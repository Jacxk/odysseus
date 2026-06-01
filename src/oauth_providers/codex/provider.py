"""ChatGPT (Codex) subscription OAuth model provider."""

from __future__ import annotations

import base64
import fcntl
import json
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from src.oauth.flow import exchange_code, refresh_access_token
from src.oauth_providers.base import OAuthProviderConfig, default_auth_status

CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
AUTH_URL = "https://auth.openai.com/oauth/authorize"
TOKEN_URL = "https://auth.openai.com/oauth/token"
SCOPE = "openid profile email offline_access"
REDIRECT_URI = "http://localhost:1455/auth/callback"
ORIGINATOR = "odysseus"

BASE_URL = "https://chatgpt.com/backend-api/codex"
RESPONSES_URL = f"{BASE_URL}/responses"

CURATED_MODELS = [
    "gpt-5.4", "gpt-5.4-mini", "gpt-5.5", "gpt-5.3-codex",
    "gpt-5.2-codex", "gpt-5-codex", "gpt-5.2", "gpt-5",
    "gpt-5-mini", "gpt-5-nano",
]

REFRESH_LOCK_PATH = os.path.join(os.path.expanduser("~"), ".codex", ".odysseus_refresh.lock")


def _parse_jwt_payload(token: str) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload_b64 = parts[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        return json.loads(base64.urlsafe_b64decode(payload_b64))
    except Exception:
        return None


def _extract_account_id(tokens: Dict[str, Any]) -> Optional[str]:
    for token_key in ("id_token", "access_token", "access"):
        payload = _parse_jwt_payload(tokens.get(token_key) or "")
        if not payload:
            continue
        if aid := payload.get("chatgpt_account_id"):
            return aid
        auth_ns = payload.get("https://api.openai.com/auth") or {}
        if isinstance(auth_ns, dict) and (aid := auth_ns.get("chatgpt_account_id")):
            return aid
        orgs = payload.get("organizations") or []
        if orgs and isinstance(orgs[0], dict) and (aid := orgs[0].get("id")):
            return aid
    return tokens.get("account_id") or tokens.get("accountId")


class CodexOAuthProvider:
    id = "codex_oauth"
    display_name = "ChatGPT (Codex)"
    logo = "openai"
    base_url = BASE_URL
    transport_kind = "custom"

    def oauth_config(self) -> OAuthProviderConfig:
        return OAuthProviderConfig(
            client_id=CLIENT_ID,
            auth_url=AUTH_URL,
            token_url=TOKEN_URL,
            redirect_uri=REDIRECT_URI,
            scopes=SCOPE,
            use_pkce=True,
            extra_auth_params={
                "id_token_add_organizations": "true",
                "codex_cli_simplified_flow": "true",
                "originator": ORIGINATOR,
            },
        )

    def normalize_tokens(
        self,
        token_response: Dict[str, Any],
        fallback: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        expires_in = token_response.get("expires_in") or 3600
        expires = int(time.time() * 1000) + int(expires_in) * 1000
        access = token_response.get("access_token") or token_response.get("access")
        refresh = token_response.get("refresh_token") or token_response.get("refresh")
        account_id = _extract_account_id(token_response) or (fallback or {}).get("account_id")
        email = None
        for token_key in ("id_token", "access_token"):
            payload = _parse_jwt_payload(token_response.get(token_key) or "")
            if payload and payload.get("email"):
                email = payload["email"]
                break
        out: Dict[str, Any] = {"access": access, "refresh": refresh, "expires": expires}
        if account_id:
            out["account_id"] = account_id
        if email:
            out["email"] = email
        return out

    def auth_status(self, tokens: Optional[Dict[str, Any]]) -> str:
        return default_auth_status(tokens)

    def refresh_tokens(self, refresh_token: str) -> Dict[str, Any]:
        os.makedirs(os.path.dirname(REFRESH_LOCK_PATH), exist_ok=True)
        lock_file = open(REFRESH_LOCK_PATH, "w")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            return refresh_access_token(self.oauth_config(), refresh_token)
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
            lock_file.close()

    def build_headers(self, tokens: Dict[str, Any], session_id: Optional[str] = None) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {tokens['access']}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "OpenAI-Beta": "responses=experimental",
            "originator": ORIGINATOR,
        }
        account_id = tokens.get("account_id")
        if account_id:
            headers["chatgpt-account-id"] = account_id
            headers["ChatGPT-Account-Id"] = account_id
        if session_id:
            headers["session_id"] = session_id
        return headers

    def resolve_chat_url(self, base_url: str) -> str:
        return RESPONSES_URL

    def list_models(self, ep) -> List[str]:
        return list(CURATED_MODELS)

    def probe_model(self, ep_id: str, model_id: str, timeout: int = 15) -> dict:
        from src.oauth_providers.codex.transport import probe_model
        return probe_model(ep_id, model_id, timeout=timeout)

    def is_chat_model(self, model_id: str) -> Optional[bool]:
        return True

    def on_connected(self, ep_id: str) -> None:
        from core.database import SessionLocal, ModelEndpoint
        from routes.model_routes import invalidate_models_cache

        db = SessionLocal()
        try:
            ep = db.query(ModelEndpoint).filter(ModelEndpoint.id == ep_id).first()
            if ep:
                ep.cached_models = json.dumps(CURATED_MODELS)
                db.commit()
        finally:
            db.close()
        invalidate_models_cache()

    def exchange_authorization_code(self, code: str, pkce: Dict[str, str]) -> Dict[str, Any]:
        return exchange_code(self.oauth_config(), code, pkce)


provider = CodexOAuthProvider()
