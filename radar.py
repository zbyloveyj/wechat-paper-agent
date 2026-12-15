"""Rolling literature monitor. Run 'python radar.py serve' or 'python radar.py sync'."""
import argparse
import concurrent.futures
from contextlib import closing
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

import catalog as c
import library_db as lib
import mcp_bridge as bridge


def source_names():
    return ['Europe PMC', 'Crossref' + (' · MCP' if bridge.installed() else '')] + [
        'MCP · ' + s['name'] for s in bridge.sources()]


def providers():
    def cross(topic, start, end):
        if not bridge.installed():
            return c.crossref(topic, start, end)
        try:
            return bridge.search(bridge.builtin('crossref_search'), topic, start, end)
        except Exception as exc:
            data = c.crossref(topic, start, end)
            data['fallback'] = error_name(exc)
            return data
    result = {'Europe PMC': c.europe, 'Crossref': cross}
    for s in bridge.sources():
        result['MCP · ' + s['name']] = lambda t, a, b, spec=s: bridge.search(spec, t, a, b)
    return result


def error_name(exc):
    while getattr(exc, 'exceptions', None):
        exc = exc.exceptions[0]
    return type(exc).__name__ + (' ' + str(exc.code) if getattr(exc, 'code', None) else '')


def window(day, days, last=None):
    start = day - dt.timedelta(days=days - 1)
    if last:
        start = min(start, dt.date.fromisoformat(last))
    return str(start), str(day)


def claim(db, point, force):
    db.execute('BEGIN IMMEDIATE')
    profile = lib.config(db)
    stamp = point.isoformat(timespec='seconds')
    # Keep the original scheduling key for existing configurations. Editing preferences
    # can re-rank a cached library without spending another network scan.
    search_settings = {k: profile[k] for k in ('topics', 'journals', 'days', 'at', 'enabled')}
    profile_id = lib.key([search_settings, bridge.sources()])
    with db:
        db.execute("UPDATE runs SET status='interrupted',finished=? WHERE status='running' AND started<?",
                   (stamp, (point - dt.timedelta(hours=2)).isoformat(timespec='seconds')))
        if db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone():
            return {'status': 'busy'}
        if not force:
            if not profile['enabled'] or point.strftime('%H:%M') < profile['at']:
                return {'status': 'waiting'}
            attempts = db.execute("SELECT * FROM runs WHERE profile=? AND started>=? ORDER BY id DESC",
                                  (profile_id, str(point.date()) + 'T' + profile['at'])).fetchall()
            if attempts and (attempts[0]['status'] == 'ok' or len(attempts) >= 4):
                return {'status': 'already_ran'}
            if attempts and point - dt.datetime.fromisoformat(attempts[0]['started']) < dt.timedelta(minutes=30):
                return {'status': 'retry_later'}
        a, b = window(point.date(), profile['days'])
        info = dict(start=a, end=b, checks=[], added=0, duplicates=0, excluded=0,
                    scheme=profile['name'], query_key=lib.key([profile['topics'], profile['days']]))
        rid = db.execute("INSERT INTO runs(started,status,profile,info) VALUES(?,'running',?,?)",
                         (stamp, profile_id, lib.dump(info))).lastrowid
    return rid, stamp, profile, info


def make_jobs(db, profile, day, adapters):
    jobs = []
    for source, fn in adapters.items():
        for t in lib.active(profile):
            fingerprint = lib.key([source, t, c.terms(t), c.context(t)])
            last = db.execute('SELECT day FROM cursors WHERE k=?', (fingerprint,)).fetchone()
            start, end = window(day, profile['days'], last[0] if last else None)
            jobs.append((source, fn, t, fingerprint, start, end))
    return jobs


