"""Codex subscription transport — OpenAI Responses API."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx
from fastapi import HTTPException

from src.oauth.service import ensure_valid_tokens_async
from src.oauth_providers.codex.provider import RESPONSES_URL, provider as codex_provider

logger = logging.getLogger(__name__)

DEFAULT_INSTRUCTIONS = "You are a helpful assistant."


def _text_content(text: str, role: str) -> List[Dict[str, str]]:
    if role == "assistant":
        return [{"type": "output_text", "text": text}]
    return [{"type": "input_text", "text": text}]


def messages_to_codex_payload(
    messages: List[Dict],
    model: str,
    *,
    stream: bool = True,
    max_tokens: int = 0,
    temperature: float = 1.0,
) -> Dict[str, Any]:
    sys_parts: List[str] = []
    codex_input: List[Dict[str, Any]] = []

    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if isinstance(content, list):
            text_bits = []
            for part in content:
                if isinstance(part, dict) and part.get("type") in ("text", "input_text"):
                    text_bits.append(str(part.get("text", "")))
                elif isinstance(part, str):
                    text_bits.append(part)
            content = "\n".join(text_bits)
        content = str(content or "")

        if role == "system":
            if content.strip():
                sys_parts.append(content)
            continue
        if role == "tool":
            codex_input.append({
                "role": "user",
                "content": _text_content(f"[Tool result]\n{content}", "user"),
            })
            continue
        if role not in ("user", "assistant"):
            role = "user"
        codex_input.append({"role": role, "content": _text_content(content, role)})

    instructions = "\n\n".join(sys_parts).strip() or DEFAULT_INSTRUCTIONS
    payload: Dict[str, Any] = {
        "model": model,
        "instructions": instructions,
        "input": codex_input or [{"role": "user", "content": _text_content("Hello", "user")}],
        "stream": stream,
        "store": False,
    }
    if max_tokens and max_tokens > 0:
        payload["max_output_tokens"] = max_tokens
    return payload


def _parse_sse_event(raw_line: str) -> Optional[Dict[str, Any]]:
    line = raw_line.strip()
    if not line.startswith("data:"):
        return None
    data = line[5:].strip()
    if not data or data == "[DONE]":
        return None
    try:
        return json.loads(data)
    except json.JSONDecodeError:
        return None


def _extract_delta_from_event(event: Dict[str, Any]) -> Optional[str]:
    etype = event.get("type") or ""
    if etype in ("response.output_text.delta", "response.text.delta"):
        return event.get("delta") or event.get("text")
    if etype == "response.reasoning_summary_text.delta":
        return event.get("delta")
    if "delta" in event and isinstance(event["delta"], str):
        return event["delta"]
    return None


def _extract_text_from_response(data: Dict[str, Any]) -> str:
    if "output_text" in data and isinstance(data["output_text"], str):
        return data["output_text"]
    output = data.get("output") or []
    parts: List[str] = []
    for item in output:
        if not isinstance(item, dict):
            continue
        for block in item.get("content") or []:
            if isinstance(block, dict) and block.get("type") in ("output_text", "text") and block.get("text"):
                parts.append(block["text"])
    if parts:
        return "".join(parts)
    resp = data.get("response") or {}
    if isinstance(resp, dict):
        return _extract_text_from_response(resp)
    raise HTTPException(502, f"Unexpected Codex response schema: {str(data)[:400]}")


def _is_codex_url(url: str) -> bool:
    return "chatgpt.com/backend-api/codex" in (url or "").lower()


async def _resolve_tokens_and_headers(
    headers: Optional[Dict[str, str]],
    endpoint_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> Dict[str, str]:
    h = dict(headers or {})
    ep_id = endpoint_id or h.pop("_odysseus_endpoint_id", None)
    sid = session_id or h.pop("session_id", None) or str(uuid.uuid4())

    if ep_id:
        tokens = await ensure_valid_tokens_async(ep_id)
        codex_h = codex_provider.build_headers(tokens, sid)
        codex_h.update({k: v for k, v in h.items() if k.lower() not in codex_h})
        return codex_h

    if not h.get("Authorization"):
        raise HTTPException(401, "Codex not authenticated — sign in via Admin")
    if "session_id" not in h:
        h["session_id"] = sid
    if "Accept" not in h:
        h["Accept"] = "text/event-stream"
    if "OpenAI-Beta" not in h:
        h["OpenAI-Beta"] = "responses=experimental"
    return h


async def stream(
    url: str,
    model: str,
    messages: List[Dict],
    headers: Optional[Dict] = None,
    temperature: float = 1.0,
    max_tokens: int = 0,
    timeout: int = 300,
    endpoint_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> AsyncIterator[str]:
    target_url = url if _is_codex_url(url) else RESPONSES_URL
    try:
        h = await _resolve_tokens_and_headers(headers, endpoint_id, session_id)
    except RuntimeError as e:
        yield f'event: error\ndata: {json.dumps({"error": str(e), "status": 401})}\n\n'
        return

    payload = messages_to_codex_payload(messages, model, stream=True, max_tokens=max_tokens, temperature=temperature)
    stream_timeout = httpx.Timeout(connect=10.0, read=float(timeout), write=30.0, pool=5.0)
    try:
        from src.llm_core import _get_http_client, note_model_activity
        note_model_activity(target_url, model)
        client = _get_http_client()
        async with client.stream("POST", target_url, json=payload, headers=h, timeout=stream_timeout) as r:
            if not r.is_success:
                raw = await r.aread()
                from src.llm_core import _format_upstream_error
                friendly = _format_upstream_error(r.status_code, raw, target_url)
                yield f'event: error\ndata: {json.dumps({"error": friendly, "status": r.status_code})}\n\n'
                return
            async for line in r.aiter_lines():
                if not line:
                    continue
                event = _parse_sse_event(line)
                if not event:
                    continue
                delta = _extract_delta_from_event(event)
                if delta:
                    yield f"data: {json.dumps({'delta': delta})}\n\n"
        yield "data: [DONE]\n\n"
    except httpx.ConnectError as e:
        yield f'event: error\ndata: {json.dumps({"error": f"Cannot reach Codex: {e}", "status": 503})}\n\n'
    except httpx.ReadTimeout:
        yield f'event: error\ndata: {json.dumps({"error": "Codex read timeout", "status": 504})}\n\n'
    except Exception as e:
        logger.exception("Codex stream error")
        yield f'event: error\ndata: {json.dumps({"error": str(e), "status": 502})}\n\n'


async def call_async(
    url: str,
    model: str,
    messages: List[Dict],
    headers: Optional[Dict] = None,
    temperature: float = 1.0,
    max_tokens: int = 0,
    timeout: int = 120,
    endpoint_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> str:
    target_url = url if _is_codex_url(url) else RESPONSES_URL
    h = await _resolve_tokens_and_headers(headers, endpoint_id, session_id)
    payload = messages_to_codex_payload(messages, model, stream=False, max_tokens=max_tokens, temperature=temperature)
    call_timeout = httpx.Timeout(connect=10.0, read=float(timeout), write=30.0, pool=5.0)
    from src.llm_core import _get_http_client, note_model_activity
    note_model_activity(target_url, model)
    client = _get_http_client()
    r = await client.post(target_url, json=payload, headers={**h, "Accept": "application/json"}, timeout=call_timeout)
    if not r.is_success:
        from src.llm_core import _format_upstream_error
        raise HTTPException(r.status_code, _format_upstream_error(r.status_code, r.text, target_url))
    return _extract_text_from_response(r.json())


def probe_model(ep_id: str, model: str, timeout: int = 15) -> dict:
    import time as _time

    from src.oauth.service import ensure_valid_tokens

    try:
        tokens = ensure_valid_tokens(ep_id)
    except Exception as e:
        return {"status": "fail", "error": str(e)[:80]}

    h = codex_provider.build_headers(tokens, str(uuid.uuid4()))
    payload = messages_to_codex_payload([{"role": "user", "content": "Say OK"}], model, stream=False, max_tokens=5)
    t0 = _time.time()
    try:
        r = httpx.post(RESPONSES_URL, json=payload, headers={**h, "Accept": "application/json"}, timeout=timeout)
        latency = round((_time.time() - t0) * 1000)
        if r.is_success:
            return {"status": "ok", "latency_ms": latency}
        return {"status": "fail", "latency_ms": latency, "error": f"HTTP {r.status_code}"}
    except httpx.TimeoutException:
        return {"status": "timeout", "latency_ms": timeout * 1000, "error": f"Timed out ({timeout}s)"}
    except Exception as e:
        return {"status": "fail", "error": str(e)[:80]}
