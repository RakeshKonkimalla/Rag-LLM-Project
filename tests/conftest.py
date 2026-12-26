"""Keep local test runs away from hosted feedback storage, even if secrets are in the shell or .env."""
import os

import pytest

# Module level runs before web.server imports and calls load_dotenv(); dotenv never overrides keys that already exist.
os.environ['NOTANT_FEEDBACK_BACKEND'] = 'sqlite'
os.environ['NOTANT_FEEDBACK_DATABASE_URL'] = ''
os.environ.pop('RENDER', None)


@pytest.fixture(autouse=True)
def _isolate_feedback_storage(monkeypatch):
    monkeypatch.setenv('NOTANT_FEEDBACK_BACKEND', 'sqlite')
    monkeypatch.setenv('NOTANT_FEEDBACK_DATABASE_URL', '')
    monkeypatch.delenv('RENDER', raising=False)
