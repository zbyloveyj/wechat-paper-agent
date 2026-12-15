import asyncio
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import catalog as c
import library_db as lib
import mcp_bridge
import radar
import agent

POINT = dt.datetime(2026, 1, 2, 8, 0, tzinfo=c.CST)
TOPIC = dict(name='虚拟细胞', keywords=[], enabled=True)
RAW = dict(title='The virtual cell for perturbed human cells', date='2026-01-01',
           doi='10.1234/ABCDE', journal='Nature Methods', abstract='A virtual cell', oa=True)


def adapter(rows, truncated=False):
    return lambda *_: dict(papers=rows, truncated=truncated)


class Tracking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=lib.ROOT)
        self.addCleanup(tmp.cleanup)
        home = patch.object(lib, 'HOME', Path(tmp.name))
        home.start()
        self.addCleanup(home.stop)
        self.db = lib.connect()
        self.addCleanup(self.db.close)
        self.profile = lib.config(self.db)
        self.profile['topics'] = [TOPIC.copy()]
        lib.save_config(self.db, self.profile)

    def run_jobs(self, sources, point=POINT, force=True):
        with patch.object(c, 'now', return_value=point), patch.object(radar, 'providers', return_value=sources):
            return radar.sync(force=force)

    def test_auto_day_boundary_and_gap(self):
        self.assertEqual(radar.window(POINT.date(), 3), ('2025-12-31', '2026-01-02'))
        self.assertEqual(radar.window(POINT.date(), 3, '2025-12-20')[0], '2025-12-20')
        self.assertEqual(radar.window(POINT.date(), 1)[0], str(POINT.date()))
        self.assertEqual(self.run_jobs({'A': adapter([])}, POINT-dt.timedelta(seconds=1), False)['status'], 'waiting')
        self.assertEqual(self.run_jobs({'A': adapter([])}, force=False)['status'], 'ok')
        self.assertEqual(self.run_jobs({'A': adapter([])}, force=False)['status'], 'already_ran')
        later = self.run_jobs({'A': adapter([])}, POINT+dt.timedelta(days=10), False)
        self.assertEqual(later['checks'][0]['start'], '2026-01-02')
        self.assertEqual(later['start'], '2026-01-10')

    def test_multi_source_preserve_notes_merge_identifiers(self):
        src = {'A': adapter([RAW]), 'B': adapter([dict(RAW, doi='https://doi.org/10.1234/abcde', pmcid='PMC81')])}
        report = self.run_jobs(src)
        self.assertEqual((report['added'], report['duplicates'], report['priority']), (1, 1, 1))
        lib.mark(self.db, 1, state='queued', star=True, note='compare design')
        self.assertEqual(self.run_jobs(src)['added'], 0)
        p = lib.papers(self.db, self.profile, '2026-01-02')[0]
        self.assertEqual((p['pmcid'], p['sources'], p['state'], p['note'], p['star']),
                         ('PMC81', ['A', 'B'], 'queued', 'compare design', True))
        self.assertNotIn('compare design', (lib.HOME/'reports'/'latest.md').read_text(encoding='utf-8'))

    def test_same_title_distinct_dois(self):
        result = self.run_jobs({'source': adapter([RAW, dict(RAW, doi='10.1234/another')])})
        self.assertEqual(result['added'], 2)

    def test_history_block_and_restore_filter(self):
        self.assertEqual(lib.exclude(self.db, ['doi:10.1234/abcde']), 1)
        out = self.run_jobs({'A': adapter([RAW])})
        self.assertEqual((out['added'], out['excluded']), (0, 1))
        self.assertRaises(ValueError, lib.exclude, self.db, ['not a DOI'])

    def test_preprint_and_bad_dates_are_separate(self):
        rows = [dict(RAW, preprint=True), dict(RAW, doi='10.1234/2', date='2026-01-03'),
                dict(RAW, doi='10.1234/3', date='2025-12-30'), dict(RAW, doi='10.1234/4', date='2026-01')]
        r = self.run_jobs({'A': adapter(rows)})
        self.assertEqual((r['added'], r['priority'], r['candidates']), (1, 0, 0))
        self.assertEqual(r['checks'][0]['rejected'], 3)

    def test_source_failure_retries_without_recounting(self):
        def failed(*_):
            raise TimeoutError('sensitive error string')
        r = self.run_jobs({'A': adapter([RAW]), 'B': failed})
        self.assertEqual((r['status'], r['added']), ('partial', 1))
        self.assertNotIn('sensitive', json.dumps(r))
        self.assertEqual(self.run_jobs({'A': adapter([RAW])}, force=False)['status'], 'retry_later')
        r = self.run_jobs({'A': adapter([]), 'B': adapter([RAW])}, POINT+dt.timedelta(days=8))
        starts = {x['source']: x['start'] for x in r['checks']}
        self.assertEqual(starts, {'A': '2026-01-02', 'B': '2025-12-31'})
        self.assertEqual((r['added'], r['candidates']), (0, 0))

    def test_paused_limited_interrupted_and_busy(self):
        lib.save_config(self.db, dict(self.profile, enabled=False))
        self.assertEqual(self.run_jobs({'A': adapter([])}, force=False)['status'], 'waiting')
        self.assertEqual(self.run_jobs({'A': adapter([], True)})['status'], 'partial')
        radar.claim(self.db, POINT, True)
        self.assertEqual(self.run_jobs({'A': adapter([])})['status'], 'busy')
        self.assertEqual(self.run_jobs({'A': adapter([])}, POINT + dt.timedelta(hours=3))['status'], 'ok')
        self.assertEqual(lib.recent(self.db)[1]['status'], 'interrupted')

    def test_validation_and_local_only_settings(self):
        self.assertRaises(ValueError, lib.validate, dict(self.profile, days=0))
        self.assertRaises(ValueError, lib.validate, dict(self.profile, at='25:01'))
        self.assertRaises(ValueError, lib.validate, dict(self.profile, topics=[TOPIC, TOPIC]))
        self.assertRaises(ValueError, lib.validate, dict(self.profile, topics=[dict(TOPIC, keywords=['" OR *'])]))
        p = lib.save_config(self.db, dict(self.profile, command='not accepted'))
        self.assertNotIn('command', p)

    def test_context_and_scope(self):
        topic = dict(TOPIC, name='生物基础模型')
        self.assertIn('Geneformer', c.terms(topic))
        self.assertFalse(c.matches(topic, dict(RAW, title='Molecular dynamics for foundation models', abstract='')))
        self.assertFalse(c.matches(topic, dict(RAW, title='Foundation model in architecture', abstract='')))
        self.assertTrue(c.matches(topic, dict(RAW, title='A foundation model for human genomics')))
        self.assertIn('spatial transcriptomics', c.terms(dict(TOPIC, name='空间转录组')))
        self.assertIn('TITLE_ABS:"virtual cell"', c.query(TOPIC))
        self.assertEqual(c.journal_key('The American Journal of Psychiatry'), c.journal_key('Am J Psychiatry'))

    def test_crossref_earliest_day_and_no_guessed_month(self):
        raw = {'published-online': {'date-parts': [[2025, 12, 26]]},
               'published-print': {'date-parts': [[2026, 1, 1]]}}
        self.assertEqual(c.from_crossref(raw)['date'], '2025-12-26')
        self.assertEqual(c.from_crossref({'published': {'date-parts': [[2026, 1]]}})['date'], '')
        self.assertIsNone(c.normalize(dict(RAW, doi='javascript:alert(0)')))
        self.assertEqual(c.clean('&lt;i&gt;A&lt;/i&gt;'), 'A')

    def test_europe_cursor_and_preprint(self):
        page = {'resultList': {'result': [{'source': 'PPR', 'title': 'virtual cell'}]},
                'hitCount': 2, 'nextCursorMark': 'abc'}
        with patch.object(c, 'fetch', side_effect=[page, page]) as fn:
            r = c.europe(TOPIC, '2026-01-01', '2026-01-02')
            self.assertTrue(r['papers'][0]['preprint'])
            self.assertEqual(fn.call_args.args[1]['cursorMark'], 'abc')
            self.assertIn('FIRST_PDATE:[2026-01-01 TO 2026-01-02]', r['query'])
            self.assertFalse(r['truncated'])

    def test_mcp_mapping_and_fallback(self):
        async def invoke(spec, args):
            self.assertEqual(args['words'][0], 'virtual cell')
            return [RAW]
        with patch.object(mcp_bridge, 'call', invoke):
            result = mcp_bridge.search({'parameters': {'words': 'terms'}}, TOPIC, 'a', 'b')
        self.assertEqual(result['papers'], [RAW])
        with patch.object(mcp_bridge, 'installed', return_value=True), patch.object(
                mcp_bridge, 'search', side_effect=TimeoutError), patch.object(c, 'crossref', adapter([RAW])):
            fallback = radar.providers()['Crossref'](TOPIC, 'a', 'b')
            self.assertEqual(fallback['fallback'], 'TimeoutError')

    def test_state_and_missing_fulltext(self):
        self.run_jobs({'A': adapter([RAW])})
        self.assertRaises(ValueError, lib.mark, self.db, 1, state='published')
        self.assertRaises(ValueError, radar.prepare_one, 1)
        lib.mark(self.db, 1, state='hidden')
        self.assertEqual(self.run_jobs({'A': adapter([RAW])})['candidates'], 0)

    def test_preview_parses_chinese_without_any_writes_or_network(self):
        phrase = ('每天下午三点半追踪近一周的虚拟细胞和单细胞基础模型，只看 Nature Methods 和 Cell，'
                  '排除综述和预印本，仅开放获取，最多三篇，面向研究生，深入浅出，约2500字，重点讲实验对照')
        before = self.db.total_changes
        with patch.object(c, 'fetch', side_effect=AssertionError('offline preview')):
            out = lib.preview(self.db, self.profile, phrase)
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(self.profile, lib.config(self.db))
        p = out['profile']
        self.assertFalse(out['skipped'])
        self.assertEqual((p['days'], p['at'], p['journals']), (7, '15:30', ['Nature Methods', 'Cell']))
        self.assertTrue(all(p['selection'][k] for k in ['only_oa', 'only_journals', 'no_reviews', 'no_preprints']))
        self.assertEqual(p['selection']['limit'], 3)
        self.assertEqual(p['writing'], dict(audience='研究生', tone='深入浅出', words=2500, focus='实验对照'))
        self.assertEqual(list(out['terms']), ['虚拟细胞', '单细胞基础模型'])

    def test_incremental_changes_and_unsupported_instructions(self):
        p = lib.preview(self.db, self.profile, '每天早上8:30，优先 AJP、MP 和 JAMA Psychiatry')['profile']
        r = lib.preview(self.db, p, '添加主题睡眠队列(sleep cohort)，优先单细胞，按影响因子大于50排序')
        self.assertEqual(r['profile']['at'], '08:30')
        self.assertEqual(len(r['profile']['journals']), 3)
        self.assertEqual(r['terms']['睡眠队列'], ['sleep cohort'])
        self.assertEqual(r['profile']['selection']['favor'], ['单细胞'])
        self.assertEqual(r['skipped'], ['按影响因子大于50排序'])
        self.assertRaises(ValueError, lib.preview, self.db, p, '每天25:30')
        self.assertRaises(ValueError, lib.preview, self.db, p, '最多101篇')
        self.assertRaises(ValueError, lib.preview, self.db, p, '必含RNA，排除RNA')

    def test_multiple_profiles_note_preservation_and_races(self):
        self.run_jobs({'A': adapter([RAW])})
        lib.mark(self.db, 1, star=True, note='private notes', state='read')
        snap = lib.snapshot(self.db)
        other = dict(self.profile, name='专刊收集', days=10)
        lib.save_config(self.db, other, create=True, expected=snap['revision'])
        self.assertEqual(len(lib.profiles(self.db)), 2)
        self.assertRaises(ValueError, lib.save_config, self.db, other, create=True)
        self.assertRaises(ValueError, lib.save_config, self.db, self.profile, expected=snap['revision'])
        self.assertRaises(ValueError, lib.remove_profile, self.db, other['name'], lib.key(lib.profiles(self.db)))
        lib.save_config(self.db, self.profile)
        lib.remove_profile(self.db, other['name'], lib.key(lib.profiles(self.db)))
        after = lib.snapshot(self.db)
        self.assertEqual((after['profile']['days'], len(after['profiles'])), (3, 1))
        self.assertEqual(after['papers'][0]['note'], 'private notes')
        self.assertTrue(after['papers'][0]['star'])

    def test_soft_ranking_hard_filters_and_daily_limit(self):
        rows = [RAW, dict(RAW, doi='10.1234/b', title='Virtual cell for protein folding', journal='Computing'),
                dict(RAW, doi='10.1234/c', title='Virtual cell in mice', oa=False),
                dict(RAW, doi='10.1234/d', title='Virtual cell review', kind='Review'),
                dict(RAW, doi='10.1234/e', title='Virtual cell as preprint', preprint=True)]
        self.run_jobs({'A': adapter(rows)})
        with patch.object(c, 'now', return_value=POINT):
            r = lib.preview(self.db, self.profile, '优先蛋白质，排除小鼠和综述，隐藏预印本，最多1篇')
            self.assertEqual((r['candidates'], r['preprints'], len(r['picks'])), (2, 0, 1))
            self.assertIn('protein', r['picks'][0]['title'])
            p = lib.preview(self.db, r['profile'], '仅开放获取，只看 Nature Methods')
            self.assertEqual(p['candidates'], 1)
            self.assertEqual(lib.preview(self.db, p['profile'], '必含蛋白质')['candidates'], 0)
            lib.save_config(self.db, r['profile'])
            self.assertIn('为我推荐 · 1 篇', radar.current_report(self.db))
            self.assertEqual(len(lib.recommendations(self.db)['papers']), 1)

    def test_star_boost_is_optional_and_never_overrides_filters(self):
        self.run_jobs({'A': adapter([RAW,dict(RAW, doi='10.1234/t', title='New virtual cell study', journal='Other')])})
        lib.mark(self.db, 1, star=True, note='must remain private', state='read')
        with patch.object(c, 'now', return_value=POINT):
            p = lib.preview(self.db, self.profile, '参考我的收藏，只推荐未读')['profile']
            lib.save_config(self.db, p)
            picks = lib.recommendations(self.db)
            self.assertEqual(len(picks['papers']), 1)
            self.assertTrue(picks['papers'][0]['affinity'])
            self.assertNotIn('private', lib.dump(picks))
            self.assertEqual(lib.preview(self.db, p, '只看 Nature Methods')['picks'], [])

    def test_writing_profile_captured_when_preparing_cached_paper(self):
        self.run_jobs({'A': adapter([dict(RAW, pmcid='PMC81')])})
        folder = lib.HOME / 'reading' / 'PMC81'
        folder.mkdir(parents=True)
        agent.save_json(folder/'paper.json', dict(sections=[dict(id='p1')], figures=[], authors=['Test'],
                                                  source='https://example.org/paper', license='CC BY', **RAW))
        p = lib.preview(self.db, self.profile, '面向临床医生，写作侧重样本代表性，目标2500字')['profile']
        lib.save_config(self.db, p)
        radar.prepare_one(1)
        frozen = (folder/'prompt.txt').read_text(encoding='utf-8')
        self.assertIn('临床医生', frozen)
        self.assertIn('样本代表性', frozen)
        lib.save_config(self.db, self.profile)
        agent.save_json(folder/'offline.json', dict(title='稿件', overview='概述[证据:p1]', sections=[]))
        agent.write(folder, folder/'offline.json')
        self.assertEqual(frozen, (folder/'prompt.txt').read_text(encoding='utf-8'))
        self.assertNotIn('临床医生', (folder/'article.md').read_text(encoding='utf-8'))

    def test_upgrading_day_keeps_existing_success_and_reports_in_scope(self):
        self.run_jobs({'A': adapter([RAW])})
        p = lib.preview(self.db, self.profile, '优先蛋白质，面向研究生')['profile']
        lib.save_config(self.db, p)
        self.assertEqual(self.run_jobs({'A': adapter([RAW])}, force=False)['status'], 'already_ran')
        with patch.object(c, 'now', return_value=POINT):
            self.assertNotIn('尚未完成对应日期', radar.current_report(self.db))
            lib.save_config(self.db, dict(p, name='不同方向', topics=[dict(TOPIC, name='空间转录组')]))
            new = radar.current_report(self.db)
            self.assertIn('尚未完成对应日期', new)
            self.assertNotIn(RAW['title'], new)


