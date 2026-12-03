"""Version project-owned TOML and Markdown, and save reviewed proposals as Wiki cards."""

from hashlib import sha256
import json
import os
from pathlib import Path
import tomllib
from uuid import uuid4

import tomlkit

from .repository import Problem
from .workspaces import WorkspaceProfile, inside, read_bounded


CONTEXT_FILES = {"profile": "profile.toml", "notes": "context.md"}
MAX_CONTEXT_BYTES = 48_000


def atomic_write(path: Path, content: bytes):
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_bytes(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read(home: Path, path: Path) -> bytes:
    if path.is_symlink():
        raise ValueError("项目资料不能使用符号链接")
    return read_bounded(inside(home, path), MAX_CONTEXT_BYTES) if path.exists() else b""


def _subdir(home: Path, name: str) -> Path:
    path = home / name
    path.mkdir(exist_ok=True)
    if path.is_symlink() or path.is_junction() or inside(home, path).parent != home:
        raise ValueError("项目资料目录应在项目根目录内")
    return path


def context_revision(root: Path, kind: str) -> dict:
    home = inside(root, root / "project")
    name = CONTEXT_FILES[kind]
    raw = _read(home, home / name)
    current = sha256(raw).hexdigest()
    revisions = _subdir(home, "revisions")
    snapshot = revisions / f"{current}.{name}"
    if not snapshot.exists():
        atomic_write(snapshot, raw)
    return {"version": current, "text": raw.decode("utf-8-sig")}


def context_history(root: Path, kind: str) -> list[dict]:
    revisions = _subdir(inside(root, root / "project"), "revisions")
    records = [item for item in revisions.glob(f"*.{CONTEXT_FILES[kind]}") if item.is_file() and not item.is_symlink()]
    return [{"version": path.name.split(".", 1)[0], "modified_at": path.stat().st_mtime}
            for path in sorted(records, key=lambda entry: entry.stat().st_mtime_ns, reverse=True)[:20]]


def update_context(root: Path, project_id: str, kind: str, expected: str, content: str) -> dict:
    raw = content.encode("utf-8")
    if len(raw) > MAX_CONTEXT_BYTES:
        raise ValueError("项目资料超过长度限制")
    if kind == "profile":
        new = WorkspaceProfile.model_validate(tomllib.loads(content))
        if new.project_id and new.project_id != project_id:
            raise ValueError("当前项目 ID 必须保持一致")
    previous = context_revision(root, kind)
    if previous["version"] != expected:
        raise Problem(409, "STALE_CONTEXT", "文件已被更新，请重新载入后编辑")
    home = inside(root, root / "project")
    atomic_write(home / CONTEXT_FILES[kind], raw)
    return context_revision(root, kind)


def update_profile_fields(root: Path, project_id: str, expected: str, changes: dict) -> dict:
    current = context_revision(root, "profile")
    if current["version"] != expected:
        raise Problem(409, "STALE_CONTEXT", "项目设定已更新，请重新载入后保存")
    document = tomlkit.parse(current["text"])
    for key, value in changes.items():
        if value is None:
            document.pop(key, None)
        else:
            document[key] = value
    return update_context(root, project_id, "profile", expected, document.as_string())


def wiki_cards(root: Path) -> list[dict]:
    home = _subdir(inside(root, root / "project"), "wiki")
    cards = []
    for path in list(home.glob("*.md"))[:200]:
        try:
            data = _read(home, path).decode("utf-8")
            _, header, body = data.split("+++\n", 2)
            values = tomllib.loads(header)
            if not isinstance(values.get("title"), str) or not isinstance(values.get("review_id"), str):
                continue
            cards.append(values | {"id": path.stem, "body": body.strip()})
        except (OSError, ValueError):
            continue
    return sorted(cards, key=lambda card: card["title"])


def save_card(root: Path, review_id: str, report: dict, index: int, status: str, notes: str):
    proposals = (report.get("research_diagnosis") or {}).get("suggestions", [])
    if index >= len(proposals):
        raise Problem(404, "SUGGESTION_NOT_FOUND", "找不到该报告中的建议")
    proposal = proposals[index]
    source = proposal["citation"]
    home = _subdir(inside(root, root / "project"), "wiki")
    fields = {
        "title": proposal["variable"], "status": status, "review_id": review_id,
        "paper": source["path"], "paper_title": source["title"], "page": source["page"], "paper_hash": source["file_hash"],
    }
    header = "\n".join(f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items())
    body = (f"+++\n{header}\n+++\n\n## 方法\n\n{proposal['procedure']}\n\n"
            f"## 实验记录\n\n{notes}\n")
    atomic_write(home / f"{review_id}-{index}.md", body.encode("utf-8"))
    return wiki_cards(root)
