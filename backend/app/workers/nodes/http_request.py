"""Real executor for the "http_request" node type.

Pure logic (no DB / Celery imports) so it can be unit-tested in isolation. The
orchestrator wraps ``execute`` with the NodeExecution bookkeeping.

Config shape (from the node's ``data.config`` in graph_json)::

    {
        "method": "GET",
        "url": "https://api.example.com/{{nodeA.body.id}}",
        "headers": "Authorization: Bearer x\\nContent-Type: application/json",
        "body": "{ \\"echo\\": \\"{{nodeA.body.value}}\\" }"
    }

Templating: any ``{{node_id.field.subfield}}`` token in the url / header values /
body is replaced with the referenced value pulled from ``upstream_outputs``
(``{node_id: output_data}``). Unresolvable tokens are left untouched.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

DEFAULT_TIMEOUT = 30.0
# Cap stored response bodies so we don't dump megabytes into JSONB.
MAX_BODY_CHARS = 100_000

_TEMPLATE_RE = re.compile(r"\{\{\s*([^}]+?)\s*\}\}")


class HttpNodeError(Exception):
    """Raised on network errors or non-2xx responses.

    Carries the partial ``output`` (when there was a response) so the caller can
    still persist what came back before marking the node failed. ``transient``
    indicates whether the failure is worth retrying (network error / timeout /
    5xx) versus permanent (4xx, misconfiguration).
    """

    def __init__(
        self,
        message: str,
        output: dict[str, Any] | None = None,
        *,
        transient: bool = False,
    ) -> None:
        super().__init__(message)
        self.output = output or {}
        self.transient = transient


def _resolve(path: str, upstream_outputs: dict[str, Any]) -> Any:
    """Resolve a dotted ``node_id.field.sub`` path against upstream outputs."""
    parts = [p for p in path.strip().split(".") if p != ""]
    if not parts:
        return None
    current: Any = upstream_outputs.get(parts[0])
    for part in parts[1:]:
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return current


def render(value: Any, upstream_outputs: dict[str, Any]) -> Any:
    """Recursively substitute ``{{...}}`` templates in strings/dicts/lists."""
    if isinstance(value, str):

        def _replace(match: re.Match[str]) -> str:
            resolved = _resolve(match.group(1), upstream_outputs)
            if resolved is None:
                return match.group(0)  # leave unresolved tokens untouched
            if isinstance(resolved, (dict, list)):
                return json.dumps(resolved)
            return str(resolved)

        return _TEMPLATE_RE.sub(_replace, value)
    if isinstance(value, dict):
        return {k: render(v, upstream_outputs) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, upstream_outputs) for v in value]
    return value


def _parse_headers(raw: Any, upstream_outputs: dict[str, Any]) -> dict[str, str]:
    """Accept headers as a "Key: Value" per-line string or a dict."""
    headers: dict[str, str] = {}
    if isinstance(raw, dict):
        for key, val in raw.items():
            headers[str(key)] = str(render(val, upstream_outputs))
    elif isinstance(raw, str):
        for line in raw.splitlines():
            line = line.strip()
            if not line or ":" not in line:
                continue
            key, _, val = line.partition(":")
            headers[key.strip()] = render(val.strip(), upstream_outputs)
    return headers


def _header_value(headers: dict[str, str], name: str) -> str | None:
    for key, val in headers.items():
        if key.lower() == name.lower():
            return val
    return None


def _parse_response_body(response: httpx.Response) -> Any:
    content_type = response.headers.get("content-type", "")
    if "json" in content_type.lower():
        try:
            return response.json()
        except (ValueError, json.JSONDecodeError):
            pass
    text = response.text
    if len(text) > MAX_BODY_CHARS:
        return {"_truncated": True, "text": text[:MAX_BODY_CHARS]}
    return text


def execute(
    node_config: dict[str, Any],
    upstream_outputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Perform the configured HTTP request.

    Returns the output dict on 2xx. Raises ``HttpNodeError`` on network failure
    or a non-2xx status (with the response captured in ``.output``).
    """
    upstream_outputs = upstream_outputs or {}
    node_config = node_config or {}

    method = str(node_config.get("method") or "GET").upper()
    url = render(node_config.get("url") or "", upstream_outputs)
    if not isinstance(url, str) or not url.strip():
        # Misconfiguration — retrying won't help.
        raise HttpNodeError("HTTP Request node has no URL configured.", transient=False)

    headers = _parse_headers(node_config.get("headers"), upstream_outputs)
    rendered_body = render(node_config.get("body"), upstream_outputs)

    send_kwargs: dict[str, Any] = {}
    if rendered_body not in (None, ""):
        if isinstance(rendered_body, (dict, list)):
            send_kwargs["json"] = rendered_body
        else:
            text = str(rendered_body)
            content_type = _header_value(headers, "content-type") or ""
            if "json" in content_type.lower():
                try:
                    send_kwargs["json"] = json.loads(text)
                except (ValueError, json.JSONDecodeError):
                    send_kwargs["content"] = text
            else:
                send_kwargs["content"] = text

    request_meta = {"method": method, "url": url, "headers": headers}

    try:
        with httpx.Client(follow_redirects=True, timeout=DEFAULT_TIMEOUT) as client:
            response = client.request(method, url, headers=headers, **send_kwargs)
    except httpx.HTTPError as exc:
        # Network errors and timeouts are transient — worth retrying.
        raise HttpNodeError(
            f"HTTP request failed: {exc}",
            output={"request": request_meta, "error": str(exc)},
            transient=True,
        ) from exc

    output = {
        "request": request_meta,
        "status_code": response.status_code,
        "headers": dict(response.headers),
        "body": _parse_response_body(response),
    }

    if not 200 <= response.status_code < 300:
        # 5xx are treated as transient (server hiccups); 4xx are permanent.
        raise HttpNodeError(
            f"HTTP {response.status_code} from {method} {url}",
            output=output,
            transient=response.status_code >= 500,
        )

    return output
