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


if __name__ == '__main__':
    unittest.main()
