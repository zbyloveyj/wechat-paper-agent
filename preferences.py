"""Local, explicit personalization. Parsing is deterministic and never invokes an LLM."""
import copy
import re
import unicodedata

import catalog as c

DEFAULT = '日常追踪'
SWITCHES = {'only_oa': '只看开放获取', 'favor_oa': '优先开放获取', 'only_journals': '只看清单期刊',
            'no_reviews': '排除综述', 'no_preprints': '隐藏预印本',
            'unread': '只推荐未读', 'affinity': '参考收藏偏好'}
EDITOR = {'audience': '科研读者', 'tone': '专业清晰', 'words': 0, 'focus': ''}
EXTRA = {'单细胞': ['single cell', 'single cells', 'scRNA-seq', 'scRNAseq'],
         '扰动预测': ['perturbation prediction', 'perturbation response', 'perturbation', 'perturbations'],
         '细胞扰动': ['perturbation', 'perturbations', 'perturb-seq'],
         '多组学': ['multi-omics', 'multiomics', 'multi-omic'],
         '肿瘤': ['tumor', 'tumour', 'cancer', 'oncology'], '肿瘤免疫': ['tumor immunity', 'cancer immunology', 'tumor immunology'],
         '蛋白质': ['protein', 'proteins'], '小鼠': ['mouse', 'mice', 'murine'],
         '动物实验': ['mice', 'mouse', 'rats', 'rat model', 'animal model', 'animal studies'],
         '临床试验': ['clinical trial', 'clinical trials'], '随机对照试验': ['randomized controlled trial', 'randomised controlled trial'],
         '多模态': ['multimodal', 'multi-modal'], '脑影像': ['neuroimaging', 'brain imaging', 'fmri'],
         '心血管': ['cardiovascular', 'cardiac'], '空间组学': ['spatial omics', 'spatial transcriptomics'],
         '精神疾病': ['psychiatric', 'mental disorder', 'mental disorders'],
         '精神病学': ['psychiatry', 'psychiatric'], '人群队列': ['cohort', 'cohorts'],
         '脑科学': ['neuroscience', 'brain', 'cortex'], '神经科学': ['neuroscience', 'neurosciences', 'neuronal'],
         '肿瘤微环境': ['tumor microenvironment', 'tumour microenvironment'],
         '免疫': ['immune', 'immunology', 'immunity'], '小鼠研究': ['mouse', 'mice', 'murine'],
         '人工智能': ['artificial intelligence', 'machine learning', 'deep learning'],
         '单细胞转录组': ['single-cell transcriptomics', 'single-cell RNA sequencing', 'scRNA-seq'],
         '多模态大模型': ['multimodal large language model', 'multimodal foundation model'],
         '基因组学': ['genomics', 'genomic'], '深度学习': ['deep learning'], '机器学习': ['machine learning']}
KNOWN = ['虚拟细胞', '数字细胞', '生物基础模型', '基础模型', '单细胞基础模型', '精神疾病与脑影像',
         '精神影像', '影像遗传学', '单细胞多组学', '空间转录组', '抑郁症', '抑郁', '脑网络',
         '脑连接', '肠脑轴', '精神分裂症', '自闭症', '孤独症', '阿尔茨海默病', '大语言模型', *EXTRA]
ABBREV = {'AJP': 'American Journal of Psychiatry', 'MP': 'Molecular Psychiatry',
          'JAMA Psychiatry': 'JAMA Psychiatry', 'NC': 'Nature Communications',
          'Nature': 'Nature', 'Science': 'Science', 'Cell': 'Cell'}
NUMBER = r'(?:\d+|[零〇一二两三四五六七八九十]+)'


def text(value, maxlen, label, allow_empty=False):
    if not isinstance(value, str) or len(value.strip()) > maxlen or (not value.strip() and not allow_empty):
        raise ValueError(f'{label}长度应在 {0 if allow_empty else 1}–{maxlen} 字之间')
    return value.strip()


