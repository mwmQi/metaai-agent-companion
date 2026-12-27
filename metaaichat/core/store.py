"""Persistent local state for the Meta AI CLI (cookie + chat transcripts)."""

from __future__ import annotations

import fcntl
import json
import os
import time
from pathlib import Path
from typing import Any

DEFAULT_STATE_DIR = Path(
    os.environ.get("METACHAT_HOME", str(Path.home() / ".config" / "metaaichat"))
)


def state_path(state_dir: str | os.PathLike | None = None) -> Path:
    base = Path(state_dir) if state_dir else DEFAULT_STATE_DIR
    return base / "session.json"


def _empty_state() -> dict[str, Any]:
    return {
        "version": 1,
        "cookie": None,
        "token": None,
        "token_expires_at": 0,
        "default_model": "muse-spark",
        "conversations": {},
    }


def load_state(state_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    path = state_path(state_dir)
    if not path.exists():
        # One-time fallback for installs that stored state under an older name.
        for name in ("metachat", "meta-ai"):
            legacy = Path.home() / ".config" / name / "session.json"
            if state_dir is None and legacy.exists():
                path = legacy
                break
        else:
            return _empty_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_state()
    merged = _empty_state()
    merged.update(data if isinstance(data, dict) else {})
    if not isinstance(merged.get("conversations"), dict):
        merged["conversations"] = {}
    return merged


def save_state(state: dict[str, Any], state_dir: str | os.PathLike | None = None) -> Path:
    path = state_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, indent=2, ensure_ascii=False)
    # Exclusive lock around truncate+write so concurrent CLI calls cannot
    # interleave partial JSON (exclusive lock around truncate + write).
    with open(path, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    os.chmod(path, 0o600)
    return path


def _pairs_to_header(pairs: list[tuple[str, str]]) -> str | None:
    usable = [(k, v) for k, v in pairs if k and v]
    if not usable:
        return None
    names = {k for k, _ in usable}
    if "ecto_1_sess" not in names:
        return None
    return "; ".join(f"{k}={v}" for k, v in usable)


def _from_json(raw: str) -> str | None:
    """Cookie-Editor / Cookie Master style JSON exports."""

    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None

    entries = None
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        if isinstance(data.get("cookies"), list):
            entries = data["cookies"]
        elif "ecto_1_sess" in data:
            return f"ecto_1_sess={data['ecto_1_sess']}"

    if not entries:
        return None
    pairs: list[tuple[str, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        domain = str(item.get("domain") or "")
        if domain and "meta.ai" not in domain:
            continue
        name = item.get("name")
        value = item.get("value")
        if name and value:
            pairs.append((str(name), str(value)))
    return _pairs_to_header(pairs)


def _from_netscape(raw: str) -> str | None:
    """Netscape cookies.txt exports."""

    pairs: list[tuple[str, str]] = []
    saw_netscape = False
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) < 7:
            continue
        saw_netscape = True
        domain, name, value = cols[0], cols[5], cols[6]
        if "meta.ai" not in domain:
            continue
        if name and value:
            pairs.append((name, value))
    return _pairs_to_header(pairs) if saw_netscape else None


def normalize_cookie(value: str | None) -> str | None:
    """Accept cookie values in any common format.

    Supported: bare ``ecto_1_sess`` value, ``name=value; ...`` header, a
    ``Cookie:`` header, ``curl`` copy, JSON export (Cookie-Editor / Cookie
    Master, list or ``{"cookies": [...]}``), and Netscape ``cookies.txt``.
    """

    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None

    if raw.startswith("[") or raw.startswith("{"):
        parsed = _from_json(raw)
        if parsed:
            return parsed

    if "\t" in raw:
        parsed = _from_netscape(raw)
        if parsed:
            return parsed

    if raw.lower().startswith("cookie:"):
        raw = raw[len("cookie:") :].strip()
    raw = raw.strip("\"'")
    if not raw:
        return None
    if "=" not in raw:
        raw = f"ecto_1_sess={raw}"
    return raw


def mask_secret(value: str | None, keep: int = 6) -> str:
    if not value:
        return "(none)"
    if len(value) <= keep * 2:
        return value[:2] + "…"
    return f"{value[:keep]}…{value[-4:]}"


def record_exchange(
    state: dict[str, Any],
    conversation_id: str,
    prompt: str,
    answer: str,
    model: str,
    branch_path: str = "0",
) -> dict[str, Any]:
    now = int(time.time())
    conv = state["conversations"].get(conversation_id)
    if not conv:
        conv = {
            "id": conversation_id,
            "title": prompt[:80],
            "model": model,
            "branch_path": branch_path,
            "created_at": now,
            "messages": [],
        }
        state["conversations"][conversation_id] = conv
    conv["title"] = conv.get("title") or prompt[:80]
    conv["model"] = model
    conv["updated_at"] = now
    conv["messages"].append({"role": "user", "content": prompt, "ts": now})
    conv["messages"].append({"role": "assistant", "content": answer, "ts": now})
    return conv
