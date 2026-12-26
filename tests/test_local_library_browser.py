"""Real-browser checks for web/static/local-library.js.

The real FastAPI app (and therefore its real Content-Security-Policy) serves the
library, the vendored PDF.js and a tiny test page. Headless Chrome runs the
checks twice against one profile to prove data survives a page reload.
Set CHROME_BIN to override browser discovery; the test skips if none is found.
"""
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

uvicorn = pytest.importorskip('uvicorn')
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse

from web import server

HERE = Path(__file__).resolve().parent
VENDOR = server.WEB / 'static' / 'vendor' / 'pdfjs'
CHROME_CANDIDATES = (
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    'google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'chrome',
)


def _chrome():
    for c in filter(None, (os.environ.get('CHROME_BIN'),) + CHROME_CANDIDATES):
        found = c if os.path.isabs(c) and os.path.exists(c) else shutil.which(c)
        if found:
            return found
    return None


PAGE = ('<!doctype html><meta charset="utf-8"><title>local library</title>'
        '<script src="/static/local-library.js"></script>'
        '<script src="/__test__/checks.js"></script>')


@pytest.fixture(scope='module')
def harness():
    reports = {}
    app = server.app
    if not any(getattr(r, 'path', '') == '/__test__/page' for r in app.routes):
        @app.get('/__test__/page', include_in_schema=False)
        def page():
            return HTMLResponse(PAGE)

        @app.get('/__test__/checks.js', include_in_schema=False)
        def checks():
            from fastapi.responses import Response
            return Response((HERE / 'browser' / 'local_library_checks.js').read_text(),
                            media_type='text/javascript')

        @app.post('/__test__/report', include_in_schema=False)
        async def report(request: Request):
            data = await request.json()
            server._test_reports[data['phase']] = data
            return JSONResponse({'ok': True})
    server._test_reports = reports

    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield port, reports, app
    srv.should_exit = True
    thread.join(5)


def _run_phase(chrome, profile, port, reports, phase):
    reports.pop(phase, None)
    proc = subprocess.Popen(
        [chrome, '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
         f'--user-data-dir={profile}', f'http://127.0.0.1:{port}/__test__/page?phase={phase}'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 90
        while phase not in reports and time.time() < deadline:
            time.sleep(0.2)
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    assert phase in reports, 'browser never reported results'
    return reports[phase]


def test_vendored_pdfjs_served_under_real_csp(harness):
    from fastapi.testclient import TestClient
    c = TestClient(server.app)
    for name in ('pdf.min.mjs', 'pdf.worker.min.mjs'):
        r = c.get(f'/static/vendor/pdfjs/{name}')
        assert r.status_code == 200, name
        assert r.headers['content-type'].split(';')[0] in ('text/javascript', 'application/javascript')
        assert "script-src 'self'" in r.headers['content-security-policy']
        assert 'worker-src' not in r.headers['content-security-policy']  # falls back to script-src 'self'
    assert c.get('/static/local-library.js').status_code == 200
    assert (VENDOR / 'LICENSE').read_text().lstrip().startswith('Apache License')


def test_local_library_in_browser_with_reload(harness, tmp_path):
    chrome = _chrome()
    if not chrome:
        pytest.skip('Chrome/Chromium not found; set CHROME_BIN')
    port, reports, _ = harness
    profile = tmp_path / 'profile'
    for phase in ('1', '2'):
        data = _run_phase(chrome, profile, port, reports, phase)
        assert not data['error'], data['error']
        failed = [r for r in data['results'] if not r['ok']]
        assert data['results'], 'no checks ran'
        assert not failed, failed
