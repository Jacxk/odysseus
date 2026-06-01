import base64
import json

from src.oauth.flow import build_authorize_url, parse_callback_url
from src.oauth.pkce import generate_pkce, generate_state
from src.oauth_providers.codex.provider import provider as codex_provider


def test_generate_pkce_has_verifier_and_challenge():
    pkce = generate_pkce()
    assert len(pkce["verifier"]) >= 43
    assert len(pkce["challenge"]) >= 43
    assert pkce["verifier"] != pkce["challenge"]


def test_generate_state_is_urlsafe():
    st = generate_state()
    # URL-safe base64-ish (no padding)
    assert isinstance(st, str) and len(st) >= 20
    assert "=" not in st


def test_build_authorize_url_contains_required_params():
    pkce = generate_pkce()
    state = generate_state()
    url = build_authorize_url(codex_provider.oauth_config(), pkce, state)
    assert "auth.openai.com/oauth/authorize" in url
    assert "code_challenge=" in url
    assert f"state={state}" in url
    assert "codex_cli_simplified_flow=true" in url


def test_parse_callback_url_extracts_code_and_state():
    code, state, err, desc = parse_callback_url("http://localhost/cb?code=abc&state=st123")
    assert code == "abc"
    assert state == "st123"
    assert err is None
    assert desc is None


def _fake_jwt(payload: dict) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"{header}.{body}.sig"


def test_copilot_oauth_config_uses_github_device_urls():
    import src.oauth_providers  # noqa: F401
    from src.oauth_providers.copilot.provider import provider as copilot_provider

    cfg = copilot_provider.oauth_config()
    assert cfg.client_id == "Iv1.b507a08c87ecfe98"
    assert "github.com" in cfg.auth_url
    assert cfg.scopes == "read:user"
    assert copilot_provider.flow_kind == "device"


def test_codex_normalize_tokens_extracts_account_id_and_email():
    stored = codex_provider.normalize_tokens(
        {
            "access_token": "acc",
            "refresh_token": "ref",
            "expires_in": 3600,
            "id_token": _fake_jwt({"chatgpt_account_id": "acct-123", "email": "u@example.com"}),
        }
    )
    assert stored["access"] == "acc"
    assert stored["refresh"] == "ref"
    assert stored["account_id"] == "acct-123"
    assert stored["email"] == "u@example.com"
