"""metaaichat — drive Meta AI web chat from the terminal."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, NoReturn

import click

from .core.chat import send_message
from .core.conversation import DEFAULT_MODEL, MODELS, resolve_model
from .core.store import (
    load_state,
    mask_secret,
    normalize_cookie,
    save_state,
)


VERSION = "1.0.0"
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3


def _emit(as_json: bool, payload: dict[str, Any], human: str | None = None) -> None:
    if as_json:
        click.echo(json.dumps(payload, ensure_ascii=False))
    elif human is not None:
        click.echo(human)


def _die(as_json: bool, message: str, code: int, kind: str) -> NoReturn:
    if as_json:
        click.echo(
            json.dumps({"ok": False, "error": kind, "message": message}, ensure_ascii=False)
        )
    else:
        click.secho(f"error: {message}", fg="red", err=True)
    raise SystemExit(code)


@click.group(invoke_without_command=True)
@click.version_option(VERSION, prog_name="metaaichat")
@click.option("--json", "as_json", is_flag=True, help="Machine-readable JSON output.")
@click.option(
    "--state-dir",
    default=None,
    help="Directory holding session.json (default: ~/.config/metaaichat).",
)
@click.pass_context
def cli(ctx: click.Context, as_json: bool, state_dir: str | None) -> None:
    """Meta AI web chat from the command line.

    Run with no arguments for an interactive chat REPL.
    """

    ctx.ensure_object(dict)
    ctx.obj["json"] = as_json
    ctx.obj["state_dir"] = state_dir
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


# ── auth ─────────────────────────────────────────────────────────────────────


@cli.group()
def auth() -> None:
    """Manage the Meta AI web session cookie."""


COOKIE_STEPS = """How to get your Meta AI cookie (2 minutes):

