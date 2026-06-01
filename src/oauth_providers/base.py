"""OAuth model provider protocol and shared types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional, Protocol, runtime_checkable


SAFETY_MARGIN_MS = 30_000


@dataclass
class OAuthProviderConfig:
    client_id: str
    auth_url: str
    token_url: str
    redirect_uri: str
    scopes: str
    use_pkce: bool = True
    client_secret: Optional[str] = None
    extra_auth_params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderManifest:
    id: str
    display_name: str
    logo: str
    base_url: str
    flow_kind: str = "authorization_code"


@runtime_checkable
class OAuthModelProvider(Protocol):
    id: str
    display_name: str
    logo: str
    base_url: str
    transport_kind: Literal["openai_chat", "custom"]

    def oauth_config(self) -> OAuthProviderConfig: ...
    def normalize_tokens(self, token_response: Dict[str, Any], fallback: Optional[Dict[str, Any]] = None) -> Dict[str, Any]: ...
    def auth_status(self, tokens: Optional[Dict[str, Any]]) -> str: ...
    def refresh_tokens(self, refresh_token: str) -> Dict[str, Any]: ...
    def build_headers(self, tokens: Dict[str, Any], session_id: Optional[str] = None) -> Dict[str, str]: ...
    def resolve_chat_url(self, base_url: str) -> str: ...
    def list_models(self, ep) -> List[str]: ...
    def probe_model(self, ep_id: str, model_id: str, timeout: int = 15) -> dict: ...
    def is_chat_model(self, model_id: str) -> Optional[bool]: ...
    def on_connected(self, ep_id: str) -> None: ...


def default_auth_status(tokens: Optional[Dict[str, Any]]) -> str:
    import time

    if not tokens or not tokens.get("access"):
        return "missing"
    expires = tokens.get("expires") or 0
    if expires < int(time.time() * 1000) + SAFETY_MARGIN_MS:
        if tokens.get("refresh"):
            return "expired"
        return "missing"
    return "connected"