def validate(raw, strings):
    name = text(raw.get('name', DEFAULT), 32, '方案名称')
    if any(ord(ch) < 32 for ch in name):
        raise ValueError('方案名称不能换行')
    prefs = raw.get('selection', {})
    writing = raw.get('writing', {})
    if not isinstance(prefs, dict) or not isinstance(writing, dict):
        raise ValueError('请检查筛选或写作设置')
    opts = {k: prefs.get(k, False) for k in SWITCHES}
    if any(type(v) is not bool for v in opts.values()):
        raise ValueError('筛选开关需要布尔值')
    opts.update({k: strings(prefs.get(k, []), 24) for k in ('favor', 'avoid', 'require')})
    limit = prefs.get('limit', 5)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('每日推荐上限为 1–100 篇')
    if opts['only_journals'] and not raw.get('journals'):
        raise ValueError('请先指定至少一本重点期刊')
    if set(map(c.norm, opts['avoid'])) & set(map(c.norm, opts['require'])):
        raise ValueError('同一关键词不能同时要求和排除')
    opts['limit'] = limit
    style = {k: text(writing.get(k, EDITOR[k]), cap, label, k == 'focus')
             for k, cap, label in [('audience', 80, '目标读者'), ('tone', 80, '行文风格'), ('focus', 800, '写作侧重')]}
    n = writing.get('words', 0)
    if type(n) is not int or (n != 0 and not 300 <= n <= 20000):
        raise ValueError('篇幅请设为 300–20000 字，或用 0 表示不限')
    style['words'] = n
    return dict(name=name, selection=opts, writing=style)


def phrases(value):
    if value in EXTRA:
        return [value, *EXTRA[value]]
    if value in KNOWN:
        return [value, *c.terms(dict(name=value, keywords=[]))]
    return [value]


def matched(value, haystack):
    for alias in phrases(value):
        normalized = c.norm(alias)
        if not normalized:
            continue
        if re.search('[\u3400-\u9fff]', normalized):
            if normalized in haystack:
                return True
        elif ' ' + normalized + ' ' in haystack:
            return True
    return False


def rank(items, profile):
    """Hard filters affect the feed. Soft preferences only reorder eligible papers."""
    rules = profile['selection']
    starred = [p for p in items if p['star'] and not p['excluded'] and p['state'] != 'hidden'] if rules['affinity'] else []
    journals = {c.journal_key(p['journal']) for p in starred if p['journal']}
    topics = {k for p in starred for k in p['hits']}
    for p in items:
        haystack = ' ' + c.norm(' '.join([p['title'], p['abstract'], *p['keywords']])) + ' '
        blocked = [w for w in rules['avoid'] if matched(w, haystack)]
        favored = [w for w in rules['favor'] if matched(w, haystack)]
        review = bool(re.search(r'\b(?:reviews?|meta[- ]?analyses|meta[- ]?analysis|systematic review|scoping review)\b|综述',
                                p['kind'] + ' ' + p['title'], re.I))
        reasons = []
        if rules['only_oa'] and not p['oa']:
            reasons.append('未确认开放获取')
        if rules['only_journals'] and not p['priority']:
            reasons.append('不在期刊清单')
        if rules['no_preprints'] and p['preprint']:
            reasons.append('预印本')
        if rules['no_reviews'] and review:
            reasons.append('综述或荟萃分析')
        if blocked:
            reasons.append('排除词 · ' + '、'.join(blocked))
        if rules['require'] and not any(matched(x, haystack) for x in rules['require']):
            reasons.append('未命中必含词')
        p['window'] = p['window'] and not reasons
        p['filtered_by'] = reasons
        p['favored'] = favored
        interests = []
        if not p['star'] and c.journal_key(p['journal']) in journals:
            interests.append('常收藏期刊')
        if not p['star'] and topics.intersection(p['hits']):
            interests.append('收藏相关主题')
        p['affinity'] = interests
        p['recommended'] = False
    items.sort(key=lambda p: (len(p['favored']), rules['favor_oa'] and p['oa'], p['priority'],
                              len(p['affinity']), p['date'], p['oa'], p['id']),
               reverse=True)
    chosen = [p for p in items if p['window'] and not p['preprint'] and not p['excluded']
              and p['state'] != 'hidden' and (not rules['unread'] or p['state'] == 'unread')]
    for p in chosen[:rules['limit']]:
        p['recommended'] = True
    return items