1. Open https://www.meta.ai in Chrome/Edge/Safari and sign in.
2. Press F12 to open DevTools.
3. macOS: Application tab -> Storage -> Cookies -> https://www.meta.ai
   Chrome/Edge: Application tab -> Cookies -> https://www.meta.ai
   (Firefox: Storage tab -> Cookies -> https://www.meta.ai)
4. Click the row named ecto_1_sess.
5. Copy its Value (long text) or right-click the request and "Copy as cURL"
   and paste everything here — either works.

Easier: use a cookie-grabber extension (Cookie-Editor, EditThisCookie, Cookie
Master, etc.), open meta.ai, and copy the ecto_1_sess value or export cookies.
Accepted --cookie/--cookie-file formats: bare value, Cookie header, curl copy,
JSON export (Cookie-Editor/Cookie Master) and Netscape cookies.txt.

Tip: paste the whole Cookie header too; metaaichat extracts ecto_1_sess."""


@auth.command("login")
@click.option("--cookie", default=None, help="ecto_1_sess value or full Cookie header.")
@click.option("--cookie-file", type=click.Path(exists=True), default=None)
@click.pass_context
def auth_login(ctx: click.Context, cookie: str | None, cookie_file: str | None) -> None:
    """Save your Meta AI session cookie (interactive guide if no value given)."""

    as_json = ctx.obj["json"]
    raw = cookie
    if not raw and cookie_file:
        raw = Path(cookie_file).read_text(encoding="utf-8")
    if not raw and sys.stdin.isatty() and not as_json:
        click.echo(COOKIE_STEPS)
        click.echo()
        raw = click.prompt("Paste cookie value or Cookie header", hide_input=True)
    if not raw:
        _die(as_json, COOKIE_STEPS, EXIT_USAGE, "usage")
    normalized = normalize_cookie(raw)
    if not normalized:
        _die(as_json, "That did not look like a cookie. " + COOKIE_STEPS, EXIT_USAGE, "usage")

    state = load_state(ctx.obj["state_dir"])
    state["cookie"] = normalized
    state["token"] = None
    state["token_expires_at"] = 0
    path = save_state(state, ctx.obj["state_dir"])
    _emit(
        as_json,
        {"ok": True, "cookie": mask_secret(normalized), "path": str(path)},
        f"Saved Meta AI cookie to {path} ({mask_secret(normalized)})",
    )


@auth.command("status")
@click.pass_context
def auth_status(ctx: click.Context) -> None:
    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])
    cookie = normalize_cookie(state.get("cookie"))
    payload = {
        "ok": bool(cookie),
        "authenticated": bool(cookie),
        "cookie": mask_secret(cookie),
        "state_file": str(Path(ctx.obj["state_dir"] or "") / "session.json")
        if ctx.obj["state_dir"]
        else "~/.config/metaaichat/session.json",
        "default_model": state.get("default_model", DEFAULT_MODEL),
        "conversations": len(state["conversations"]),
    }
    human = (
        f"cookie: {payload['cookie']}\n"
        f"default model: {payload['default_model']}\n"
        f"conversations: {payload['conversations']}"
    )
    _emit(as_json, payload, human)


@auth.command("logout")
@click.pass_context
def auth_logout(ctx: click.Context) -> None:
    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])
    state["cookie"] = None
    state["token"] = None
    save_state(state, ctx.obj["state_dir"])
    _emit(as_json, {"ok": True}, "Logged out (cookie removed).")


# ── models ───────────────────────────────────────────────────────────────────


@cli.group()
def models() -> None:
    """Inspect available Meta AI modes."""


@models.command("list")
@click.pass_context
def models_list(ctx: click.Context) -> None:
    as_json = ctx.obj["json"]
    payload = {
        "ok": True,
        "default": DEFAULT_MODEL,
        "models": [
            {"name": name, "mode": info["mode"], "label": info["label"]}
            for name, info in MODELS.items()
        ],
    }
    if as_json:
        _emit(True, payload)
    else:
        for item in payload["models"]:
            marker = "*" if item["name"] == DEFAULT_MODEL else " "
            click.echo(f"{marker} {item['name']:<26} {item['label']}")


# ── chat ─────────────────────────────────────────────────────────────────────


@cli.group()
def chat() -> None:
    """Send prompts and keep a local transcript."""


@chat.command("send")
@click.argument("prompt", nargs=-1, required=False)
@click.option("--file", "files", multiple=True, type=click.Path(exists=True), help="Attach a photo, video or file (repeatable).")
@click.option("--model", default=None, help="muse-spark | muse-spark-thinking.")
@click.option("--conversation", "conversation_id", default=None, help="Continue a conversation id.")
@click.option("--new", "new_conversation", is_flag=True, help="Force a fresh conversation.")
@click.option("--timeout", default=60, show_default=True)
@click.option("--ws-timeout", default=180, show_default=True)
@click.option("--save-media", type=click.Path(), default=None, help="Download images/videos and write code artifacts here.")
@click.pass_context
def chat_send(
    ctx: click.Context,
    prompt: tuple[str, ...],
    files: tuple[str, ...],
    model: str | None,
    conversation_id: str | None,
    new_conversation: bool,
    timeout: int,
    ws_timeout: int,
    save_media: str | None,
) -> None:
    """Ask Meta AI a question and print the answer."""

    as_json = ctx.obj["json"]
    text = " ".join(prompt).strip()
    if not text and not files:
        _die(as_json, "Provide a prompt or --file", EXIT_USAGE, "usage")
    state = load_state(ctx.obj["state_dir"])
    try:
        summary, _ = send_message(
            state,
            text,
            model=model,
            conversation_id=conversation_id,
            new_conversation=new_conversation,
            files=list(files),
            timeout=timeout,
            ws_timeout=ws_timeout,
        )
    except ValueError as exc:
        _die(as_json, str(exc), EXIT_USAGE, "usage")
    except Exception as exc:  # noqa: BLE001 - classified below
        _fail_backend(as_json, exc)

    save_state(state, ctx.obj["state_dir"])
    saved = None
    if save_media:
        saved = _save_media(summary.get("media") or {}, save_media)
        summary = {**summary, "saved": saved}
    payload = {"ok": True, **summary}
    if as_json:
        _emit(True, payload)
    else:
        click.echo(summary["content"])
        media = summary.get("media") or {}
        for image in media.get("images") or []:
            click.echo(f"image: {image['url']}")
        for video in media.get("videos") or []:
            click.echo(f"video: {video['url']}")
        for artifact in media.get("artifacts") or []:
            click.echo(f"artifact: {artifact['language']} ({artifact.get('id')})")
        if saved:
            for path in saved:
                click.echo(f"saved: {path}")
        click.echo(
            f"\n[conversation {summary['conversation_id']} · {summary['model']} · "
            f"{summary['elapsed_ms']} ms]",
            err=True,
        )


def _fail_backend(as_json: bool, exc: Exception) -> None:
    from .transport.backend import AuthError, RegionError, TransportError

    if isinstance(exc, AuthError):
        _die(as_json, str(exc), EXIT_AUTH, "auth")
    if isinstance(exc, RegionError):
        _die(as_json, str(exc), EXIT_ERROR, "region")
    if isinstance(exc, TransportError):
        _die(as_json, str(exc), EXIT_ERROR, "transport")
    _die(as_json, str(exc), EXIT_ERROR, "backend")


@chat.command("repl")
@click.option("--model", default=None)
@click.option("--conversation", "conversation_id", default=None)
@click.pass_context
def repl(ctx: click.Context, model: str | None, conversation_id: str | None) -> None:
    """Interactive multi-turn chat (default when no subcommand is given)."""

    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])
    current_model = model or state.get("default_model") or DEFAULT_MODEL
    current_conv = conversation_id

    if not sys.stdin.isatty():
        _emit(
            as_json,
            {
                "ok": True,
                "repl": False,
                "reason": "stdin is not a terminal; use `chat send \"prompt\"`",
                "conversation_id": current_conv,
                "model": current_model,
            },
            'stdin is not a terminal — use `metaaichat chat send "prompt"`.',
        )
        return

    commands = {
        "/new": "start a fresh conversation",
        "/use <id>": "switch to an existing conversation",
        "/history": "show this conversation's messages",
        "/model <name>": "switch mode (muse-spark, muse-spark-thinking)",
        "/help": "show this help",
        "/quit": "leave the REPL",
    }
    click.echo(f"MetaAIChat {VERSION} — Meta AI web chat")
    click.echo("Commands: " + " · ".join(commands))

    while True:
        try:
            line = input(f"metaaichat[{current_conv or 'new'}]> ")
        except (EOFError, KeyboardInterrupt):
            click.echo("\nbye")
            return
        line = (line or "").strip()
        if not line:
            continue
        if line in ("/quit", "/exit", "/q"):
            click.echo("bye")
            return
        if line == "/help":
            for name, desc in commands.items():
                click.echo(f"  {name:<16} {desc}")
            continue
        if line == "/new":
            current_conv = None
            click.secho("Starting a new conversation", fg="green")
            continue
        if line.startswith("/use "):
            current_conv = line.split(None, 1)[1].strip()
            click.secho(f"Using {current_conv}", fg="green")
            continue
        if line == "/history":
            conv = state["conversations"].get(current_conv or "", {})
            for msg in conv.get("messages", []):
                click.echo(f"{msg['role']}: {msg['content'][:200]}")
            continue
        if line.startswith("/model "):
            candidate = line.split(None, 1)[1].strip()
            try:
                current_model, _ = resolve_model(candidate)
            except ValueError as exc:
                click.secho(str(exc), fg="red")
                continue
            state["default_model"] = current_model
            click.secho(f"Model: {current_model}", fg="green")
            continue

        try:
            summary, _ = send_message(
                state,
                line,
                model=current_model,
                conversation_id=current_conv,
                new_conversation=not current_conv,
            )
        except Exception as exc:  # noqa: BLE001
            click.secho(str(exc), fg="red")
            continue
        save_state(state, ctx.obj["state_dir"])
        current_conv = summary["conversation_id"]
        click.echo()
        click.echo(summary["content"])
        click.echo()


# ── conversations ────────────────────────────────────────────────────────────


@cli.group()
def conversations() -> None:
    """Inspect local transcripts."""


@conversations.command("list")
@click.option(
    "--remote",
    is_flag=True,
    help="List conversations stored on your Meta AI account (server history).",
)
@click.option("--limit", default=50, show_default=True)
@click.pass_context
def conversations_list(ctx: click.Context, remote: bool, limit: int) -> None:
    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])

    if remote:
        try:
            items = _remote_client(state).list_conversations(limit=limit)
        except Exception as exc:  # noqa: BLE001
            _fail_backend(as_json, exc)
        payload = {"ok": True, "remote": True, "count": len(items), "conversations": items}
        if as_json:
            _emit(True, payload)
        else:
            for c in items:
                pin = "*" if c.get("pinned") else " "
                click.echo(
                    f"{pin} {c['conversation_id']}  {c.get('updated_at') or '':<24}  {c['title']}"
                )
            if not items:
                click.echo("No conversations on the account.")
        return

    items = sorted(
        state["conversations"].values(), key=lambda c: c.get("updated_at", 0), reverse=True
    )
    payload = {
        "ok": True,
        "remote": False,
        "count": len(items),
        "conversations": [
            {
                "id": c["id"],
                "title": c.get("title", ""),
                "model": c.get("model", ""),
                "messages": len(c.get("messages", [])),
                "updated_at": c.get("updated_at"),
            }
            for c in items
        ],
    }
    if as_json:
        _emit(True, payload)
    else:
        for c in payload["conversations"]:
            click.echo(f"{c['id']}  {c['model']:<22} {c['messages']:>3} msgs  {c['title']}")
        if not payload["conversations"]:
            click.echo("No conversations yet.")


@conversations.command("show")
@click.argument("conversation_id")
@click.option(
    "--remote",
    is_flag=True,
    help="Fetch the transcript from Meta AI instead of local state.",
)
@click.pass_context
def conversations_show(ctx: click.Context, conversation_id: str, remote: bool) -> None:
    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])

    if remote:
        try:
            messages = _remote_client(state).conversation_messages(conversation_id)
        except Exception as exc:  # noqa: BLE001
            _fail_backend(as_json, exc)
        conv = {"id": conversation_id, "remote": True, "messages": messages}
        if as_json:
            _emit(True, {"ok": True, "conversation": conv})
        else:
            click.echo(f"# {conversation_id} (remote)")
            for msg in messages:
                click.echo(f"\n{msg['role']}:\n{msg['content']}")
        return

    conv = state["conversations"].get(conversation_id)
    if not conv:
        _die(as_json, f"Unknown conversation: {conversation_id}", EXIT_USAGE, "not_found")
    if as_json:
        _emit(True, {"ok": True, "conversation": conv})
    else:
        click.echo(f"# {conv['id']} ({conv.get('model', '')})")
        for msg in conv.get("messages", []):
            click.echo(f"\n{msg['role']}:\n{msg['content']}")


def _remote_client(state: dict[str, Any]):
    """Build a MetaAiClient for account-history commands."""

    from .transport.backend import MetaAiClient

    cookie = normalize_cookie(state.get("cookie"))
    if not cookie:
        raise ValueError(
            "No Meta AI cookie saved. Run `metaaichat auth login --cookie <ecto_1_sess>` first."
        )
    return MetaAiClient(cookie, timeout=30)


@conversations.command("delete")
@click.argument("conversation_id")
@click.pass_context
def conversations_delete(ctx: click.Context, conversation_id: str) -> None:
    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])
    existed = state["conversations"].pop(conversation_id, None) is not None
    save_state(state, ctx.obj["state_dir"])
    _emit(
        as_json,
        {"ok": True, "deleted": existed, "id": conversation_id},
        f"Deleted {conversation_id}" if existed else f"No such conversation: {conversation_id}",
    )


# ── media & artifacts ────────────────────────────────────────────────────────


def _save_media(media: dict[str, Any], out_dir: str) -> list[str]:
    """Download images/videos and materialize code artifacts into out_dir."""

    from pathlib import Path
    from urllib.parse import urlparse

    import requests

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    for index, image in enumerate(media.get("images") or [], 1):
        suffix = Path(urlparse(image["url"]).path).suffix or ".jpg"
        dest = out / f"image_{index}{suffix}"
        try:
            response = requests.get(image["url"], timeout=60)
            response.raise_for_status()
            dest.write_bytes(response.content)
            saved.append(str(dest))
        except Exception:  # noqa: BLE001
            continue
    for index, video in enumerate(media.get("videos") or [], 1):
        suffix = Path(urlparse(video["url"]).path).suffix or ".mp4"
        dest = out / f"video_{index}{suffix}"
        try:
            response = requests.get(video["url"], timeout=120)
            response.raise_for_status()
            dest.write_bytes(response.content)
            saved.append(str(dest))
        except Exception:  # noqa: BLE001
            continue
    for index, artifact in enumerate(media.get("artifacts") or [], 1):
        ext = artifact.get("extension") or "txt"
        dest = out / f"artifact_{index}.{ext}"
        dest.write_text(artifact.get("source_code") or "", encoding="utf-8")
        saved.append(str(dest))
    return saved


@cli.group()
def media() -> None:
    """Inspect or download images, videos and code artifacts from a chat."""


@media.command("list")
@click.argument("conversation_id")
@click.pass_context
def media_list(ctx: click.Context, conversation_id: str) -> None:
    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])
    try:
        found = _remote_client(state).conversation_media(conversation_id)
    except Exception as exc:  # noqa: BLE001
        _fail_backend(as_json, exc)
    payload = {"ok": True, "conversation_id": conversation_id, **found}
    if as_json:
        _emit(True, payload)
    else:
        click.echo(f"images: {len(found.get('images', []))}")
        for image in found.get("images", []):
            click.echo(f"  {image['name'] or ''} {image['url']}")
        click.echo(f"videos: {len(found.get('videos', []))}")
        for video in found.get("videos", []):
            click.echo(f"  {video['url']}")
        click.echo(f"artifacts: {len(found.get('artifacts', []))}")
        for art in found.get("artifacts", []):
            click.echo(f"  {art['language']} {art['id']} ({len(art['source_code'])} chars)")
        for item in found.get("files", []):
            click.echo(f"file: {item['name']} -> {item['container_path']}")


@media.command("save")
@click.argument("conversation_id")
@click.option("--out", "out_dir", required=True, help="Directory for downloaded files.")
@click.pass_context
def media_save(ctx: click.Context, conversation_id: str, out_dir: str) -> None:
    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])
    try:
        found = _remote_client(state).conversation_media(conversation_id)
    except Exception as exc:  # noqa: BLE001
        _fail_backend(as_json, exc)
    saved = _save_media(found, out_dir)
    payload = {"ok": True, "conversation_id": conversation_id, "saved": saved, **found}
    if as_json:
        _emit(True, payload)
    else:
        for path in saved:
            click.echo(path)
        if not saved:
            click.echo("Nothing to download.")


# ── transcribe ──────────────────────────────────────────────────────────────

@cli.command("transcribe")
@click.argument("audio", type=click.Path(exists=True, dir_okay=False))
@click.option("--language", default=None, help="Hint for the transcript's language tag (informational).")
@click.option("--partials", is_flag=True, help="Include every streaming partial transcript in the output.")
@click.option("--pace", is_flag=True, help="Stream in real time like the mic button (slower; default pushes frames as fast as possible).")
@click.option("--chunk-ms", default=100, show_default=True, help="Audio frame size sent per socket message.")
@click.pass_context
def transcribe_cmd(
    ctx: click.Context,
    audio: str,
    language: str | None,
    partials: bool,
    pace: bool,
    chunk_ms: int,
) -> None:
    """Transcribe an audio or video file with Meta AI's speech-to-text (mic button engine).

    Needs ffmpeg. Any format it decodes works: mp3, wav, m4a, ogg, mp4, webm.
    """

    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])
    try:
        client = _remote_client(state)
        result = client.transcribe(
            audio, chunk_ms=chunk_ms, pace=pace, language=language
        )
    except ValueError as exc:
        _die(as_json, str(exc), EXIT_USAGE, "usage")
    except Exception as exc:  # noqa: BLE001
        _fail_backend(as_json, exc)

    payload = {"ok": True, "audio": audio, **result}
    if not partials:
        payload.pop("partials", None)
    if as_json:
        _emit(True, payload)
    else:
        click.echo(result["text"])
        click.echo(
            f"\n[{result['duration_ms'] / 1000:.1f}s audio · {result['elapsed_ms']} ms]",
            err=True,
        )




# ── capabilities ─────────────────────────────────────────────────────────────

CAPABILITIES = {
    "summary": "Meta AI web chat combines a code sandbox, live research, parallel workers, media generation and buildable web artifacts.",
    "python_sandbox": "Run Python for computation, data analysis, plotting, image/video processing, and generating PDF, DOCX, PPTX, XLSX and CSV files.",
    "shell_workspace": "No interactive terminal and no internet/package installs inside the sandbox, but files can be created, read, edited, searched and persisted in the conversation workspace across turns.",
    "web_research": "Search the live web, open and read pages, search real photos, and search public Instagram/Facebook/Threads posts, with citations.",
    "subagents": {"max_parallel": 16, "details": "Split independent work across up to 16 parallel subagents, then synthesize the results."},
    "image_generation": "Create images from text, edit uploaded/generated images, use reference photos, make up to 10 separate images per response.",
    "video_generation": "Text-to-video and image-to-video with motion and audio, edit videos, speech/singing/music/SFX, up to about 10 seconds per clip.",
    "artifacts": "Build previewable interactive web apps, games, dashboards, visualizations and editorial pages, including maps and embedded public social reels.",
    "file_analysis": "Read uploaded PDFs page by page, documents, spreadsheets, text and code files; search within uploads; analyze images to describe, locate or count objects.",
    "audio_music": "Understand/analyze uploaded audio and video soundtracks; generate music, songs, speech, singing and sound effects; use audio as input to combined workflows.",
    "combined_workflows": [
        "Vocal/song audio + lyrics -> analyzed beat, scenes cut on chorus, karaoke captions and an assembled MP4 (original audio muxed in code; clips up to ~10s each)",
        "Reference search + image generation -> real place/product/person reference turned into a new scene",
        "Public reels/posts + artifact -> embed playable social clips in a travel guide, lookbook or trend dashboard",
        "Photo -> transparent sprites/icons -> playable HTML game using them",
        "Parallel production -> split research/scenes/characters/topics across up to 16 subagents, then assemble one final output",
        "Document -> presentation -> extract PDF/spreadsheet, summarize, generate visuals and slides",
    ],
    "limits": "Generative video clips are up to about 10s each (longer MVs are assembled from multiple clips); exact voice preservation is done by editing/muxing the original audio in code, not by regenerating singing; no shell/internet/package installs inside the Python sandbox.",
    "discovery": "This list is not exhaustive — ask Meta AI about capabilities for a specific task: metaaichat --json chat send \"List the capabilities and tools you would use for: <task>\"",
    "metaaichat_support": "Attach files/images/video with --file; download generated images/videos and code artifacts with --save-media or media save; transcribe audio/video files with `transcribe`; continue threads with --conversation; history via conversations --remote.",
}


@cli.command("capabilities")
@click.pass_context
def capabilities_cmd(ctx: click.Context) -> None:
    """Show what Meta AI can do in a chat (sandbox, research, agents, media)."""

    as_json = ctx.obj["json"]
    if as_json:
        _emit(True, {"ok": True, "capabilities": CAPABILITIES})
        return
    click.echo(CAPABILITIES["summary"])
    for key, value in CAPABILITIES.items():
        if key == "summary":
            continue
        if isinstance(value, dict):
            click.echo(f"- {key}: {value['details']}")
        else:
            click.echo(f"- {key}: {value}")

# ── doctor ───────────────────────────────────────────────────────────────────


@cli.command("doctor")
@click.pass_context
def doctor(ctx: click.Context) -> None:
    """Check cookie, network access and the meta.ai access token."""

    as_json = ctx.obj["json"]
    state = load_state(ctx.obj["state_dir"])
    checks: list[dict[str, Any]] = []

    cookie = normalize_cookie(state.get("cookie"))
    checks.append(
        {"name": "cookie", "ok": bool(cookie), "detail": mask_secret(cookie)}
    )

    token = None
    if cookie:
        from .transport.backend import MetaAiClient, MetaAiError

        try:
            token = MetaAiClient(cookie, timeout=20).fetch_access_token()
            checks.append({"name": "meta.ai page + accessToken", "ok": True, "detail": "token acquired"})
        except MetaAiError as exc:
            checks.append(
                {
                    "name": "meta.ai page + accessToken",
                    "ok": False,
                    "detail": str(exc),
                }
            )
    else:
        checks.append(
            {
                "name": "meta.ai page + accessToken",
                "ok": False,
                "detail": "skipped — no cookie",
            }
        )

    ok = all(c["ok"] for c in checks)
    payload = {"ok": ok, "checks": checks}
    if as_json:
        _emit(True, payload)
    else:
        for c in checks:
            mark = "✓" if c["ok"] else "✗"
            click.echo(f"{mark} {c['name']}: {c['detail']}")
    if not ok:
        raise SystemExit(EXIT_AUTH if not cookie else EXIT_ERROR)


def main() -> None:
    cli(obj={})


if __name__ == "__main__":
    main()
