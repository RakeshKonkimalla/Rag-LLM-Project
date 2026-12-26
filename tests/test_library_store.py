import sqlite3
import threading

import numpy as np
import pytest

from library_store import BASELINE_SUBJECTS, Library


def P(*texts):
    return [{'text': t, 'page': i + 1} for i, t in enumerate(texts)]


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / 'lib.sqlite3')


def test_baseline_and_custom_subjects(db):
    lib = Library(db, 'a@x.com')
    assert lib.subjects() == list(BASELINE_SUBJECTS)
    assert lib.create_subject('  Organic   chemistry ') == 'Organic chemistry'
    assert lib.create_subject('organic CHEMISTRY') == 'Organic chemistry'
    assert lib.create_subject(BASELINE_SUBJECTS[1].upper()) == BASELINE_SUBJECTS[1]
    assert lib.subjects() == list(BASELINE_SUBJECTS) + ['Organic chemistry']
    for bad in ('', '   ', 'x' * 100, 'a\x00b', None):
        with pytest.raises(ValueError):
            lib.create_subject(bad)


def test_persistence_and_owner_case(db):
    lib = Library(db, 'A@X.com')
    lib.create_subject('Biology')
    assert lib.add('Biology', 'cell.pdf', 'h1', P('cell'), [[1, 0]]) is True
    again = Library(db, ' a@x.com ')
    assert 'Biology' in again.subjects()
    assert again.files('biology') == [{'id': 1, 'name': 'cell.pdf'}]
    assert again.search('Biology', [1], [1, 0], 3)[0]['text'] == 'cell'


def test_cross_account_isolation(db):
    a, b = Library(db, 'a@x.com'), Library(db, 'b@x.com')
    a.create_subject('Secret')
    a.add('Secret', 'a.pdf', 'h', P('alpha'), [[1, 0]])
    assert 'Secret' not in b.subjects()
    with pytest.raises(ValueError):
        b.files('Secret')
    with pytest.raises(ValueError):
        b.add('Secret', 'b.pdf', 'h', P('beta'), [[1, 0]])
    with pytest.raises(ValueError):
        b.search('Secret', [1], [1, 0], 5)
    # same custom name and same hash for another account are independent
    b.create_subject('Secret')
    assert b.files('Secret') == []
    assert b.search('Secret', [1], [1, 0], 5) == []
    assert b.add('Secret', 'a.pdf', 'h', P('beta'), [[0, 1]]) is True
    assert a.search('Secret', [1], [1, 0], 5)[0]['text'] == 'alpha'
    # a builtin subject is separate per owner too
    general = BASELINE_SUBJECTS[0]
    a.add(general, 'g.pdf', 'g', P('mine'), [[1, 0]])
    assert b.files(general) == []
    assert b.search(general, [a.files(general)[0]['id']], [1, 0], 5) == []


def test_duplicate_handling_scoped_to_subject(db):
    lib = Library(db, 'a@x.com')
    lib.create_subject('Other')
    assert lib.add('Python', 'a.pdf', 'h', P('t'), [[1, 0]]) is True
    assert lib.add('Python', 'renamed.pdf', 'h', P('t'), [[1, 0]]) is False
    assert len(lib.files('Python')) == 1
    assert lib.add('Other', 'a.pdf', 'h', P('t'), [[1, 0]]) is True


def test_duplicate_is_atomic_under_concurrency(db):
    Library(db, 'a@x.com')
    results = []

    def work():
        results.append(Library(db, 'a@x.com').add('Python', 'f.pdf', 'same', P('t'), [[1, 0]]))

    threads = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count(True) == 1 and results.count(False) == 7
    assert len(Library(db, 'a@x.com').files('Python')) == 1
    con = sqlite3.connect(db)
    assert con.execute('SELECT COUNT(*) FROM chunks').fetchone()[0] == 1


def test_failed_add_leaves_nothing_behind(db):
    lib = Library(db, 'a@x.com')
    with pytest.raises(ValueError):
        lib.add('Python', 'a.pdf', 'h', P('one', 'two'), [[1, 0]])
    with pytest.raises(ValueError):
        lib.add('Python', 'a.pdf', 'h', P('one'), [[0, 0]])
    with pytest.raises(ValueError):
        lib.add('Python', 'a.pdf', 'h', [{'text': 'x', 'page': 0}], [[1, 0]])
    with pytest.raises(ValueError):
        lib.add('Nope', 'a.pdf', 'h', P('one'), [[1, 0]])
    assert lib.files('Python') == []
    assert lib.add('Python', 'a.pdf', 'h', P('one'), [[1, 0]]) is True


def test_search_only_selected_documents_with_conflicting_passages(db):
    lib = Library(db, 'a@x.com')
    lib.add('Python', 'old.pdf', 'h1', P('The limit is 10'), [[1, 0]])
    lib.add('Python', 'new.pdf', 'h2', P('The limit is 99'), [[1, 0.01]])
    lib.add('Python', 'other.pdf', 'h3', P('unrelated'), [[0, 1]])
    ids = {f['name']: f['id'] for f in lib.files('Python')}
    only_old = lib.search('Python', [ids['old.pdf']], [1, 0], 5)
    assert [r['name'] for r in only_old] == ['old.pdf']
    both = lib.search('Python', [ids['old.pdf'], ids['new.pdf']], [1, 0.01], 5)
    assert [r['name'] for r in both] == ['new.pdf', 'old.pdf']
    assert {r['text'] for r in both} == {'The limit is 10', 'The limit is 99'}
    assert lib.search('Python', [], [1, 0], 5) == []
    assert lib.search('Python', [ids['other.pdf']], [1, 0], 5)[0]['name'] == 'other.pdf'


def test_selected_ids_cannot_cross_subject(db):
    lib = Library(db, 'a@x.com')
    lib.create_subject('Other')
    lib.add('Other', 'o.pdf', 'h', P('other'), [[1, 0]])
    other_id = lib.files('Other')[0]['id']
    assert lib.search('Python', [other_id, 9999], [1, 0], 5) == []
    with pytest.raises(ValueError):
        lib.search('Python', ['1'], [1, 0], 5)


def test_normalized_cosine_scores_and_k(db):
    lib = Library(db, 'a@x.com')
    lib.add('Python', 'f.pdf', 'h', P('same', 'diag', 'orth'),
            [[5, 0], [3, 3], [0, 2]])
    fid = lib.files('Python')[0]['id']
    res = lib.search('Python', [fid, fid], [100, 0], 2)
    assert [r['text'] for r in res] == ['same', 'diag']
    assert res[0]['score'] == pytest.approx(1.0)
    assert res[1]['score'] == pytest.approx(np.sqrt(0.5), rel=1e-5)
    assert res[0]['page'] == 1 and res[1]['page'] == 2
    assert set(res[0]) == {'name', 'document_id', 'page', 'text', 'score'}
    assert lib.search('Python', [fid], [1, 0], 0) == []
    assert len(lib.search('Python', [fid], [1, 0], 50)) == 3
    with pytest.raises(ValueError):
        lib.search('Python', [fid], [0, 0], 3)
    assert lib.search('Python', [fid], [1, 0, 0], 3) == []  # dimension mismatch
