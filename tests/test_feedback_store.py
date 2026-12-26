"""Feedback storage backends. Postgres tests need a disposable database:

    NOTANT_TEST_POSTGRES_URL=postgresql://user:pass@localhost:5432/dbname pytest tests/test_feedback_store.py

Each test creates and drops its own notant_test_* database on that (loopback-only) server, so the role needs
CREATEDB. Skipped when the variable is unset.
"""
import os
import threading
import uuid

import pytest
from fastapi.testclient import TestClient

import auth_provider
from web import feedback_store as store, server

PG_URL = os.environ.get('NOTANT_TEST_POSTGRES_URL', '')
needs_pg = pytest.mark.skipif(not PG_URL, reason='NOTANT_TEST_POSTGRES_URL not set')


@pytest.mark.parametrize('env,expected', [
    ({}, 'sqlite'),
    ({'NOTANT_FEEDBACK_DATABASE_URL': 'postgresql://x/y'}, 'postgres'),
    ({'NOTANT_FEEDBACK_BACKEND': 'sqlite', 'NOTANT_FEEDBACK_DATABASE_URL': 'postgresql://x/y'}, 'sqlite'),
    ({'RENDER': 'true', 'NOTANT_FEEDBACK_BACKEND': 'sqlite'}, 'sqlite'),
])
def test_backend_selection(monkeypatch, env, expected):
    for k in ('NOTANT_FEEDBACK_BACKEND', 'NOTANT_FEEDBACK_DATABASE_URL', 'RENDER'):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert store.backend() == expected


@pytest.mark.parametrize('env', [
    {'RENDER': 'true'},  # Render must not silently use ephemeral SQLite
    {'NOTANT_FEEDBACK_BACKEND': 'postgres'},  # explicit postgres needs a URL
    {'NOTANT_FEEDBACK_BACKEND': 'mysql'},
])
def test_misconfiguration_fails_loudly(monkeypatch, env):
    for k in ('NOTANT_FEEDBACK_BACKEND', 'NOTANT_FEEDBACK_DATABASE_URL', 'RENDER'):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(RuntimeError):
        store.backend()


def test_unreachable_postgres_never_falls_back_to_sqlite(monkeypatch, tmp_path):
    monkeypatch.setenv('NOTANT_FEEDBACK_DB', str(tmp_path / 'f.sqlite'))
    monkeypatch.setenv('NOTANT_FEEDBACK_BACKEND', 'postgres')
    monkeypatch.setenv('NOTANT_FEEDBACK_DATABASE_URL', 'postgresql://u:p@127.0.0.1:1/none?connect_timeout=1')
    with pytest.raises(Exception):
        store.add_feedback('a', 'Feedback', 'hello')
    assert not (tmp_path / 'f.sqlite').exists()


