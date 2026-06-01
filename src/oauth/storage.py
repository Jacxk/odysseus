"""OAuth token persistence on ModelEndpoint."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from core.database import SessionLocal, ModelEndpoint


def load_tokens(ep) -> Optional[Dict[str, Any]]:
    raw = getattr(ep, "oauth_tokens", None)
    if not raw:
        return None
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return None


def save_tokens(ep_id: str, tokens: Dict[str, Any], *, auth_type: str) -> None:
    db = SessionLocal()
    try:
        ep = db.query(ModelEndpoint).filter(ModelEndpoint.id == ep_id).first()
        if not ep:
            raise ValueError(f"Endpoint {ep_id} not found")
        ep.oauth_tokens = json.dumps(tokens)
        ep.auth_type = auth_type
        db.commit()
    finally:
        db.close()


def clear_tokens(ep_id: str) -> None:
    db = SessionLocal()
    try:
        ep = db.query(ModelEndpoint).filter(ModelEndpoint.id == ep_id).first()
        if ep:
            ep.oauth_tokens = None
            db.commit()
    finally:
        db.close()


def get_endpoint(ep_id: str) -> Optional[ModelEndpoint]:
    db = SessionLocal()
    try:
        return db.query(ModelEndpoint).filter(ModelEndpoint.id == ep_id).first()
    finally:
        db.close()
