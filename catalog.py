"""Search profiles, explicit dates, and bibliographic adapters. All input is data."""
import datetime as dt
import html
import json
import re
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen

CST = dt.timezone(dt.timedelta(hours=8))
EUROPE = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search'
CROSSREF = 'https://api.crossref.org/works'
RULES = [
    (r'虚拟细胞|数字细胞|virtual cell|digital cell',
     ['virtual cell', 'digital cell', 'whole-cell model', 'cellular digital twin',
      'in silico cell', 'virtual human cell', 'AI virtual cell', 'virtual single cell']),
    (r'基础模型|基座模型|foundation model|生物大模型',
     ['foundation model', 'foundation models', 'single-cell foundation model',
      'biological foundation model', 'protein language model', 'genomic language model',
      'RNA language model', 'DNA language model', 'cell language model', 'scGPT', 'Geneformer']),
    (r'精神疾病与脑影像|精神影像|影像精神|psychiatric neuroimaging',
     ['depression', 'major depressive disorder', 'anhedonia', 'schizophrenia',
      'bipolar disorder', 'psychiatric disorders', 'psychosis', 'autism']),
    (r'空间转录组|spatial transcriptom', ['spatial transcriptomics', 'spatial transcriptome', 'spatial omics']),
    (r'单细胞多组学|single.cell multi', ['single-cell multiomics', 'single-cell multi-omics', 'single cell multiome']),
    (r'抑郁|depression', ['depression', 'major depressive disorder', 'depressive symptoms', 'anhedonia']),
    (r'脑网络|脑连接|brain connectivity', ['brain network', 'brain connectivity', 'functional connectome']),
    (r'肠脑轴|gut.brain', ['gut-brain axis', 'microbiota-gut-brain axis', 'brain-gut axis']),
    (r'精神分裂', ['schizophrenia', 'psychosis']),
    (r'自闭症|孤独症', ['autism', 'autism spectrum disorder']),
    (r'阿尔茨海默|阿尔兹海默', ['Alzheimer disease', "Alzheimer's disease", 'Alzheimer dementia']),
    (r'影像遗传', ['imaging genetics', 'imaging genomics', 'neuroimaging genetics']),
    (r'大语言模型|大模型应用', ['large language model', 'large language models', 'LLM']),
]
BRAIN = ['brain', 'fMRI', 'neuroimaging', 'MRI', 'connectivity', 'connectome',
         'connectivity gradients', 'functional network', 'cortex', 'cortical', 'neural circuits']
BIOMED = ('cell cells cellular genomic genomics genome genomes transcriptomics transcriptomic gene genes '
          'DNA RNA protein proteins omics bioinformatics perturbation drug drugs '
          'biomedical clinical medical pathology disease diseases cancer tumor tumour brain neuronal EEG '
          'fMRI MRI biological enzymatic enzyme patient patients diagnostic '
          'healthcare therapies therapeutics microbiome microbiota epigenetic radiology receptor '
          'histology histopathology tissue tissues biomarkers metabolism phenotype phenotypes biology '
          'metabolomics methylation immune oncology therapeutic immunology').lower().split()
PRIORITY_ALIASES = {
    'am j psychiatry': 'american journal of psychiatry', 'mol psychiatry': 'molecular psychiatry',
    'nat commun': 'nature communications', 'nat methods': 'nature methods',
    'nat med': 'nature medicine', 'nat genet': 'nature genetics', 'nat biotechnol': 'nature biotechnology',
    'transl psychiatry': 'translational psychiatry', 'nat neurosci': 'nature neuroscience',
    'cell rep': 'cell reports', 'sci adv': 'science advances', 'biol psychiatry': 'biological psychiatry',
    'nature aging': 'nature aging', 'nature ageing': 'nature aging',
}


def now():
    return dt.datetime.now(CST)


def clean(value, limit=800):
    s = re.sub(r'<[^>]*>', ' ', html.unescape(str(value or '')))
    return ' '.join(s.split())[:limit]


