"""OAuth 2.0 device authorization grant (RFC 8628)."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

import httpx

from src.oauth.pending import get_session, pop_session, start_device_session
from src.oauth.storage import save_tokens
from src.oauth_providers import registry
from src.oauth_providers.base import OAuthProviderConfig

DEVICE_CODE_URL = "https://github.com/login/device/code"
DEVICE_TOKEN_URL = "https://github.com/login/oauth/access_token"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


class DeviceFlowPending(Exception):
    """User has not completed device authorization yet."""

    def __init__(self, interval: int = 5):
        self.interval = interval
        super().__init__("authorization_pending")


class DeviceFlowError(Exception):
    pass


def _parse_oauth_body(r: httpx.Response) -> Dict[str, Any]:
    """GitHub may return JSON or application/x-www-form-urlencoded."""
    ct = (r.headers.get("content-type") or "").lower()
    if "application/json" in ct:
        try:
            data = r.json()
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    text = (r.text or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    from urllib.parse import parse_qs
    parsed = parse_qs(text, keep_blank_values=True)
    return {k: (v[0] if len(v) == 1 else v) for k, v in parsed.items()}


def _raise_for_device_error(body: Dict[str, Any]) -> None:
    error = body.get("error")
    if not error:
        return
    if error == "authorization_pending":
        raise DeviceFlowPending(int(body.get("interval") or 5))
    if error == "slow_down":
        raise DeviceFlowPending(int(body.get("interval") or 10))
    if error in ("expired_token", "access_denied"):
        raise DeviceFlowError(body.get("error_description") or error)
    raise RuntimeError(f"Device token poll failed: {error} {body.get('error_description', '')}")


def _device_flow_headers() -> Dict[str, str]:
    return {
        "Accept": "application/json",
        "User-Agent": "GitHubCopilotChat/0.35.0",
    }


def request_device_code(config: OAuthProviderConfig) -> Dict[str, Any]:
    data = {
        "client_id": config.client_id,
        "scope": config.scopes,
    }
    r = httpx.post(DEVICE_CODE_URL, data=data, headers=_device_flow_headers(), timeout=30)
    if not r.is_success:
        raise RuntimeError(f"Device code request failed: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def poll_device_token(config: OAuthProviderConfig, device_code: str) -> Dict[str, Any]:
    data = {
        "client_id": config.client_id,
        "device_code": device_code,
        "grant_type": DEVICE_GRANT,
    }
    r = httpx.post(DEVICE_TOKEN_URL, data=data, headers=_device_flow_headers(), timeout=30)
    body = _parse_oauth_body(r)

    # GitHub often returns HTTP 200 with error=authorization_pending while waiting.
    _raise_for_device_error(body)

    access = body.get("access_token") or body.get("access")
    if access:
        return body

    if r.is_success:
        raise RuntimeError("Device token response missing access_token")

    _raise_for_device_error(body)
    error = body.get("error") or "unknown_error"
    raise RuntimeError(f"Device token poll failed: HTTP {r.status_code} {error}")


def begin_device_flow(
    provider,
    resource_id: str,
    return_url: Optional[str] = None,
) -> Dict[str, Any]:
    config = provider.oauth_config()
    device_resp = request_device_code(config)
    device_code = device_resp.get("device_code") or ""
    if not device_code:
        raise RuntimeError("No device_code in GitHub response")
    interval = int(device_resp.get("interval") or 5)
    state = start_device_session(
        provider_id=provider.id,
        resource_id=resource_id,
        device_code=device_code,
        interval=interval,
        return_url=return_url,
    )
    user_code = device_resp.get("user_code") or ""
    verification_uri = device_resp.get("verification_uri") or "https://github.com/login/device"
    verification_uri_complete = device_resp.get("verification_uri_complete") or ""
    if not verification_uri_complete and user_code:
        from urllib.parse import urlencode
        verification_uri_complete = f"{verification_uri}?{urlencode({'user_code': user_code})}"
    return {
        "flow_type": "device",
        "state": state,
        "verification_uri": verification_uri,
        "verification_uri_complete": verification_uri_complete or verification_uri,
        "user_code": user_code,
        "interval": interval,
        "expires_in": device_resp.get("expires_in"),
    }


def poll_device_flow(state: str) -> Tuple[str, str, Optional[str], Optional[str]]:
    """Poll device flow; on success returns (ep_id, provider_id, return_url, email)."""
    pending = get_session(state)
    if pending.get("flow") != "device":
        raise ValueError("Not a device flow session")
    provider_id = pending["provider_id"]
    ep_id = pending["resource_id"]
    return_url = pending.get("return_url")
    provider = registry.get(provider_id)
    config = provider.oauth_config()
    device_code = pending["device_code"]

    try:
        token_response = poll_device_token(config, device_code)
    except DeviceFlowPending:
        raise
    except DeviceFlowError:
        pop_session(state)
        raise

    try:
        if hasattr(provider, "complete_device_login"):
            token_response = provider.complete_device_login(token_response)
        stored = provider.normalize_tokens(token_response)
        save_tokens(ep_id, stored, auth_type=provider.id)
        provider.on_connected(ep_id)
    except Exception:
        raise
    else:
        pop_session(state)
    return ep_id, provider_id, return_url, stored.get("email")
