"""answer_cards contract with the Groq call faked; no network."""
import json

import pytest

import study


def hit(name, text, score=1.0, page=1):
    return {'name': name, 'text': text, 'score': score, 'page': page}


class Reply:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass

    def json(self):
        return {'choices': [{'message': {'content': self.content}}]}


@pytest.fixture
def groq(monkeypatch):
    monkeypatch.setenv('GROQ_API_KEY', 'k')
    calls = []

    def install(content):
        def post(url, **kw):
            calls.append(kw)
            return Reply(content)
        monkeypatch.setattr(study.requests, 'post', post)
        return calls
    return install


def payload(*cards):
    return json.dumps({'cards': list(cards)})


def test_single_passage_many_points_one_request(groq):
    calls = groq(payload({'title': 'int', 'text': 'Whole numbers.', 'source_ids': [1]},
                         {'title': 'float', 'text': 'Decimals.', 'source_ids': [1]}))
    hits = [hit('c.txt', 'int and float'), hit('c.txt', 'ignored', score=0)]
    cards, evidence = study.answer_cards('types?', hits)
    assert [c['title'] for c in cards] == ['int', 'float']
    assert evidence == [hits[0]]
    assert len(calls) == 1 and calls[0]['json']['response_format'] == {'type': 'json_object'}
    assert 'ignored' not in calls[0]['json']['messages'][1]['content']


def test_multi_file_cards_stay_separate(groq):
    hits = [hit('a.txt', 'A says x'), hit('b.txt', 'B says y')]
    groq(payload({'title': 'A', 'text': 'x', 'source_ids': [1]}, {'title': 'B', 'text': 'y', 'source_ids': [2]}))
    cards, evidence = study.answer_cards('q', hits)
    assert [c['source_ids'] for c in cards] == [[1], [2]] and evidence == hits
    groq(payload({'title': 'Mixed', 'text': 'x and y', 'source_ids': [1, 2]}))
    with pytest.raises(ValueError):
        study.answer_cards('q', hits)


def test_no_evidence_skips_provider(monkeypatch):
    monkeypatch.setattr(study.requests, 'post', lambda *a, **k: pytest.fail('called'))
    assert study.answer_cards('q', []) == ([], [])
    assert study.answer_cards('q', [hit('a.txt', 't', score=0)]) == ([], [])


def test_missing_key(monkeypatch):
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    with pytest.raises(ValueError, match='GROQ_API_KEY'):
        study.answer_cards('q', [hit('a.txt', 't')])


@pytest.mark.parametrize('content', [
    'not json', '[]', '{}', '{"cards": "x"}', None,
    payload({'title': 'T', 'text': 'x', 'source_ids': [2]}),
    payload({'title': 'T', 'text': 'x', 'source_ids': [0]}),
    payload({'title': 'T', 'text': 'x', 'source_ids': [True]}),
    payload({'title': 'T', 'text': 'x', 'source_ids': []}),
    payload({'title': '', 'text': 'x', 'source_ids': [1]}),
    payload({'title': 'T', 'text': 5, 'source_ids': [1]}),
    payload('card'),
    payload(*[{'title': 'T', 'text': 'x', 'source_ids': [1]}] * 9),
])
def test_invalid_provider_response(groq, content):
    groq(content)
    with pytest.raises(ValueError, match='Groq could not'):
        study.answer_cards('q', [hit('a.txt', 't')])


def test_provider_can_return_no_cards(groq):
    groq(payload())
    assert study.answer_cards('q', [hit('a.txt', 't')]) == ([], [hit('a.txt', 't')])
