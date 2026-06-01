"""Tests for GitHub Copilot OAuth provider."""

from unittest.mock import MagicMock, patch

import pytest

import src.oauth_providers  # noqa: F401
from src.oauth_providers.copilot.provider import provider as copilot_provider


def test_registry_registers_copilot_provider():
    from src.oauth_providers import registry

    p = registry.get("copilot_oauth")
    assert p.id == "copilot_oauth"
    assert p.display_name == "GitHub Copilot"
    assert p.flow_kind == "device"
    assert p.transport_kind == "openai_chat"


def test_copilot_normalize_tokens():
    stored = copilot_provider.normalize_tokens(
        {
            "access_token": "copilot-tok",
            "refresh_token": "gho_abc",
            "expires_at_ms": 1_700_000_000_000,
            "email": "dev@github.com",
        }
    )
    assert stored["access"] == "copilot-tok"
    assert stored["refresh"] == "gho_abc"
    assert stored["expires"] == 1_700_000_000_000
    assert stored["email"] == "dev@github.com"


def test_copilot_build_headers():
    h = copilot_provider.build_headers({"access": "tok123"})
    assert h["Authorization"] == "Bearer tok123"
    assert h["Copilot-Integration-Id"] == "vscode-chat"
    assert h["Editor-Version"].startswith("vscode/")
    assert "X-GitHub-Api-Version" not in h


def test_filter_to_curated_chat_models_returns_catalog():
    from src.oauth_providers.copilot.provider import (
        CURATED_MODELS,
        filter_to_curated_chat_models,
        is_non_chat_copilot_model,
    )

    assert is_non_chat_copilot_model("text-embedding-3-small")
    assert is_non_chat_copilot_model("trajectory-compaction")
    assert filter_to_curated_chat_models(
        ["gpt-4o-2024-11-20", "text-embedding-3-small", "claude-opus-4.7"],
    ) == list(CURATED_MODELS)


@patch("src.oauth_providers.copilot.provider.httpx.get")
def test_list_models_returns_curated_only(mock_get):
    from src.oauth_providers.copilot.provider import CURATED_MODELS

    mock_resp = MagicMock()
    mock_resp.is_success = True
    mock_resp.json.return_value = {
        "data": [
            {"id": "gpt-4o-2024-05-13"},
            {"id": "text-embedding-3-small"},
            {"id": "gpt-4.1"},
        ]
    }
    mock_get.return_value = mock_resp
    ep = MagicMock()
    ep.id = "ep1"
    ep.base_url = "https://api.githubcopilot.com"

    with patch("src.oauth_providers.copilot.provider.ensure_valid_tokens", return_value={"access": "tok"}):
        models = copilot_provider.list_models(ep)
    assert models == list(CURATED_MODELS)


@patch("src.oauth_providers.copilot.provider.httpx.get")
def test_complete_device_login(mock_get):
    copilot_resp = MagicMock()
    copilot_resp.is_success = True
    copilot_resp.status_code = 200
    copilot_resp.text = ""
    copilot_resp.json.return_value = {
        "token": "tid=copilot;proxy-ep=proxy.individual.githubcopilot.com",
        "expires_at": 1_700_000_100,
    }
    user_resp = MagicMock()
    user_resp.is_success = True
    user_resp.json.return_value = {"email": "user@example.com", "login": "user"}
    mock_get.side_effect = [copilot_resp, user_resp]

    out = copilot_provider.complete_device_login({"access_token": "gho_test"})
    assert "copilot" in out["access_token"]
    assert out["refresh_token"] == "gho_test"
    assert out["email"] == "user@example.com"
    assert out["api_base"] == "https://api.individual.githubcopilot.com"
    copilot_call = mock_get.call_args_list[0]
    assert "Editor-Version" in copilot_call.kwargs["headers"]
    assert "Copilot-Integration-Id" in copilot_call.kwargs["headers"]


def test_copilot_base_url_from_token():
    from src.oauth_providers.copilot.provider import _copilot_base_url_from_token

    tok = "tid=abc;proxy-ep=proxy.individual.githubcopilot.com;exp=1"
    assert _copilot_base_url_from_token(tok) == "https://api.individual.githubcopilot.com"
    assert _copilot_base_url_from_token("plain") == "https://api.githubcopilot.com"


