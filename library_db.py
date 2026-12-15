"""Private SQLite library. One store shared by the UI, daily task and MCP tools."""
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

import catalog as c
import preferences as pref

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get('PAPER_RADAR_HOME') or ROOT / '.radar').resolve()
STATES = ('unread', 'reading', 'queued', 'read', 'hidden')


def dump(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def key(data):
    return hashlib.sha256(dump(data).encode()).hexdigest()[:24]


def connect():
    HOME.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(HOME / 'radar.sqlite', timeout=20)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript("""
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS profiles(name TEXT PRIMARY KEY, body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS papers(
        id INTEGER PRIMARY KEY, data TEXT NOT NULL, first_seen TEXT NOT NULL,
        state TEXT DEFAULT 'unread', star INTEGER DEFAULT 0, note TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS aliases(alias TEXT PRIMARY KEY, paper INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS excluded(doi TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS runs(
        id INTEGER PRIMARY KEY, started TEXT, finished TEXT, status TEXT, profile TEXT, info TEXT);
    CREATE TABLE IF NOT EXISTS cursors(k TEXT PRIMARY KEY, day TEXT);
    """)
    return db


def strings(items, count=25):
    if not isinstance(items, list) or len(items) > count:
        raise ValueError(f'请输入最多 {count} 项')
    result = []
    for s in items:
        if not isinstance(s, str) or not (1 <= len(s.strip()) <= 100) or any(ch in s for ch in '"\n\r\\') or not c.norm(s):
            raise ValueError('名称与关键词须为 1–100 字，不能包含双引号或换行')
        if s.strip() not in result:
            result.append(s.strip())
    return result


def validate(data):
    if not isinstance(data, dict) or type(data.get('days')) is not int or not 1 <= data['days'] <= 90:
        raise ValueError('回看天数应在 1–90 天之间')
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(data.get('at', ''))):
        raise ValueError('请使用 24 小时制，例如 08:00')
    if type(data.get('enabled')) is not bool or not isinstance(data.get('topics'), list) or not 1 <= len(data['topics']) <= 12:
        raise ValueError('请配置 1–12 个主题')
    topics = []
    for t in data['topics']:
        if not isinstance(t, dict) or type(t.get('enabled')) is not bool:
            raise ValueError('主题配置有误')
        name = strings([t.get('name')])[0]
        if any(x['name'].casefold() == name.casefold() for x in topics):
            raise ValueError('主题名称重复')
        topic = dict(name=name, keywords=strings(t.get('keywords', []), 12), enabled=t['enabled'])
        if t.get('exact') is True:
            topic['exact'] = True
        topics.append(topic)
    if not any(t['enabled'] for t in topics):
        raise ValueError('请至少启用一个主题')
    return dict(at=data['at'], days=data['days'], enabled=data['enabled'], topics=topics,
                journals=strings(data.get('journals', []), 250), **pref.validate(data, strings))


def config(db):
    s = db.execute("SELECT v FROM settings WHERE k='profile'").fetchone()
    return validate(json.loads(s[0] if s else (ROOT / 'topics.json').read_text(encoding='utf-8')))


def profiles(db):
    saved = {r['name']: validate(json.loads(r['body'])) for r in db.execute('SELECT * FROM profiles ORDER BY name')}
    active_profile = config(db)
    saved[active_profile['name']] = active_profile
    return saved


def save_config(db, profile, *, expected=None, create=False):
    p = validate(profile)
    with db:
        db.execute('BEGIN IMMEDIATE')
        before = config(db)
        saved = profiles(db)
        if expected is not None and expected != key(saved):
            raise ValueError('方案已在其他窗口更新，请重新打开设置')
        if create and p['name'] in saved:
            raise ValueError('该名称已使用，请另取一个方案名')
        if p['name'] not in saved and len(saved) >= 30:
            raise ValueError('最多保存 30 套方案')
        db.execute('INSERT OR IGNORE INTO profiles VALUES(?,?)', (before['name'], dump(before)))
        db.execute('INSERT OR REPLACE INTO profiles VALUES(?,?)', (p['name'], dump(p)))
        db.execute("INSERT OR REPLACE INTO settings VALUES('profile', ?)", (dump(p),))
    return p


def remove_profile(db, name, expected):
    with db:
        db.execute('BEGIN IMMEDIATE')
        if key(profiles(db)) != expected:
            raise ValueError('方案已变化，请重新打开设置')
        if config(db)['name'] == name:
            raise ValueError('不能移除当前方案，请先切换')
        if not db.execute('DELETE FROM profiles WHERE name=?', (name,)).rowcount:
            raise ValueError('找不到该方案')
    return {'removed': True}


def preview(db, base, request=''):
    profile = validate(base)
    notes, skipped = [], []
    if request:
        source = json.loads((ROOT / 'topics.json').read_text(encoding='utf-8'))
        proposed, notes, skipped = pref.parse(profile, request, source['journals'])
        profile = validate(proposed)
    items = papers(db, profile, str(c.now().date()))
    candidates = [p for p in items if visible(p)]
    return dict(profile=profile, changes=notes, skipped=skipped,
                terms={t['name']: c.terms(t) for t in active(profile)},
                candidates=len(candidates), priority=sum(p['priority'] for p in candidates),
                preprints=sum(p['preprint'] and p['window'] and not p['excluded'] and p['state'] != 'hidden' for p in items),
                picks=[dict(title=p['title'], id=p['id'], favored=p['favored']) for p in candidates if p['recommended']])