@pytest.fixture
def pg(monkeypatch):
    """A fixture-owned temporary database on a loopback server; nothing else is ever dropped."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    base = conninfo_to_dict(PG_URL)
    host = base.get('host', '')
    if host not in ('', 'localhost', '127.0.0.1', '::1') and not host.startswith('/'):
        pytest.fail(f'Refusing to run destructive tests against non-loopback host {host!r}.')
    name = f'notant_test_{uuid.uuid4().hex[:12]}'
    with psycopg.connect(PG_URL, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE {name}')
    url = make_conninfo(PG_URL, dbname=name)
    monkeypatch.setenv('NOTANT_FEEDBACK_DATABASE_URL', url)
    monkeypatch.setenv('NOTANT_FEEDBACK_BACKEND', 'postgres')
    store._schema_ready.clear()
    try:
        with psycopg.connect(url, autocommit=True) as db:
            yield db
    finally:
        store._schema_ready.clear()
        with psycopg.connect(PG_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS {name} WITH (FORCE)')


@needs_pg
def test_schema_is_private_idempotent_and_locked_down(pg):
    store.add_feedback('acct', 'Feedback', 'hi')
    store._schema_ready.clear()
    store.add_feedback('acct', 'Feedback', 'again')  # re-running the DDL is harmless
    assert pg.execute('SELECT count(*) FROM notant_private.feedback').fetchone()[0] == 2
    assert pg.execute("SELECT to_regclass('public.feedback')").fetchone()[0] is None
    assert pg.execute("SELECT relrowsecurity FROM pg_class WHERE oid='notant_private.feedback'::regclass").fetchone()[0]
    assert pg.execute("SELECT relrowsecurity FROM pg_class WHERE oid='notant_private.feedback_reviews'::regclass").fetchone()[0]


@needs_pg
def test_postgres_limit_is_per_account_and_window(pg):
    for _ in range(10):
        store.add_feedback('a', 'Feedback', 'm')
    with pytest.raises(store.RateLimited):
        store.add_feedback('a', 'Feedback', 'm')
    store.add_feedback('b', 'Feedback', 'm')
    pg.execute("UPDATE notant_private.feedback SET created_at = now() - interval '2 days' WHERE account_id='a' AND id = "
               "(SELECT min(id) FROM notant_private.feedback WHERE account_id='a')")
    store.add_feedback('a', 'Feedback', 'after the window rolls')
    assert pg.execute("SELECT count(*) FROM notant_private.feedback WHERE account_id='a'").fetchone()[0] == 11


@needs_pg
def test_postgres_limit_holds_under_concurrency(pg):
    store.add_feedback('warm', 'Feedback', 'creates schema')
    results = []

    def send():
        try:
            store.add_feedback('racer', 'Feedback', 'm'); results.append('ok')
        except store.RateLimited:
            results.append('limited')
    threads = [threading.Thread(target=send) for _ in range(25)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert results.count('ok') == 10 and results.count('limited') == 15


@needs_pg
def test_first_requests_race_on_schema_creation_safely(pg):
    errors = []

    def send(i):
        try:
            store.add_feedback(f'u{i}', 'Feedback', 'm')
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
    threads = [threading.Thread(target=send, args=(i,)) for i in range(12)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert not errors
    assert pg.execute('SELECT count(*) FROM notant_private.feedback').fetchone()[0] == 12


@needs_pg
def test_schema_cache_not_marked_when_ddl_fails(pg, monkeypatch):
    good = store.SCHEMA_SQL
    with monkeypatch.context() as m:
        m.setattr(store, 'SCHEMA_SQL', type('Bad', (), {'read_text': staticmethod(lambda: 'SELECT 1/0')})())
        with pytest.raises(Exception):
            store.add_feedback('a', 'Feedback', 'm')
    assert not store._schema_ready
    assert store.SCHEMA_SQL is good
    store.add_feedback('a', 'Feedback', 'm')  # recovers once DDL is valid
    assert store._schema_ready


@needs_pg
def test_postgres_review_and_listing_pagination_and_stamps(pg):
    for i in range(60):
        store.add_feedback(f'acct{i}', 'Feature request' if i % 2 else 'Feedback', f'msg {i}')
    assert store.set_reviewed(999999, True) is False
    assert store.set_reviewed(60, True) and store.set_reviewed(60, True)  # idempotent
    page = store.list_feedback(None, 'all')
    assert [r[0] for r in page][:3] == [60, 59, 58] and len(page) == 51
    assert len(store.list_feedback(page[49][0], 'all')) == 10
    reviewed, new = store.list_feedback(None, 'reviewed'), store.list_feedback(None, 'new')
    assert [r[0] for r in reviewed] == [60] and 60 not in [r[0] for r in new] and len(new) == 51
    assert len(page[0][1]) == 19 and page[0][1][4] == '-' and page[0][1][10] == ' '  # 'YYYY-MM-DD HH:MM:SS'
    assert store.set_reviewed(60, False)
    assert store.list_feedback(None, 'reviewed') == []


@pytest.fixture
def http(pg, monkeypatch):
    def provider(method, path, *, json=None, params=None, token=None):
        if path == 'token':
            return 200, {'access_token': json['email'], 'expires_in': 3600}
        if path == 'user':
            return 200, {'id': str(uuid.uuid5(uuid.NAMESPACE_DNS, token)), 'email': token, 'email_confirmed_at': '2026-01-01'}
        return 204, {}
    monkeypatch.setattr(auth_provider, '_request', provider)

    def signed_in(email):
        c = TestClient(server.app)
        csrf = c.get('/api/session').json()['csrf']
        assert c.post('/api/auth/login', headers={'X-CSRF-Token': csrf}, json={'email': email, 'password': 'testpass1'}).is_success
        c.headers['X-CSRF-Token'] = c.get('/api/session').json()['csrf']
        return c
    return signed_in('admin@example.test'), signed_in('student@example.test')


@needs_pg
def test_http_contract_matches_sqlite_behaviour(http, monkeypatch):
    admin, student = http
    monkeypatch.setenv('NOTANT_ADMIN_USER_ID', admin.get('/api/session').json()['account_id'])
    body = {'kind': 'Feature request', 'message': 'Dark mode <b>please</b>'}
    assert student.post('/api/feedback', json={**body, 'message': '  '}).status_code == 422
    assert student.post('/api/feedback', json=body, headers={'X-CSRF-Token': 'no'}).status_code == 403
    assert TestClient(server.app).post('/api/feedback', json=body).status_code in (401, 403)
    for _ in range(10):
        assert student.post('/api/feedback', json=body).status_code == 201
    assert student.post('/api/feedback', json=body).status_code == 429
    assert admin.post('/api/feedback', json={**body, 'message': 'Review me'}).status_code == 201
    assert student.get('/admin/feedback').status_code == 403
    inbox = admin.get('/admin/feedback')
    assert inbox.status_code == 200 and 'Dark mode &lt;b&gt;please&lt;/b&gt;' in inbox.text and 'UTC' in inbox.text
    item = store.list_feedback(None, 'all')[0][0]
    path = f'/admin/feedback/{item}/review'
    assert student.post(path, json={'reviewed': True}).status_code == 403
    assert admin.post('/admin/feedback/999999/review', json={'reviewed': True}).status_code == 404
    for decision in (True, False):
        assert admin.post(path, json={'reviewed': decision}).json() == {'reviewed': decision}
        assert ('Review me' in admin.get('/admin/feedback?status=reviewed').text) == decision
