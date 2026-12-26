"""Desktop/mobile acceptance check. Use only synthetic data and a temporary database.

Run with .venv/bin/python tools/check_web_preview.py. Requires Playwright and
Chromium (set CHROME_BIN to a local Chrome binary). Pass --live-groq to enable a
real, billable answer for the synthetic notes; Supabase is always simulated.
"""
import os
import re
import socket
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import auth_provider
from web import server


def provider(method, path, *, json=None, params=None, token=None):
    if path == 'token':
        return 200, {'access_token': 'demo-token', 'expires_in': 3600}
    if path == 'user' and token == 'demo-token':
        return 200, {'id': str(uuid.UUID(int=1)), 'email': 'test@example.test', 'email_confirmed_at': '2026-01-01'}
    if path == 'logout':
        return 204, {}
    raise AssertionError(f'Unexpected auth request: {method} {path}')


def browse(browser, url, width):
    sent = []
    page = browser.new_page(viewport={'width': width, 'height': 860})
    errors = []
    page.on('request', lambda r: sent.append((r.method, r.url, r.post_data or '')) if r.method != 'GET' else None)
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url)
    page.locator('#auth-email').fill('test@example.test')
    page.locator('#auth-password').fill('Synthetic123!')
    page.locator('#auth-submit').click()
    expect(page.locator('#app-view')).to_be_visible()
    mobile = width < 600
    def library():
        if mobile and not page.locator('#library').is_visible():
            page.locator('#lib-toggle').click()
    library()
    subject = f'Practice {width}'
    page.locator('#subject-new').fill(subject)
    page.locator('#subject-form button').click()
    expect(page.locator('#subject-select')).to_have_value(subject)
    files = [('A.txt', 'The Cedar pendulum period was 3.7 seconds.'),
             ('B.txt', 'The Maple pendulum period was 5.2 seconds.'),
             ('Old.txt', 'The Cedar pendulum period was 9.8 seconds.')]
    sent.clear()
    with tempfile.TemporaryDirectory() as folder:
        if mobile:
            with page.expect_file_chooser() as chooser:
                page.locator('label[for=file-input]').click()
            chooser.value.set_files([{'name': name, 'mimeType': 'text/plain', 'buffer': text.encode()} for name, text in files])
        else:
            # Drive Chromium's file drag events through the DevTools Input domain.
            devtools = page.context.new_cdp_session(page)
            page.locator('#upload-form').scroll_into_view_if_needed()
            bounds = page.locator('#upload-form').bounding_box()
            point = {'x': bounds['x'] + 12, 'y': bounds['y'] + 12}
            for batch in [[('invalid.zip', 'not a supported file')], files]:
                paths = []
                for name, text in batch:
                    f = Path(folder) / name; f.write_text(text); paths.append(str(f))
                data = {'items': [], 'files':paths, 'dragOperationsMask':1}
                for event in ['dragEnter','dragOver','drop']:
                    devtools.send('Input.dispatchDragEvent', {'type':event, **point, 'data':data})
                if len(batch) == 1:
                    expect(page.locator('#upload-msg')).to_contain_text('not added')
        names = page.locator('#upload-name')
        assert names.inner_text().splitlines() == [name for name, _ in files]
        save = page.locator('#upload-btn').bounding_box()
        assert names.bounding_box()['y'] >= save['y'] + save['height']
        page.locator('#upload-btn').click()
        checks = page.locator('#file-list input[type=checkbox]')
        expect(checks).to_have_count(3)
    assert not sent, f'Upload made network requests: {sent}'
    page.reload()  # notes persist in this browser; session cookie keeps the account
    expect(page.locator('#app-view')).to_be_visible()
    library()
    page.locator('#subject-select').select_option(subject)
    expect(checks).to_have_count(3)
    for i in range(3): checks.nth(i).set_checked(i < 2)
    if mobile: page.locator('#lib-toggle').click()
    page.locator('#question').fill('What are the measured pendulum periods for Cedar and Maple?')
    # Force one transient error; retry must keep the file scope and the question.
    page.route('**/api/ask', lambda route: route.fulfill(status=503, content_type='application/json', body='{"detail":"Temporary provider error"}'), times=1)
    page.locator('#ask-btn').click()
    expect(page.locator('#ask-msg')).to_contain_text('Temporary provider error')
    page.locator('#ask-btn').click()
    expect(page.locator('#answer-text')).to_contain_text('3.7', timeout=75000)
    result = page.locator('#answer-text').inner_text()
    assert '5.2' in result and '9.8' not in result, result
    assert 'Old.txt' not in page.locator('#answer-text').inner_text()
    assert page.locator('.answer-card').count() >= 2
    for name,text in files[:2]:
        page.get_by_role('button', name=re.compile('Read passage .*' + re.escape(name))).first.click()
        item = page.locator('#passages details').filter(has_text=name).first
        if not item.get_attribute('open') == '': item.locator('summary').click()
        expect(item).to_contain_text(text)
    asks = [r for r in sent if r[1].endswith('/api/ask')]
    assert asks and all('passages' in r[2] and 'Old.txt' not in r[2] for r in asks), asks
    assert not [r for r in sent if '/api/files' in r[1] or '/api/subjects' in r[1]], sent
    print(f'{width}px: {result}', flush=True)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    library(); page.locator('#subject-new').fill('Mathematics'); page.locator('#subject-form button').click(); expect(page.locator('#subject-select')).to_have_value('Mathematics'); expect(page.locator('#answer-box')).to_be_hidden()
    page.get_by_role('button', name='Feedback & feature requests').click()
    page.locator('#close-feedback').click(); expect(page.locator('#feedback-dialog')).to_be_hidden()
    page.locator('#open-feedback').click()
    page.locator('#send-feedback').click(); expect(page.locator('#feedback-message')).to_be_focused()
    page.locator('#feedback-kind').select_option('Feature request')
    note = f'Synthetic preview request at {width}px'
    page.locator('#feedback-message').fill(note)
    page.route('**/api/feedback', lambda route: route.fulfill(status=503, content_type='application/json', body='{"detail":"Try again shortly."}'), times=1)
    page.locator('#send-feedback').click()
    expect(page.locator('#feedback-dialog')).to_be_visible()
    expect(page.locator('#feedback-status')).to_have_text('Try again shortly.')
    expect(page.locator('#feedback-message')).to_have_value(note)
    page.locator('#send-feedback').click()
    expect(page.locator('#feedback-dialog')).to_be_hidden()
    expect(page.locator('#feedback-confirmation')).to_contain_text('saved')
    expect(page.locator('#feedback-confirmation')).to_have_css('position', 'fixed')
    expect(page.locator('#feedback-confirmation')).to_be_empty(timeout=8000)
    page.locator('#open-feedback').click(); expect(page.locator('#feedback-message')).to_have_value(''); page.keyboard.press('Escape')
    page.locator('#admin-inbox').click()
    page.evaluate('window.inboxDocument = true')
    card = page.locator('article').filter(has_text=note)
    expect(card).to_have_count(1)
    page.get_by_role('link',name='New',exact=True).click()
    expect(page.get_by_role('link',name='New',exact=True)).to_have_attribute('aria-current','true')
    page.route('**/admin/feedback/*/review', lambda r: r.fulfill(status=503, body='unavailable'), times=1)
    card.get_by_role('button',name='Mark reviewed').click(); expect(page.locator('#review-status')).to_contain_text('try again')
    card.get_by_role('button',name='Mark reviewed').click(); expect(card).to_have_count(0)
    expect(page.locator('#review-status')).to_have_text('Marked reviewed.')
    assert page.evaluate('window.inboxDocument === true'), 'Filter/review unexpectedly reloaded the entire page'
    page.get_by_role('link',name='Reviewed',exact=True).click(); expect(card.get_by_role('button',name='Reopen')).to_be_visible(); page.reload()
    card.get_by_role('button',name='Reopen').click(); expect(card).to_have_count(0)
    page.get_by_role('link',name='New',exact=True).click(); expect(card).to_contain_text('Mark reviewed')
    page.get_by_role('link',name='Back to my shelf').click()
    page.locator('#logout-btn').click(); expect(page.locator('#auth-view')).to_be_visible()
    assert page.request.post(url + '/api/ask', data={'question': 'x', 'passages': []}).status in (401, 403)
    assert not errors, errors
    page.close()


