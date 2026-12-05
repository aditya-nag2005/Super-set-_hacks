"""Darwin API server.

    cd backend && uvicorn main:app --reload --port 8000

POST /api/runs                      start a reliability run
GET  /api/runs                      list runs (newest first)
GET  /api/runs/{run_id}             latest aggregate state
GET  /api/runs/{run_id}/events      SSE stream (replays history, then live)
GET  /api/runs/{run_id}/traces/{trace_id}
GET  /api/health
"""

from __future__ import annotations

import json
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ValidationError, field_validator

from config import Settings, get_settings
from documents import MAX_BYTES, MAX_FILES, DocumentError, PolicyDocument, load_documents
from events import SSE_HEARTBEAT, EventBus, bus, format_sse
from orchestrator import ApprovalError, Orchestrator

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("darwin.api")

_REMOTE_URL = re.compile(r"^(https?://|git@|ssh://|file://)")
_BRANCH = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")


class RunRequest(BaseModel):
    repo_url: str | None = None
    branch: str | None = None
    # pause after each set of proposed patches until someone applies them
    require_approval: bool | None = None
    # generate a fresh crash-test suite even if an identical one is cached
    fresh_evals: bool = False

    @field_validator("branch")
    @classmethod
    def _branch_ok(cls, v: str | None) -> str | None:
        if v is not None and (not _BRANCH.match(v) or v.startswith("-") or ".." in v):
            raise ValueError("invalid branch name")
        return v


class ApplyRequest(BaseModel):
    patch_ids: list[str] | None = None
    repair_families: list[str] | None = None
    iteration: int | None = None


class FinishRequest(BaseModel):
    iteration: int | None = None


