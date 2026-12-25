"""OpenAI-compatible router in front of Meta AI web chat.

Exposes ``/v1/models`` and ``/v1/chat/completions`` (streaming and
non-streaming) using the same authenticated meta.ai client as the CLI.  That
lets coding agents such as pi, Cline, Codex or OpenCode use a Meta AI account
as an OpenAI-compatible provider.

Tool calling is emulated: Meta's web chat has no native function-calling API,
so tool schemas are injected into the prompt and the model is asked to answer
with a JSON ``tool_calls`` object.  The router translates that back into real
OpenAI ``tool_calls`` so agents can run their normal loop.

Run:  metaaichat-router --port 8787
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .core.conversation import MODELS, resolve_model
from .core.store import load_state, normalize_cookie
from .transport.backend import MetaAiClient, MetaAiError

ROUTER_VERSION = "1.0.0"
DEFAULT_PORT = 8787


# ── prompt translation ───────────────────────────────────────────────────────


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                if part.get("type") in ("text", "input_text"):
                    parts.append(str(part.get("text", "")))
            elif isinstance(part, str):
                parts.append(part)
        return "\n".join(p for p in parts if p)
    return "" if content is None else str(content)


def _tool_prompt(tools: list[dict[str, Any]]) -> str:
    specs = []
    for tool in tools:
        fn = tool.get("function") if isinstance(tool, dict) else None
        if not isinstance(fn, dict):
            continue
        specs.append(
            {
                "name": fn.get("name", ""),
                "description": (fn.get("description") or "")[:400],
                "parameters": fn.get("parameters") or {"type": "object"},
            }
        )
    if not specs:
        return ""
    return (
        "\n\n# Tools\n"
        "You can call the tools below. Call tools by replying with ONLY a JSON "
        "object (no markdown fences, no prose) in exactly this shape:\n"
        '{"tool_calls":[{"name":"<tool_name>","arguments":{...}}]}\n'
        "Rules:\n"
        "- Use exact tool names and arguments that match the JSON schema.\n"
        "- You may request several tool calls in one JSON array.\n"
        "- After a tool result arrives (as a Tool message), continue the task: "
        "call another tool or give the final answer.\n"
        "- When you do not need a tool, reply normally in plain text.\n"
        "- Never invent tool results.\n\n"
        "Tool definitions:\n"
        + json.dumps(specs, ensure_ascii=False)
    )


def build_prompt(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> str:
    """Fold an OpenAI message list (plus tool schemas) into one Meta AI prompt."""

    system_parts: list[str] = []
    turns: list[str] = []
    for message in messages or []:
        role = str(message.get("role", "user"))
        text = _text_of(message.get("content"))
        if role in ("system", "developer"):
            if text:
                system_parts.append(text)
        elif role == "assistant":
            tool_calls = message.get("tool_calls") or []
            if tool_calls:
                rendered = []
                for call in tool_calls:
                    fn = (call or {}).get("function") or {}
                    rendered.append(
                        {
                            "name": fn.get("name"),
                            "arguments": _maybe_json(fn.get("arguments")),
                        }
                    )
                turns.append(
                    "Assistant called tools: "
                    + json.dumps({"tool_calls": rendered}, ensure_ascii=False)
                )
            if text:
                turns.append(f"Assistant: {text}")
        elif role == "tool":
            name = message.get("name") or message.get("tool_call_id") or "tool"
            turns.append(f"Tool result ({name}):\n{text}")
        else:
            turns.append(f"User: {text}")

    body = "\n\n".join(turns).strip()
    instruction = (
        "The transcript above ends with the latest user/tool message. "
        "Continue the conversation as the assistant — reply to the last message."
    )
    parts = []
    if system_parts:
        parts.append("\n\n".join(system_parts))
    if tools:
        parts.append(_tool_prompt(tools).strip())
    parts.append(f"[Conversation]\n{body}\n\n[Instruction]\n{instruction}")
    return "\n\n".join(p for p in parts if p)


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, ValueError):
            return value
    return value


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Find the first balanced JSON object in a reply, tolerating fences."""

    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3]
    start = None
    depth = 0
    in_string = False
    escape = False
    for i, ch in enumerate(cleaned):
        if start is None:
            if ch == "{":
                start = i
                depth = 1
            continue
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(cleaned[start : i + 1])
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    pass
                start = None
    return None