def exclude(db, ids):
    values = {c.doi(x) for x in ids}
    if '' in values or len(values) > 10000:
        raise ValueError('请使用有效 DOI 或 doi.org 链接，最多一万条')
    with db:
        db.executemany('INSERT OR IGNORE INTO excluded VALUES(?)', [(v,) for v in values])
    return db.execute('SELECT COUNT(*) FROM excluded').fetchone()[0]


def identities(p):
    aliases = [k + ':' + p[k] for k in ['doi', 'pmid', 'pmcid'] if p[k]]
    title = c.norm(p['title'])
    if len(title) >= 32:
        aliases.append('title:' + key([title, p['date'][:4]]))
    return aliases


def put(db, p, topic, source, hits, timestamp):
    keys = identities(p)
    row = None
    for alias in keys:
        candidate = db.execute('SELECT papers.id, data FROM aliases JOIN papers ON paper=papers.id WHERE alias=?',
                               (alias,)).fetchone()
        if candidate:
            old = json.loads(candidate['data'])
            if p['doi'] and old['doi'] and old['doi'] != p['doi']:
                continue
            row = candidate
            break
    paper = dict(p, sources=[source], hits={topic: hits})
    if row:
        pid = row['id']
        paper = old
        if p['date'] < old['date']:
            paper['date'], paper['date_basis'] = p['date'], p['date_basis']
        for k in ['doi', 'pmcid', 'pmid', 'journal', 'authors', 'kind']:
            paper[k] = paper[k] or p[k]
        if len(p['abstract']) > len(paper['abstract']):
            paper['abstract'] = p['abstract']
        paper['keywords'] = sorted(set(paper['keywords'] + p['keywords']))
        paper['oa'] |= p['oa']
        paper['preprint'] &= p['preprint']
        if p['doi']:
            paper['url'] = p['url']
        paper['sources'] = sorted(set(paper['sources'] + [source]))
        paper['hits'][topic] = sorted(set(paper['hits'].get(topic, []) + hits))
        db.execute('UPDATE papers SET data=? WHERE id=?', (dump(paper), pid))
    else:
        pid = db.execute('INSERT INTO papers(data,first_seen) VALUES(?,?)', (dump(paper), timestamp)).lastrowid
    db.executemany('INSERT OR IGNORE INTO aliases VALUES(?,?)', [(k, pid) for k in keys])
    return not row


def mark(db, pid, *, state=None, star=None, note=None):
    if state is not None and state not in STATES:
        raise ValueError('状态无效')
    if star is not None and type(star) is not bool:
        raise ValueError('收藏状态无效')
    if note is not None and (not isinstance(note, str) or len(note) > 5000):
        raise ValueError('笔记最多 5000 字')
    with db:
        exists = db.execute('UPDATE papers SET state=COALESCE(?,state),star=COALESCE(?,star),'
                            'note=COALESCE(?,note) WHERE id=?', (state, star, note, pid)).rowcount
        if not exists:
            raise ValueError('未找到文献')
    return {'id': pid, 'saved': True}


def active(profile):
    return [t for t in profile['topics'] if t['enabled']]


def papers(db, profile, today):
    today = c.dt.date.fromisoformat(today)
    start = str(today - c.dt.timedelta(days=profile['days'] - 1))
    preferred = {c.journal_key(j) for j in profile['journals']}
    blocked = {x[0] for x in db.execute('SELECT doi FROM excluded')}
    result = []
    for r in db.execute('SELECT * FROM papers ORDER BY id DESC'):
        p = json.loads(r['data'])
        for field, cap in [('title', 800), ('abstract', 6000)]:
            p[field] = c.clean(p[field], cap)
        hits = {t['name']: h for t in active(profile) if (h := c.matches(t, p))}
        p.update(id=r['id'], state=r['state'], star=bool(r['star']), note=r['note'], first_seen=r['first_seen'],
                 fresh=r['first_seen'][:10] == str(today), excluded=p['doi'] in blocked,
                 window=bool(hits) and start <= p['date'] <= str(today), hits=hits,
                 priority=not p['preprint'] and c.journal_key(p['journal']) in preferred)
        result.append(p)
    return pref.rank(result, profile)


def visible(p):
    return p['window'] and not p['excluded'] and p['state'] != 'hidden' and not p['preprint']


def recommendations(db, new_only=False):
    profile = config(db)
    rows = papers(db, profile, str(c.now().date()))
    fields = ('id', 'title', 'doi', 'date', 'journal', 'url', 'hits', 'favored', 'affinity', 'oa', 'priority', 'fresh')
    return dict(scheme=profile['name'], limit=profile['selection']['limit'],
                papers=[{k: p[k] for k in fields} for p in rows if p['recommended'] and (not new_only or p['fresh'])])


def recent(db, n=8):
    return [dict(json.loads(r['info']), id=r['id'], started=r['started'], finished=r['finished'], status=r['status'])
            for r in db.execute('SELECT * FROM runs ORDER BY id DESC LIMIT ?', (n,))]


def snapshot(db):
    profile = config(db)
    day = str(c.now().date())
    items = papers(db, profile, day)
    vocabulary = {t['name']: c.terms(t) for t in profile['topics']}
    suggestions = {}
    for name, known in vocabulary.items():
        counts = collections.Counter(c.norm(k) for p in items if name in p['hits'] and visible(p)
                                     for k in set(p['keywords']) if 3 <= len(k) <= 60)
        suggestions[name] = [k for k, n in counts.most_common(30) if n > 1 and k not in map(c.norm, known)][:5]
    saved = profiles(db)
    return dict(profile=profile, profiles=list(saved.values()), revision=key(saved), today=day, papers=items,
                runs=recent(db), terms=vocabulary,
                suggestions=suggestions, excluded=db.execute('SELECT COUNT(*) FROM excluded').fetchone()[0])