def run():
    real = '--live-groq' in sys.argv
    def synthetic(question, hits):
        assert {h['name'] for h in hits} == {'A.txt','B.txt'}, hits
        return [{'title': h['name'], 'text': h['text'], 'source_ids': [i]} for i,h in enumerate(hits,1)], hits
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, NOTANT_ADMIN_USER_ID=str(uuid.UUID(int=1)), NOTANT_FEEDBACK_DB=str(Path(tmp)/'feedback.sqlite'), NOTANT_FEEDBACK_BACKEND='sqlite', NOTANT_FEEDBACK_DATABASE_URL=''), socket.socket() as sock, patch.object(auth_provider, '_request', provider), patch.object(server, 'answer_cards', server.answer_cards if real else synthetic):
        sock.bind(('127.0.0.1', 0)); addr,port = sock.getsockname()
        srv = uvicorn.Server(uvicorn.Config(server.app, log_level='warning', access_log=False))
        thread = threading.Thread(target=srv.run, kwargs={'sockets':[sock]},daemon=True); thread.start()
        try:
            for _ in range(100):
                if srv.started: break
                time.sleep(.05)
            assert srv.started
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.getenv('CHROME_BIN') or None)
                for width in [1280, 390]: browse(browser,f'http://{addr}:{port}',width)
                browser.close()
        finally:
            srv.should_exit = True; thread.join(10)


if __name__ == '__main__': run()
