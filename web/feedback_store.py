"""Feedback and review storage: SQLite by default, PostgreSQL (e.g. Supabase) when configured.

NOTANT_FEEDBACK_DATABASE_URL is a server-only secret. Tables live in the private schema
notant_private (see sql/feedback_postgres.sql), never in Supabase's API-exposed public schema.
Both backends return timestamps as 'YYYY-MM-DD HH:MM:SS' UTC text.
"""
from contextlib import contextmanager
import os
import sqlite3
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = Path(__file__).with_name('sql') / 'feedback_postgres.sql'
DAILY_LIMIT = 10


def database_url() -> str:
    return os.environ.get('NOTANT_FEEDBACK_DATABASE_URL', '').strip()


def backend() -> str:
    """'postgres' or 'sqlite'. Never falls back silently when Postgres is intended.

    NOTANT_FEEDBACK_BACKEND=postgres|sqlite is explicit. Unset: Postgres if a URL is set; on Render
    (RENDER env var) SQLite must be requested explicitly, since its disk is ephemeral.
    """
    choice = os.environ.get('NOTANT_FEEDBACK_BACKEND', '').strip().lower()
    if choice not in ('', 'postgres', 'sqlite'):
        raise RuntimeError("NOTANT_FEEDBACK_BACKEND must be 'postgres' or 'sqlite'.")
    if not choice:
        if database_url():
            choice = 'postgres'
        elif os.environ.get('RENDER'):
            raise RuntimeError('Set NOTANT_FEEDBACK_DATABASE_URL (or NOTANT_FEEDBACK_BACKEND=sqlite) on Render; '
                               'refusing to store feedback on ephemeral SQLite.')
        else:
            choice = 'sqlite'
    if choice == 'postgres' and not database_url():
        raise RuntimeError('NOTANT_FEEDBACK_BACKEND=postgres requires NOTANT_FEEDBACK_DATABASE_URL.')
    return choice


class RateLimited(Exception):
    pass


@contextmanager
def _sqlite():
    path = Path(os.environ.get('NOTANT_FEEDBACK_DB', ROOT / '.study-data/feedback.sqlite3'))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY, account_id TEXT NOT NULL, '
                   'created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, kind TEXT NOT NULL, message TEXT NOT NULL)')
        db.execute('CREATE INDEX IF NOT EXISTS feedback_account_time ON feedback(account_id, created_at)')
        db.execute('CREATE TABLE IF NOT EXISTS feedback_reviews (feedback_id INTEGER PRIMARY KEY REFERENCES feedback(id), '
                   'reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
        with db:  # commit on success, roll back on error
            yield db
    finally:
        db.close()


_schema_ready: set[str] = set()
_schema_lock = threading.Lock()
_SCHEMA_ADVISORY_KEY = 7164001  # serialises first-time DDL across processes/instances


@contextmanager
def _postgres():
    import psycopg  # lazy: SQLite deployments need no driver
    url = database_url()
    # prepare_threshold=None keeps this compatible with Supabase's transaction pooler.
    with psycopg.connect(url, prepare_threshold=None, connect_timeout=10) as db:  # commit/rollback on exit
        if url not in _schema_ready:
            with _schema_lock:  # one in-process initialiser; others wait, then see it ready
                if url not in _schema_ready:
                    with db.transaction():  # DDL committed before the cache is marked
                        db.execute('SELECT pg_advisory_xact_lock(%s)', (_SCHEMA_ADVISORY_KEY,))
                        db.execute(SCHEMA_SQL.read_text())
                    _schema_ready.add(url)
        yield db


def add_feedback(account_id: str, kind: str, message: str) -> None:
    if backend() == 'postgres':
        with _postgres() as db:
            db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (account_id,))  # serialise per account
            recent = db.execute("SELECT count(*) FROM notant_private.feedback WHERE account_id=%s "
                                "AND created_at >= now() - interval '1 day'", (account_id,)).fetchone()[0]
            if recent >= DAILY_LIMIT:
                raise RateLimited
            db.execute('INSERT INTO notant_private.feedback(account_id,kind,message) VALUES(%s,%s,%s)',
                       (account_id, kind, message))
        return
    with _sqlite() as db:
        db.execute('BEGIN IMMEDIATE')
        recent = db.execute("SELECT count(*) FROM feedback WHERE account_id=? AND created_at >= datetime('now','-1 day')",
                            (account_id,)).fetchone()[0]
        if recent >= DAILY_LIMIT:
            raise RateLimited
        db.execute('INSERT INTO feedback(account_id,kind,message) VALUES(?,?,?)', (account_id, kind, message))


def set_reviewed(item_id: int, reviewed: bool) -> bool:
    """Returns False when the submission does not exist."""
    pg = backend() == 'postgres'
    t, m = ('notant_private.', '%s') if pg else ('', '?')
    with (_postgres() if pg else _sqlite()) as db:
        if not db.execute(f'SELECT 1 FROM {t}feedback WHERE id={m}', (item_id,)).fetchone():
            return False
        if reviewed:
            verb = 'INSERT INTO notant_private.feedback_reviews(feedback_id) VALUES(%s) ON CONFLICT DO NOTHING' if pg \
                else 'INSERT OR IGNORE INTO feedback_reviews(feedback_id) VALUES(?)'
            db.execute(verb, (item_id,))
        else:
            db.execute(f'DELETE FROM {t}feedback_reviews WHERE feedback_id={m}', (item_id,))
    return True


def list_feedback(before: int | None, status: str, limit: int = 51):
    """Rows of (id, created_at text, kind, message, reviewed_at or None), newest first."""
    pg = backend() == 'postgres'
    t = 'notant_private.' if pg else ''
    stamp = "to_char(f.created_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS')" if pg else 'f.created_at'
    b, s = ('%s::bigint', '%s::text') if pg else ('?', '?')
    sql = (f'SELECT f.id, {stamp}, f.kind, f.message, r.reviewed_at FROM {t}feedback f '
           f'LEFT JOIN {t}feedback_reviews r ON r.feedback_id=f.id WHERE ({b} IS NULL OR f.id < {b}) '
           f"AND ({s}='all' OR ({s}='reviewed')=(r.feedback_id IS NOT NULL)) ORDER BY f.id DESC LIMIT {int(limit)}")
    with (_postgres() if pg else _sqlite()) as db:
        return db.execute(sql, (before, before, status, status)).fetchall()
