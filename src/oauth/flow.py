"""Generic OAuth authorization-code flow."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlencode

import httpx

from src.oauth.pending import pop_session, start_session
from src.oauth.pkce import generate_pkce
from src.oauth_providers.base import OAuthProviderConfig


def build_authorize_url(config: OAuthProviderConfig, pkce: Dict[str, str], state: str) -> str:
    params: Dict[str, Any] = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": config.redirect_uri,
        "scope": config.scopes,
        "state": state,
    }
    if config.use_pkce:
        params["code_challenge"] = pkce["challenge"]
        params["code_challenge_method"] = "S256"
    params.update(config.extra_auth_params)
    return f"{config.auth_url}?{urlencode(params)}"


def exchange_code(config: OAuthProviderConfig, code: str, pkce: Dict[str, str]) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": config.redirect_uri,
        "client_id": config.client_id,
    }
    if config.client_secret:
        data["client_secret"] = config.client_secret
    if config.use_pkce:
        data["code_verifier"] = pkce["verifier"]
    r = httpx.post(config.token_url, data=data, timeout=30)
    if not r.is_success:
        raise RuntimeError(f"Token exchange failed: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def refresh_access_token(config: OAuthProviderConfig, refresh_token: str) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": config.client_id,
    }
    if config.client_secret:
        data["client_secret"] = config.client_secret
    r = httpx.post(config.token_url, data=data, timeout=30)
    if not r.is_success:
        raise RuntimeError(f"Token refresh failed: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def begin_flow(
    provider,
    resource_id: str,
    return_url: Optional[str] = None,
) -> Tuple[str, str]:
    pkce, state = start_session(
        provider_id=provider.id,
        resource_id=resource_id,
        return_url=return_url,
    )
    auth_url = build_authorize_url(provider.oauth_config(), pkce, state)
    return auth_url, state


def parse_callback_url(callback_url: str) -> Tuple[str, str, Optional[str], Optional[str]]:
    from urllib.parse import parse_qs, urlparse

    parsed = urlparse(callback_url.strip())
    params = parse_qs(parsed.query)
    error = params.get("error", [None])[0]
    error_desc = params.get("error_description", [error])[0] if error else None
    code = params.get("code", [None])[0]
    state = params.get("state", [None])[0]
    return code or "", state or "", error, error_desc
