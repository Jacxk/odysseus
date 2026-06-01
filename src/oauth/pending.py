"""Pending OAuth session store (PKCE + resource binding)."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional, Tuple

from src.oauth.pkce import generate_pkce, generate_state

_pending: Dict[str, Dict[str, Any]] = {}
_lock = threading.Lock()
_TTL_SEC = 600


def start_session(
    *,
    provider_id: str,
    resource_id: str,
    return_url: Optional[str] = None,
) -> Tuple[Dict[str, str], str]:
    pkce = generate_pkce()
    state = generate_state()
    with _lock:
        _prune_locked()
        _pending[state] = {
            "flow": "authorization_code",
            "pkce": pkce,
            "provider_id": provider_id,
            "resource_id": resource_id,
            "return_url": (return_url or "").strip() or None,
            "created_at": time.time(),
        }
    return pkce, state


def start_device_session(
    *,
    provider_id: str,
    resource_id: str,
    device_code: str,
    interval: int,
    return_url: Optional[str] = None,
) -> str:
    state = generate_state()
    with _lock:
        _prune_locked()
        _pending[state] = {
            "flow": "device",
            "device_code": device_code,
            "interval": max(1, int(interval)),
            "provider_id": provider_id,
            "resource_id": resource_id,
            "return_url": (return_url or "").strip() or None,
            "created_at": time.time(),
        }
    return state


def get_session(state: str) -> Dict[str, Any]:
    with _lock:
        _prune_locked()
        pending = _pending.get(state)
    if not pending:
        raise ValueError("Invalid or expired OAuth state")
    return pending


def pop_session(state: str) -> Dict[str, Any]:
    with _lock:
        pending = _pending.pop(state, None)
    if not pending:
        raise ValueError("Invalid or expired OAuth state")
    return pending


def _prune_locked() -> None:
    cutoff = time.time() - _TTL_SEC
    stale = [k for k, v in _pending.items() if v.get("created_at", 0) < cutoff]
    for k in stale:
        _pending.pop(k, None)