def norm(s):
    return ' '.join(re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', str(s)).casefold()))


def journal_key(s):
    s = norm(s).removeprefix('the ')
    return PRIORITY_ALIASES.get(s, s)


def terms(topic):
    if topic.get('exact'):
        return topic['keywords'] or [topic['name']]
    if topic['name'] == '单细胞基础模型':
        return list(dict.fromkeys(['single-cell foundation model', 'single cell foundation models',
                                  'cell language model', 'scGPT', 'Geneformer'] + topic['keywords']))
    words = [w for pattern, entries in RULES if re.search(pattern, topic['name'], re.I) for w in entries]
    words.extend(topic['keywords'])
    # Free English phrases outside the curated profiles are also directly searchable.
    if not words:
        words = [topic['name']]
    return list(dict.fromkeys(w.strip() for w in words if w.strip()))


def context(topic):
    name = topic['name']
    if topic.get('exact'):
        return []
    if re.search(RULES[2][0], name, re.I):
        return BRAIN
    if re.search(RULES[1][0], name, re.I) and not re.search('通用|不限领域', name):
        return BIOMED
    return []


def matches(topic, paper):
    full = ' ' + norm(paper['title'] + ' ' + paper.get('abstract', '') + ' ' +
                      ' '.join(paper.get('keywords', []))) + ' '
    def found(word):
        value = norm(word)
        if re.search('[\u3400-\u9fff]', value):
            return value in full
        return (' ' + value + ' ') in full or (value.endswith(('cell', 'model', 'twin', 'network'))
                                                 and ' ' + value + 's ' in full)
    hits = [w for w in terms(topic) if found(w)]
    extra = context(topic)
    if not hits or (extra and not any(found(x) for x in extra)):
        return []
    if not topic.get('exact') and topic['name'] == '单细胞基础模型' and not any(
            found(w) for w in ('single cell','single cells','scRNA-seq','scGPT','Geneformer','cell language model')):
        return []
    if extra == BRAIN:
        title = ' ' + norm(paper['title']) + ' '
        if not any(' ' + norm(w) + ' ' in title for w in hits + BRAIN + ['neural', 'cerebral', 'fnirs']):
            return []
        if not any(found(x) for x in BRAIN[1:] + ['functional brain', 'brain networks', 'fnirs', 'brain structure']):
            return []
    return hits


def query(topic):
    def group(words):
        return '(' + ' OR '.join('TITLE_ABS:"' + w + '"' for w in words) + ')'
    q = group(terms(topic))
    if context(topic) == BRAIN:
        q += ' AND (' + ' OR '.join('TITLE_ABS:' + x for x in BRAIN[:6]) + ')'
    return q


def fetch(url, params):
    req = Request(url + '?' + urlencode(params), headers={
        'User-Agent': 'WeChatPaperAgent/2.0 (https://github.com/zbyloveyj/wechat-paper-agent)',
        'Accept': 'application/json'})
    for attempt in range(2):
        try:
            with urlopen(req, timeout=38) as r:
                raw = r.read(14_000_001)
                if len(raw) > 14_000_000:
                    raise ValueError('返回数据过大')
                return json.loads(raw)
        except HTTPError as e:
            if attempt or e.code not in (429, 500, 502, 503, 504):
                raise
            wait = e.headers.get('Retry-After', '3')
            if wait.isdigit() and int(wait) > 15:
                raise
            time.sleep(int(wait) if wait.isdigit() else 3)
        except (URLError, TimeoutError, ConnectionError):
            if attempt:
                raise
            time.sleep(1)


def doi(value):
    s = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '', str(value or '').lower().strip())
    return s if re.fullmatch(r'10\.\d{4,9}/[^\s<>"#]+', s) else ''


def date_exact(value):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(value)):
        return ''
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        return ''


def normalize(raw):
    """The same validation applies to built-in and user-configured MCP sources."""
    if not isinstance(raw, dict):
        return None
    p = {k: clean(raw.get(k), n) for k, n in (
        ('title', 800), ('abstract', 6000), ('journal', 250), ('authors', 600),
        ('pmcid', 25), ('pmid', 20), ('kind', 100), ('date_basis', 60))}
    p['doi'] = doi(raw.get('doi'))
    p['date'] = date_exact(raw.get('date'))
    if not re.fullmatch('PMC[0-9]+', p['pmcid']):
        p['pmcid'] = ''
    if not p['pmid'].isdigit():
        p['pmid'] = ''
    if not p['title'] or not p['date'] or not (p['doi'] or p['pmid'] or p['pmcid']):
        return None
    p['oa'] = raw.get('oa') is True
    p['preprint'] = raw.get('preprint') is True or 'preprint' in p['kind'].lower()
    p['keywords'] = [clean(k, 80) for k in raw['keywords'][:20] if isinstance(k, str)] if isinstance(raw.get('keywords'), list) else []
    p['url'] = ('https://doi.org/' + quote(p['doi'], safe='/():;._-') if p['doi'] else
                'https://europepmc.org/articles/' + p['pmcid'] if p['pmcid'] else
                'https://pubmed.ncbi.nlm.nih.gov/' + p['pmid'] + '/')
    return p


