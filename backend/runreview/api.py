from __future__ import annotations

from contextlib import asynccontextmanager, nullcontext
import logging
import os
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, File, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from openai import APIError
from pydantic import Field, StringConstraints, ValidationError

from .contracts import Contract, Digest, Key, MAX_MANIFEST_BYTES, MAX_PREDICTION_BYTES, RuleSet, canonical_json, digest, read_package
from .evaluations import catalog, research_catalog
from .literature import LiteratureError, fetch_paper, paper_source, search_papers, source_path
from .literature_brief import abstract_excerpts, summarize_papers
from .preferences import COOKIE, Preferences
from .report_markdown import render_markdown
from .repository import Problem, Repository
from .run_history import HistoryInput, candidate_history, run_history, run_record
from .settings import Settings
from .validation import AttemptInput, PlanInput, ValidationPlans, VerdictInput
from .workspaces import WorkspaceSync, inside, load_profile
from .workspace_context import atomic_write, context_history, context_revision, save_card, update_context, update_profile_fields, wiki_cards

log = logging.getLogger(__name__)


class NewProject(Contract):
    project_id: Key
    name: Annotated[str, Field(min_length=1, max_length=150)]


class ConnectWorkspace(Contract):
    directory: Annotated[str, Field(min_length=1, max_length=480)]


class NewReview(Contract):
    baseline_id: UUID
    candidate_id: UUID
    mode: Literal["default", "rules", "research"] = "default"
    use_project_baseline: bool = False
    paper_path: Annotated[str, StringConstraints(min_length=1, max_length=480)] | None = None


class LiteratureQuery(Contract):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=240)]


class PublicPaperInput(Contract):
    work_id: Annotated[str, StringConstraints(pattern=r"^W[0-9]{1,20}$")]


class Approval(Contract):
    status: Literal["pending_review", "approved"]


class NewRules(Contract):
    expected_version: Annotated[int, Field(ge=1)]
    config: RuleSet


class NewSchedule(Contract):
    baseline_id: UUID
    interval_seconds: Annotated[int, Field(ge=5, le=86400)]


class PreferenceInput(Contract):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
    prefer_saved_outputs: bool | None = None


class FeedbackTarget(Contract):
    kind: Literal["suggestion", "question"]
    index: Annotated[int, Field(ge=0, le=1)]


class ReviewFeedbackInput(PreferenceInput):
    target: FeedbackTarget | None = None


class ContextInput(Contract):
    expected: str
    text: Annotated[str, Field(max_length=48000)]


class ProjectProfileInput(Contract):
    expected: Digest
    question: Annotated[str, StringConstraints(strip_whitespace=True, max_length=8000)]
    primary_metric: Key
    allow_external_model: bool
    review_saved_outputs_only: bool | None = None


class ProjectBaselineInput(Contract):
    expected: Digest
    run_id: UUID


class WikiInput(Contract):
    suggestion: Annotated[int, Field(ge=0, le=1)]
    status: Literal["planned", "tried", "abandoned"]
    notes: Annotated[str, Field(max_length=3000)] = ""


def researcher(request: Request) -> UUID | None:
    try:
        return UUID(request.cookies.get(COOKIE, ""))
    except ValueError:
        return None


