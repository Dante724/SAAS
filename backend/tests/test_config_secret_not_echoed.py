"""QA low #11: a refused config must never print SECRET_KEY (or any other value).

pydantic echoes a model validator's input in its error text, so a boot refused because
ENVIRONMENT wasn't set (production checks apply) printed the start of SECRET_KEY."""
import pytest
from pydantic import ValidationError

from backend.config import Settings

FAKE_SECRET = "QK7wPzLm" + "z" * 40
LEAK = FAKE_SECRET[:5]   # pydantic truncates long values in the middle, so check the start


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)


def test_unset_environment_error_hides_secret():
    # ENVIRONMENT unset -> production checks; wildcard CORS / SQLite refuse the boot.
    with pytest.raises(ValidationError) as e:
        Settings(_env_file=None, SECRET_KEY=FAKE_SECRET)
    text = str(e.value) + repr(e.value)
    assert "ENVIRONMENT is not set" in text
    assert LEAK not in text


def test_secret_from_env_var_is_not_echoed(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", FAKE_SECRET)
    with pytest.raises(ValidationError) as e:
        Settings(_env_file=None)
    text = str(e.value) + repr(e.value)
    assert "ENVIRONMENT is not set" in text
    assert LEAK not in text


def test_bad_environment_value_error_hides_secret():
    with pytest.raises(ValidationError) as e:
        Settings(_env_file=None, ENVIRONMENT="prod", SECRET_KEY=FAKE_SECRET)
    text = str(e.value) + repr(e.value)
    assert "ENVIRONMENT must be" in text
    assert LEAK not in text
