"""GitHub Copilot subscription OAuth model provider (device flow)."""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

import httpx

from src.oauth.service import ensure_valid_tokens
from src.oauth.storage import get_endpoint, load_tokens
from src.oauth_providers.base import OAuthProviderConfig, default_auth_status

CLIENT_ID = "Iv1.b507a08c87ecfe98"
SCOPE = "read:user"
BASE_URL = "https://api.githubcopilot.com"
COPILOT_TOKEN_URL = "https://api.github.com/copilot_internal/v2/token"
GITHUB_USER_URL = "https://api.github.com/user"

# GitHub only issues Copilot session tokens to approved editor clients (VS Code).
COPILOT_TOKEN_HEADERS: Dict[str, str] = {
    "User-Agent": "GitHubCopilotChat/0.37.4",
    "Editor-Version": "vscode/1.109.2",
    "Editor-Plugin-Version": "copilot-chat/0.37.4",
    "Copilot-Integration-Id": "vscode-chat",
}

# Inference (chat/models) — do NOT send X-GitHub-Api-Version; Copilot rejects it as invalid apiVersion.
COPILOT_INFERENCE_HEADERS: Dict[str, str] = {
    **COPILOT_TOKEN_HEADERS,
    "X-Initiator": "user",
}

CURATED_MODELS = [
    "gpt-4o",
    "gpt-4",
    "gpt-4.1",
    "o1",
    "o3-mini",
    "claude-3.5-sonnet",
    "claude-3.7-sonnet",
    "claude-sonnet-4",
    "gemini-2.0-flash",
]

# Non-chat Copilot API ids we never surface in the picker.
_NON_CHAT_SUBSTRINGS = (
    "text-embedding",
    "embedding",
    "trajectory-compaction",
    "oswe-vscode",
)


def is_non_chat_copilot_model(model_id: str) -> bool:
    mid = (model_id or "").lower()
    for substr in _NON_CHAT_SUBSTRINGS:
        if substr in mid:
            return True
    return False


def _api_id_matches_curated_entry(api_id: str, entry: str) -> bool:
    """Match canonical id or dated snapshot (gpt-4o-2024-…), not gpt-4o → gpt-4."""
    if api_id == entry:
        return True
    return api_id.startswith(entry + "-")


def filter_to_curated_chat_models(api_ids: Optional[List[str]] = None) -> List[str]:
    """Return canonical curated chat models for UI (not the raw /models API dump)."""
    del api_ids  # API ids are used for probes only; picker/admin use this catalog.
    return list(CURATED_MODELS)


def _github_user_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _copilot_base_url_from_token(session_token: str, fallback: str = BASE_URL) -> str:
    match = re.search(r"proxy-ep=([^;]+)", session_token or "")
    if match:
        api_host = match.group(1).replace("proxy.", "api.", 1)
        return f"https://{api_host}"
    return fallback


def _fetch_github_user(github_access: str) -> Optional[str]:
    try:
        r = httpx.get(GITHUB_USER_URL, headers=_github_user_headers(github_access), timeout=15)
        if r.is_success:
            return r.json().get("email") or r.json().get("login")
    except Exception:
        pass
    return None


def _fetch_copilot_token(github_access: str) -> Dict[str, Any]:
    last_error = ""
    for auth in (f"Bearer {github_access}", f"token {github_access}"):
        headers = {
            "Accept": "application/json",
            "Authorization": auth,
            **COPILOT_TOKEN_HEADERS,
        }
        r = httpx.get(COPILOT_TOKEN_URL, headers=headers, timeout=30)
        if r.is_success:
            data = r.json()
            token = data.get("token") or data.get("access_token")
            if not token:
                raise RuntimeError("No Copilot token in GitHub response")
            expires_at = data.get("expires_at")
            if expires_at:
                if isinstance(expires_at, (int, float)):
                    if expires_at > 1e12:
                        expires_ms = int(expires_at)
                    else:
                        expires_ms = int(expires_at * 1000)
                else:
                    expires_ms = int(time.time() * 1000) + 25 * 60 * 1000
            else:
                expires_in = int(data.get("expires_in") or 1500)
                expires_ms = int(time.time() * 1000) + expires_in * 1000
            api_base = _copilot_base_url_from_token(token)
            return {"token": token, "expires": expires_ms, "api_base": api_base}
        last_error = f"HTTP {r.status_code} {r.text[:300]}"
        if r.status_code not in (401, 403):
            break
    raise RuntimeError(f"Copilot token exchange failed: {last_error}")


