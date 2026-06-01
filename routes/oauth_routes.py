"""Generic OAuth routes for model endpoint providers."""

from __future__ import annotations

import json
import logging
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from core.database import SessionLocal, ModelEndpoint
from core.middleware import require_admin
from src.oauth.device_flow import DeviceFlowError, DeviceFlowPending, begin_device_flow, poll_device_flow
from src.oauth.flow import begin_flow, parse_callback_url
from src.oauth.service import auth_status, complete_oauth_with_code
from src.oauth.storage import clear_tokens, get_endpoint, load_tokens
from src.oauth.ui import oauth_result_page
from src.oauth_providers import registry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/oauth", tags=["oauth"])


def _get_oauth_ep(ep_id: str, provider_id: str) -> ModelEndpoint:
    ep = get_endpoint(ep_id)
    if not ep:
        raise HTTPException(404, "Endpoint not found")
    if (getattr(ep, "auth_type", None) or "api_key") != provider_id:
        raise HTTPException(400, f"Not a {provider_id} endpoint")
    return ep


@router.get("/providers")
def list_oauth_providers(request: Request):
    require_admin(request)
    return [
        {
            "id": m.id,
            "display_name": m.display_name,
            "logo": m.logo,
            "base_url": m.base_url,
            "flow_kind": m.flow_kind,
        }
        for m in registry.list_providers()
    ]


@router.get("/{provider_id}/status/{ep_id}")
def oauth_status(provider_id: str, ep_id: str, request: Request):
    require_admin(request)
    registry.get(provider_id)
    ep = get_endpoint(ep_id)
    if not ep:
        raise HTTPException(404, "Endpoint not found")
    tokens = load_tokens(ep)
    return {
        "status": auth_status(ep),
        "email": (tokens or {}).get("email"),
        "account_id": (tokens or {}).get("account_id"),
    }


@router.post("/{provider_id}/start/{ep_id}")
async def oauth_start(provider_id: str, ep_id: str, request: Request):
    require_admin(request)
    provider = registry.get(provider_id)
    _get_oauth_ep(ep_id, provider_id)
    return_url = ""
    try:
        body = await request.json()
        return_url = (body.get("return_url") or "").strip()
    except Exception:
        pass
    if not return_url:
        host = request.headers.get("host", "localhost:7000")
        scheme = request.headers.get("x-forwarded-proto", "http")
        return_url = f"{scheme}://{host}/"
    flow_kind = getattr(provider, "flow_kind", "authorization_code")
    if flow_kind == "device":
        device = begin_device_flow(provider, ep_id, return_url=return_url)
        return {
            "flow_type": "device",
            "ep_id": ep_id,
            "provider_id": provider_id,
            "state": device["state"],
            "verification_uri": device["verification_uri"],
            "verification_uri_complete": device.get("verification_uri_complete"),
            "user_code": device["user_code"],
            "interval": device["interval"],
        }
    auth_url, _state = begin_flow(provider, ep_id, return_url=return_url)
    return {"flow_type": "authorization_code", "auth_url": auth_url, "ep_id": ep_id, "provider_id": provider_id}


@router.post("/{provider_id}/poll/{ep_id}")
async def oauth_poll(provider_id: str, ep_id: str, request: Request):
    require_admin(request)
    registry.get(provider_id)
    _get_oauth_ep(ep_id, provider_id)
    state = ""
    try:
        body = await request.json()
        state = (body.get("state") or "").strip()
    except Exception:
        pass
    if not state:
        raise HTTPException(400, "Missing state")
    try:
        ep_id_done, _, _return_url, email = poll_device_flow(state)
        if ep_id_done != ep_id:
            raise HTTPException(400, "Endpoint mismatch")
        tokens = load_tokens(get_endpoint(ep_id_done))
        return {
            "ok": True,
            "status": "connected",
            "email": email or (tokens or {}).get("email"),
        }
    except DeviceFlowPending as e:
        return {"pending": True, "interval": e.interval}
    except DeviceFlowError as e:
        raise HTTPException(410, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, str(e))


@router.post("/{provider_id}/exchange/{ep_id}")
async def oauth_exchange(provider_id: str, ep_id: str, request: Request):
    require_admin(request)
    registry.get(provider_id)
    _get_oauth_ep(ep_id, provider_id)
    wants_json = "application/json" in request.headers.get("accept", "")
    callback_url = ""
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        body = await request.json()
        callback_url = (body.get("callback_url") or "").strip()
    else:
        form = await request.form()
        callback_url = (form.get("callback_url") or "").strip()

    def _fail(message: str, status: int = 400):
        if wants_json:
            raise HTTPException(status, message)
        return HTMLResponse(oauth_result_page("Error", message), status_code=status)

    code, state, error, error_desc = parse_callback_url(callback_url)
    if error:
        return _fail(error_desc or error)
    if not code:
        return _fail("No authorization code in URL")
    if not state:
        return _fail("No state in URL")
    try:
        ep_id_done, _, _return_url, email = complete_oauth_with_code(code, state)
        tokens = load_tokens(get_endpoint(ep_id_done))
        if wants_json:
            return {
                "ok": True,
                "status": "connected",
                "email": email or (tokens or {}).get("email"),
            }
        return HTMLResponse(
            oauth_result_page("Connected", "OAuth connected successfully.", success=True)
        )
    except HTTPException:
        raise
    except Exception as e:
        return _fail(str(e))


@router.post("/{provider_id}/logout/{ep_id}")
def oauth_logout(provider_id: str, ep_id: str, request: Request):
    require_admin(request)
    registry.get(provider_id)
    _get_oauth_ep(ep_id, provider_id)
    clear_tokens(ep_id)
    from routes.model_routes import invalidate_models_cache
    invalidate_models_cache()
    return {"ok": True, "status": "missing"}


def create_oauth_endpoint(request: Request, provider_id: str, name: str = "", shared: str = "true"):
    """Create an OAuth-backed model endpoint."""
    from src.auth_helpers import get_current_user as _gcu
    from src.settings import load_settings as _load_settings, save_settings as _save_settings
    from routes.model_routes import invalidate_models_cache

    require_admin(request)
    provider = registry.get(provider_id)
    ep_id = str(uuid.uuid4())[:8]
    display_name = (name or "").strip() or provider.display_name
    _shared_flag = (shared or "").strip().lower() in ("true", "1", "yes")
    _owner_val = None if _shared_flag else (_gcu(request) or None)
    models = provider.list_models(None)

    db = SessionLocal()
    try:
        ep = ModelEndpoint(
            id=ep_id,
            name=display_name,
            base_url=provider.base_url,
            api_key=None,
            is_enabled=True,
            model_type="llm",
            auth_type=provider_id,
            oauth_tokens=None,
            cached_models=json.dumps(models),
            owner=_owner_val,
        )
        db.add(ep)
        db.commit()
        settings = _load_settings()
        if not settings.get("default_endpoint_id") and models:
            settings["default_endpoint_id"] = ep_id
            settings["default_model"] = models[0]
            _save_settings(settings)
    finally:
        db.close()
    invalidate_models_cache()
    return {
        "id": ep_id,
        "name": display_name,
        "auth_status": "missing",
        "models": models,
        "provider_id": provider_id,
    }
