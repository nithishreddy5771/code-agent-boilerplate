"""The HTTP surface fails closed and rate limits each client."""

import pytest
from fastapi.testclient import TestClient

from code_agent_boilerplate import api
from code_agent_boilerplate.config import Settings
from code_agent_boilerplate.security import RateLimited, RateLimiter

BODY = {
    "repository": {"id": "svc", "url": "git@example.com:o/svc.git", "allowed_edit_paths": ["src/"]},
    "request": "Change x.",
}


def test_rate_limiter_counts_within_the_window():
    now = [0.0]
    limiter = RateLimiter(2, 60, clock=lambda: now[0])
    limiter.check("client")
    limiter.check("client")
    with pytest.raises(RateLimited):
        limiter.check("client")
    now[0] = 61.0
    limiter.check("client")  # the window has moved on


def test_rate_limiter_keeps_clients_apart():
    limiter = RateLimiter(1, 60, clock=lambda: 0.0)
    limiter.check("a")
    limiter.check("b")


def _client(tmp_path, monkeypatch, **settings_kwargs) -> TestClient:
    monkeypatch.setattr(
        api,
        "settings",
        Settings(state_db_path=tmp_path / "state" / "state.db", **settings_kwargs),
    )
    monkeypatch.setattr(api, "_limiter", None)
    monkeypatch.setattr(api, "_limiter_settings", None)
    return TestClient(api.app)


def test_without_a_configured_key_the_api_refuses(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, api_key="")
    assert client.post("/v1/runs", json=BODY, headers={"x-api-key": "anything"}).status_code == 503


def test_a_wrong_key_is_rejected(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, api_key="right")
    assert client.post("/v1/runs", json=BODY, headers={"x-api-key": "wrong"}).status_code == 401
    assert client.post("/v1/runs", json=BODY).status_code == 401


def test_the_right_key_gets_through(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, api_key="right")
    assert client.post("/v1/runs", json=BODY, headers={"x-api-key": "right"}).status_code == 201


def test_healthz_needs_no_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, api_key="right")
    assert client.get("/healthz").status_code == 200


def test_the_rate_limit_answers_429(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, api_key="k", rate_limit_per_minute=2)
    headers = {"x-api-key": "k"}
    assert client.post("/v1/runs", json=BODY, headers=headers).status_code == 201
    assert client.post("/v1/runs", json=BODY, headers=headers).status_code == 201
    assert client.post("/v1/runs", json=BODY, headers=headers).status_code == 429