@patch("src.oauth.device_flow.request_device_code")
@patch("src.oauth.device_flow.start_device_session")
def test_begin_device_flow_returns_device_fields(mock_start, mock_request):
    from src.oauth.device_flow import begin_device_flow

    mock_request.return_value = {
        "device_code": "dc",
        "user_code": "ABCD-1234",
        "verification_uri": "https://github.com/login/device",
        "verification_uri_complete": "https://github.com/login/device?user_code=ABCD-1234",
        "interval": 5,
        "expires_in": 900,
    }
    mock_start.return_value = "state-xyz"

    result = begin_device_flow(copilot_provider, "ep1", return_url="/")
    assert result["flow_type"] == "device"
    assert result["user_code"] == "ABCD-1234"
    assert result["state"] == "state-xyz"
    assert "user_code=ABCD-1234" in result["verification_uri_complete"]
    mock_start.assert_called_once()


def test_poll_device_token_pending_on_http_200():
    from src.oauth.device_flow import DeviceFlowPending, poll_device_token
    from src.oauth_providers.copilot.provider import provider as copilot_provider

    class FakeResp:
        is_success = True
        status_code = 200
        text = '{"error": "authorization_pending", "interval": 5}'
        headers = {"content-type": "application/json"}

        def json(self):
            return {"error": "authorization_pending", "interval": 5}

    with patch("src.oauth.device_flow.httpx.post", return_value=FakeResp()):
        with pytest.raises(DeviceFlowPending) as exc:
            poll_device_token(copilot_provider.oauth_config(), "dc")
        assert exc.value.interval == 5


def test_poll_device_token_parses_form_encoded_success():
    from src.oauth.device_flow import poll_device_token
    from src.oauth_providers.copilot.provider import provider as copilot_provider

    class FakeResp:
        is_success = True
        status_code = 200
        text = "access_token=gho_test&token_type=bearer&scope=read%3Auser"
        headers = {"content-type": "application/x-www-form-urlencoded"}

        def json(self):
            raise ValueError("not json")

    with patch("src.oauth.device_flow.httpx.post", return_value=FakeResp()):
        out = poll_device_token(copilot_provider.oauth_config(), "dc")
        assert out["access_token"] == "gho_test"


@patch("src.oauth.device_flow.poll_device_token")
def test_poll_device_flow_pending(mock_poll):
    from src.oauth.device_flow import DeviceFlowPending, poll_device_flow
    from src.oauth.pending import start_device_session

    state = start_device_session(
        provider_id="copilot_oauth",
        resource_id="ep1",
        device_code="dc",
        interval=5,
    )
    mock_poll.side_effect = DeviceFlowPending(5)
    with pytest.raises(DeviceFlowPending):
        poll_device_flow(state)


@patch("src.oauth.device_flow.registry.get")
@patch("src.oauth.device_flow.poll_device_token")
@patch("src.oauth.device_flow.save_tokens")
def test_poll_device_flow_success(mock_save, mock_poll, mock_get):
    from src.oauth.device_flow import poll_device_flow
    from src.oauth.pending import start_device_session

    mock_poll.return_value = {"access_token": "gho_x"}
    mock_provider = MagicMock()
    mock_provider.id = "copilot_oauth"
    mock_provider.complete_device_login.return_value = {
        "access_token": "cp",
        "refresh_token": "gho_x",
        "expires_in": 1500,
        "email": "a@b.com",
    }
    mock_provider.normalize_tokens.return_value = {
        "access": "cp",
        "refresh": "gho_x",
        "expires": 9_999_999_999_999,
        "email": "a@b.com",
    }
    mock_get.return_value = mock_provider

    state = start_device_session(
        provider_id="copilot_oauth",
        resource_id="ep1",
        device_code="dc",
        interval=5,
    )
    ep_id, provider_id, _url, email = poll_device_flow(state)
    assert ep_id == "ep1"
    assert provider_id == "copilot_oauth"
    assert email == "a@b.com"
    mock_save.assert_called_once()
