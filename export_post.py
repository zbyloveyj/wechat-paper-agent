"""Export one Markdown post to one portable HTML file. No network or third-party deps."""
import argparse
import base64
import html
from pathlib import Path
import re


def inline(value):
    escaped = html.escape(value)
    return re.sub(r'\[([^]]+)\]\((https://[^)]+)\)',
                  r'<a href="\2" style="color:#136e71">\1</a>', escaped)


def export(source, target):
    source, target = Path(source).resolve(), Path(target)
    md = source.read_text(encoding='utf-8')
    md = re.sub(r'^原文：\[论文与版权信息\][^\n]*$', '', md, flags=re.M)
    md = re.sub(r'。来源：原文主文Figure \d+；截图对应原文PDF第\d+页。', '。', md)
    blocks, title, figures = [], '论文解读', 0
    for para in re.split(r'\n\s*\n', md.strip()):
        para = para.strip()
        if not para:
            continue
        if para.startswith('# '):
            title = para[2:]
            continue
        match = re.fullmatch(r'!\[([^]]*)\]\(([^)]+)\)', para)
        if match:
            path = (source.parent / match[2]).resolve()
            if not path.is_relative_to(source.parent):
                raise ValueError('图片必须位于文章目录内')
            data = path.read_bytes()
            if data.startswith(b'\x89PNG\r\n\x1a\n'):
                mime = 'image/png'
            elif data.startswith(b'\xff\xd8\xff'):
                mime = 'image/jpeg'
            elif data.startswith((b'GIF87a', b'GIF89a')):
                mime = 'image/gif'
            else:
                raise ValueError('仅支持 PNG/JPEG/GIF：' + str(path))
            encoded = base64.b64encode(data).decode()
            blocks.append('<p><img alt="' + html.escape(match[1], quote=True) + '" src="data:' + mime + ';base64,' + encoded + '" style="display:block;width:100%;height:auto"></p>')
            figures += 1
        elif para.startswith('## '):
            blocks.append('<h2 style="font-size:21px;line-height:1.6;color:#136e71;margin:30px 0 14px">' + inline(para[3:]) + '</h2>')
        elif para.startswith('|'):
            rows = []
            for row in para.splitlines():
                if re.fullmatch(r'[| :\-]+', row):
                    continue
                rows.append('<tr>' + ''.join('<td style="border:1px solid #ddd;padding:8px;font-size:14px;overflow-wrap:anywhere">' + inline(c.strip()) + '</td>' for c in row.strip('|').split('|')) + '</tr>')
            blocks.append('<table style="border-collapse:collapse;width:100%">' + ''.join(rows) + '</table>')
        else:
            blocks.append('<p style="font-size:16px;line-height:1.95;margin:0 0 18px">' + inline(para.strip('*')) + '</p>')
    body = '<section id="post" style="font-family:Arial,\'Microsoft YaHei\',sans-serif;color:#303b3b">' + ''.join(blocks) + '</section>'
    script = '''function selectNode(n){let r=document.createRange();r.selectNodeContents(n);let s=getSelection();s.removeAllRanges();s.addRange(r);}
async function copyPost(id){let n=document.getElementById(id);try{if(id==='title'){await navigator.clipboard.writeText(n.innerText);}else{await navigator.clipboard.write([new ClipboardItem({'text/html':new Blob([n.outerHTML],{type:'text/html'}),'text/plain':new Blob([n.innerText],{type:'text/plain'})})]);}document.getElementById('status').textContent='已复制；粘贴后请检查图片。';}catch(e){selectNode(n);document.getElementById('status').textContent='已选中，请按 Ctrl+C 复制。';}}'''
    result = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>' + html.escape(title) + '</title><body style="max-width:800px;margin:30px auto;padding:20px"><aside><button onclick="copyPost(\'title\')">复制标题</button> <button onclick="copyPost(\'post\')">复制正文</button><p id="status" style="font-size:13px">公众号可能过滤粘贴图片，请在编辑器中检查。按钮不属于正文。</p></aside><h1 id="title">' + html.escape(title) + '</h1>' + body + '<script>' + script + '</script></body></html>'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(result, encoding='utf-8')
    return figures


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='将一篇 Markdown 与本地配图导出为一个独立 HTML')
    parser.add_argument('source')
    parser.add_argument('target')
    args = parser.parse_args()
    print('已嵌入图片：', export(args.source, args.target))
