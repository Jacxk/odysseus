"""PKCE and OAuth state helpers."""

from __future__ import annotations

import base64
import hashlib
import secrets
from typing import Dict


def generate_pkce() -> Dict[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return {"verifier": verifier, "challenge": challenge}


def generate_state() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
