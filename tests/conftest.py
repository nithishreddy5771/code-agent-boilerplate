"""Test-wide setup: an API key, no rate-limit carry-over, and inline execution."""

import pytest

from code_agent_boilerplate import api
from code_agent_boilerplate.runner import InlineExecutor

API_KEY = "test-key"


@pytest.fixture(autouse=True)
def test_environment(monkeypatch):
    monkeypatch.setenv("API_KEY", API_KEY)
    monkeypatch.setattr(api, "_executor", InlineExecutor())
    monkeypatch.setattr(api, "_limiter", None)
    monkeypatch.setattr(api, "_limiter_settings", None)
    yield


@pytest.fixture
def headers():
    return {"x-api-key": API_KEY}