def create_app(settings: Settings | None = None, orchestrator: Orchestrator | None = None, event_bus: EventBus | None = None) -> FastAPI:
    settings = settings or get_settings()
    event_bus = event_bus or bus
    orch = orchestrator or Orchestrator(settings, event_bus)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        Path(settings.work_dir).mkdir(parents=True, exist_ok=True)
        log.info(
            "Darwin ready: eval_backend=%s llm=%s github_mode=%s work_dir=%s",
            orch.evaluation.backend_name,
            settings.llm_provider,
            settings.github_mode,
            settings.work_dir,
        )
        yield
        await orch.shutdown()

    # FastAPI's built-in OpenTelemetry middleware activates whenever a global provider
    # exists and is incompatible with some opentelemetry-api releases; Darwin does
    # not use it, so keep it off explicitly.
    try:
        app = FastAPI(title="Darwin", version="0.1.0", lifespan=lifespan, telemetry={"tracing": False, "metrics": False, "logs": False})
    except TypeError:  # older FastAPI without the telemetry option
        app = FastAPI(title="Darwin", version="0.1.0", lifespan=lifespan)
    app.state.orchestrator = orch
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["*"],
    )

    @app.get("/api/health")
    async def health() -> dict:
        return {
            "ok": True,
            "eval_backend": orch.evaluation.backend_name,
            "eval_isolation": settings.eval_isolation,
            "llm_provider": settings.llm_provider,
            "llm_model": settings.llm_model if settings.llm_provider == "anthropic" else None,
            "github_mode": settings.github_mode,
            "require_approval": settings.require_approval,
            "accepts_documents": True,
            "active_runs": orch.active_runs(),
        }

    @app.post("/api/runs")
    async def start_run(request: Request) -> dict:
        """JSON {repo_url, branch, require_approval, fresh_evals}, or multipart/form-data with the same
        fields plus repeated `documents` files (PDF, DOCX, MD, TXT)."""
        docs: list[PolicyDocument] = []
        try:
            if request.headers.get("content-type", "").startswith("multipart/form-data"):
                form = await request.form(max_files=MAX_FILES + 1, max_fields=20)
                fields: dict = {k: v for k, v in form.items() if isinstance(v, str) and k in ("repo_url", "branch", "require_approval", "fresh_evals")}
                for flag in ("require_approval", "fresh_evals"):
                    if flag in fields:
                        fields[flag] = fields[flag].strip().lower() in ("1", "true", "yes", "on")
                req = RunRequest.model_validate({k: v for k, v in fields.items() if v != ""})
                uploads = [f for f in form.getlist("documents") if not isinstance(f, str)]
                docs = load_documents([(u.filename or "document", await u.read(MAX_BYTES + 1)) for u in uploads])
            else:
                body = await request.body()
                req = RunRequest.model_validate_json(body) if body.strip() else RunRequest()
        except ValidationError as exc:
            raise RequestValidationError(exc.errors(include_url=False, include_context=False)) from exc
        except DocumentError as exc:
            raise HTTPException(422, str(exc)) from exc
        repo_url = (req.repo_url or settings.default_repo_url or "").strip()
        branch = (req.branch or settings.default_branch).strip()
        if not repo_url:
            raise HTTPException(422, "repo_url is required (or set DARWIN_DEFAULT_REPO_URL)")
        if not _REMOTE_URL.match(repo_url):
            path = Path(repo_url).expanduser()
            is_bare = (path / "HEAD").is_file() and (path / "objects").is_dir()
            if not ((path / ".git").exists() or is_bare):
                raise HTTPException(422, f"repo_url must be a git URL or a local git repository path: {repo_url}")
        if orch.active_runs() >= settings.max_concurrent_runs:
            raise HTTPException(429, f"{settings.max_concurrent_runs} runs already active; try again when one finishes")
        state = orch.create_run(repo_url, branch, require_approval=req.require_approval, documents=docs, fresh_evals=req.fresh_evals)
        orch.start(state)
        return {"run_id": state.run_id, "status": "started", "require_approval": state.require_approval, "documents": state.documents}

    @app.post("/api/runs/{run_id}/apply")
    async def apply_changes(run_id: str, req: ApplyRequest) -> dict:
        """Apply the selected proposed patches; the run then validates and continues."""
        try:
            return orch.submit_decision(run_id, action="apply", patch_ids=req.patch_ids, repair_families=req.repair_families, iteration=req.iteration)
        except ApprovalError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.post("/api/runs/{run_id}/finish")
    async def finish_run(run_id: str, req: FinishRequest | None = None) -> dict:
        """Stop iterating; a PR is opened only if the last accepted state was approved."""
        try:
            return orch.submit_decision(run_id, action="finish", iteration=req.iteration if req else None)
        except ApprovalError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/runs")
    async def list_runs() -> list[dict]:
        rows = sorted(orch.runs.values(), key=lambda r: r.created_at, reverse=True)
        return [
            {
                "run_id": r.run_id,
                "status": r.status,
                "repo_url": r.repo_url,
                "branch": r.branch,
                "created_at": r.created_at,
                "outcome": r.outcome,
                "pr_url": r.pr_url,
            }
            for r in rows
        ]

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str) -> dict:
        state = orch.runs.get(run_id)
        if state is None:
            raise HTTPException(404, f"unknown run {run_id}")
        return state.public()

    @app.get("/api/runs/{run_id}/scenarios")
    async def get_scenarios(run_id: str) -> list[dict]:
        """The visible eval set this run generated (held-out evals are never listed)."""
        state = orch.runs.get(run_id)
        if state is None:
            raise HTTPException(404, f"unknown run {run_id}")
        path = Path(settings.work_dir) / run_id / "scenarios.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []

    @app.get("/api/runs/{run_id}/traces/{trace_id}")
    async def get_trace(run_id: str, trace_id: str) -> dict:
        trace = orch.traces.get(run_id, {}).get(trace_id)
        if trace is None:
            raise HTTPException(404, f"unknown trace {trace_id}")
        return trace

    @app.get("/api/runs/{run_id}/events")
    async def stream_events(run_id: str, request: Request, last_event_id: int | None = None):
        if run_id not in orch.runs:
            raise HTTPException(404, f"unknown run {run_id}")
        header = request.headers.get("last-event-id")
        start = last_event_id if last_event_id is not None else (int(header) if header and header.isdigit() else 0)
        if event_bus.is_closed(run_id) and start >= len(event_bus.history(run_id)):
            # A browser EventSource reconnects after the stream ends; 204 tells it to stop.
            return Response(status_code=204)

        async def gen():
            yield "retry: 2000\n\n"
            async for item in event_bus.subscribe(run_id, start, heartbeat_s=settings.sse_heartbeat_s):
                if await request.is_disconnected():
                    break
                if item is None:
                    yield SSE_HEARTBEAT
                else:
                    seq, event = item
                    yield format_sse(seq, event)

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    return app


app = create_app()
