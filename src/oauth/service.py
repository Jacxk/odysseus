"""OAuth token lifecycle and flow completion for model endpoints."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional, Tuple

from src.oauth.flow import exchange_code
from src.oauth.pending import pop_session
from src.oauth.storage import clear_tokens, get_endpoint, load_tokens, save_tokens
from src.oauth_providers import registry


def get_provider_for_ep(ep) -> Optional[object]:
    auth_type = (getattr(ep, "auth_type", None) or "api_key").strip()
    return registry.get_optional(auth_type)


def auth_status(ep) -> str:
    provider = get_provider_for_ep(ep)
    if not provider:
        return "missing"
    tokens = load_tokens(ep)
    if not tokens or not tokens.get("access"):
        return "missing"
    import time

    from src.oauth_providers.base import SAFETY_MARGIN_MS

    now_ms = int(time.time() * 1000)
    expires = tokens.get("expires") or 0
    if expires < now_ms + SAFETY_MARGIN_MS and tokens.get("refresh"):
        try:
            ensure_valid_tokens(ep.id)
            tokens = load_tokens(ep) or tokens
        except Exception:
            pass
    return provider.auth_status(tokens)


def ensure_valid_tokens(ep_id: str) -> Dict[str, Any]:
    ep = get_endpoint(ep_id)
    if not ep:
        raise ValueError(f"Endpoint {ep_id} not found")
    provider = get_provider_for_ep(ep)
    if not provider:
        raise RuntimeError("Not an OAuth endpoint")
    tokens = load_tokens(ep)
    if not tokens or not tokens.get("access"):
        raise RuntimeError(f"{provider.display_name} not authenticated — sign in via Admin")
    from src.oauth_providers.base import SAFETY_MARGIN_MS
    import time

    now_ms = int(time.time() * 1000)
    if (tokens.get("expires") or 0) >= now_ms + SAFETY_MARGIN_MS:
        return tokens
    refresh = tokens.get("refresh")
    if not refresh:
        raise RuntimeError(f"{provider.display_name} token expired — reconnect via Admin")
    refreshed = provider.refresh_tokens(refresh)
    new_tokens = provider.normalize_tokens(refreshed, tokens)
    save_tokens(ep_id, new_tokens, auth_type=provider.id)
    return new_tokens


async def ensure_valid_tokens_async(ep_id: str) -> Dict[str, Any]:
    return await asyncio.to_thread(ensure_valid_tokens, ep_id)


def complete_oauth_with_code(code: str, state: str) -> Tuple[str, str, Optional[str], Optional[str]]:
    """Returns (ep_id, provider_id, return_url, email)."""
    pending = pop_session(state)
    provider_id = pending["provider_id"]
    ep_id = pending["resource_id"]
    return_url = pending.get("return_url")
    provider = registry.get(provider_id)
    token_response = provider.exchange_authorization_code(code, pending["pkce"])
    stored = provider.normalize_tokens(token_response)
    save_tokens(ep_id, stored, auth_type=provider.id)
    provider.on_connected(ep_id)
    return ep_id, provider_id, return_url, stored.get("email")
