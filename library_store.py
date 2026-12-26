"""Per-account document library backed by SQLite.

Every query is scoped by owner, subject and document so one account can never
read or rank another account's files. Vectors are stored as raw float32 bytes
(no pickle) and ranked by cosine similarity with numpy.
"""
import re
import sqlite3

import numpy as np

BASELINE_SUBJECTS = ('C', 'C++', 'C#', 'Python', 'Java', 'Java Script', 'Ruby',
                     'Frontend-Web development', 'Backend-Web development',
                     'Mathematics', 'Physics', 'Chemistry')
MAX_SUBJECT_LEN = 60
_SQL_BATCH = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS subjects (
    owner TEXT NOT NULL,
    key TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (owner, key)
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    name TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    UNIQUE (owner, subject_key, content_hash)
);
CREATE INDEX IF NOT EXISTS documents_scope ON documents (owner, subject_key);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks (doc_id);
"""


def _key(name):
    return name.casefold()


def _clean_subject(name):
    if not isinstance(name, str):
        raise ValueError('subject name must be text')
    name = re.sub(r'\s+', ' ', name).strip()
    if not name:
        raise ValueError('subject name is required')
    if len(name) > MAX_SUBJECT_LEN:
        raise ValueError('subject name is too long')
    if any(not ch.isprintable() for ch in name):
        raise ValueError('subject name has invalid characters')
    return name


def _unit_rows(vectors, count=None):
    arr = np.asarray(vectors, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    if arr.ndim != 2 or arr.shape[1] == 0:
        raise ValueError('vectors must be a 2-D array')
    if count is not None and arr.shape[0] != count:
        raise ValueError('one vector is required per passage')
    if not np.all(np.isfinite(arr)):
        raise ValueError('vectors must be finite')
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise ValueError('vectors must be non-zero')
    return (arr / norms).astype(np.float32)


class Library:
    def __init__(self, path, owner):
        if not path:
            raise ValueError('a database path is required')
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError('owner is required')
        self.path = str(path)
        self.owner = owner.strip().casefold()
        with self._connect() as db:
            db.executescript(_SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.execute('PRAGMA foreign_keys = ON')
        try:
            db.execute('PRAGMA journal_mode = WAL')
        except sqlite3.DatabaseError:
            pass
        return _Conn(db)

    def _resolve(self, db, subject):
        """Return (key, canonical name) of an existing subject for this owner."""
        if not isinstance(subject, str):
            raise ValueError('unknown subject')
        text = re.sub(r'\s+', ' ', subject).strip()
        key = _key(text)
        for base in BASELINE_SUBJECTS:
            if _key(base) == key:
                return key, base
        row = db.execute('SELECT name FROM subjects WHERE owner=? AND key=?',
                         (self.owner, key)).fetchone()
        if not row:
            raise ValueError('unknown subject')
        return key, row[0]

    def subjects(self):
        with self._connect() as db:
            rows = db.execute('SELECT name FROM subjects WHERE owner=?', (self.owner,)).fetchall()
        custom = sorted((r[0] for r in rows), key=lambda n: (n.casefold(), n))
        return list(BASELINE_SUBJECTS) + custom

    def create_subject(self, name):
        name = _clean_subject(name)
        key = _key(name)
        for base in BASELINE_SUBJECTS:
            if _key(base) == key:
                return base
        with self._connect() as db:
            db.execute('INSERT OR IGNORE INTO subjects (owner, key, name) VALUES (?,?,?)',
                       (self.owner, key, name))
            return db.execute('SELECT name FROM subjects WHERE owner=? AND key=?',
                              (self.owner, key)).fetchone()[0]

    def files(self, subject):
        with self._connect() as db:
            key, _ = self._resolve(db, subject)
            rows = db.execute('SELECT id, name FROM documents WHERE owner=? AND subject_key=? '
                              'ORDER BY name COLLATE NOCASE, id', (self.owner, key)).fetchall()
        return [{'id': r[0], 'name': r[1]} for r in rows]

    def add(self, subject, filename, content_hash, passages, vectors):
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError('filename is required')
        if not isinstance(content_hash, str) or not content_hash.strip():
            raise ValueError('content_hash is required')
        passages = list(passages)
        if not passages:
            raise ValueError('at least one passage is required')
        for p in passages:
            if (not isinstance(p, dict) or not isinstance(p.get('text'), str) or not p['text'].strip()
                    or isinstance(p.get('page'), bool) or not isinstance(p.get('page'), int)
                    or p['page'] < 1):
                raise ValueError('each passage needs non-empty text and a positive integer page')
        mat = _unit_rows(vectors, len(passages))
        dim = int(mat.shape[1])
        with self._connect() as db:
            key, _ = self._resolve(db, subject)
            db.execute('BEGIN IMMEDIATE')
            try:
                cur = db.execute('INSERT OR IGNORE INTO documents (owner, subject_key, name, content_hash) '
                                 'VALUES (?,?,?,?)', (self.owner, key, filename.strip(), content_hash.strip()))
                if cur.rowcount == 0:
                    db.execute('ROLLBACK')
                    return False
                doc_id = cur.lastrowid
                db.executemany(
                    'INSERT INTO chunks (doc_id, ord, page, text, dim, vec) VALUES (?,?,?,?,?,?)',
                    [(doc_id, i, p['page'], p['text'], dim, mat[i].tobytes())
                     for i, p in enumerate(passages)])
                db.execute('COMMIT')
            except BaseException:
                if db.in_transaction:
                    db.execute('ROLLBACK')
                raise
        return True

    def search(self, subject, selected_ids, vector, k):
        if isinstance(k, bool) or not isinstance(k, int):
            raise ValueError('k must be an integer')
        query = _unit_rows(vector, 1)[0]
        ids = []
        for i in selected_ids or ():
            if isinstance(i, bool) or not isinstance(i, int):
                raise ValueError('document ids must be integers')
            if i not in ids:
                ids.append(i)
        if k <= 0 or not ids:
            return []
        rows = []
        with self._connect() as db:
            key, _ = self._resolve(db, subject)
            for start in range(0, len(ids), _SQL_BATCH):
                batch = ids[start:start + _SQL_BATCH]
                marks = ','.join('?' * len(batch))
                rows += db.execute(
                    'SELECT d.name, c.page, c.text, c.dim, c.vec, c.id, d.id FROM chunks c '
                    'JOIN documents d ON d.id = c.doc_id '
                    'WHERE d.owner=? AND d.subject_key=? AND d.id IN (%s)' % marks,
                    [self.owner, key] + batch).fetchall()
        rows = [r for r in rows if r[3] == query.shape[0]]
        if not rows:
            return []
        mat = np.vstack([np.frombuffer(r[4], dtype=np.float32) for r in rows])
        scores = mat @ query
        order = sorted(range(len(rows)), key=lambda i: (-float(scores[i]), rows[i][5]))[:k]
        return [{'name': rows[i][0], 'document_id': rows[i][6], 'page': rows[i][1], 'text': rows[i][2],
                 'score': float(scores[i])} for i in order]


class _Conn:
    """sqlite3 connection that is closed (not just committed) on context exit."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, attr):
        return getattr(self._db, attr)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._db.close()
        return False