def retrieve(job):
    source, fn, topic, code, start, end = job
    check = dict(source=source, topic=topic['name'], start=start, end=end, hit=0, received=0, rejected=0)
    rows = []
    try:
        result = fn(topic, start, end)
        check.update(received=len(result['papers']), sampled=bool(result.get('sampled')),
                     status='limited' if result.get('truncated') else 'ok',
                     query=c.clean(result.get('query'), 2500))
        if source == 'Crossref':
            check['transport'] = 'MCP' if bridge.installed() and not result.get('fallback') else 'HTTPS'
            if result.get('fallback'):
                check['fallback'] = result['fallback']
        seen = set()
        for raw in result['papers']:
            p = c.normalize(raw)
            if not p or not start <= p['date'] <= end:
                check['rejected'] += 1
                continue
            hits = c.matches(topic, p)
            identity = lib.identities(p)[0]
            if hits and identity not in seen:
                rows.append((p, hits))
                seen.add(identity)
        check['hit'] = len(rows)
    except Exception as exc:
        check.update(status='failed', error=error_name(exc))
    return check, rows, code


def process(db, rid, stamp, info, jobs):
    # Parallel across services, sequential within a source. All SQLite updates stay on the caller thread.
    blocked = {x[0] for x in db.execute('SELECT doi FROM excluded')}
    groups = {s: [j for j in jobs if j[0] == s] for s in dict.fromkeys(j[0] for j in jobs)}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(groups))) as pool:
        pending = {pool.submit(retrieve, batch.pop(0)): batch for batch in groups.values()}
        while pending:
            done, _ = concurrent.futures.wait(pending, return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                batch = pending.pop(future)
                check, rows, code = future.result()
                if batch:
                    pending[pool.submit(retrieve, batch.pop(0))] = batch
                with db:
                    for p, hits in rows:
                        if p['doi'] in blocked:
                            info['excluded'] += 1
                            continue
                        new = lib.put(db, p, check['topic'], check['source'], hits, stamp)
                        info['added' if new else 'duplicates'] += 1
                    if check['status'] == 'ok':
                        db.execute('INSERT OR REPLACE INTO cursors VALUES(?,?)', (code, check['end']))
                    else:
                        # A failed very first run has no preceding success to recover from.
                        db.execute('INSERT OR IGNORE INTO cursors VALUES(?,?)', (code, check['start']))
                    info['checks'].append(check)
                    db.execute("UPDATE runs SET info=? WHERE id=?", (lib.dump(info), rid))


def sync(force=False):
    with closing(lib.connect()) as db:
        point = c.now()
        task = claim(db, point, force)
        if isinstance(task, dict):
            return task
        rid, stamp, profile, info = task
        try:
            jobs = make_jobs(db, profile, point.date(), providers())
            process(db, rid, stamp, info, jobs)
            states = {s['status'] for s in info['checks']}
            status = 'ok' if states == {'ok'} else 'failed' if states == {'failed'} else 'partial'
            candidates = [p for p in lib.papers(db, profile, info['end']) if lib.visible(p)]
            info.update(candidates=len(candidates), priority=sum(p['priority'] for p in candidates),
                        fresh=sum(p['fresh'] for p in candidates))
            finished = c.now().isoformat(timespec='seconds')
            report = digest(profile, candidates, dict(info, status=status, finished=finished))
            save_report(info['end'], report, profile)
        except Exception as e:
            status = 'failed'
            info['error'] = error_name(e)
            finished = c.now().isoformat(timespec='seconds')
        with db:
            db.execute('UPDATE runs SET status=?,finished=?,info=? WHERE id=?',
                       (status, finished, lib.dump(info), rid))
        return dict(info, status=status, id=rid, finished=finished)


def safe_md(value):
    return re.sub(r'([\\\[\]<>*_#' + chr(96) + r'|])', r'\\\1', c.clean(value, 2000))


def digest(profile, items, run):
    recommendations = [p for p in items if p.get('recommended')]
    lines = ['# 文献追踪日报 · ' + run['end'], '',
             '当前方案 · ' + safe_md(profile['name']), '',
             f"北京时间 {run['start']} 至 {run['end']}，更新于 {run['finished'][11:16]}。",
             f"重点期刊 {sum(p['priority'] for p in items)} 篇，其他期刊 {sum(not p['priority'] for p in items)} 篇。"
             f"本日新发现 {sum(p['fresh'] for p in items)} 篇。", '']
    if run['status'] == 'cached':
        lines += ['**本报告根据当前方案筛选本机文献，尚未完成对应日期与主题的联网检索。**', '']
    elif run['status'] != 'ok':
        lines += ['**本次检索未完整完成，下列内容包含本地缓存。空结果不能代表没有发表。**', '']
    lines += [f"## 为我推荐 · {len(recommendations)} 篇", '',
              f"本方案最多推荐 {profile['selection']['limit']} 篇，文末保留符合筛选条件的完整清单。", '']
    for i, p in enumerate(recommendations, 1):
        reasons = ['偏好词 ' + w for w in p['favored']] + p['affinity']
        if p['priority']:
            reasons.append('重点期刊')
        if not reasons:
            reasons = list(p['hits'])
        lines += [f"{i}. [{safe_md(p['title'])}](<{p['url']}>) · " + safe_md('、'.join(reasons)), '']
    lines += ['## 按主题调研', '']
    questions = ['哪些细胞类型、干预和数据集被留作独立测试？模型能否预测未见过的扰动？',
                 '预训练数据与测试集是否重叠？对照基线、外部验证和迁移任务是否充分？',
                 '病例如何分层？是否控制药物、年龄、站点和头动等混杂因素？']
    for t in lib.active(profile):
        subset = [p for p in items if t['name'] in p['hits']]
        lines += ['### ' + safe_md(t['name']), '',
                  f"期刊候选 {len(subset)} 篇，重点期刊 {sum(p['priority'] for p in subset)} 篇，"
                  f"来源标为开放获取 {sum(p['oa'] for p in subset)} 篇。", '']
        q = next((questions[i] for i, (pattern, _) in enumerate(c.RULES[:3])
                  if re.search(pattern, t['name'], re.I)), '比较研究对象、对照、数据来源和独立验证。')
        if subset:
            lines += ['精读问题 · ' + q, '']
    lines += ['## 检索记录', '']
    for chk in run['checks']:
        lines.append(f"- {safe_md(chk['topic'])} · {safe_md(chk['source'])} · {chk['start']} ~ {chk['end']}"
                     f" · {dict(ok='完成',failed='失败',limited='达到上限')[chk['status']]} {chk.get('error','')} · 初筛 {chk['hit']} 条"
                     + (' · 相关性抽样' if chk.get('sampled') else ''))
    for name, priority in [('重点期刊', True), ('其他期刊候选', False)]:
        lines.extend(['', '## ' + name, ''])
        subset = [p for p in items if p['priority'] == priority]
        if not subset:
            lines += ['当前库中没有符合条件的记录。', '']
        for p in subset:
            lines += ['### ' + safe_md(p['title']), '',
                      f"{p['date']} · {safe_md(p['journal'] or '期刊待确认')} · [原文](<{p['url']}>)", '',
                      '命中 ' + ' / '.join(safe_md(t + ' · ' + ', '.join(words)) for t, words in p['hits'].items()), '']
    lines.extend(['## 调研提示', '', '按原文核实首发日、研究类型、分组和对照。全文与单图授权须另外确认。'])
    return '\n'.join(lines) + '\n'


def current_report(db):
    profile = lib.config(db)
    now = c.now()
    start, today = window(now.date(), profile['days'])
    fingerprint = lib.key([profile['topics'], profile['days']])
    old_key = lib.key([{k: profile[k] for k in ('topics', 'journals', 'days', 'at', 'enabled')}, bridge.sources()])
    legacy = {r[0] for r in db.execute('SELECT id FROM runs WHERE profile=? AND started>=?', (old_key, today))}
    previous = next((r for r in lib.recent(db, 80) if r['end'] == today and r.get('finished')
                     and (r.get('query_key') == fingerprint or ('query_key' not in r and r['id'] in legacy))), None)
    run = previous or dict(start=start, end=today, finished=now.isoformat(timespec='seconds'),
                           checks=[], status='cached')
    items = [p for p in lib.papers(db, profile, today) if lib.visible(p)]
    return digest(profile, items, run)


def save_report(day, text, profile=None):
    directory = lib.HOME / 'reports'
    directory.mkdir(exist_ok=True)
    files = [day + '.md', 'latest.md']
    if profile:
        files.append(day + '-' + lib.key(profile['name']) + '.md')
    for filename in files:
        tmp = directory / (uuid.uuid4().hex + '.tmp')
        tmp.write_text(text, encoding='utf-8')
        os.replace(tmp, directory / filename)


def prepare_one(pid):
    import agent
    with closing(lib.connect()) as db:
        row = db.execute('SELECT data FROM papers WHERE id=?', (pid,)).fetchone()
        if not row:
            raise ValueError('未找到文献')
        pmc = json.loads(row[0])['pmcid']
        if not re.fullmatch(r'PMC\d+', pmc):
            raise ValueError('暂无可用的 PMC 全文编号')
        folder = lib.HOME / 'reading' / pmc
        if not (folder / 'paper.json').exists():
            agent.prepare(pmc, folder.parent)
        paper = json.loads((folder / 'paper.json').read_text(encoding='utf-8'))
        style = lib.config(db)['writing']
        agent.save_json(folder / 'writing.json', style)
        (folder / 'prompt.txt').write_text(agent.make_prompt(paper, preferences=style), encoding='utf-8')
        lib.mark(db, pid, state='queued')
    return dict(pmcid=pmc, paragraphs=len(paper['sections']), figures=len(paper['figures']),
                missing=sum(not f['local'] for f in paper['figures']), warnings=paper.get('warnings', []))


def main():
    parser = argparse.ArgumentParser(description='科研文献追踪与调研工作台')
    sub = parser.add_subparsers(dest='cmd', required=True)
    for name in ['sync', 'due', 'status', 'mcp', 'client-config', 'picks', 'profiles']:
        sub.add_parser(name)
    sub.add_parser('preview').add_argument('request')
    sub.add_parser('use').add_argument('name')
    sub.add_parser('exclude').add_argument('file', type=Path)
    sub.add_parser('configure').add_argument('file', type=Path)
    sub.add_parser('prepare').add_argument('paper_id', type=int)
    serve = sub.add_parser('serve')
    serve.add_argument('--port', type=int, default=8765)
    serve.add_argument('--open', action='store_true')
    args = parser.parse_args()
    if args.cmd == 'serve':
        import workspace
        return workspace.serve(args.port, args.open)
    if args.cmd == 'mcp':
        return bridge.serve()
    if args.cmd == 'client-config':
        result = {'mcpServers': {'paper-radar': {'command': sys.executable, 'args': [str(lib.ROOT / 'radar.py'), 'mcp']}}}
    elif args.cmd in ('sync', 'due'):
        result = sync(force=args.cmd == 'sync')
    elif args.cmd == 'prepare':
        result = prepare_one(args.paper_id)
    else:
        with closing(lib.connect()) as db:
            if args.cmd == 'preview':
                result = lib.preview(db, lib.config(db), args.request)
            elif args.cmd == 'profiles':
                result = dict(active=lib.config(db)['name'], names=list(lib.profiles(db)))
            elif args.cmd == 'use':
                if args.name not in lib.profiles(db):
                    parser.error('未找到已保存的方案')
                result = lib.save_config(db, lib.profiles(db)[args.name])
            elif args.cmd == 'picks':
                result = lib.recommendations(db)
            elif args.cmd == 'exclude':
                result = {'excluded': lib.exclude(db, [s.strip() for s in args.file.read_text(encoding='utf-8-sig').splitlines() if s.strip()])}
            elif args.cmd == 'configure':
                result = lib.save_config(db, json.loads(args.file.read_text(encoding='utf-8-sig')))
            else:
                snap = lib.snapshot(db)
                result = dict(scheme=snap['profile']['name'], topics=snap['terms'],
                              last=snap['runs'][:1], excluded=snap['excluded'],
                              sources=source_names(), total=len(snap['papers']))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {'failed': 1, 'partial': 2}.get(result.get('status'), 0)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