def from_europe(r):
    j = (r.get('journalInfo') or {}).get('journal') or {}
    types = (r.get('pubTypeList') or {}).get('pubType', [])
    return dict(title=r.get('title'), abstract=r.get('abstractText'), authors=r.get('authorString'),
                journal=j.get('title') or r.get('journalTitle') or j.get('medlineAbbreviation'),
                kind=', '.join(types), preprint=r.get('source') == 'PPR',
                date=r.get('firstPublicationDate'), date_basis='首次发表记录',
                pmid=r.get('pmid'), pmcid=r.get('pmcid'), doi=r.get('doi'),
                oa=r.get('isOpenAccess') == 'Y', keywords=(r.get('keywordList') or {}).get('keyword', []))


def europe(topic, start, end):
    q = f'{query(topic)} AND FIRST_PDATE:[{start} TO {end}]'
    items, cursor = [], '*'
    for _ in range(5):
        r = fetch(EUROPE, dict(query=q, sort='FIRST_PDATE_D desc', resultType='core',
                               format='json', pageSize=50, cursorMark=cursor))
        rows = r.get('resultList', {}).get('result')
        if not isinstance(rows, list) or not isinstance(r.get('hitCount'), int):
            raise ValueError('Europe PMC 响应格式异常')
        items += [from_europe(x) for x in rows]
        nxt = r.get('nextCursorMark')
        if len(items) >= r['hitCount'] or not rows or not nxt or nxt == cursor:
            break
        cursor = nxt
    return dict(papers=items, truncated=len(items) < r['hitCount'], query=q, total=r['hitCount'])


def from_crossref(r):
    dates = []
    for field, label in [('published-online', '在线发表'), ('published-print', '印刷发表'), ('published', '出版记录')]:
        parts = (r.get(field) or {}).get('date-parts') or [[]]
        if len(parts[0]) == 3:
            try:
                dates.append((dt.date(*parts[0]).isoformat(), label))
            except (TypeError, ValueError):
                pass
    date, basis = min(dates, key=lambda d: d[0]) if dates else ('', '')
    authors = ', '.join(' '.join(str(a.get(k, '')) for k in ('given', 'family')).strip()
                        for a in r.get('author', [])[:10])
    return dict(title=(r.get('title') or [''])[0], abstract=r.get('abstract'), authors=authors,
                journal=(r.get('container-title') or [''])[0], kind=r.get('type'),
                date=date, date_basis=basis, doi=r.get('DOI'),
                oa=any(re.search(r'^https?://creativecommons\.org/(?:licenses|publicdomain)/',
                                 x.get('URL') or '') for x in r.get('license', [])))


def crossref(topic, start, end):
    # Crossref title search is relevance ranked. Never treat the first page as an exhaustive census.
    words = terms(topic)
    if context(topic) == BRAIN:
        words = ['depression brain imaging', 'schizophrenia brain connectivity', 'bipolar disorder neuroimaging'] + topic['keywords']
    else:
        words = list(dict.fromkeys(words[:2] + topic['keywords'][:2]))
    output = []
    for i, phrase in enumerate(words[:4]):
        if i:
            time.sleep(1.1)
        data = fetch(CROSSREF, {'query.title': phrase, 'rows': 35, 'filter':
                     f'from-pub-date:{start},until-pub-date:{end},type:journal-article',
                     'select': 'DOI,title,abstract,container-title,author,published,published-online,published-print,license,type'})
        rows = data.get('message', {}).get('items')
        if not isinstance(rows, list):
            raise ValueError('Crossref 响应格式异常')
        output.extend(from_crossref(x) for x in rows)
    return dict(papers=output, query=' | '.join(words[:4]), sampled=True)