def parse_tool_calls(text: str) -> list[dict[str, Any]] | None:
    """Return OpenAI tool_calls if the reply is a tool-call JSON object."""

    obj = _extract_json_object(text)
    if not obj:
        return None
    raw = obj.get("tool_calls")
    if not isinstance(raw, list) or not raw:
        return None
    calls = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            return None
        name = item.get("name") or ((item.get("function") or {}).get("name"))
        args = item.get("arguments")
        if args is None and isinstance(item.get("function"), dict):
            args = item["function"].get("arguments")
        if not name:
            return None
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        calls.append(
            {
                "id": f"call_{uuid.uuid4().hex[:24]}",
                "type": "function",
                "function": {
                    "name": str(name),
                    "arguments": json.dumps(args if args is not None else {}, ensure_ascii=False),
                },
                "_index": index,
            }
        )
    return calls


def _canonical_arguments(value: Any) -> str:
    """Normalize arguments whether the client sent a JSON string or an object."""

    parsed = _maybe_json(value)
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except json.JSONDecodeError:
            return parsed
    return json.dumps(parsed, sort_keys=True, ensure_ascii=False)


# ── service layer ────────────────────────────────────────────────────────────


class RouterService:
    def __init__(self, *, cookie: str | None, state_dir: str | None, timeout: int = 120):
        self.cookie = normalize_cookie(cookie)
        self.state_dir = state_dir
        self.timeout = timeout
        self._conv_cache: dict[str, str] = {}
        self._cache_path = self._cache_file()
        self._load_cache()

    def _cache_file(self):
        from pathlib import Path

        base = Path(self.state_dir) if self.state_dir else Path.home() / ".config" / "metaaichat"
        return base / "router_cache.json"

    def _load_cache(self) -> None:
        try:
            data = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._conv_cache = {
                    str(k): str(v) for k, v in data.items() if isinstance(v, str)
                }
        except (OSError, json.JSONDecodeError):
            pass

    def _save_cache(self) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(
                json.dumps(self._conv_cache, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass

    def _client(self) -> MetaAiClient:
        cookie = self.cookie
        if not cookie:
            cookie = normalize_cookie(load_state(self.state_dir).get("cookie"))
        if not cookie:
            raise MetaAiError(
                "No Meta AI cookie configured. Run `metaaichat auth login` "
                "or set METACHAT_COOKIE."
            )
        return MetaAiClient(cookie, timeout=60, ws_timeout=self.timeout)

    def _history_key(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> str:
        """Stable hash of a conversation prefix (system + tools + turns)."""

        normalized = []
        for message in messages:
            item: dict[str, Any] = {
                "role": message.get("role"),
                "content": _text_of(message.get("content")),
            }
            calls = message.get("tool_calls") or []
            if calls:
                item["tool_calls"] = [
                    {
                        "name": ((c or {}).get("function") or {}).get("name"),
                        "arguments": _canonical_arguments(
                            ((c or {}).get("function") or {}).get("arguments")
                        ),
                    }
                    for c in calls
                ]
            normalized.append(item)
        blob = json.dumps(
            {"model": model, "tools": tools or [], "messages": normalized},
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(blob.encode()).hexdigest()

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        model_name, info = resolve_model(_normalize_model(model))

        # Continue the Meta AI conversation that produced the previous
        # assistant turn instead of creating a fresh chat per API call.
        last_assistant = -1
        for index, message in enumerate(messages):
            if message.get("role") == "assistant":
                last_assistant = index

        conversation_id = None
        prior_key = None
        if last_assistant >= 0:
            prior_key = self._history_key(
                model_name, messages[: last_assistant + 1], tools
            )
            conversation_id = self._conv_cache.get(prior_key)

        if conversation_id:
            # Meta's web continuation (is_new_conversation=false) does not
            # reliably reload earlier turns, so keep sending the full folded
            # transcript — the conversation id is reused only to keep one
            # meta.ai chat per agent session.
            prompt = build_prompt(messages, tools)
            is_new = False
        else:
            conversation_id = _new_conversation_id()
            prompt = build_prompt(messages, tools)
            is_new = True

        if not prompt.strip():
            raise ValueError("messages must contain text")

        result = self._client().chat(
            prompt,
            conversation_id=conversation_id,
            is_new_conversation=is_new,
            model_mode=info["mode"],
        )
        tool_calls = parse_tool_calls(result.content) if tools else None
        media = result.media or {}
        if tool_calls:
            content = None
            finish_reason = "tool_calls"
        else:
            content = result.content
            finish_reason = "stop"
            refs = []
            for image in media.get("images") or []:
                refs.append(f"image: {image['url']}")
            for video in media.get("videos") or []:
                refs.append(f"video: {video['url']}")
            for art in media.get("artifacts") or []:
                refs.append(f"artifact: {art['language']} ({len(art['source_code'])} chars)")
            if refs:
                content += "\n\n[Generated media]\n" + "\n".join(refs)

        # Remember which conversation owns the history up to this reply so the
        # next agent step (tool result or follow-up user turn) continues it.
        assistant_history: dict[str, Any] = {"role": "assistant", "content": result.content}
        if tool_calls:
            assistant_history["content"] = None
            assistant_history["tool_calls"] = [
                {
                    "type": "function",
                    "function": {
                        "name": call["function"]["name"],
                        "arguments": _canonical_arguments(call["function"]["arguments"]),
                    },
                }
                for call in tool_calls
            ]
        next_key = self._history_key(model_name, messages + [assistant_history], tools)
        if len(self._conv_cache) >= 2000:
            self._conv_cache.pop(next(iter(self._conv_cache)), None)
        self._conv_cache[next_key] = conversation_id
        if prior_key and not is_new:
            self._conv_cache[prior_key] = conversation_id
        self._save_cache()

        return {
            "model": model_name,
            "content": content,
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
            "elapsed_ms": result.elapsed_ms,
            "request_id": result.request_id,
            "prompt_chars": len(prompt),
            "conversation_id": conversation_id,
            "continued": not is_new,
            "media": media,
        }


def _new_conversation_id() -> str:
    from .core.conversation import generate_conversation_id

    return generate_conversation_id()


def _normalize_model(model: str | None) -> str:
    raw = (model or "muse-spark").strip().lower()
    if "/" in raw:
        raw = raw.rsplit("/", 1)[1]
    aliases = {
        "meta": "muse-spark",
        "metaaichat": "muse-spark",
        "muse": "muse-spark",
        "muse-spark-instant": "muse-spark",
        "muse-spark-thinking": "muse-spark-thinking",
    }
    raw = aliases.get(raw, raw)
    if raw not in MODELS:
        # Unknown ids fall back to the default rather than breaking the agent.
        return "muse-spark"
    return raw


# ── HTTP layer ───────────────────────────────────────────────────────────────


def _estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 4)


def _completion_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex[:24]}"


class RouterHandler(BaseHTTPRequestHandler):
    server_version = f"metaaichat-router/{ROUTER_VERSION}"
    service: RouterService
    api_key: str | None = None

    # ── helpers ─────────────────────────────────────────────────────────────

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter logs
        print(f"[metaaichat-router] {self.address_string()} {fmt % args}", flush=True)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def _error(self, status: int, message: str, err_type: str = "invalid_request_error") -> None:
        self._send_json(
            status, {"error": {"message": message, "type": err_type, "code": status}}
        )

    def _authorized(self) -> bool:
        if not self.api_key:
            return True
        header = self.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        return token == self.api_key

    def _read_json(self) -> dict[str, Any] | None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            data = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    # ── routes ──────────────────────────────────────────────────────────────

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/health", "/"):
            self._send_json(200, {"status": "ok", "service": "metaaichat-router", "version": ROUTER_VERSION})
            return
        if path in ("/v1/models", "/models"):
            if not self._authorized():
                self._error(401, "invalid api key", "authentication_error")
                return
            created = int(time.time())
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": name,
                            "object": "model",
                            "created": created,
                            "owned_by": "meta-ai-web",
                        }
                        for name in MODELS
                    ],
                },
            )
            return
        self._error(404, f"unknown path {path}", "not_found")

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path not in ("/v1/chat/completions", "/chat/completions"):
            self._error(404, f"unknown path {path}", "not_found")
            return
        if not self._authorized():
            self._error(401, "invalid api key", "authentication_error")
            return
        body = self._read_json()
        if body is None:
            self._error(400, "body must be a JSON object")
            return
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            self._error(400, "messages must be a non-empty array")
            return
        tools = body.get("tools") if isinstance(body.get("tools"), list) else None
        requested_model = str(body.get("model") or "muse-spark")
        stream = bool(body.get("stream"))
        tool_choice = body.get("tool_choice")
        if tool_choice == "none":
            tools = None

        try:
            result = self.service.chat(
                model=requested_model, messages=messages, tools=tools
            )
        except ValueError as exc:
            self._error(400, str(exc))
            return
        except MetaAiError as exc:
            self._error(502, str(exc), "upstream_error")
            return
        except Exception as exc:  # noqa: BLE001
            self._error(500, f"router error: {exc}", "server_error")
            return

        payload = self._build_response(requested_model, result)
        if not stream:
            self._send_json(200, payload)
        else:
            self._send_stream(payload)

    # ── response shaping ────────────────────────────────────────────────────

    @staticmethod
    def _build_response(model: str, result: dict[str, Any]) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": result["content"]}
        if result["tool_calls"]:
            message["tool_calls"] = [
                {k: v for k, v in call.items() if k != "_index"}
                for call in result["tool_calls"]
            ]
        prompt_tokens = max(1, int(result.get("prompt_chars", 0)) // 4)
        completion_tokens = _estimate_tokens(result.get("content") or "")
        return {
            "id": _completion_id(),
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": result["finish_reason"],
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
            "metaaichat_media": result.get("media") or {},
        }

    def _send_stream(self, payload: dict[str, Any]) -> None:
        completion_id = payload["id"]
        created = payload["created"]
        model = payload["model"]
        choice = payload["choices"][0]
        message = choice["message"]
        finish_reason = choice["finish_reason"]

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        def chunk(delta: dict[str, Any], finish: str | None = None) -> None:
            event = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()

        chunk({"role": "assistant"})
        if message.get("content"):
            text = message["content"]
            step = 24
            for i in range(0, len(text), step):
                chunk({"content": text[i : i + step]})
        if message.get("tool_calls"):
            for i, call in enumerate(message["tool_calls"]):
                chunk(
                    {
                        "tool_calls": [
                            {
                                "index": i,
                                "id": call["id"],
                                "type": "function",
                                "function": {
                                    "name": call["function"]["name"],
                                    "arguments": call["function"]["arguments"],
                                },
                            }
                        ]
                    }
                )
        chunk({}, finish_reason)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def make_server(host: str, port: int, service: RouterService, api_key: str | None = None):
    handler = type(
        "BoundRouterHandler",
        (RouterHandler,),
        {"service": service, "api_key": api_key},
    )
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="metaaichat-router", description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--cookie", default=None, help="Cookie header or ecto_1_sess value")
    parser.add_argument("--api-key", default=None, help="Require Bearer auth on /v1 routes")
    parser.add_argument("--timeout", type=int, default=120, help="Per-turn WebSocket timeout (s)")
    args = parser.parse_args(argv)

    cookie = args.cookie or __import__("os").environ.get("METACHAT_COOKIE")
    service = RouterService(cookie=cookie, state_dir=args.state_dir, timeout=args.timeout)
    server = make_server(args.host, args.port, service, api_key=args.api_key)
    print(f"metaaichat-router {ROUTER_VERSION} listening on http://{args.host}:{args.port}/v1")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
