"""Codex-specific endpoint_resolver tests."""
from src.endpoint_resolver import build_chat_url, build_endpoint_headers
from src.oauth_providers.codex.provider import RESPONSES_URL


class _FakeEp:
    def __init__(self, auth_type="api_key", api_key=None, base_url="https://api.openai.com/v1", oauth_tokens=None, id="ep1"):
        self.auth_type = auth_type
        self.api_key = api_key
        self.base_url = base_url
        self.oauth_tokens = oauth_tokens
        self.id = id


def test_build_chat_url_codex():
    url = build_chat_url("https://chatgpt.com/backend-api/codex", "codex_oauth")
    assert url == RESPONSES_URL


def test_build_endpoint_headers_api_key():
    ep = _FakeEp(api_key="sk-test")
    h = build_endpoint_headers(ep)
    assert h["Authorization"] == "Bearer sk-test"


def test_build_endpoint_headers_codex_oauth():
    import json
    ep = _FakeEp(
        auth_type="codex_oauth",
        base_url="https://chatgpt.com/backend-api/codex",
        oauth_tokens=json.dumps({
            "access": "tok",
            "refresh": "ref",
            "expires": 9999999999999,
            "account_id": "acct-1",
        }),
    )
    h = build_endpoint_headers(ep)
    assert h["Authorization"] == "Bearer tok"
    assert h["chatgpt-account-id"] == "acct-1"
    assert h["_odysseus_endpoint_id"] == "ep1"
