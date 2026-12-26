"""End-to-end tests: real CLI subprocesses + optional live meta.ai turn."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest


def _resolve_cli(name: str):
    force = os.environ.get("METACHAT_FORCE_INSTALLED", "").strip() == "1"
    path = shutil.which(name)
    if path:
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. Install with: pip install -e .")
    return [sys.executable, "-m", "metaaichat"]


CLI_BASE = _resolve_cli("metaaichat")


def run(args, *, state_dir, env=None, input_text=None, check=True):
    full_env = os.environ.copy()
    full_env.update(env or {})
    return subprocess.run(
        CLI_BASE + ["--state-dir", str(state_dir), *args],
        capture_output=True,
        text=True,
        env=full_env,
        input=input_text,
        check=check,
    )


class TestCLISurface:
    def test_help(self, tmp_path):
        result = run(["--help"], state_dir=tmp_path)
        assert result.returncode == 0
        assert "Meta AI web chat" in result.stdout

    def test_capabilities_json(self, tmp_path):
        result = run(["--json", "capabilities"], state_dir=tmp_path)
        data = json.loads(result.stdout)
        assert data["ok"] is True
        assert data["capabilities"]["subagents"]["max_parallel"] == 16

    def test_models_list_json(self, tmp_path):
        result = run(["--json", "models", "list"], state_dir=tmp_path)
        data = json.loads(result.stdout)
        names = {m["name"] for m in data["models"]}
        assert {"muse-spark", "muse-spark-thinking"} <= names
        assert data["default"] == "muse-spark"

    def test_auth_login_status_logout(self, tmp_path):
        login = run(
            ["--json", "auth", "login", "--cookie", "ecto_1_sess=secretvalue"],
            state_dir=tmp_path,
        )
        assert json.loads(login.stdout)["ok"] is True
        assert (tmp_path / "session.json").exists()

        status = json.loads(run(["--json", "auth", "status"], state_dir=tmp_path).stdout)
        assert status["authenticated"] is True
        assert "secretvalue" not in status["cookie"]

        run(["--json", "auth", "logout"], state_dir=tmp_path)
        status = json.loads(run(["--json", "auth", "status"], state_dir=tmp_path).stdout)
        assert status["authenticated"] is False

    def test_chat_send_without_cookie_is_auth_error(self, tmp_path):
        result = run(
            ["--json", "chat", "send", "hello"], state_dir=tmp_path, check=False
        )
        assert result.returncode == 3
        payload = json.loads(result.stdout)
        assert payload["ok"] is False and payload["error"] == "auth"

    def test_repl_non_tty_exits_cleanly(self, tmp_path):
        result = run(["--json", "chat", "repl"], state_dir=tmp_path, input_text="")
        assert result.returncode == 0
        assert json.loads(result.stdout)["repl"] is False

    def test_conversation_list_show_delete(self, tmp_path):
        state = {
            "version": 1,
            "cookie": None,
            "conversations": {
                "c.test1": {
                    "id": "c.test1",
                    "title": "Test chat",
                    "model": "muse-spark",
                    "updated_at": 1,
                    "messages": [{"role": "user", "content": "hi", "ts": 1}],
                }
            },
        }
        (tmp_path / "session.json").write_text(json.dumps(state))
        listing = json.loads(run(["--json", "conversations", "list"], state_dir=tmp_path).stdout)
        assert listing["count"] == 1

        shown = json.loads(
            run(["--json", "conversations", "show", "c.test1"], state_dir=tmp_path).stdout
        )
        assert shown["conversation"]["title"] == "Test chat"

        deleted = json.loads(
            run(["--json", "conversations", "delete", "c.test1"], state_dir=tmp_path).stdout
        )
        assert deleted["deleted"] is True

        missing = run(
            ["--json", "conversations", "show", "c.test1"], state_dir=tmp_path, check=False
        )
        assert missing.returncode == 2


@pytest.mark.skipif(
    os.environ.get("META_AI_LIVE") != "1" or not os.environ.get("META_AI_COOKIE"),
    reason="Set META_AI_LIVE=1 and META_AI_COOKIE to exercise the real meta.ai gateway.",
)
def test_live_chat_turn(tmp_path):
    """Real network E2E: one prompt through meta.ai's GraphQL + WebSocket gateway."""

    env = {"METAAI_LIVE_COOKIE": os.environ["META_AI_COOKIE"]}
    run(
        ["--json", "auth", "login", "--cookie", os.environ["META_AI_COOKIE"]],
        state_dir=tmp_path,
    )
    result = run(
        ["--json", "chat", "send", "Reply with exactly: pong"],
        state_dir=tmp_path,
        env=env,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(f"live chat failed: {result.stdout} {result.stderr}")
    data = json.loads(result.stdout)
    assert data["ok"] is True
    assert data["content"].strip()
    print(f"\n  live answer: {data['content'][:200]}")
    print(f"  conversation: {data['conversation_id']}")


@pytest.mark.skipif(
    os.environ.get("META_AI_LIVE") != "1" or not os.environ.get("META_AI_COOKIE"),
    reason="Set META_AI_LIVE=1 and META_AI_COOKIE to exercise account history.",
)
def test_live_remote_history(tmp_path):
    """Account history list + transcript fetch through the real GraphQL backend."""

    run(
        ["--json", "auth", "login", "--cookie", os.environ["META_AI_COOKIE"]],
        state_dir=tmp_path,
    )
    listing = run(["--json", "conversations", "list", "--remote", "--limit", "10"], state_dir=tmp_path)
    data = json.loads(listing.stdout)
    assert data["ok"] is True and data["count"] >= 1
    cid = data["conversations"][0]["conversation_id"]
    shown = run(["--json", "conversations", "show", cid, "--remote"], state_dir=tmp_path)
    conv = json.loads(shown.stdout)["conversation"]
    assert conv["remote"] is True and conv["messages"]
    print(f"\n  history conversations: {data['count']}; first: {cid}")
