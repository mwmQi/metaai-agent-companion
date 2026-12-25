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


def normalize_cookie(value: str | None) -> str | None:
    """Accept a bare ecto_1_sess value or a full DevTools cookie header."""

    if not value:
        return None
    raw = value.strip()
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
