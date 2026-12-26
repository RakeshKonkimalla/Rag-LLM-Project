"""Exercise the real Streamlit script with synthetic identities and a fake Groq reply."""
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from library_store import Library
from study import search_vector, passages_for


def test_selected_file_is_the_only_context_sent(tmp_path, monkeypatch):
    path = tmp_path / 'library.db'
    monkeypatch.setenv('STUDY_DB_PATH', str(path))
    monkeypatch.setenv('GROQ_API_KEY', 'test-only')
    lib = Library(path, 'student-a')
    for name, text in [('A.txt', 'The deadline is Monday.'), ('B.txt', 'The deadline is Friday.')]:
        lib.add('Python', name, name, passages_for(name, text.encode()), [search_vector(text)])
    reply = Mock()
    reply.json.return_value = {'choices': [{'message': {'content': 'Monday [1].'}}]}
    with patch('auth.require_user', return_value=('student-a', 'student@example.test')), patch('study.requests.post', return_value=reply) as api:
        ui = AppTest.from_file('app.py').run()
        ui.selectbox[0].select('Python').run()
        assert not ui.exception
        assert ui.button[-1].disabled
        ui.checkbox[0].check().run()
        ui.text_area[0].input('When is the deadline?').run()
        ui.button[-1].click().run()
        assert not ui.exception
        args, kwargs = api.call_args
        assert args[0] == 'https://api.groq.com/openai/v1/chat/completions'
        assert kwargs['json']['model'] == 'openai/gpt-oss-20b'
        prompt = kwargs['json']['messages'][-1]['content']
        assert 'Monday' in prompt and 'Friday' not in prompt
        assert '[1] A.txt' in [e.label for e in ui.expander]
        ui.checkbox[1].check().run()
        assert not ui.expander  # no stale source or answer
        ui.selectbox[0].select('Mathematics').run()
        ui.selectbox[0].select('Python').run()
        assert not any(c.value for c in ui.checkbox)
        assert not ui.exception


def test_create_subject_via_dropdown(tmp_path, monkeypatch):
    monkeypatch.setenv('STUDY_DB_PATH', str(tmp_path / 'library.db'))
    with patch('auth.require_user', return_value=('student-a', 'student@example.test')):
        ui = AppTest.from_file('app.py').run()
        ui.selectbox[0].select(0).run()
        ui.text_input[0].input('Astronomy')
        ui.button[-1].click().run()
        assert not ui.exception
        assert ui.selectbox[0].value == 'Astronomy'
        assert not ui.checkbox
