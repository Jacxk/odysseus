"""Codex-specific endpoint_resolver tests."""
from unittest.mock import patch

from src.endpoint_resolver import (
    build_chat_url,
    build_endpoint_headers,
    refresh_oauth_request_headers,
)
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


def test_refresh_oauth_request_headers_replaces_stale_session_bearer():
    import json

    ep = _FakeEp(
        auth_type="copilot_oauth",
        base_url="https://api.individual.githubcopilot.com",
        oauth_tokens=json.dumps(
            {"access": "fresh-token", "refresh": "gho_x", "expires": 9_999_999_999_999}
        ),
        id="ep-copilot",
    )
    stale = {
        "Authorization": "Bearer stale-token",
        "_odysseus_endpoint_id": "ep-copilot",
        "Copilot-Integration-Id": "vscode-chat",
    }
    fresh_tokens = {"access": "fresh-token", "refresh": "gho_x", "expires": 9_999_999_999_999}

    with patch("src.oauth.storage.get_endpoint", return_value=ep), patch(
        "src.oauth.service.ensure_valid_tokens", return_value=fresh_tokens
    ):
        out = refresh_oauth_request_headers(
            stale,
            url="https://api.individual.githubcopilot.com/chat/completions",
        )
    assert out["Authorization"] == "Bearer fresh-token"
    assert out["_odysseus_endpoint_id"] == "ep-copilot"
    assert stale["Authorization"] == "Bearer stale-token"
