import base64
from pathlib import Path
import tempfile
import unittest
from export_post import export


class ExportTests(unittest.TestCase):
    def test_portable_html_contains_image_but_not_removed_footer(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            (root/'figure.png').write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='))
            (root/'article.md').write_text('# 标题\n\n## 先设计再看结果\n\n正文<script>不执行</script>\n\n![图1](figure.png)\n\n原文：[论文与版权信息](https://example.org)。本稿包含全部1张主文Figure。', encoding='utf-8')
            self.assertEqual(export(root/'article.md', root/'post.html'), 1)
            output=(root/'post.html').read_text(encoding='utf-8')
            self.assertIn('data:image/png;base64,', output)
            self.assertNotIn('本稿包含全部', output)
            self.assertIn('&lt;script&gt;', output)

    def test_asset_outside_article_folder_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root=Path(tmp)
            (root/'article.md').write_text('# 标题\n\n![图](../outside.png)', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '文章目录内'):
                export(root/'article.md', root/'post.html')


if __name__=='__main__':unittest.main()