def ensure_researcher(request: Request, response: Response) -> UUID:
    owner = researcher(request)
    if owner is None:
        owner = uuid4()
        response.set_cookie(COOKIE, str(owner), httponly=True, samesite="strict", max_age=31_536_000)
    return owner


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    repo = Repository(settings)
    validation = ValidationPlans(repo)
    workspace = WorkspaceSync(repo, settings.workspace_root) if settings.workspace_root else None
    preferences = Preferences(settings)

    @asynccontextmanager
    async def lifespan(_app):
        repo.ensure_project("digits", "Digits 分类复盘")
        if workspace:
            workspace.start()
        try:
            yield
        finally:
            if workspace:
                workspace.stop()
            repo.engine.dispose()

    app = FastAPI(title="RunReview", version="1.0.0", lifespan=lifespan)
    app.state.repository = repo
    app.state.workspace = workspace
    path = "/api/v1/projects"
    project = path + "/{project_id}"
    review = project + "/reviews/{review_id}"

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(Problem)
    async def known_error(request: Request, exception: Problem):
        return JSONResponse(
            {"code": exception.code, "message": str(exception), "request_id": request.state.request_id},
            status_code=exception.status,
        )

    @app.exception_handler(APIError)
    async def provider_error(request: Request, exception: APIError):
        return JSONResponse({"code": "MEMORY_PROVIDER_ERROR", "message": "向量服务暂时不可用",
                             "request_id": request.state.request_id}, status_code=502)

    @app.get("/api/v1/health")
    def health():
        with repo.engine.connect() as conn:
            return {"status": "ok", "postgresql": bool(conn.dialect.server_version_info)}

    @app.get(path)
    def list_projects():
        return repo.list_projects()

    @app.get("/api/v1/evaluations")
    def evaluations():
        return catalog(Path("evals/cases-v1.json"), Path(os.getenv("RUNREVIEW_EVAL_RESULTS_DIR", "artifacts")))

    @app.get("/api/v1/research/evaluations")
    def research_evaluations():
        return research_catalog(Path("evals/research-cases-v1.json"), Path(os.getenv("RUNREVIEW_EVAL_RESULTS_DIR", "artifacts")))

    @app.get("/api/v1/research/workspaces")
    def research_workspaces():
        return {"enabled": workspace is not None, "workspaces": workspace.list() if workspace else [],
                "model_available": bool(repo.settings.model_provider == "openai" and repo.settings.model_base_url
                                        and os.getenv("RUNREVIEW_MODEL_API_KEY")),
                "metrics": [{"key": item.key, "name": item.name, "task": item.task} for item in repo.registry.metrics]}

    @app.get("/api/v1/research/folders")
    def research_folders(directory: str = "."):
        if workspace is None:
            raise Problem(409, "WORKSPACE_ROOT_UNAVAILABLE", "本机项目目录尚未配置")
        try:
            return workspace.folders(directory)
        except (ValueError, OSError):
            raise Problem(422, "FOLDER_UNAVAILABLE", "无法读取所选项目目录") from None

    @app.post("/api/v1/research/workspaces", status_code=201)
    def connect_workspace(body: ConnectWorkspace):
        if workspace is None:
            raise Problem(409, "WORKSPACE_ROOT_UNAVAILABLE", "本机项目目录尚未配置")
        try:
            return workspace.connect(body.directory)
        except ValueError as error:
            detail = error.errors(include_input=False, include_url=False)[0]["msg"] if isinstance(error, ValidationError) else str(error)
            raise Problem(422, "FOLDER_UNAVAILABLE", detail) from None
        except OSError:
            raise Problem(422, "FOLDER_UNAVAILABLE", "无法初始化所选项目目录") from None

    @app.get("/api/v1/research/preferences")
    def list_preferences(request: Request, response: Response):
        owner = ensure_researcher(request, response)
        return {"enabled": preferences.enabled, "items": preferences.list(owner) if preferences.enabled else []}

    @app.post("/api/v1/research/preferences", status_code=201)
    def remember(body: PreferenceInput, request: Request, response: Response):
        owner = ensure_researcher(request, response)
        return {"items": preferences.add(owner, body.text, bool(body.prefer_saved_outputs))}

    @app.put("/api/v1/research/preferences/{memory_id}")
    def revise_preference(memory_id: UUID, body: PreferenceInput, request: Request):
        owner = researcher(request)
        if owner is None:
            raise Problem(404, "PREFERENCE_NOT_FOUND", "找不到这条偏好")
        return {"items": preferences.change(owner, memory_id, body.text, body.prefer_saved_outputs)}

    @app.delete("/api/v1/research/preferences/{memory_id}")
    def forget(memory_id: UUID, request: Request):
        owner = researcher(request)
        if owner is None:
            raise Problem(404, "PREFERENCE_NOT_FOUND", "找不到这条偏好")
        return {"items": preferences.change(owner, memory_id, None)}

    def project_directory(project_id: str):
        if workspace is None:
            raise Problem(404, "WORKSPACE_NOT_FOUND", "找不到已连接的项目目录")
        return workspace.connected(project_id)

    def current_workspace_profile(project_id: str) -> dict:
        return workspace.profile(project_id) if workspace else {}

    @app.put(project + "/research-profile")
    def save_research_profile(project_id: Key, body: ProjectProfileInput):
        root = project_directory(project_id)
        with workspace.edit_lock():
            task = load_profile(root).task
            if not any(metric.key == body.primary_metric and metric.task in (None, task) for metric in repo.registry.metrics):
                raise Problem(422, "METRIC_NOT_AVAILABLE", "请选择当前研究任务支持的主要指标")
            result = update_profile_fields(root, project_id, body.expected, body.model_dump(exclude={"expected"}, exclude_none=True))
            workspace.scan()
        return {"version": result["version"]}

    @app.put(project + "/research-baseline")
    def save_research_baseline(project_id: Key, body: ProjectBaselineInput):
        root = project_directory(project_id)
        with workspace.edit_lock():
            external_id = repo.run_external_id(project_id, str(body.run_id))
            result = update_profile_fields(root, project_id, body.expected, {"baseline_run_id": external_id})
            workspace.scan()
        return {"version": result["version"], "run_id": external_id, "id": body.run_id}

    @app.get(project + "/context/{kind}")
    def research_context(project_id: Key, kind: Literal["profile", "notes"]):
        root = project_directory(project_id)
        return context_revision(root, kind) | {"history": context_history(root, kind)}

    @app.put(project + "/context/{kind}")
    def edit_context(project_id: Key, kind: Literal["profile", "notes"], body: ContextInput):
        root = project_directory(project_id)
        try:
            with workspace.edit_lock():
                result = update_context(root, project_id, kind, body.expected, body.text)
                workspace.scan()
        except (ValueError, OSError) as error:
            message = error.errors(include_input=False, include_url=False)[0]["msg"] if isinstance(error, ValidationError) else str(error)
            raise Problem(422, "INVALID_CONTEXT", message) from None
        return result | {"history": context_history(root, kind)}

    @app.get(project + "/wiki")
    def research_wiki(project_id: Key):
        return wiki_cards(project_directory(project_id))

    @app.put(review + "/wiki")
    def log_research_proposal(project_id: Key, review_id: UUID, body: WikiInput):
        saved = repo.details(project_id, str(review_id))["report"] or {}
        return save_card(project_directory(project_id), str(review_id), saved, body.suggestion, body.status, body.notes)

    @app.post(path, status_code=201)
    def create_project(body: NewProject):
        repo.ensure_project(body.project_id, body.name)
        return {"project_id": body.project_id}

    @app.get(project + "/runs")
    def list_runs(project_id: Key, limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0):
        return repo.list_runs(project_id, limit, offset)

    @app.get(project + "/paper")
    def research_paper(project_id: Key, path: str, sha256: str | None = None):
        if not workspace:
            raise Problem(404, "PAPER_NOT_FOUND", "该项目下找不到这份论文")
        pdf = workspace.paper(project_id, path)
        if sha256:
            from hashlib import file_digest
            with pdf.open("rb") as content:
                if file_digest(content, "sha256").hexdigest() != sha256:
                    raise Problem(409, "PAPER_CHANGED", "本地 PDF 已变化，请找回报告引用的版本")
        return FileResponse(pdf, media_type="application/pdf", filename=pdf.name, content_disposition_type="inline")

    @app.post(project + "/literature/search")
    def public_literature_search(project_id: Key, body: LiteratureQuery):
        project_directory(project_id)
        try:
            papers = search_papers(body.query)
        except LiteratureError as error:
            raise Problem(502, "LITERATURE_SEARCH_UNAVAILABLE", str(error)) from None
        profile = current_workspace_profile(project_id)
        briefs = (summarize_papers(papers, settings) if profile.get("allow_external_model")
                  and not profile.get("review_saved_outputs_only") else {})
        for paper in papers:
            abstract = paper.pop("abstract", "")
            paper["brief"] = (abstract_excerpts(abstract) | briefs.get(paper["id"], {})) or None
            paper["abstract_preview"] = abstract if len(abstract) <= 320 else abstract[:320].rsplit(" ", 1)[0] + "…"
        return {"items": papers, "source": "OpenAlex"}

    @app.post(project + "/literature/import")
    def import_public_paper(project_id: Key, body: PublicPaperInput):
        root = project_directory(project_id)
        try:
            source, content = fetch_paper(body.work_id)
        except LiteratureError as error:
            raise Problem(422, "PUBLIC_PAPER_UNAVAILABLE", str(error)) from None
        with workspace.edit_lock():
            try:
                papers = inside(root, root / "papers")
                if papers != root / "papers":
                    raise ValueError("论文目录须位于已连接的项目内")
                target = papers / f"openalex-{body.work_id}-{source['sha256'][:16]}.pdf"
                metadata = source_path(target)
                if target.is_symlink() or metadata.is_symlink():
                    raise ValueError("论文或来源记录的位置已被占用")
                if target.exists():
                    from hashlib import file_digest
                    with target.open("rb") as current:
                        if file_digest(current, "sha256").hexdigest() != source["sha256"]:
                            raise ValueError("同名论文的内容已修改，请保留现有文件并手动导入")
                if metadata.exists():
                    if not paper_source(target, source["sha256"]):
                        raise ValueError("同名论文的来源记录已修改，请保留现有文件并手动导入")
                else:
                    atomic_write(metadata, canonical_json(source))
                if not target.exists():
                    atomic_write(target, content)
                workspace.scan()
            except (OSError, ValueError) as error:
                message = str(error) if isinstance(error, ValueError) else "论文目录暂时无法写入"
                raise Problem(409, "PUBLIC_PAPER_IMPORT_FAILED", message) from None
        return {"path": target.relative_to(root).as_posix(), "title": source["title"]}

    @app.post(project + "/runs")
    def import_run(
        project_id: Key, response: Response, run: Annotated[UploadFile, File()],
        predictions: Annotated[UploadFile | None, File()] = None,
    ):
        uploaded = predictions.file.read(MAX_PREDICTION_BYTES + 1) if predictions else None
        try:
            parsed = read_package(run.file.read(MAX_MANIFEST_BYTES + 1), uploaded)
        except (ValidationError, ValueError) as error:
            message = error.errors(include_input=False, include_url=False)[0]["msg"] if isinstance(error, ValidationError) else str(error)
            raise Problem(422, "INVALID_EXPERIMENT", message) from error
        run_id, inserted = repo.store_run(project_id, parsed, uploaded)
        response.status_code = 201 if inserted else 200
        return {"id": run_id, "run_id": parsed.run_id}

    @app.get(project + "/reviews")
    def list_reviews(project_id: Key, limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0):
        return repo.list_reviews(project_id, limit, offset)

    @app.get(project + "/comparison-readiness")
    def comparison_readiness(project_id: Key, baseline_id: UUID, candidate_id: UUID):
        result = repo.comparison_readiness(project_id, str(baseline_id), str(candidate_id))
        with repo.engine.connect() as conn:
            return result | {"candidate_history": run_history(conn, project_id, str(candidate_id))}

    @app.get(project + "/runs/{run_id}")
    def get_run_record(project_id: Key, run_id: UUID):
        with repo.engine.connect() as conn:
            result = run_record(conn, project_id, str(run_id))
        profile = current_workspace_profile(project_id)
        return result | {"profile_version": profile.get("profile_version"), "default_run": profile.get("baseline_run_id")}

    @app.post(project + "/experiment-history/check")
    def check_experiment_history(project_id: Key, body: HistoryInput):
        with repo.engine.connect() as conn:
            return candidate_history(conn, project_id, str(body.baseline_id), body.candidate_changes)

    @app.get("/api/v1/reviews/{review_id}/location")
    def review_location(review_id: UUID):
        return {"project_id": repo.review_project(str(review_id))}

    @app.post(project + "/reviews")
    def submit(project_id: Key, body: NewReview, response: Response, request: Request):
        if body.paper_path and body.mode != "research":
            raise Problem(422, "PAPER_REQUIRES_RESEARCH", "请选择科研复盘以使用指定论文")
        override = "off" if body.mode == "rules" else None
        owner = researcher(request)
        personal = []
        if owner and workspace and body.mode == "research" and preferences.enabled:
            profile = current_workspace_profile(project_id)
            personal = preferences.shortlist(owner, profile.get("task", "classification"),
                                             semantic=profile.get("allow_external_model", False) and
                                             not profile.get("review_saved_outputs_only", False))
        review_id, created = repo.create_review(project_id, str(body.baseline_id), str(body.candidate_id), override,
                                               research=body.mode == "research", preferences=[p["text"] for p in personal],
                                               preference_owner=digest(str(owner)) if personal else None,
                                               use_project_baseline=body.use_project_baseline,
                                               paper_path=body.paper_path,
                                               saved_output_preference=next((p["text"] for p in personal if p["prefer_saved_outputs"]), None))
        response.status_code = 202 if created else 200
        log.info("Review %s %s", review_id, "queued" if created else "reused")
        return {"review_id": review_id, "created": created}

    @app.post(review + "/feedback")
    def revisit(project_id: Key, review_id: UUID, body: ReviewFeedbackInput, request: Request, response: Response):
        owner = ensure_researcher(request, response)
        feedback = body.model_dump(mode="json", exclude_none=True)
        new_id, created = repo.create_feedback_review(project_id, str(review_id), digest(str(owner)), feedback)
        response.status_code = 202 if created else 200
        return {"review_id": new_id, "created": created}

    @app.get(review)
    def detail(project_id: Key, review_id: UUID, request: Request, response: Response,
               before_event: Annotated[int | None, Query(ge=1)] = None):
        result = repo.details(project_id, str(review_id), before_event)
        diagnosis = (result["report"] or {}).get("research_diagnosis")
        if diagnosis:
            result["training_plan_blocked"] = bool(current_workspace_profile(project_id).get("review_saved_outputs_only"))
            viewer = digest(str(researcher(request)))
            owner = diagnosis.pop("preference_owner", None)
            if owner and owner != viewer:
                diagnosis["preferences"] = []
                diagnosis.pop("preference_usage", None)
            feedback_owner = diagnosis.pop("feedback_owner", None)
            if feedback_owner and feedback_owner != viewer:
                diagnosis.pop("feedback", None)
            if owner or feedback_owner:
                response.headers["Cache-Control"] = "no-store"
        return result

    @app.get(review + "/evidence/{evidence_id}")
    def evidence_detail(project_id: Key, review_id: UUID, evidence_id: Key):
        return repo.get_evidence(project_id, str(review_id), evidence_id)

    plan_route = review + "/validation-plans"

    @app.get(plan_route)
    def validation_plans(project_id: Key, review_id: UUID):
        return validation.list(project_id, str(review_id))

    @app.post(plan_route)
    def save_validation_plan(project_id: Key, review_id: UUID, body: PlanInput):
        with workspace.edit_lock() if workspace else nullcontext():
            if current_workspace_profile(project_id).get("review_saved_outputs_only"):
                raise Problem(409, "PROJECT_REVIEW_ONLY", "当前项目只复核已有结果，暂停创建训练计划")
            return {"plan_id": validation.create(project_id, str(review_id), body)}

    @app.post(plan_route + "/{plan_id}/attempts", status_code=202)
    def attach_validation_run(project_id: Key, review_id: UUID, plan_id: UUID, body: AttemptInput):
        baseline = str(body.baseline_id) if body.baseline_id else None
        return {"review_id": validation.attach(project_id, str(review_id), str(plan_id), str(body.candidate_id), baseline)}

    @app.put(plan_route + "/{plan_id}/attempts/{candidate_id}/verdict", status_code=204)
    def assess_validation(project_id: Key, review_id: UUID, plan_id: UUID, candidate_id: UUID, body: VerdictInput):
        validation.assess(project_id, str(review_id), str(plan_id), str(candidate_id), body)

    @app.get(review + "/markdown")
    def download_markdown(project_id: Key, review_id: UUID):
        review_key = str(review_id)
        published, facts = repo.export_report(project_id, review_key)
        return Response(render_markdown(project_id, review_key, published, facts), media_type="text/markdown",
                        headers={"Content-Disposition": f'attachment; filename="runreview-{review_key}.md"',
                                 "Cache-Control": "no-store"})

    @app.get(review + "/sample-review")
    def sample_review(
        project_id: Key, review_id: UUID, category: Literal["new", "fixed"] = "new",
        offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=30)] = 12,
        label: Annotated[int | None, Query(ge=0)] = None,
        summary_only: bool = False,
    ):
        return repo.sample_review(project_id, str(review_id), category, offset, limit, label, summary_only=summary_only)

    @app.put(review + "/approval")
    def approval(project_id: Key, review_id: UUID, body: Approval):
        return repo.set_approval(project_id, str(review_id), body.status)

    @app.get(project + "/rules")
    def rules(project_id: Key, version: Annotated[int | None, Query(ge=1)] = None):
        return repo.get_rules(project_id, version)

    @app.put(project + "/rules")
    def change_rules(project_id: Key, body: NewRules):
        try:
            return repo.set_rules(project_id, body.expected_version, body.config)
        except ValueError as error:
            raise Problem(422, "INVALID_RULE", str(error)) from error

    @app.get(project + "/schedule")
    def read_schedule(project_id: Key):
        return repo.get_schedule(project_id)

    @app.put(project + "/schedule")
    def configure_schedule(project_id: Key, body: NewSchedule):
        return repo.set_schedule(project_id, str(body.baseline_id), body.interval_seconds)

    return app
