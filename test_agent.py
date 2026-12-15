import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import agent
import datetime as dt
import urllib.parse

XML = b'''<article><front><journal-meta><journal-title>Test Journal</journal-title></journal-meta><article-meta><article-id pub-id-type="doi">10.test/example</article-id><title-group><article-title>Test paper</article-title></title-group><abstract><p>Abstract only</p></abstract><permissions><license>CC BY</license></permissions></article-meta></front><body><sec><title>Results</title><p>Forty samples were measured.</p><fig id="F1"><label>Figure 1</label><caption><p>Measurement</p></caption><graphic href="original-f1"/></fig></sec></body></article>'''


class PipelineTests(unittest.TestCase):
    def paper(self):
        p = agent.parse_xml(XML)
        p.update(source='https://example.org/paper', warnings=[])
        return p

    def test_missing_figure_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Figure'):
            agent.render(self.paper(), {'title': '标题', 'overview': '总览', 'sections': [
                {'heading': '结果', 'body': '结果[证据:p1]\n{{FIG:F1}}'}]})

    def test_nonexistent_evidence_rejected(self):
        with self.assertRaisesRegex(ValueError, '证据'):
            agent.render(self.paper(), {'title': '标题', 'overview': '[证据:p999]', 'sections': []})

    def test_archive_exact_match_and_no_path_extraction(self):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, 'w') as z:
            z.writestr('../../original-f1.png', b'fixture')
            z.writestr('../unrelated.png', b'unrelated')
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as d:
            p = self.paper()
            agent.archive_assets(raw.getvalue(), p, Path(d))
            self.assertEqual(p['figures'][0]['local'], 'images/figure-1.png')
            self.assertEqual(list(Path(d).rglob('*.png')), [Path(d) / 'images/figure-1.png'])

    def test_render_and_write_offline(self):
        p = self.paper()
        p['figures'][0]['local'] = 'images/figure-1.png'
        draft = {'title': '研究解读', 'overview': '总体介绍。', 'sections': [
            {'heading': '研究结果', 'body': '测量了40个样本。[证据:p1]\n\n{{FIG:F1}}'}]}
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as d:
            folder = Path(d)
            agent.save_json(folder / 'paper.json', p)
            agent.save_json(folder / 'input.json', draft)
            output = agent.write(folder, folder / 'input.json', image_base='https://cdn.example/test')
            result = output.read_text(encoding='utf-8')
            self.assertIn('https://cdn.example/test/images/figure-1.png', result)
            self.assertNotIn('[证据:', result)
            self.assertIn('[证据:p1]', (folder / 'article.evidence.md').read_text(encoding='utf-8'))

    def test_search_uses_date_filter_and_preserves_failure(self):
        with patch.object(agent, 'request', return_value=b'{"hitCount":0,"resultList":{"result":[]}}') as call:
            self.assertEqual(agent.search('microbiome')['papers'], [])
            self.assertIn('FIRST_PDATE', call.call_args.args[0])

    def test_three_days_includes_today_and_two_previous_dates(self):
        with patch.object(agent, 'request', return_value=b'{"resultList":{"result":[]}}') as call:
            agent.search('cell', days=3)
            today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
            query = urllib.parse.parse_qs(urllib.parse.urlparse(call.call_args.args[0]).query)['query'][0]
            self.assertIn(f'[{today-dt.timedelta(days=2)} TO {today}]', query)

    def test_all_main_figures_must_be_included(self):
        p = self.paper()
        p['figures'][0]['local'] = 'images/figure-1.png'
        with self.assertRaisesRegex(ValueError, '未齐全'):
            agent.render(p, {'title': '标题', 'overview': '[证据:p1]', 'sections': []})


if __name__ == '__main__':
    unittest.main()