def writing_brief(style):
    if not style:
        return ''
    size = f"目标篇幅约 {style['words']} 字" if style['words'] else '按证据量安排篇幅'
    return ('以下仅为个人表达偏好，不提供事实，不改变原文证据、全部主图与科学性要求。\n'
            f"目标读者为{style['audience']}，采用{style['tone']}的表达。{size}。\n"
            + ('优先说明' + style['focus'] + '。\n' if style['focus'] else ''))


def number(s):
    if s.isdigit():
        return int(s)
    s = s.replace('两', '二').replace('〇', '零')
    if '十' in s:
        left, right = s.split('十', 1)
        if '十' in right:
            raise ValueError('请用阿拉伯数字表示数量')
        return number(left or '一') * 10 + number(right or '零')
    return int(''.join(str('零一二三四五六七八九'.index(k)) for k in s))


def split_words(s):
    return [x.strip(' “”…「」') for x in re.split(r'[、,，|；;]+|(?:以及|或者|和|与|及|或)(?=\s*[\u4e00-\u9fffA-Za-z])', s)
            if x.strip()]


def new_topic(name):
    return {'name':name, 'keywords':list(EXTRA.get(name, [])), 'enabled':True}


def parse(base, sentence, journal_names):
    """Return an editable proposal and unrecognized clauses. No I/O or mutation."""
    request = unicodedata.normalize('NFKC', text(sentence, 1600, '需求'))
    p = copy.deepcopy(base)
    rules, style = p['selection'], p['writing']
    notes, skipped = [], []
    journal_map = {k.casefold(): k for k in journal_names + p['journals']}
    journal_map.update({k.casefold(): v for k, v in ABBREV.items()})
    topic_parts, append = [], False
    def put(container, k, value, label):
        container[k] = value
        notes.append(label)
    def add_words(k, words, label):
        put(rules, k, list(dict.fromkeys(rules[k] + words)), label + ' · ' + '、'.join(words))
    # Preserve lists of journal names and topics, including input using western commas.
    groups = []
    for part in re.split(r'[,;\n。！？!?]+', request):
        part = part.strip()
        if not part:
            continue
        if groups and ((part.casefold() in journal_map and any(
                k in groups[-1].casefold() for k in journal_map)) or
                (part in KNOWN and re.match('^(?:主题|检索|追踪|关注|优先|排除|必含)', groups[-1]))):
            groups[-1] += '、' + part
        else:
            groups.append(part)
    parts = []
    for group in groups:
        if re.match(r'^(?:写作侧重|风格|重点讲|写作要求|解读重点|先讲|先介绍)', group):
            parts.append(group)
        else:
            parts.extend(re.split(r'(?<=[\u4e00-\u9fffA-Za-z0-9)])(?<!OA)(?<!不)(?<!开放获取)(?<!期刊)(?=优先|排除|不要|面向|写给|最多|只看|只要|仅限|必含|重点讲|参考收藏)', group, flags=re.I))
    for clause in parts:
        chunk = clause.strip()
        if not chunk:
            continue
        before = len(notes)
        # Parse time and lookback independently so a single clause can contain both.
        hour = re.search(r'(?:每天|每日|早上|上午|中午|下午|晚上|早晨|凌晨|早晚|早|晚|定时|在)*(' + NUMBER +
                         r')(?::(\d{1,2})|[点时](半|' + NUMBER + r'分?)?)', chunk)
        if hour:
            hh, part = number(hour[1]), hour[2] or hour[3] or '0'
            mm = 30 if part == '半' else number(part.rstrip('分'))
            if hh < 12 and re.search('下午|晚|中午', hour[0]):
                hh += 12
            if hh == 12 and re.search('凌晨|晚上', hour[0]):
                hh = 0
            put(p, 'at', f'{hh:02d}:{mm:02d}', '每天 ' + f'{hh:02d}:{mm:02d}')
            chunk = chunk.replace(hour[0], ' ')
        days = re.search(r'(?:过去|最近|近|回看|检索最近)?\s*(' + NUMBER + r')\s*(天|日内|周|星期)', chunk)
        if days:
            n = number(days[1]) * (7 if days[2] in ('周', '星期') else 1)
            put(p, 'days', n, f'近 {n} 天')
            chunk = chunk.replace(days[0], ' ')
        elif '今天' in chunk or '今日' in chunk:
            put(p, 'days', 1, '仅今天')
            chunk = re.sub('今天|今日', '', chunk)
        amount = re.search(r'(?:每天|每日|最多|只要|给我|推荐|精选|上限|不超过|取前|前|推送|选出|只推|保留|\s)*(' + NUMBER + r')\s*篇', chunk)
        if amount:
            n = number(amount[1])
            put(rules, 'limit', n, f'最多推荐 {n} 篇')
            chunk = chunk.replace(amount[0], ' ')
        size = re.search(r'(?:每篇|目标|篇幅|长度|约|写到|控制在|写|大约|\s)*(\d{3,5})\s*字(?:左右|上下)?', chunk)
        if size:
            put(style, 'words', int(size[1]), '约 ' + size[1] + ' 字')
            chunk = chunk.replace(size[0], ' ')
        if re.fullmatch(r'(?:优先(?:看)?\s*(?:OA|开放获取)|(?:OA|开放获取)\s*优先)', chunk, re.I):
            rules['only_oa'] = False
            put(rules, 'favor_oa', True, '优先开放获取')
            continue
        if re.fullmatch(r'(?:优先(?:看)?)?(?:高水平期刊|顶刊|重点期刊)(?:优先)?', chunk):
            put(rules, 'only_journals', False, '清单期刊优先')
            continue
        for pattern, key, val, label in [
            (r'暂停(?:自动)?追踪|关闭自动(?:追踪|检索)', 'enabled', False, '暂停自动追踪'),
            (r'开启自动(?:追踪|检索)|恢复(?:自动)?追踪', 'enabled', True, '启用自动追踪'),
            (r'不限(?:OA|开放获取)|(?:也看|包括|允许|包含)非(?:OA|开放获取)|不要求(?:OA|开放获取)', 'only_oa', False, '不限开放状态'),
            (r'(?:(?:仅限|只看|只要|仅看|仅要|必须是|只接受|仅|要求|只要是)\s*)?(?:OA\b|开放获取|开放访问)(?:的)?(?:论文|文章)?$', 'only_oa', True, '仅开放获取'),
            (r'不限期刊|所有期刊|取消期刊限制', 'only_journals', False, '不限期刊'),
            (r'只看(?:重点期刊|清单期刊|顶刊)|仅限(?:重点期刊|清单期刊|顶刊)', 'only_journals', True, '仅期刊清单'),
            (r'只(?:看|推荐)未读', 'unread', True, '只推荐未读'),
            (r'(?:包括|也推荐|也看)已读', 'unread', False, '包含已读'),
            (r'(?:根据|参考|按)(?:我的)?收藏(?:推荐|排序|偏好)?', 'affinity', True, '参考收藏偏好'),
            (r'不参考收藏|关闭收藏偏好', 'affinity', False, '关闭收藏偏好'),
        ]:
            # Avoid interpreting a negated condition as a positive request.
            if key == 'affinity' and val and '不参考' in chunk:
                continue
            if key == 'only_oa' and val and not re.fullmatch(pattern, chunk.strip(), re.I):
                continue
            if re.search(pattern, chunk, re.I):
                put(p if key == 'enabled' else rules, key, val, label)
                if key == 'only_oa':
                    rules['favor_oa'] = False
                chunk = re.sub(pattern, '', chunk, flags=re.I).strip()
        chunk = re.sub(r'^(?:(?:请|帮我|我想|我的|希望|给我|每天|每日|自动|定时|按时|只需要|的|\s)+)', '', chunk).strip()
        if not chunk:
            if len(notes) == before:
                skipped.append(clause.strip())
            continue
        if re.match(r'^(面向|受众|读者|写给|给.+看)', chunk):
            audience = re.sub(r'^(?:面向|受众|读者|写给|给)(?:是|为|:)?\s*|(?:阅读|看)$', '', chunk)
            put(style, 'audience', audience, '读者 · ' + audience)
            continue
        m = re.match(r'^(?:风格|语气|文风)(?:是|为|:)?\s*(.+)$', chunk)
        if m or re.fullmatch('通俗易懂|深入浅出|深入解读|学术严谨|严谨专业|口语化|通俗科普', chunk):
            put(style, 'tone', m[1] if m else chunk, chunk)
            continue
        m = re.match(r'^(?:写作侧重|侧重|重点讲|重点写|着重|写作要求|解读重点|关注点)[:为是]?\s*(.+)$', chunk)
        if m or re.match('先讲|先说|先写|先介绍|先梳理', chunk):
            put(style, 'focus', m[1] if m else chunk, '写作 · ' + chunk)
            continue
        m = re.match(r'^(排除|隐藏|不要|不看|过滤掉|剔除|去掉|不含|包括|保留|也看|允许|恢复|包含)(.+)$', chunk)
        if m:
            negative = m[1] in ('排除','隐藏','不要','不看','过滤掉','剔除','去掉','不含')
            rest = []
            for w in split_words(m[2].strip(' :')):
                if re.fullmatch('预印本|preprints?', w, re.I):
                    put(rules, 'no_preprints', negative, '隐藏预印本' if negative else '预印本单列')
                elif re.fullmatch(r'综述(?:文章|论文)?|文献综述|系统综述|荟萃分析|Meta分析|reviews?', w, re.I):
                    put(rules, 'no_reviews', negative, '排除综述' if negative else '保留综述')
                elif negative:
                    rest.append(w)
                else:
                    skipped.append(m[1] + w)
            if rest:
                add_words('avoid', rest, '排除')
            continue
        if chunk in ('清空排除词', '清空优先词', '清空必含词'):
            put(rules, {'清空排除词':'avoid', '清空优先词':'favor', '清空必含词':'require'}[chunk], [], chunk)
            continue
        m = re.match(r'^(必含词|必含|需包含|必须包含|必须含有|关键词必须有|优先词|优先推荐|优先看|偏好|优先|重点期刊|只看期刊|期刊|仅限|只看|只要)[:为是]?\s*(.+)$', chunk)
        if m:
            prefix, value = m.groups()
            words = split_words(value)
            if prefix.startswith(('必','需','关键词')):
                add_words('require', words, '必含其一')
                continue
            if '期刊' in prefix or (words and all(w.casefold() in journal_map for w in words)):
                js = [journal_map.get(w.casefold(), w) for w in words]
                put(p, 'journals', js, '期刊 · ' + '、'.join(js))
                rules['only_journals'] = prefix in ('只看期刊', '只看', '仅限', '只要')
                continue
            if prefix.startswith(('优先', '偏好')):
                add_words('favor', words, '优先')
                continue
        explicit = re.match(r'^(新增主题|添加主题|增加主题|追加|新增|加上|研究方向|主题|只追踪|追踪|检索|重点关注|只关注|关注|主要看|查找|搜索|只看|只要|仅限|看|搜|找)(?:为|是|:)?\s*', chunk)
        if explicit:
            append = append or explicit[1] in ('新增主题','添加主题','增加主题','追加','新增','加上')
            chunk = chunk[explicit.end():].strip()
        chunk = re.sub(r'^(?:关于|有关|的|一下|\s)+|(?:相关)?(?:的)?(?:论文|文章|文献|研究|方向)$', '', chunk).strip()
        if not chunk:
            continue
        pattern = '|'.join(re.escape(x) for x in sorted(KNOWN, key=len, reverse=True))
        protected = re.sub(pattern, lambda m: m[0].replace('与', '~'), chunk)
        values = [v.replace('~', '与') for v in split_words(protected)]
        if values and (explicit or all(w in KNOWN for w in values)) and not re.search(
                r'影响因子|按.+排序|大于|高于|每周|高引用|开源代码|IF\s*[><]|排名', chunk, re.I):
            topic_parts.extend(values)
        else:
            skipped.append(chunk)
    if topic_parts:
        existing = {t['name']: t for t in p['topics']}
        updated = dict(existing) if append else {}
        for name in topic_parts:
            bilingual = re.fullmatch(r'(.+?)\s*\(([^()]+)\)', name)
            if bilingual:
                name = bilingual[1].strip()
                updated[name] = dict(name=name, keywords=[bilingual[2].strip()], enabled=True, exact=True)
            else:
                updated[name] = dict(existing.get(name, new_topic(name)), enabled=True)
                if c.terms(updated[name]) == [name] and re.search('[\u4e00-\u9fff]', name):
                    notes.append('原词检索，建议补充英文 · ' + name)
        put(p, 'topics', list(updated.values()), ('添加' if append else '追踪') + ' · ' + '、'.join(topic_parts))
    return p, notes, skipped
