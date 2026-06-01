"""OAuth model provider registry."""

from __future__ import annotations

from typing import Dict, List, Optional

from src.oauth_providers.base import OAuthModelProvider, ProviderManifest

_providers: Dict[str, OAuthModelProvider] = {}
_transports: Dict[str, object] = {}


def register(provider: OAuthModelProvider, transport: Optional[object] = None) -> None:
    _providers[provider.id] = provider
    if transport is not None:
        _transports[provider.id] = transport


def get(provider_id: str) -> OAuthModelProvider:
    p = _providers.get(provider_id)
    if not p:
        raise KeyError(f"Unknown OAuth provider: {provider_id}")
    return p


def get_optional(provider_id: str) -> Optional[OAuthModelProvider]:
    return _providers.get(provider_id)


def is_oauth_auth_type(auth_type: str) -> bool:
    return auth_type in _providers


def list_providers() -> List[ProviderManifest]:
    out: List[ProviderManifest] = []
    for p in _providers.values():
        out.append(ProviderManifest(
            id=p.id,
            display_name=p.display_name,
            logo=p.logo,
            base_url=p.base_url,
            flow_kind=getattr(p, "flow_kind", "authorization_code"),
        ))
    return out


def get_transport(provider_id: str) -> Optional[object]:
    return _transports.get(provider_id)
