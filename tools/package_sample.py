"""Build a single, offline HTML file from allow-listed synthetic demo assets only."""
from base64 import b64encode
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

static = Path(__file__).resolve().parents[1] / 'web' / 'static'
html = (static / 'preview/index.html').read_text()
logo = b64encode((static / 'notant.svg').read_bytes()).decode('ascii')
html = html.replace('/static/notant.svg', 'data:image/svg+xml;base64,' + logo)
for name in ['app.css', 'shelf.css']:
    html = html.replace(f'<link rel="stylesheet" href="/static/{name}">', '<style>' + (static / name).read_text() + '</style>')
for url, path in [('/static/drop-files.js', 'drop-files.js'), ('/static/shelf.js', 'shelf.js'), ('./sample.js', 'preview/sample.js')]:
    html = html.replace(f'<script src="{url}" defer></script>', '')
    html = html.replace('</body>', '<script>' + (static / path).read_text() + '</script></body>')
html = html.replace('<a href="/">Open my workspace</a>', '<span>Offline demo</span>').replace('Sample shelf · No sign-in needed.', 'Sample shelf · Prepared answers. No account or internet needed.')
with ZipFile(static / 'preview/notant-demo.zip', 'w', ZIP_DEFLATED) as archive:
    archive.writestr('Notant.html', html)