class CopilotOAuthProvider:
    id = "copilot_oauth"
    display_name = "GitHub Copilot"
    logo = "github"
    base_url = BASE_URL
    transport_kind = "openai_chat"
    flow_kind = "device"

    def oauth_config(self) -> OAuthProviderConfig:
        return OAuthProviderConfig(
            client_id=CLIENT_ID,
            auth_url="https://github.com/login/device/code",
            token_url="https://github.com/login/oauth/access_token",
            redirect_uri="",
            scopes=SCOPE,
            use_pkce=False,
        )

    def complete_device_login(self, github_token_response: Dict[str, Any]) -> Dict[str, Any]:
        github_access = github_token_response.get("access_token") or ""
        if not github_access:
            raise RuntimeError("No GitHub access token in device flow response")
        copilot = _fetch_copilot_token(github_access)
        email = _fetch_github_user(github_access)
        expires_ms = copilot["expires"]
        expires_in = max(1, (expires_ms - int(time.time() * 1000)) // 1000)
        out: Dict[str, Any] = {
            "access_token": copilot["token"],
            "refresh_token": github_access,
            "expires_in": expires_in,
            "expires_at_ms": expires_ms,
            "api_base": copilot.get("api_base"),
        }
        if email:
            out["email"] = email
        return out

    def normalize_tokens(
        self,
        token_response: Dict[str, Any],
        fallback: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        access = token_response.get("access_token") or token_response.get("access")
        refresh = token_response.get("refresh_token") or token_response.get("refresh")
        if token_response.get("expires_at_ms"):
            expires = int(token_response["expires_at_ms"])
        else:
            expires_in = token_response.get("expires_in") or 1500
            expires = int(time.time() * 1000) + int(expires_in) * 1000
        email = token_response.get("email") or (fallback or {}).get("email")
        out: Dict[str, Any] = {"access": access, "refresh": refresh, "expires": expires}
        if email:
            out["email"] = email
        api_base = token_response.get("api_base") or (fallback or {}).get("api_base")
        if api_base:
            out["api_base"] = api_base
        elif access:
            out["api_base"] = _copilot_base_url_from_token(access)
        return out

    def auth_status(self, tokens: Optional[Dict[str, Any]]) -> str:
        return default_auth_status(tokens)

    def refresh_tokens(self, refresh_token: str) -> Dict[str, Any]:
        copilot = _fetch_copilot_token(refresh_token)
        expires_ms = copilot["expires"]
        expires_in = max(1, (expires_ms - int(time.time() * 1000)) // 1000)
        return {
            "access_token": copilot["token"],
            "refresh_token": refresh_token,
            "expires_in": expires_in,
            "expires_at_ms": expires_ms,
            "api_base": copilot.get("api_base"),
        }

    def _api_base(self, tokens: Dict[str, Any], ep_base: Optional[str] = None) -> str:
        return (
            tokens.get("api_base")
            or _copilot_base_url_from_token(tokens.get("access") or "", ep_base or BASE_URL)
        )

    def build_headers(self, tokens: Dict[str, Any], session_id: Optional[str] = None) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {tokens['access']}",
            "Content-Type": "application/json",
            **COPILOT_INFERENCE_HEADERS,
        }
        if session_id:
            headers["X-Request-Id"] = session_id
        return headers

    def resolve_chat_url(self, base_url: str) -> str:
        base = (base_url or BASE_URL).rstrip("/")
        return f"{base}/chat/completions"

    def _fetch_api_model_ids(self, ep) -> Optional[List[str]]:
        tokens = ensure_valid_tokens(ep.id)
        headers = self.build_headers(tokens)
        api_base = self._api_base(tokens, ep.base_url)
        r = httpx.get(f"{api_base.rstrip('/')}/models", headers=headers, timeout=20)
        if not r.is_success:
            return None
        data = r.json()
        ids: List[str] = []
        for item in data.get("data") or data.get("models") or []:
            if isinstance(item, dict):
                mid = item.get("id") or item.get("name")
                if mid:
                    ids.append(str(mid))
            elif isinstance(item, str):
                ids.append(item)
        return ids or None

    def list_models(self, ep) -> List[str]:
        if ep is None:
            return list(CURATED_MODELS)
        try:
            api_ids = self._fetch_api_model_ids(ep)
            return filter_to_curated_chat_models(api_ids)
        except Exception:
            return list(CURATED_MODELS)

    def probe_model(self, ep_id: str, model_id: str, timeout: int = 15) -> dict:
        import time as _time

        ep = get_endpoint(ep_id)
        if not ep:
            return {"status": "error", "error": "Endpoint not found"}
        try:
            tokens = ensure_valid_tokens(ep_id)
            headers = self.build_headers(tokens)
            url = self.resolve_chat_url(self._api_base(tokens, ep.base_url))
            payload = {
                "model": model_id,
                "messages": [{"role": "user", "content": "Say OK"}],
                "max_tokens": 5,
                "temperature": 0,
            }
            t0 = _time.time()
            r = httpx.post(url, headers=headers, json=payload, timeout=timeout)
            latency = int((_time.time() - t0) * 1000)
            if r.is_success:
                return {"status": "ok", "latency_ms": latency}
            return {"status": "error", "latency_ms": latency, "error": r.text[:200]}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def is_chat_model(self, model_id: str) -> Optional[bool]:
        if is_non_chat_copilot_model(model_id):
            return False
        if model_id in CURATED_MODELS:
            return True
        return None

    def on_connected(self, ep_id: str) -> None:
        from routes.model_routes import invalidate_models_cache, save_oauth_endpoint_models

        ep = get_endpoint(ep_id)
        models = self.list_models(ep) if ep else list(CURATED_MODELS)
        tokens = load_tokens(ep) if ep else None
        save_oauth_endpoint_models(ep_id, models, api_base=tokens.get("api_base") if tokens else None)
        invalidate_models_cache()

    def exchange_authorization_code(self, code: str, pkce: Dict[str, str]) -> Dict[str, Any]:
        raise NotImplementedError("Copilot uses device flow")


provider = CopilotOAuthProvider()
