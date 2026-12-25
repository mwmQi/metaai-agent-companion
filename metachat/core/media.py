"""Extract images, videos and code artifacts from Meta AI messages/events."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable

IMAGE_EXT = ("jpg", "jpeg", "png", "webp", "gif")
VIDEO_EXT = ("mp4", "webm", "mov")
LANG_EXT = {
    "css": "css",
    "tsx": "tsx",
    "jsx": "jsx",
    "javascript": "js",
    "js": "js",
    "typescript": "ts",
    "ts": "ts",
    "python": "py",
    "py": "py",
    "html": "html",
    "json": "json",
    "markdown": "md",
    "md": "md",
    "svg": "svg",
    "bash": "sh",
    "shell": "sh",
    "sql": "sql",
}

CONTAINER_LINK_RE = re.compile(r"\[([^\]]+)\]\(container://([^)]+)\)")


def _walk(value: Any, visit) -> None:
    if isinstance(value, dict):
        visit(value)
        for item in value.values():
            _walk(item, visit)
    elif isinstance(value, list):
        for item in value:
            _walk(item, visit)


def _unique(items: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out = []
    for item in items:
        ident = str(item.get(key) or "")
        if not ident or ident in seen:
            continue
        seen.add(ident)
        out.append(item)
    return out


def extract_from_sections(sections: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Collect media/artifacts from unified-response sections."""

    images: list[dict[str, Any]] = []
    videos: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []

    def visit(node: dict[str, Any]) -> None:
        typename = str(node.get("__typename") or "")
        if "ImagePrimitive" in typename or ("full_image" in node or "preview_image" in node):
            source = node.get("full_image") or node.get("preview_image") or {}
            url = source.get("url") or source.get("url_fallback")
            if url:
                images.append(
                    {
                        "url": url,
                        "width": source.get("width"),
                        "height": source.get("height"),
                        "name": (node.get("source") or {}).get("source_display_name") or "",
                    }
                )
        if "VideoPrimitive" in typename or "video" in typename.lower():
            for key in ("video", "video_url", "full_video", "preview_video", "source", "playable_url"):
                val = node.get(key)
                if isinstance(val, dict):
                    url = val.get("url") or val.get("url_fallback")
                    if url and isinstance(url, str):
                        videos.append({"url": url, "width": val.get("width"), "height": val.get("height")})
                elif isinstance(val, str) and val.startswith("http") and (
                    val.split("?")[0].endswith(tuple(f".{e}" for e in VIDEO_EXT)) or key != "source"
                ):
                    videos.append({"url": val})
        if isinstance(node.get("source_code"), str) and node.get("source_code"):
            artifacts.append(
                {
                    "language": str(node.get("language") or "txt").lower(),
                    "source_code": node["source_code"],
                }
            )

    for section in sections or []:
        _walk(section, visit)

    return {
        "images": _unique(images, "url"),
        "videos": _unique(videos, "url"),
        "artifacts": _dedupe_artifacts(artifacts),
    }


def _dedupe_artifacts(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out = []
    for art in artifacts:
        digest = hashlib.sha256(art["source_code"].encode()).hexdigest()[:16]
        if digest in seen:
            continue
        seen.add(digest)
        item = dict(art)
        item["id"] = digest
        item["extension"] = LANG_EXT.get(item["language"], item["language"][:8] or "txt")
        out.append(item)
    return out


def extract_from_conversation(conversation: dict[str, Any]) -> dict[str, Any]:
    """Collect media/artifacts from a raw conversation GraphQL payload."""

    sections: list[Any] = []
    for edge in ((conversation or {}).get("messages") or {}).get("edges") or []:
        node = edge.get("node") or {}
        renderer = node.get("contentRenderer") or {}
        unified = renderer.get("unified_response") if isinstance(renderer, dict) else None
        if isinstance(unified, dict):
            sections.extend(unified.get("sections") or [])
            sections.extend(unified.get("embedded_screens") or [])
        for media in node.get("images") or []:
            if isinstance(media, dict) and media.get("url"):
                sections.append({"view_model": {"primitive": {"image": media}}})
        for media in node.get("videos") or []:
            if isinstance(media, dict) and media.get("url"):
                sections.append({"view_model": {"primitive": {"video": media}}})
    result = extract_from_sections(sections)
    # Also surface container:// links from message text.
    result["files"] = []
    for edge in ((conversation or {}).get("messages") or {}).get("edges") or []:
        node = edge.get("node") or {}
        text = node.get("content") or ""
        if isinstance(text, str):
            for name, path in CONTAINER_LINK_RE.findall(text):
                result["files"].append({"name": name, "container_path": path})
    result["files"] = _unique(result["files"], "container_path")
    return result


def decode_media_urls(text: str) -> list[str]:
    return re.findall(r"!\[[^\]]*\]\((https?://[^)]+)\)", text or "")