@unittest.skipUnless(mcp_bridge.installed(), 'Optional MCP SDK smoke test')
class MCPIntegration(unittest.TestCase):
    def test_stdio_tool_roundtrip_offline(self):
        with tempfile.TemporaryDirectory(dir=lib.ROOT) as tmp:
            # Run with a private empty library, never open the developer's personal database.
            file = Path(tmp)/'server.py'
            file.write_text('import sys,os\nsys.path.insert(0,' + repr(str(lib.ROOT)) +
                            ')\nos.environ["PAPER_RADAR_HOME"]=' + repr(tmp) +
                            '\nimport mcp_bridge\nmcp_bridge.serve()\n', encoding='utf-8')
            result = asyncio.run(mcp_bridge.call(dict(command=sys.executable, args=[str(file)],
                                                      tool='tracking_status'), {}, timeout=20))
            self.assertIn('虚拟细胞', result['terms'])
            self.assertNotIn('writing', result['profile'])
            result = asyncio.run(mcp_bridge.call(dict(command=sys.executable, args=[str(file)],
                                                      tool='preview_preferences'), {'request': '近七天，优先单细胞'}, timeout=20))
            self.assertIn('近 7 天', result['changes'])
            self.assertNotIn('profile', result)


if __name__ == '__main__':
    unittest.main()
