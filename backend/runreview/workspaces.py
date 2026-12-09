"""Synchronize experiment files in a directory explicitly connected to RunReview."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
import logging
import os
from pathlib import Path
from threading import Event, RLock, Thread
from time import monotonic
import tomllib

from pydantic import Field, ValidationError
from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from .contracts import (
    Contract, Key, MAX_MANIFEST_BYTES, MAX_PREDICTION_BYTES, canonical_json, digest, read_package,
)
from .literature import paper_source
from .repository import Problem, Repository
from .paper_baselines import PaperBaselines
from .schema import research_workspaces, runs

log = logging.getLogger(__name__)
DIRECTORIES = ("project", "papers", "experiments")
SCAN_SECONDS = 2
QUIET_SECONDS = 0.75
MAX_FILES = 3000
RESULT_NAMES = {"run.json", "result.json", "result.csv"}


class WorkspaceProfile(Contract):
    name: str = Field(min_length=1, max_length=150)
    project_id: Key | None = None
    task: Key = "classification"
    question: str = Field(default="", max_length=8000)
    instructions: str = Field(default="", max_length=12000)
    target_venue: str = Field(default="", max_length=250)
    constraints: list[str] = Field(default_factory=list, max_length=30)
    primary_metric: Key = "accuracy"
    allow_external_model: bool = False
    review_saved_outputs_only: bool = False
    baseline_run_id: Key | None = None


def inside(root: Path, path: Path) -> Path:
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("无法读取文件或目录") from error
    if not resolved.is_relative_to(root):
        raise ValueError("路径指向工作区以外")
    return resolved


def init_workspace(path: Path) -> WorkspaceProfile:
    if not path.is_dir():
        raise ValueError("请选择已经存在的项目目录")
    path = path.resolve()
    for name in DIRECTORIES:
        directory = path / name
        directory.mkdir(exist_ok=True)
        if inside(path, directory).parent != path or directory.is_symlink():
            raise ValueError(f"{name}/ 需要是项目内的实际目录")
    config = path / "project" / "profile.toml"
    try:
        with config.open("x", encoding="utf-8") as handle:
            title = json.dumps(path.name or "研究项目", ensure_ascii=False)
            handle.write(f'name = {title}\ntask = "classification"\nquestion = ""\ninstructions = ""\n'
                         'target_venue = ""\nconstraints = []\nprimary_metric = "accuracy"\n')
    except FileExistsError:
        pass
    return load_profile(path)


def read_bounded(path: Path, max_bytes: int) -> bytes:
    with path.open("rb") as handle:
        result = handle.read(max_bytes + 1)
    if len(result) > max_bytes:
        raise ValueError(f"文件超过 {max_bytes} 字节")
    return result


def load_profile(path: Path) -> WorkspaceProfile:
    return WorkspaceProfile.model_validate(tomllib.loads(
        read_bounded(inside(path, path / "project/profile.toml"), MAX_MANIFEST_BYTES).decode("utf-8-sig")
    ))


def _csv_result(source: bytes) -> dict:
    rows = list(csv.DictReader(StringIO(source.decode("utf-8-sig"), newline="")))
    if len(rows) != 1 or None in rows[0]:
        raise ValueError("result.csv 应含一行结果，表头使用 metric_ 指定指标列")
    row = {key: value.strip() for key, value in rows[0].items() if value and value.strip()}
    data = {key: value for key, value in row.items() if not key.startswith(("metric_", "split_fingerprint_"))}
    for key in ("test_n", "train_seed", "schema_version"):
        if key in data:
            data[key] = int(data[key])
    data["metrics"] = {key.removeprefix("metric_"): value for key, value in row.items()
                       if key.startswith("metric_") and key not in {"metric_registry_version"}}
    if "metric_registry_version" in row:
        data["metric_registry_version"] = row["metric_registry_version"]
    if "split_fingerprint_digest" in row:
        data["split_fingerprint"] = {"digest": row["split_fingerprint_digest"],
                                     "algo": row.get("split_fingerprint_algo", "sha256-json-v1")}
    return data


def load_experiment(workspace: Path, source: Path, project_id: str, registry_version: str):
    source_data = read_bounded(inside(workspace, source), MAX_MANIFEST_BYTES)
    if source.suffix.lower() == ".csv":
        manifest = _csv_result(source_data)
    else:
        manifest = json.loads(source_data)
    if not isinstance(manifest, dict):
        raise ValueError("实验结果必须是一个对象")
    prediction_path = source.parent / "predictions.jsonl"
    predictions = read_bounded(inside(workspace, prediction_path), MAX_PREDICTION_BYTES) if prediction_path.exists() else None
    if source.name != "run.json":
        manifest.setdefault("schema_version", 1)
        manifest.setdefault("metric_registry_version", registry_version)
        manifest.setdefault("train_seed", 0)
        if predictions is not None and not manifest.get("artifacts"):
            manifest["artifacts"] = {"predictions": {"name": "predictions.jsonl", "sha256": sha256(predictions).hexdigest()}}
    manifest["project_id"] = project_id
    run = read_package(canonical_json(manifest), predictions)
    return run, predictions


def _files(workspace: Path, directory: str):
    home = inside(workspace, workspace / directory)
    if home.parent != workspace:
        raise ValueError(f"{directory}/ 必须在当前项目中")
    count = 0
    for root, folders, files in os.walk(home):
        here = Path(root)
        folders[:] = sorted(name for name in folders if not name.startswith(".")
                            and not (here / name).is_symlink() and not (here / name).is_junction())
        for name in sorted(files):
            path = here / name
            if path.is_symlink() or name.startswith("."):
                continue
            count += 1
            if count > MAX_FILES:
                raise ValueError(f"{directory}/ 超过 {MAX_FILES} 个文件，请按项目归档")
            yield path


def _detail(error: Exception) -> str:
    if isinstance(error, ValidationError):
        issue = error.errors(include_input=False, include_url=False)[0]
        path = ".".join(map(str, issue["loc"]))
        return f"{path} · {issue['msg']}"
    if isinstance(error, OSError) and not isinstance(error, FileNotFoundError):
        return "文件暂时无法读取"
    return str(error)


class WorkspaceSync:
    def __init__(self, repo: Repository, root: Path):
        self.repo = repo
        self.root = root.resolve()
        self._lock = RLock()
        self._wake = Event()
        self._stop = Event()
        self._seen: dict[Path, tuple[tuple, float, bool, str | None]] = {}
        self._paper_hashes: dict[Path, tuple[tuple[int, int], str]] = {}
        self._observer = None
        self._thread = None
        self._watched: set[Path] = set()

    def _directory(self, directory: str) -> Path:
        relative = Path(directory)
        if not directory or len(directory) > 480 or relative.is_absolute() or relative.drive or ".." in relative.parts:
            raise ValueError("请选择授权父目录中的子目录")
        path = inside(self.root, self.root / relative)
        if not path.is_dir():
            raise ValueError("请选择存在的项目目录")
        return path

    def folders(self, directory: str = ".") -> dict:
        path = self._directory(directory)
        children = []
        for entry in sorted(path.iterdir(), key=lambda value: value.name.casefold()):
            if entry.name.startswith(".") or entry.name in DIRECTORIES or entry.is_symlink() or not entry.is_dir():
                continue
            try:
                child = inside(self.root, entry)
            except ValueError:
                continue
            children.append({"directory": child.relative_to(self.root).as_posix(), "name": entry.name})
        return {"directory": path.relative_to(self.root).as_posix(), "folders": children}

    def list(self) -> list[dict]:
        with self.repo.engine.connect() as conn:
            baseline = runs.alias("workspace_baseline")
            scoped = research_workspaces.outerjoin(baseline, and_(
                baseline.c.project_id == research_workspaces.c.project_id,
                baseline.c.external_id == research_workspaces.c.profile["baseline_run_id"].astext,
            ))
            query = select(research_workspaces, baseline.c.id.label("baseline_id")).select_from(scoped)
            return [dict(row) for row in conn.execute(query.order_by(research_workspaces.c.directory)).mappings()]

    def profile(self, project_id: str) -> dict:
        with self.repo.engine.connect() as conn:
            return conn.scalar(select(research_workspaces.c.profile).where(research_workspaces.c.project_id == project_id)) or {}

    def connected(self, project_id: str) -> Path:
        with self.repo.engine.connect() as conn:
            directory = conn.scalar(select(research_workspaces.c.directory).where(research_workspaces.c.project_id == project_id))
        if directory is None:
            raise Problem(404, "WORKSPACE_NOT_FOUND", "找不到已连接的项目目录")
        return self._directory(directory)

    def edit_lock(self):
        return self._lock

    def paper(self, project_id: str, relative: str) -> Path:
        with self.repo.engine.connect() as conn:
            row = conn.execute(select(research_workspaces).where(
                research_workspaces.c.project_id == project_id)).mappings().one_or_none()
        if row is None or not any(relative == item["path"] for item in row["papers"]):
            raise Problem(404, "PAPER_NOT_FOUND", "该项目下找不到这份论文")
        try:
            root = self._directory(row["directory"])
            return inside(inside(root, root / "papers"), root / relative)
        except ValueError:
            raise Problem(404, "PAPER_NOT_FOUND", "论文文件已无法读取") from None

    def connect(self, directory: str) -> dict:
        with self._lock:
            path = self._directory(directory)
            relative = path.relative_to(self.root).as_posix()
            profile = init_workspace(path)
            project_id = profile.project_id or "workspace-" + digest(relative)[:20]
            existing = next((row for row in self.list() if row["project_id"] == project_id or row["directory"] == relative), None)
            if existing and (existing["directory"], existing["project_id"]) != (relative, project_id):
                raise Problem(409, "WORKSPACE_CONFLICT", "该项目 ID 或目录已连接到另一个研究项目")
            self.repo.ensure_project(project_id, profile.name)
            with self.repo.engine.begin() as conn:
                conn.execute(insert(research_workspaces).values(
                    project_id=project_id, directory=relative, profile=profile.model_dump(), papers=[], issues=[],
                ).on_conflict_do_nothing())
            self._wake.set()
            return {"project_id": project_id, "directory": relative}

    def _watch(self, path: Path):
        from watchdog.events import FileSystemEventHandler

        if self._observer is None:
            return
        wake = self._wake

        class Listener(FileSystemEventHandler):
            def on_any_event(self, event):
                if event.event_type in {"created", "closed", "deleted", "modified", "moved"}:
                    wake.set()

        for name in DIRECTORIES:
            folder = inside(path, path / name)
            if folder not in self._watched:
                self._observer.schedule(Listener(), str(folder), recursive=True)
                self._watched.add(folder)

    def _sync_file(self, path: Path, source: Path, project_id: str) -> str | None:
        prediction = source.parent / "predictions.jsonl"
        def signature():
            return tuple((stat.st_mtime_ns, stat.st_size) for item in (source, prediction)
                         if item.exists() for stat in (inside(path, item).stat(),))
        current = signature()
        seen = self._seen.get(source)
        now = monotonic()
        if not seen or seen[0] != current:
            self._seen[source] = (current, now, False, None)
            return None
        _, first, processed, issue = seen
        if processed or now - first < QUIET_SECONDS:
            return issue
        try:
            run, predictions = load_experiment(path, source, project_id, self.repo.registry.registry_version)
            if signature() != current:
                self._seen.pop(source, None)
                return None
            self.repo.store_run(project_id, run, predictions)
        except (OSError, ValueError, Problem) as error:
            issue = _detail(error)
        self._seen[source] = (current, first, True, issue)
        return issue

    def scan(self) -> None:
        with self._lock:
            for row in self.list():
                self._scan(row)

    def _scan(self, row: dict) -> None:
        issues, papers = [], []
        profile = row["profile"]
        try:
            path = self._directory(row["directory"])
            latest = load_profile(path)
            if latest.project_id and latest.project_id != row["project_id"]:
                raise ValueError("profile.toml 的 project_id 与已连接项目不一致")
            profile = latest.model_dump()
            from .workspace_context import context_revision

            profile["profile_version"] = context_revision(path, "profile")["version"]
            notes = context_revision(path, "notes")
            profile["notes_version"] = notes["version"]
            profile["research_notes"] = notes["text"][:12000]
            self._watch(path)
            for paper in _files(path, "papers"):
                if paper.suffix.lower() != ".pdf":
                    continue
                try:
                    stat = paper.stat()
                    signature = (stat.st_mtime_ns, stat.st_size)
                    stored = self._paper_hashes.get(paper)
                    if not stored or stored[0] != signature:
                        raw = read_bounded(inside(path, paper), 40 * 1024 * 1024)
                        stored = (signature, sha256(raw).hexdigest())
                        self._paper_hashes[paper] = stored
                    record = {"path": paper.relative_to(path).as_posix(), "name": paper.name, "sha256": stored[1]}
                    if source := paper_source(paper, stored[1]):
                        record.update(name=source["title"], source=source)
                    papers.append(record)
                except (OSError, ValueError) as error:
                    issues.append({"path": paper.relative_to(path).as_posix(), "message": _detail(error)})
            baseline_file = path / "papers/baselines.json"
            if baseline_file.exists():
                try:
                    scores = PaperBaselines.model_validate_json(read_bounded(inside(path, baseline_file), MAX_MANIFEST_BYTES))
                    paper_paths = {item["path"]: item["sha256"] for item in papers}
                    profile["paper_baselines"] = []
                    for item in scores.baselines:
                        if "papers/" + item.paper in paper_paths:
                            profile["paper_baselines"].append(item.model_dump(mode="json") | {
                                "file_hash": paper_paths["papers/" + item.paper]})
                        else:
                            issues.append({"path": "papers/baselines.json", "message": f"{item.id} 缺少对应的本地 PDF"})
                except (OSError, ValueError) as error:
                    issues.append({"path": "papers/baselines.json", "message": _detail(error)})
            sources = {}
            for source in _files(path, "experiments"):
                if source.name in RESULT_NAMES:
                    sources.setdefault(source.parent, []).append(source)
                elif source.parent == path / "experiments" and source.suffix.lower() in {".json", ".csv"}:
                    issues.append({"path": source.relative_to(path).as_posix(), "message": "请放入独立实验子目录并命名为 run.json、result.json 或 result.csv"})
            discovered = set()
            for packages in sources.values():
                source, *duplicates = sorted(packages, key=lambda file: {"run.json": 0, "result.json": 1, "result.csv": 2}[file.name])
                discovered.add(source)
                for ignored in duplicates:
                    issues.append({"path": ignored.relative_to(path).as_posix(), "message": f"同目录优先使用 {source.name}"})
                try:
                    problem = self._sync_file(path, source, row["project_id"])
                except (ValueError, OSError) as error:
                    problem = _detail(error)
                if problem:
                    issues.append({"path": source.relative_to(path).as_posix(), "message": problem})
            for removed in list(self._seen.keys() - discovered):
                if removed.is_relative_to(path):
                    self._seen.pop(removed, None)
        except (OSError, ValueError) as error:
            issues.append({"path": row["directory"], "message": _detail(error)})
        with self.repo.engine.begin() as conn:
            conn.execute(research_workspaces.update().where(
                research_workspaces.c.project_id == row["project_id"]
            ).values(profile=profile, papers=papers, issues=issues[:100], synced_at=datetime.now(timezone.utc)))

    def start(self) -> None:
        from watchdog.observers import Observer

        self._observer = Observer()
        self._observer.start()
        self._thread = Thread(target=self._loop, name="research-workspace-sync", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.scan()
            except SQLAlchemyError:
                log.warning("Workspace sync could not reach its database; will retry")
            self._wake.wait(SCAN_SECONDS)
            self._wake.clear()
            if self._stop.wait(0.25):
                break

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._observer:
            self._observer.stop()
            self._observer.join()
        if self._thread:
            self._thread.join()
