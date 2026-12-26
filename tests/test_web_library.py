"""HTTP contract with real sessions and browser-provided excerpts; only external service calls are faked."""
import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient

import auth_provider
from web import server


@pytest.fixture
def clients(tmp_path, monkeypatch):
    monkeypatch.setenv('NOTANT_FEEDBACK_DB', str(tmp_path / 'feedback.sqlite'))

    def provider(method, path, *, json=None, params=None, token=None):
        if path == 'token':
            return 200, {'access_token': json['email'], 'expires_in': 3600}
        if path == 'user':
            return 200, {'id': str(uuid.uuid5(uuid.NAMESPACE_DNS, token)), 'email': token,
                         'email_confirmed_at': '2026-01-01'}
        if path == 'logout':
            return 204, {}
        pytest.fail(f'Unexpected provider operation: {path}')

    monkeypatch.setattr(auth_provider, '_request', provider)

    def signed_in(email):
        c = TestClient(server.app)
        csrf = c.get('/api/session').json()['csrf']
        r = c.post('/api/auth/login', headers={'X-CSRF-Token': csrf},
                   json={'email': email, 'password': 'testpass1'})
        assert r.is_success, r.text
        c.headers['X-CSRF-Token'] = c.get('/api/session').json()['csrf']
        return c
    return signed_in('one@example.test'), signed_in('two@example.test')


def test_email_redirect_only_propagates_expected_parameters():
    r = TestClient(server.app).get('/?token_hash=test&type=recovery&next=elsewhere', follow_redirects=False)
    assert r.status_code == 303
    assert r.headers['location'] == '/auth/verify?token_hash=test&type=recovery'
    assert r.headers['referrer-policy'] == 'no-referrer'


def test_no_server_note_library_and_bounded_ask(clients, monkeypatch):
    one, _ = clients
    for path in ('/api/subjects', '/api/files?subject=C'):
        assert one.get(path).status_code == 404
        assert one.post(path, json={}).status_code == 404
    hit = {'document_id': 1, 'score': 0.8, 'name': 'lab.txt', 'text': 'The result was ten.', 'page': None}
    body = {'question': 'What was the result?', 'passages': [hit]}
    def answer(question, passages):
        assert passages == [hit]
        return [{'title': 'Result', 'text': 'Ten.', 'source_ids':[1]}], passages
    monkeypatch.setattr(server, 'answer_cards', answer)
    assert one.post('/api/ask', json=body).json()['sources'] == [{'name': 'lab.txt', 'text':hit['text'], 'page':None}]
    assert one.post('/api/ask', json={**body, 'passages': [hit]*6}).status_code == 422
    assert one.post('/api/ask', headers={'X-CSRF-Token':'bad'}, json=body).status_code == 403
    assert one.post('/api/auth/logout', json={}).is_success
    csrf = one.get('/api/session').json()['csrf']
    assert one.post('/api/ask', headers={'X-CSRF-Token':csrf}, json=body).status_code == 401


def test_feedback_inbox_is_write_only_and_limited(clients, tmp_path):
    one,two = clients
    body = {'kind':'Feature request','message':'Please add a shelf backup.'}
    assert one.get('/api/feedback').status_code == 405
    assert one.post('/api/feedback', json={**body,'message':'  '}).status_code == 422
    assert one.post('/api/feedback', json=body, headers={'X-CSRF-Token':'no'}).status_code == 403
    guest=TestClient(server.app)
    assert guest.post('/api/feedback', json=body, headers={'X-CSRF-Token':guest.get('/api/session').json()['csrf']}).status_code == 401
    for _ in range(10): assert one.post('/api/feedback', json=body).status_code == 201
    assert one.post('/api/feedback', json=body).status_code == 429
    assert two.post('/api/feedback', json={**body,'kind':'Feedback'}).status_code == 201
    with sqlite3.connect(tmp_path/'feedback.sqlite') as db:
        assert db.execute('SELECT kind,message FROM feedback LIMIT 1').fetchone() == ('Feature request',body['message'])
        assert db.execute('SELECT count(distinct account_id) FROM feedback').fetchone()[0] == 2


def test_admin_inbox_requires_configured_verified_identity(clients, monkeypatch):
    owner, student = clients
    monkeypatch.delenv('NOTANT_ADMIN_USER_ID', raising=False)
    assert owner.get('/admin/feedback').status_code == 403
    monkeypatch.setenv('NOTANT_ADMIN_USER_ID', owner.get('/api/session').json()['account_id'])
    assert TestClient(server.app).get('/admin/feedback').status_code == 401
    assert student.get('/admin/feedback').status_code == 403
    assert not student.get('/api/session').json()['is_admin']
    assert owner.get('/api/session').json()['is_admin']
    student.post('/api/feedback',json={'kind':'Feedback','message':'<b>First impression</b>'}).raise_for_status()
    inbox = owner.get('/admin/feedback'); assert inbox.status_code == 200
    assert '&lt;b&gt;First impression&lt;/b&gt;' in inbox.text


def test_review_write_is_admin_only_csrf_protected_and_reversible(clients, monkeypatch):
    owner, student = clients
    monkeypatch.setenv('NOTANT_ADMIN_USER_ID', owner.get('/api/session').json()['account_id'])
    student.post('/api/feedback', json={'kind':'Feedback', 'message':'Review me'}).raise_for_status()
    path = '/admin/feedback/1/review'
    assert student.post(path, json={'reviewed':True}).status_code == 403
    assert TestClient(server.app).post(path, json={'reviewed':True}).status_code == 401
    assert owner.post(path, headers={'X-CSRF-Token':'wrong'}, json={'reviewed':True}).status_code == 403
    assert owner.post('/admin/feedback/99/review', json={'reviewed':True}).status_code == 404
    for decision in (True, True, False):
        assert owner.post(path, json={'reviewed':decision}).json() == {'reviewed':decision}
        assert ('Review me' in owner.get('/admin/feedback?status=reviewed').text) == decision
        assert ('Review me' in owner.get('/admin/feedback?status=new').text) != decision
