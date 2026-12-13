"""Render the project's controlled Markdown subset as linked, offline HTML pages."""
import html
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = '''body{font:16px/1.85 system-ui,"Microsoft YaHei",sans-serif;color:#243445;background:#eef2f6;margin:0}
main{max-width:1050px;margin:32px auto;background:white;padding:40px 48px;border-top:6px solid #176b87}
h1,h2{color:#12546c}h1{font-size:32px}h2{border-bottom:2px solid #dfe9ed;padding-top:24px}
a{color:#176b87}nav{display:flex;gap:24px;flex-wrap:wrap;border-bottom:1px solid #dbe3e9;padding-bottom:16px}
img{width:100%;height:auto}code{font-size:14px;background:#f1f5f8;padding:2px 4px}
pre{background:#f1f5f8;padding:20px;overflow:auto;line-height:1.55}pre code{padding:0}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:10px;border:1px solid #dbe3e9;text-align:left}
th{background:#edf4f7}.table{overflow:auto}li{margin:6px 0}
@media(max-width:700px){main{padding:20px;margin:0}h1{font-size:26px}}
@media print{body{background:white}main{margin:0;padding:0;border:0}nav{display:none}h2{break-after:avoid}img,table{break-inside:avoid}}'''


def render_all(root=ROOT):
    root = Path(root)
    sources = [root/'README.md', root/'reports/调查分析报告.md', *sorted((root/'docs').glob('*.md'))]
    sources = [p for p in sources if p.exists()]
    mapping = {p.resolve(): (root/'index.html' if p.name=='README.md'
                            else root/'reports/index.html' if p.parent.name=='reports'
                            else p.with_suffix('.html')) for p in sources}
    for source in sources:
        destination = mapping[source.resolve()]
        def target(url):
            resolved = (source.parent/url).resolve()
            return os.path.relpath(mapping[resolved], destination.parent).replace('\\','/') if resolved in mapping else url

        def inline(text):
            text = html.escape(text)
            text = re.sub(r'!\[([^]]*)\]\(([^)]+)\)', lambda m: f'<img alt="{m[1]}" src="{target(m[2])}">', text)
            text = re.sub(r'\[([^]]+)\]\(([^)]+)\)', lambda m: f'<a href="{target(m[2])}">{m[1]}</a>', text)
            text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
            return re.sub(r'`([^`]+)`', r'<code>\1</code>', text)

        text = source.read_text(encoding='utf-8')
        lines = text.splitlines()
        parts = []
        i = 0
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            if line.startswith('```'):
                code = []
                i += 1
                while i < len(lines) and not lines[i].startswith('```'):
                    code.append(lines[i])
                    i += 1
                parts.append('<pre><code>'+html.escape('\n'.join(code))+'</code></pre>')
            elif line.startswith('#'):
                level = len(line)-len(line.lstrip('#'))
                parts.append(f'<h{level}>{inline(line[level:].strip())}</h{level}>')
            elif line.startswith('|'):
                rows = []
                while i < len(lines) and lines[i].startswith('|'):
                    rows.append(lines[i]); i += 1
                parts.append('<div class="table"><table>')
                for j, row in enumerate(rows):
                    if j == 1: continue
                    tag = 'th' if j == 0 else 'td'
                    parts.append('<tr>'+''.join(f'<{tag}>{inline(cell.strip())}</{tag}>' for cell in row.strip('|').split('|'))+'</tr>')
                parts.append('</table></div>')
                continue
            elif line.startswith('- ') or re.match(r'^\d+\. ', line):
                ordered = not line.startswith('- ')
                tag = 'ol' if ordered else 'ul'
                parts.append(f'<{tag}>')
                while i < len(lines) and (bool(re.match(r'^\d+\. ', lines[i])) if ordered else lines[i].startswith('- ')):
                    item = re.sub(r'^(?:\d+\.|-) ', '', lines[i])
                    parts.append('<li>'+inline(item)+'</li>'); i += 1
                parts.append(f'</{tag}>')
                continue
            else:
                parts.append('<p>'+inline(line)+'</p>')
            i += 1
        title = next((line.lstrip('# ').strip() for line in lines if line.startswith('# ')), '淘宝用户行为分析')
        nav = []
        for path,label in [('index.html','项目首页'),('reports/index.html','分析报告'),('docs/数据分析过程.html','分析过程')]:
            if (root/path) in mapping.values():
                nav.append(f'<a href="{os.path.relpath(root/path,destination.parent).replace(chr(92), chr(47))}">{label}</a>')
        document = '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+html.escape(title)+'</title><style>'+CSS+'</style></head><body><main><nav>'+''.join(nav)+'</nav>'+''.join(parts)+'</main></body></html>'
        destination.write_text(document, encoding='utf-8')
    print(f'Rendered {len(mapping)} linked HTML pages', flush=True)


if __name__ == '__main__':
    render_all()
