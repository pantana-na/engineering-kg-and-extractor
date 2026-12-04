"""Unified FastAPI Server (`okf-engineering-workbench`) for Cloud Run.

Consolidates both OKF Extractor Studio and OKF Spanner Graph-RAG Query Workbench into a single
Cloud Run service with:
  - Tabbed Zero-Build Vanilla ES Modules SPA at `/`
  - Selectable Gemini 4 Models (`/api/models`: Carbon default for Extractor, Hydrogen default for Query, Argon, Neon)
  - High-Scale Extractor Explorer (`_manifest.json` TTL cache + server-side pagination & search)
  - Parameterized Cloud Run Job Dispatcher (`/api/jobs/run` -> `okf-pipeline-job`, `JOB_MODE=extract|sync|extract_and_sync`)
  - Deterministic HITL Gate (`X-Confirm-Purge: CONFIRMED` + `X-Idempotency-Key`) for destructive Spanner Purge
  - Lazy Two-Tier Spanner Hierarchy (`/api/spanner/hierarchy/summary` & `/items`) + Parallel Concept Dossier (`asyncio.gather`)
  - Real-Time SSE Streaming Query Endpoint (`POST /api/query/chat/stream` with `X-Accel-Buffering: no`)
  - Pattern 1B Direct Cloud Run IAP Cryptographic JWT Verification Middleware & Rate Limiting

Implements SPEC-20261120-UNIFIED-WORKBENCH-V2.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.adk.agents import Agent
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.runners import InMemoryRunner, Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel, Field

load_dotenv(override=False)

from extracter_agent.agent.classifier import CognitiveClassifier
from extracter_agent.agent.guardrails import (
    SecurityGuardrailError,
    before_agent_callback,
    check_prompt_security,
)
from extracter_agent.agent.orchestrator import (
    EXTRACTER_FALLBACK_MODEL,
    EXTRACTER_FALLBACK_THINKING_LEVEL,
    create_extracter_agent,
    get_extracter_max_llm_calls,
    is_deadline_exceeded_error,
)
from extracter_agent.config import get_config as get_extracter_config
from extracter_agent.deploy_config import get_safe_cloud_run_posture
from extracter_agent.models.intent import IntentCategory
from extracter_agent.okf.indexer import generate_bundle_indexes
from extracter_agent.pdf.processor import (
    build_pdf_slice_prompt,
    compute_pdf_page_slices,
    get_extracter_slice_max_pages,
    get_pdf_metadata,
    get_raw_mime_type,
    is_supported_raw_file,
    multimodal_execution_context,
)
from extracter_agent.tools.okf_tools import inspect_existing_okf_concept_tool
from extracter_agent.tools.pdf_tools import (
    _download_pdf_from_gcs,
    find_raw_documents_tool,
    process_raw_pdf_tool,
)
from extracter_agent.web_server import (
    ALLOWED_RAW_SUBFOLDERS,
    ensure_bundle_seeded,
    list_all_okf_files,
    list_all_raw_pdfs,
    resolve_pdf_source_links,
    sync_bundle_from_gcs,
)
from query_agent.guardrails import (
    QuerySecurityGuardrailError,
    check_query_prompt_security,
    query_agent_after_model_callback,
    query_agent_after_tool_callback,
    query_agent_before_callback,
    query_agent_before_model_callback,
)
from query_agent.orchestrator import QUERY_ORCHESTRATOR_INSTRUCTIONS
from query_agent.spanner.repository import SpannerGraphRepository
from query_agent.tools.spanner_rag_tools import (
    execute_multistage_risk_and_hazop_query,
    hybrid_search_okf_spanner,
    lookup_entity_and_parameters,
    read_full_okf_concept_from_spanner,
    set_active_spanner_repository,
    sync_or_inspect_knowledge_catalog,
    trace_data_lineage_and_conflicts,
    traverse_equipment_connectivity_graph,
)
from query_agent.web_server import (
    PRE_BUILT_PROMPTS,
    TOOL_DESCRIPTIONS,
    _extract_referenced_tags,
    _fetch_catalog_payload,
    _summarize_tool_output,
    compute_telemetry_totals,
)
from unified_web.jobs import JOB_DISPATCHER, PipelineJobDispatcher, UpstreamJobServiceError
from unified_web.manifest import MANIFEST_STORE, BundleManifestStore
from unified_web.models import (
    GEMINI_MODEL_CATALOG,
    TWIN_FALLBACK_MODEL,
    TWIN_FALLBACK_THINKING_LEVEL,
    ModelCatalogResponse,
    PipelineJobRequest,
    get_allowed_gemini_models,
    get_default_extracter_model,
    get_default_query_model,
    get_default_twin_model,
    get_twin_thinking_level,
    validate_gemini_model,
)
from unified_web.security import (
    IDEMPOTENCY_HEADER,
    PURGE_CONFIRM_HEADER,
    SlidingWindowRateLimiter,
    enforce_purge_hitl_gate,
    resolve_request_principal,
)
from unified_web.twin.engine import DigitalTwinEngine
from unified_web.twin.models import (
    ALLOWED_FAULT_SCENARIOS,
    AlarmAckRequest,
    DataSourceMode,
    FaultScenarioRequest,
    TwinDiagnoseRequest,
    TwinRuleUpdateRequest,
    WhatIfIsolationRequest,
)

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
STATIC_DIR = PACKAGE_DIR / "static"

_FOCUS_TAG_SAFE_RE = re.compile(r"^[A-Za-z0-9_./:\- ()]{1,128}$")


class OkfGcsHydrationError(RuntimeError):
    """Raised when an on-demand OKF Markdown fetch from GCS fails due to upstream outage."""


def _validate_okf_concept_id(concept_id: str, bundle_dir: Path) -> tuple[str, Path]:
    """Validate and resolve a concept_id strictly inside bundle_dir (anti-path-traversal)."""
    raw = (concept_id or "").strip()
    if (
        not raw
        or ".." in raw
        or raw.startswith("/")
        or "\\" in raw
        or "\x00" in raw
        or any(ord(ch) < 32 for ch in raw)
    ):
        raise ValueError("Invalid concept_id.")
    clean_id = raw.removesuffix(".md").strip("/")
    if not clean_id or ".." in clean_id.split("/"):
        raise ValueError("Invalid concept_id.")
    bundle_root = bundle_dir.resolve()
    target_md = (bundle_root / f"{clean_id}.md").resolve()
    if not target_md.is_relative_to(bundle_root):
        raise ValueError("Invalid concept_id path traversal.")
    return clean_id, target_md


def _download_okf_md_from_gcs(concept_id: str, bundle_dir: Path) -> Path | None:
    """Fetch a single missing OKF `.md` concept from GCS on-demand and cache it atomically.

    Returns:
      - Path to the hydrated local `.md` file if found in GCS
      - None if the blob does not exist in GCS (caller returns 404)
    Raises:
      - ValueError on invalid/traversal concept_id
      - OkfGcsHydrationError on transient GCS network/permission failures (caller returns 503)
    """
    clean_id, target_md = _validate_okf_concept_id(concept_id, bundle_dir)
    cfg = get_extracter_config()
    if not cfg.use_gcs_storage or not cfg.destination_gcs_bucket:
        return None

    t0 = time.monotonic()
    prefix = cfg.destination_gcs_prefix.strip("/")
    blob_name = f"{prefix}/{clean_id}.md" if prefix else f"{clean_id}.md"
    try:
        from google.cloud import storage

        client = storage.Client(project=cfg.google_cloud_project)
        bucket = client.bucket(cfg.destination_gcs_bucket)
        blob = bucket.blob(blob_name)
        if not blob.exists(timeout=15):
            return None

        target_md.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".tmp_okf_", suffix=".tmp", dir=str(target_md.parent)
        )
        os.close(fd)
        try:
            blob.download_to_filename(tmp_name, timeout=15)
            os.replace(tmp_name, target_md)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        logger.info(
            "okf_md_gcs_fallback concept_id=%s elapsed_ms=%d bucket=%s",
            clean_id,
            elapsed_ms,
            cfg.destination_gcs_bucket,
        )
        return target_md
    except Exception as exc:
        logger.warning("okf_md_gcs_error concept_id=%s error=%s", clean_id, exc)
        raise OkfGcsHydrationError(
            f"GCS unavailable while hydrating OKF concept '{clean_id}': {exc}"
        ) from exc


class BoundedTTLCache:
    """Thread-safe bounded LRU cache with TTL expiration for Spanner read acceleration."""

    def __init__(self, *, max_size: int = 256, ttl_seconds: float = 60.0) -> None:
        self.max_size = max(1, int(max_size))
        self.ttl_seconds = float(ttl_seconds)
        self._lock = threading.Lock()
        self._store: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get(self, key: Any) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            ts, val = entry
            if (now - ts) >= self.ttl_seconds:
                self._store.pop(key, None)
                return None
            self._store.move_to_end(key)
            return val

    def set(self, key: Any, value: Any) -> None:
        now = time.monotonic()
        with self._lock:
            self._store[key] = (now, value)
            self._store.move_to_end(key)
            while len(self._store) > self.max_size:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


class UnifiedExtractRequest(BaseModel):
    """Request schema for interactive single-doc extraction or Extractor chat."""

    prompt: str = Field(default="")
    mode: str = Field(default="auto")
    target_equipment: str | None = Field(default=None)
    target_pdf: str | None = Field(default=None)
    concept_id: str = Field(default="")
    subfolder: str = Field(default="data_sheets")
    pdf_filename: str = Field(default="")
    model: str | None = Field(default=None, description="Allowlisted Gemini 4 model (default: gemini-4-carbon)")
    invoke_vertex_llm: bool = Field(default=True)
    async_job: bool = Field(default=False)
    sync_to_spanner: bool = Field(
        default=False,
        description="When True, export updated OKF bundle to GCS and sync to Cloud Spanner after extraction.",
    )
    sync_mode: str = Field(
        default="INCREMENTAL",
        description="Spanner sync mode for interactive Extract + Sync (INCREMENTAL or FULL_MIRROR).",
    )


class UnifiedQueryChatRequest(BaseModel):
    """Request schema for Knowledge Graph & Query chat (polling & SSE streaming)."""

    question: str = Field(..., min_length=1)
    session_id: str | None = Field(default=None)
    focus_tag: str | None = Field(default=None)
    category: str | None = Field(default=None)
    model: str | None = Field(default=None, description="Allowlisted Gemini 4 model (default: gemini-4-hydrogen)")


class UnifiedWorkbenchState:
    """Isolated runtime state container (cleanly injectable for tests & multi-app instances)."""

    def __init__(
        self,
        *,
        repo: SpannerGraphRepository | None = None,
        manifest_store: BundleManifestStore | None = None,
        job_dispatcher: PipelineJobDispatcher | None = None,
    ) -> None:
        self._repo = repo
        self.manifest_store = manifest_store or MANIFEST_STORE
        self.job_dispatcher = job_dispatcher or JOB_DISPATCHER
        self.session_service = InMemorySessionService()
        self.sessions_meta: dict[str, dict[str, Any]] = {}
        self.extract_jobs: dict[str, dict[str, Any]] = {}
        self._extract_jobs_lock = threading.Lock()
        self.query_jobs: dict[str, dict[str, Any]] = {}
        self.hierarchy_cache = BoundedTTLCache(max_size=16, ttl_seconds=45.0)
        self.concept_cache = BoundedTTLCache(max_size=256, ttl_seconds=60.0)
        self.graph_cache = BoundedTTLCache(max_size=128, ttl_seconds=60.0)
        self.catalog_cache = BoundedTTLCache(max_size=4, ttl_seconds=60.0)
        self.jobs_rate_limiter = SlidingWindowRateLimiter(
            max_requests=int(os.getenv("RATE_LIMIT_JOBS_PER_MIN", "10")),
            window_seconds=60.0,
        )
        self.query_rate_limiter = SlidingWindowRateLimiter(
            max_requests=int(os.getenv("RATE_LIMIT_QUERY_PER_MIN", "60")),
            window_seconds=60.0,
        )
        self._last_invalidated_sync_id: str = ""
        self._twin_engine: DigitalTwinEngine | None = None

    def get_repo(self) -> SpannerGraphRepository:
        if self._repo is None:
            use_in_memory = os.environ.get("QUERY_WEB_USE_IN_MEMORY", "false").lower() in ("true", "1", "yes")
            self._repo = SpannerGraphRepository(use_in_memory=use_in_memory)
            set_active_spanner_repository(self._repo)
        return self._repo

    def get_twin_engine(self) -> DigitalTwinEngine:
        if self._twin_engine is None:
            self._twin_engine = DigitalTwinEngine(self.get_repo())
        return self._twin_engine

    def invalidate_spanner_caches(self) -> None:
        self.hierarchy_cache.clear()
        self.concept_cache.clear()
        self.graph_cache.clear()
        self.catalog_cache.clear()
        if self._twin_engine is not None:
            self._twin_engine.invalidate_grounding()


def _create_instrumented_query_agent(
    *,
    model_name: str,
    wrap_tool: Any,
    thinking_level: str | None = None,
) -> Agent:
    from google.adk.models.google_llm import Gemini

    http_timeout_ms = int(os.getenv("QUERY_LLM_HTTP_TIMEOUT_MS", "120000"))
    resolved_thinking = (
        (thinking_level or os.getenv("QUERY_THINKING_LEVEL", "MEDIUM")).strip().upper() or "MEDIUM"
    )
    retry_opts = types.HttpRetryOptions(
        attempts=2,
        initial_delay=2.0,
        exp_base=2.0,
        http_status_codes=[429, 500, 502, 503, 504],
    )
    http_opts = types.HttpOptions(
        timeout=http_timeout_ms,
        retry_options=retry_opts,
    )
    use_vertex = (
        os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("true", "1")
        or os.getenv("GOOGLE_GENAI_USE_ENTERPRISE", "").lower() in ("true", "1")
    )
    gemini_loc = os.getenv("GEMINI_LOCATION", "global")
    client_kwargs: dict[str, Any] = {"http_options": http_opts}
    if use_vertex:
        client_kwargs["location"] = gemini_loc
    llm_model = Gemini(
        model=model_name,
        retry_options=retry_opts,
        client_kwargs=client_kwargs,
    )
    return Agent(
        name="okf_spanner_query_agent_v2",
        model=llm_model,
        generate_content_config=types.GenerateContentConfig(
            thinking_config=types.ThinkingConfig(thinking_level=resolved_thinking),
        ),
        description="Unified OKF Spanner Graph-RAG & Data Lineage Query Agent (v2)",
        instruction=QUERY_ORCHESTRATOR_INSTRUCTIONS,
        tools=[
            wrap_tool(lookup_entity_and_parameters),
            wrap_tool(traverse_equipment_connectivity_graph),
            wrap_tool(trace_data_lineage_and_conflicts),
            wrap_tool(hybrid_search_okf_spanner),
            wrap_tool(read_full_okf_concept_from_spanner),
            wrap_tool(execute_multistage_risk_and_hazop_query),
            wrap_tool(sync_or_inspect_knowledge_catalog),
        ],
        before_agent_callback=query_agent_before_callback,
        before_model_callback=query_agent_before_model_callback,
        after_tool_callback=query_agent_after_tool_callback,
        after_model_callback=query_agent_after_model_callback,
    )


def create_unified_app(
    *,
    repo: SpannerGraphRepository | None = None,
    manifest_store: BundleManifestStore | None = None,
    job_dispatcher: PipelineJobDispatcher | None = None,
    iap_verifier: Any = None,
) -> FastAPI:
    """Create the unified FastAPI application for `okf-engineering-workbench`."""
    state = UnifiedWorkbenchState(
        repo=repo,
        manifest_store=manifest_store,
        job_dispatcher=job_dispatcher,
    )
    if repo is not None:
        set_active_spanner_repository(repo)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        cfg = get_extracter_config()
        if cfg.use_gcs_storage and not os.getenv("PYTEST_CURRENT_TEST"):
            def _background_warmup_okf_bundle() -> None:
                t0 = time.monotonic()
                try:
                    res = sync_bundle_from_gcs(force=False)
                    logger.info(
                        "okf_warmup_complete downloaded=%s remote=%s elapsed_ms=%d",
                        res.get("downloaded_count", 0),
                        res.get("remote_md_count", 0),
                        int((time.monotonic() - t0) * 1000),
                    )
                except Exception as exc:
                    logger.debug("Non-blocking OKF background warmup skipped: %s", exc)

            threading.Thread(
                target=_background_warmup_okf_bundle,
                name="okf-gcs-warmup",
                daemon=True,
            ).start()
        yield

    app = FastAPI(
        title="OKF Engineering Knowledge Workbench v2",
        version="2.0.0",
        description=(
            "Unified Tabbed Workbench combining OKF Extractor Studio, Parameterized Cloud Run Pipeline Jobs, "
            "Selectable Gemini 4 Models, and High-Scale Cloud Spanner Graph-RAG & Lineage Retrieval."
        ),
        lifespan=_lifespan,
    )
    app.state.workbench = state

    @app.middleware("http")
    async def security_and_cache_middleware(request: Request, call_next: Any) -> Any:
        path = request.url.path
        if path not in ("/healthz", "/api/healthz", "/favicon.ico") and not path.startswith("/static/"):
            try:
                principal = resolve_request_principal(request, verifier=iap_verifier)
                request.state.principal = principal
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        response = await call_next(request)
        if path in ("/", "/demo") or path.startswith("/static/") or path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="unified_static")

    # ==========================================================================
    # Shell, Health & Model Catalog
    # ==========================================================================

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/demo", response_class=HTMLResponse, include_in_schema=False)
    async def serve_unified_shell() -> HTMLResponse:
        index_path = STATIC_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="Unified Workbench index.html not found.")
        return HTMLResponse(
            content=index_path.read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )

    @app.get("/favicon.ico", include_in_schema=False)
    async def serve_favicon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#38bdf8">'
            '<path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5"/></svg>'
        )
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/healthz", response_class=JSONResponse)
    @app.get("/api/healthz", response_class=JSONResponse)
    async def healthz() -> dict[str, Any]:
        cfg = get_extracter_config()
        repo_inst = state.get_repo()
        return {
            "status": "healthy",
            "service": os.getenv("UNIFIED_WEB_SERVICE_NAME", "okf-engineering-workbench"),
            "version": "2.0.0",
            "project_id": cfg.google_cloud_project,
            "region": cfg.google_cloud_location,
            "defaults": {
                "extractor": get_default_extracter_model(),
                "query": get_default_query_model(),
                "twin": get_default_twin_model(),
            },
            "spanner_instance": repo_inst.instance_id,
            "spanner_database": repo_inst.database_id,
            "spanner_embedding_mode": repo_inst.native_embedding_mode,
            "gcs_bucket": f"gs://{cfg.destination_gcs_bucket}",
            "pipeline_job_name": state.job_dispatcher._get_job_name(),
            "digital_twin": state.get_twin_engine().get_health_summary(),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    @app.get("/api/models", response_model=ModelCatalogResponse)
    async def get_model_catalog() -> ModelCatalogResponse:
        allowed_ids = set(get_allowed_gemini_models())
        models = [m for m in GEMINI_MODEL_CATALOG if m["id"] in allowed_ids]
        return ModelCatalogResponse(
            allowed_models=models,
            defaults={
                "extractor": get_default_extracter_model(),
                "query": get_default_query_model(),
                "twin": get_default_twin_model(),
            },
            location=os.getenv("GEMINI_LOCATION", "global"),
        )

    @app.get("/api/status", response_class=JSONResponse)
    @app.get("/api/demo/status", response_class=JSONResponse)
    async def get_unified_status(request: Request) -> dict[str, Any]:
        cfg = get_extracter_config()
        repo_inst = state.get_repo()
        manifest = await asyncio.to_thread(state.manifest_store.get_manifest, force_refresh=False)
        principal = getattr(request.state, "principal", None)
        return {
            "status": "online",
            "service": os.getenv("UNIFIED_WEB_SERVICE_NAME", "okf-engineering-workbench"),
            "version": "2.0.0",
            "project_id": cfg.google_cloud_project,
            "region": cfg.google_cloud_location,
            "gemini_location": cfg.gemini_location,
            "gemini_model": get_default_extracter_model(),
            "models": {
                "allowed": list(get_allowed_gemini_models()),
                "extractor_default": get_default_extracter_model(),
                "query_default": get_default_query_model(),
            },
            "cloud_run_posture": get_safe_cloud_run_posture("EXTRACTER_WEB"),
            "principal": principal.email if principal else "local-dev",
            "gcs_bucket": f"gs://{cfg.destination_gcs_bucket}",
            "gcs_raw_prefix": cfg.source_gcs_raw_prefix,
            "gcs_prefix": cfg.destination_gcs_prefix,
            "use_gcs_storage": cfg.use_gcs_storage,
            "sync_version": manifest.get("sync_version", ""),
            "raw_pdf_count": manifest.get("raw_pdf_count", 0),
            "raw_subfolders": manifest.get("raw_subfolders", {}),
            "okf_file_count": manifest.get("okf_file_count", 0),
            "okf_categories": manifest.get("okf_categories", {}),
            "conflict_count": manifest.get("conflict_count", 0),
            "spanner_instance": repo_inst.instance_id,
            "spanner_database": repo_inst.database_id,
            "spanner_graph": "OkfKnowledgeGraph",
            "spanner_embedding_mode": repo_inst.native_embedding_mode,
            "pipeline_job": {
                "job_name": state.job_dispatcher._get_job_name(),
                "backend": state.job_dispatcher._get_execution_backend(),
                "modes": ["extract", "sync", "extract_and_sync"],
            },
            "pre_built_prompts": PRE_BUILT_PROMPTS,
            "tool_registry": [{"name": k, "description": v} for k, v in TOOL_DESCRIPTIONS.items()],
        }

    # ==========================================================================
    # Tab 1: Extractor Studio (Paginated _manifest.json Explorer & Single Extract)
    # ==========================================================================

    @app.get("/api/files", response_class=JSONResponse)
    @app.get("/api/extractor/files", response_class=JSONResponse)
    async def get_paginated_files(
        kind: str = Query(default="all", pattern="^(all|raw|okf)$"),
        q: str = Query(default=""),
        subfolder: str = Query(default=""),
        category: str = Query(default=""),
        conflicts_only: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        since_version: str = Query(default=""),
        force_gcs: bool = Query(default=False),
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            state.manifest_store.query_paginated_files,
            kind=kind,
            q=q,
            subfolder=subfolder,
            category=category,
            conflicts_only=conflicts_only,
            limit=limit,
            offset=offset,
            since_version=since_version,
            force_gcs=force_gcs,
        )

    @app.get("/api/raw-pdf/metadata", response_class=JSONResponse)
    async def get_raw_document_metadata(
        subfolder: str = Query(..., min_length=1),
        filename: str = Query(..., min_length=1),
    ) -> dict[str, Any]:
        """Return lightweight document metadata (page_count, Map-Reduce slice estimate, batch recommendation)."""
        if subfolder not in ALLOWED_RAW_SUBFOLDERS:
            raise HTTPException(status_code=400, detail="Invalid raw document subfolder.")
        if ".." in filename or filename.startswith("/") or "\\" in filename or "\x00" in filename:
            raise HTTPException(status_code=400, detail="Invalid filename path.")
        if not is_supported_raw_file(filename):
            raise HTTPException(status_code=400, detail="Unsupported raw document format.")

        cfg = get_extracter_config()
        raw_dir = cfg.reference_raw_dir
        if not raw_dir.is_absolute():
            raw_dir = (REPO_ROOT / raw_dir).resolve()
        target = (raw_dir / subfolder / filename).resolve()
        if not target.is_relative_to(raw_dir.resolve()):
            raise HTTPException(status_code=400, detail="Invalid filename path.")

        if not target.is_file() and cfg.use_gcs_storage:
            downloaded = await asyncio.to_thread(
                _download_pdf_from_gcs, pdf_filename=filename, subfolder=subfolder
            )
            downloaded_path = downloaded[0] if isinstance(downloaded, tuple) else downloaded
            if downloaded_path and downloaded_path.is_file():
                target = downloaded_path

        if not target.is_file() or not is_supported_raw_file(target):
            raise HTTPException(status_code=404, detail="Raw document not found.")

        meta = await asyncio.to_thread(get_pdf_metadata, target)
        page_count = int(meta.get("page_count") or 0)
        slice_size = get_extracter_slice_max_pages()
        slices = compute_pdf_page_slices(page_count, slice_size) if target.suffix.lower() == ".pdf" else []
        batch_threshold = int(os.getenv("EXTRACTER_BATCH_RECOMMEND_PAGES", "40"))
        return {
            "status": "success",
            "subfolder": subfolder,
            "file_name": target.name,
            "page_count": page_count,
            "file_size_bytes": int(meta.get("file_size_bytes") or 0),
            "slice_size": slice_size,
            "slice_count": len(slices),
            "will_use_map_reduce": len(slices) > 1,
            "recommend_batch": bool(target.suffix.lower() == ".pdf" and page_count > batch_threshold),
            "batch_recommend_threshold_pages": batch_threshold,
        }

    @app.get("/api/raw-pdf/{subfolder}/{filename:path}")
    @app.get("/api/demo/raw-pdf/{subfolder}/{filename:path}")
    async def stream_raw_document(subfolder: str, filename: str) -> FileResponse:
        if subfolder not in ALLOWED_RAW_SUBFOLDERS:
            raise HTTPException(status_code=400, detail="Invalid raw document subfolder.")
        if ".." in filename or filename.startswith("/") or "\\" in filename or "\x00" in filename:
            raise HTTPException(status_code=400, detail="Invalid filename path.")
        if not is_supported_raw_file(filename):
            raise HTTPException(status_code=400, detail="Unsupported raw document format.")

        cfg = get_extracter_config()
        raw_dir = cfg.reference_raw_dir
        if not raw_dir.is_absolute():
            raw_dir = (REPO_ROOT / raw_dir).resolve()
        target = (raw_dir / subfolder / filename).resolve()
        if not target.is_relative_to(raw_dir.resolve()):
            raise HTTPException(status_code=400, detail="Invalid filename path.")

        if not target.is_file() and cfg.use_gcs_storage:
            downloaded = await asyncio.to_thread(
                _download_pdf_from_gcs, pdf_filename=filename, subfolder=subfolder
            )
            downloaded_path = downloaded[0] if isinstance(downloaded, tuple) else downloaded
            if downloaded_path and downloaded_path.is_file():
                target = downloaded_path

        if not target.is_file() or not is_supported_raw_file(target):
            raise HTTPException(status_code=404, detail="Raw document not found.")

        return FileResponse(
            path=str(target),
            media_type=get_raw_mime_type(target),
            headers={"Content-Disposition": f'inline; filename="{target.name}"'},
        )

    @app.post("/api/raw-docs/upload", status_code=201, response_class=JSONResponse)
    async def upload_raw_document_endpoint(
        request: Request,
        file: UploadFile = File(...),
        subfolder: str = Form(...),
        overwrite: bool = Form(default=False),
    ) -> dict[str, Any]:
        """Upload a raw engineering document directly into GCS (or local raw dir when offline) & refresh manifest."""
        principal = getattr(request.state, "principal", None)
        principal_email = principal.email if principal else "local-dev"
        state.jobs_rate_limiter.check(principal_email)

        clean_sub = (subfolder or "").strip().lower()
        if clean_sub not in ALLOWED_RAW_SUBFOLDERS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid document type '{subfolder}'. Allowed: {', '.join(ALLOWED_RAW_SUBFOLDERS)}.",
            )

        raw_filename = (file.filename or "").strip()
        if not raw_filename or ".." in raw_filename or "/" in raw_filename or "\\" in raw_filename or "\x00" in raw_filename:
            raise HTTPException(status_code=400, detail="Invalid filename (must not contain path separators or '..').")

        safe_name = Path(raw_filename).name.strip()
        if not safe_name or len(safe_name) > 200 or any(ord(ch) < 32 for ch in safe_name):
            raise HTTPException(status_code=400, detail="Invalid filename characters or length.")
        if not is_supported_raw_file(safe_name):
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file format for '{safe_name}'. Supported: PDF, DOCX, XLSX, PPTX, PNG, JPG, TIF, WEBP.",
            )

        max_bytes = int(os.getenv("MAX_RAW_UPLOAD_BYTES", str(50 * 1024 * 1024)))
        content = await file.read(max_bytes + 1)
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        if len(content) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
            )

        cfg = get_extracter_config()
        mime_type = get_raw_mime_type(safe_name)
        rel_path = f"{clean_sub}/{safe_name}"

        def _persist_upload() -> dict[str, Any]:
            if cfg.use_gcs_storage:
                from google.cloud import storage

                client = storage.Client(project=cfg.google_cloud_project)
                bucket = client.bucket(cfg.destination_gcs_bucket)
                raw_prefix = cfg.source_gcs_raw_prefix.strip("/")
                blob_path = f"{raw_prefix}/{clean_sub}/{safe_name}"
                blob = bucket.blob(blob_path)
                if blob.exists() and not overwrite:
                    raise FileExistsError(
                        f"'{rel_path}' already exists in GCS. Check 'Overwrite existing file' to replace it."
                    )
                blob.metadata = {
                    "uploaded_by": principal_email,
                    "doc_type": clean_sub,
                    "uploaded_at": datetime.now(timezone.utc).isoformat(),
                }
                blob.upload_from_string(content, content_type=mime_type)
                storage_uri = f"gs://{cfg.destination_gcs_bucket}/{blob_path}"
            else:
                raw_dir = cfg.reference_raw_dir
                if not raw_dir.is_absolute():
                    raw_dir = (REPO_ROOT / raw_dir).resolve()
                dest_dir = (raw_dir / clean_sub).resolve()
                if not dest_dir.is_relative_to(raw_dir.resolve()):
                    raise ValueError("Invalid target directory.")
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest_file = (dest_dir / safe_name).resolve()
                if not dest_file.is_relative_to(dest_dir):
                    raise ValueError("Invalid destination file path.")
                if dest_file.exists() and not overwrite:
                    raise FileExistsError(
                        f"'{rel_path}' already exists. Check 'Overwrite existing file' to replace it."
                    )
                dest_file.write_bytes(content)
                storage_uri = str(dest_file)

            state.manifest_store.invalidate()
            manifest = state.manifest_store.rebuild_manifest(
                force_gcs=False,
                persist_to_gcs=bool(cfg.use_gcs_storage),
            )
            return {"storage_uri": storage_uri, "manifest": manifest}

        try:
            res = await asyncio.to_thread(_persist_upload)
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("Raw document upload failed for %s: %s", rel_path, exc)
            return JSONResponse(
                status_code=503,
                content={
                    "status": "UPSTREAM_UNAVAILABLE_DEGRADED",
                    "component": "gcs_storage",
                    "retryable": True,
                    "detail": f"Raw document upload failed: {exc}",
                },
            )  # type: ignore[return-value]

        manifest = res["manifest"]
        logger.info(
            "Uploaded raw document %s (%d bytes) to %s by %s",
            rel_path,
            len(content),
            res["storage_uri"],
            principal_email,
        )
        return {
            "status": "success",
            "subfolder": clean_sub,
            "file_name": safe_name,
            "relative_path": rel_path,
            "size_bytes": len(content),
            "content_type": mime_type,
            "storage_uri": res["storage_uri"],
            "raw_pdf_count": manifest.get("raw_pdf_count", 0),
            "raw_subfolders": manifest.get("raw_subfolders", {}),
            "sync_version": manifest.get("sync_version", ""),
        }

    @app.get("/api/okf/{concept_id:path}", response_class=JSONResponse)
    @app.get("/api/extractor/okf/{concept_id:path}", response_class=JSONResponse)
    async def get_okf_concept(concept_id: str) -> dict[str, Any]:
        bundle_dir = ensure_bundle_seeded()
        try:
            clean_id, target_md = _validate_okf_concept_id(concept_id, bundle_dir)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        cache_source = "local"
        if not target_md.is_file():
            cfg = get_extracter_config()
            if cfg.use_gcs_storage:
                try:
                    hydrated = await asyncio.to_thread(
                        _download_okf_md_from_gcs, clean_id, bundle_dir
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                except OkfGcsHydrationError as exc:
                    return JSONResponse(
                        status_code=503,
                        content={
                            "status": "UPSTREAM_UNAVAILABLE_DEGRADED",
                            "component": "gcs_storage",
                            "retryable": True,
                            "detail": str(exc),
                        },
                    )  # type: ignore[return-value]
                if hydrated and hydrated.is_file():
                    target_md = hydrated
                    cache_source = "gcs_on_demand"

        if not target_md.is_file():
            raise HTTPException(status_code=404, detail=f"OKF concept '{clean_id}' not found.")

        raw_md = target_md.read_text(encoding="utf-8", errors="replace")
        insp = await asyncio.to_thread(
            inspect_existing_okf_concept_tool,
            concept_id=clean_id,
            output_bundle_dir=str(bundle_dir),
        )
        manifest = await asyncio.to_thread(state.manifest_store.get_manifest, force_refresh=False)
        raw_pdfs = list(manifest.get("raw_pdfs") or [])
        sources = insp.get("sources", [])
        resolved_pdfs = resolve_pdf_source_links(sources, raw_pdfs)
        conflict_lines = [
            line.strip()
            for line in raw_md.splitlines()
            if "CONFLICT" in line and not line.strip().startswith("#")
        ]
        wikilinks = sorted(set(re.findall(r"\[\[([^\[\]|]+)(?:\|[^\[\]]+)?\]\]", raw_md)))
        return {
            "status": "success",
            "concept_id": clean_id,
            "cache_source": cache_source,
            "frontmatter": insp.get("frontmatter", {}),
            "sources": sources,
            "resolved_pdf_sources": resolved_pdfs,
            "headings": insp.get("headings", []),
            "wikilinks": wikilinks,
            "has_conflict": len(conflict_lines) > 0,
            "conflict_lines": conflict_lines,
            "body_markdown": insp.get("body_markdown", raw_md),
            "raw_markdown": raw_md,
            "size_bytes": len(raw_md.encode("utf-8")),
        }

    def _run_interactive_extract_sync(
        req: UnifiedExtractRequest,
        resolved_model: str,
        effective_prompt: str,
        job_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        bundle_dir = ensure_bundle_seeded()
        tool_calls: list[dict[str, str]] = [
            {
                "step": "STEP 0 // GUARDRAIL",
                "tool": "before_agent_callback",
                "detail": f"Verified clean by pre-flight guardrail (model={resolved_model})",
            }
        ]
        before_hashes = {f["concept_id"]: f["content_hash"] for f in list_all_okf_files(bundle_dir)}

        def _record(step_dict: dict[str, str]) -> None:
            tool_calls.append(step_dict)
            if job_state is not None:
                job_state["tool_calls"] = list(tool_calls)
                job_state["current_step"] = f"{step_dict['step']} ({step_dict['tool']})"
                job_state["duration_ms"] = int((time.monotonic() - t0) * 1000)

        pdf_sub = req.subfolder if req.subfolder in ALLOWED_RAW_SUBFOLDERS else "data_sheets"
        pdf_name = req.pdf_filename.strip()
        if req.target_pdf:
            clean_pdf = req.target_pdf.replace("reference/raw/", "").strip("/")
            if "/" in clean_pdf:
                sub_p, name_p = clean_pdf.split("/", 1)
                if sub_p in ALLOWED_RAW_SUBFOLDERS:
                    pdf_sub, pdf_name = sub_p, name_p
            else:
                pdf_name = clean_pdf

        llm_summary: str | None = None
        if req.invoke_vertex_llm:
            prev_out = os.environ.get("OUTPUT_BUNDLE_DIR")
            os.environ["OUTPUT_BUNDLE_DIR"] = str(bundle_dir)
            try:
                if req.mode == "chat" and not req.target_pdf and not req.target_equipment:
                    intent_res = CognitiveClassifier(model_name=resolved_model).classify_intent(effective_prompt)
                    _record(
                        {
                            "step": "STEP 1 // COGNITIVE INTENT",
                            "tool": "CognitiveClassifier",
                            "detail": f"Intent={intent_res.intent.value} ({resolved_model})",
                        }
                    )

                async def _run_adk(run_model: str, run_thinking_level: str | None = None) -> str:
                    runner = InMemoryRunner(
                        agent=create_extracter_agent(
                            model_name=run_model,
                            thinking_level=run_thinking_level,
                        ),
                        app_name="extracter_agent_v2",
                    )
                    sess = await runner.session_service.create_session(
                        app_name="extracter_agent_v2", user_id="workbench_user"
                    )
                    msg = types.Content(role="user", parts=[types.Part.from_text(text=effective_prompt)])
                    texts: list[str] = []
                    async for ev in runner.run_async(
                        user_id="workbench_user",
                        session_id=sess.id,
                        new_message=msg,
                        run_config=RunConfig(
                            streaming_mode=StreamingMode.SSE,
                            max_llm_calls=get_extracter_max_llm_calls(),
                        ),
                    ):
                        if getattr(ev, "partial", False):
                            continue
                        if ev.content and ev.content.parts:
                            for part in ev.content.parts:
                                if getattr(part, "function_call", None):
                                    fc = part.function_call
                                    _record(
                                        {
                                            "step": f"ADK TOOL // {fc.name}",
                                            "tool": fc.name,
                                            "detail": f"Executed {fc.name}({dict(fc.args or {})})",
                                        }
                                    )
                                if getattr(part, "text", None) and not getattr(part, "thought", False):
                                    texts.append(part.text)
                    return "\n".join(texts).strip()

                async def _run_adk_with_fallback() -> str:
                    nonlocal resolved_model
                    try:
                        return await _run_adk(resolved_model)
                    except Exception as exc:
                        primary_thinking = (
                            os.getenv("EXTRACTER_THINKING_LEVEL", "MEDIUM").strip().upper() or "MEDIUM"
                        )
                        can_fallback = (
                            resolved_model != EXTRACTER_FALLBACK_MODEL
                            or primary_thinking != EXTRACTER_FALLBACK_THINKING_LEVEL
                        )
                        if not (can_fallback and is_deadline_exceeded_error(exc)):
                            raise
                        logger.warning(
                            "ADK extractor (%s, %s) hit 504 DEADLINE_EXCEEDED; falling back to %s (%s): %s",
                            resolved_model,
                            primary_thinking,
                            EXTRACTER_FALLBACK_MODEL,
                            EXTRACTER_FALLBACK_THINKING_LEVEL,
                            exc,
                        )
                        _record(
                            {
                                "step": "ADK // FALLBACK",
                                "tool": "extracter_orchestrator",
                                "detail": (
                                    f"504 DEADLINE_EXCEEDED on {resolved_model} ({primary_thinking}); "
                                    f"automatically retrying with {EXTRACTER_FALLBACK_MODEL} "
                                    f"({EXTRACTER_FALLBACK_THINKING_LEVEL})."
                                ),
                            }
                        )
                        resolved_model = EXTRACTER_FALLBACK_MODEL
                        return await _run_adk(
                            EXTRACTER_FALLBACK_MODEL,
                            EXTRACTER_FALLBACK_THINKING_LEVEL,
                        )

                llm_summary = asyncio.run(_run_adk_with_fallback())
            finally:
                if prev_out is None:
                    os.environ.pop("OUTPUT_BUNDLE_DIR", None)
                else:
                    os.environ["OUTPUT_BUNDLE_DIR"] = prev_out
        else:
            if pdf_name:
                parsed = process_raw_pdf_tool(
                    pdf_filename=pdf_name,
                    subfolder=pdf_sub,
                    max_pages=3,
                    enable_multimodal=False,
                )
                _record(
                    {
                        "step": "STEP 1 // PARSER",
                        "tool": "process_raw_pdf_tool",
                        "detail": f"Parsed {pdf_sub}/{pdf_name} (tags={len(parsed.get('tag_candidates', []))})",
                    }
                )
            else:
                disc = find_raw_documents_tool(query=req.target_equipment or req.concept_id or "document")
                _record(
                    {
                        "step": "STEP 1 // DISCOVERY",
                        "tool": "find_raw_documents_tool",
                        "detail": f"Matched {disc.get('match_count', 0)} raw document(s)",
                    }
                )

        # Rebuild fast manifest after write/extraction (and persist to GCS so all instances stay synced)
        cfg_ext = get_extracter_config()
        manifest = state.manifest_store.rebuild_manifest(
            force_gcs=False,
            persist_to_gcs=bool(cfg_ext.use_gcs_storage),
        )
        after_files = manifest.get("okf_files", [])
        touched = [
            f["concept_id"]
            for f in after_files
            if before_hashes.get(f["concept_id"]) != f["content_hash"]
        ]
        primary_concept = touched[0] if touched else (req.concept_id or None)
        reply_md = llm_summary or (
            f"### Extractor Workbench Run Complete (`{resolved_model}`)\n\n"
            f"- **Target:** `{pdf_sub}/{pdf_name}`" if pdf_name else f"### Extractor Audit Complete (`{resolved_model}`)\n"
        )
        if not llm_summary:
            reply_md += (
                f"\n- **Bundle Concepts:** `{manifest.get('okf_file_count', 0)}` "
                f"(`sync_version: {manifest.get('sync_version')}`)\n"
                f"- **Tip:** Use **Run Batch Pipeline** or **Sync to Spanner** in the top bar for timeout-free Cloud Run Job execution."
            )

        return {
            "status": "success",
            "verdict": "PASS",
            "mode": req.mode,
            "model": resolved_model,
            "concept_id": primary_concept,
            "touched_concepts": touched,
            "sync_version": manifest.get("sync_version", ""),
            "tool_calls": tool_calls,
            "reply_markdown": reply_md,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    @app.post("/api/chat/extract", response_class=JSONResponse)
    @app.post("/api/extractor/chat", response_class=JSONResponse)
    async def extractor_chat_endpoint(req: UnifiedExtractRequest) -> dict[str, Any]:
        try:
            resolved_model = validate_gemini_model(req.model, default=get_default_extracter_model())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        effective_prompt = req.prompt.strip()
        if not effective_prompt:
            if req.target_pdf:
                effective_prompt = f"Extract engineering facts from '{req.target_pdf}' into OKF v0.2 Markdown."
            elif req.target_equipment:
                effective_prompt = f"Extract all specifications for equipment '{req.target_equipment}'."
            else:
                effective_prompt = "Audit current OKF bundle status and recent extraction log."

        try:
            before_agent_callback(effective_prompt)
        except SecurityGuardrailError as exc:
            return {"status": "blocked", "verdict": "BLOCKED_BY_MODEL_ARMOR", "error": str(exc)}

        if req.async_job:
            job_id = f"ejob-{uuid.uuid4().hex[:10]}"
            job_state: dict[str, Any] = {
                "job_id": job_id,
                "status": "running",
                "verdict": "IN_PROGRESS",
                "model": resolved_model,
                "current_step": f"Running extraction ({resolved_model})...",
                "tool_calls": [],
                "duration_ms": 0,
            }
            state.extract_jobs[job_id] = job_state

            def _bg() -> None:
                try:
                    res = _run_interactive_extract_sync(req, resolved_model, effective_prompt, job_state)
                    job_state.update(res)
                    job_state["status"] = "completed"
                except Exception as exc:
                    job_state["status"] = "error"
                    job_state["error"] = str(exc)

            threading.Thread(target=_bg, daemon=True).start()
            return job_state

        return await asyncio.to_thread(
            _run_interactive_extract_sync, req, resolved_model, effective_prompt, None
        )

    @app.get("/api/chat/jobs/{job_id}", response_class=JSONResponse)
    async def get_extract_job(job_id: str) -> dict[str, Any]:
        job = state.extract_jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Extraction job '{job_id}' not found.")
        return job

    @app.post("/api/gcs/sync", response_class=JSONResponse)
    async def sync_from_gcs_endpoint(request: Request) -> dict[str, Any]:
        """Pull latest raw documents & OKF .md bundle from GCS and rebuild `_manifest.json`."""
        principal = getattr(request.state, "principal", None)
        state.query_rate_limiter.check(principal.email if principal else "local-dev")
        t0 = time.perf_counter()
        cfg = get_extracter_config()

        def _do_gcs_sync() -> dict[str, Any]:
            state.manifest_store.invalidate()
            manifest = state.manifest_store.rebuild_manifest(
                force_gcs=bool(cfg.use_gcs_storage),
                persist_to_gcs=bool(cfg.use_gcs_storage),
            )
            return manifest

        try:
            manifest = await asyncio.to_thread(_do_gcs_sync)
        except Exception as exc:
            logger.warning("GCS sync failed: %s", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "status": "UPSTREAM_UNAVAILABLE_DEGRADED",
                    "component": "gcs_storage",
                    "retryable": True,
                    "detail": f"GCS sync failed: {exc}",
                },
            )  # type: ignore[return-value]

        return {
            "status": "success",
            "gcs_bucket": f"gs://{cfg.destination_gcs_bucket}",
            "use_gcs_storage": cfg.use_gcs_storage,
            "raw_pdf_count": manifest.get("raw_pdf_count", 0),
            "okf_file_count": manifest.get("okf_file_count", 0),
            "conflict_count": manifest.get("conflict_count", 0),
            "sync_version": manifest.get("sync_version", ""),
            "raw_subfolders": manifest.get("raw_subfolders", {}),
            "okf_categories": manifest.get("okf_categories", {}),
            "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    def _resolve_interactive_extract_params(req: UnifiedExtractRequest) -> tuple[str, str]:
        try:
            resolved_model = validate_gemini_model(req.model, default=get_default_extracter_model())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        effective_prompt = req.prompt.strip()
        if not effective_prompt:
            if req.target_pdf:
                effective_prompt = (
                    f"Extract all engineering parameters, equipment tags, instrumentation, connections, "
                    f"and hazards from '{req.target_pdf}' into OKF v0.2 Markdown."
                )
            elif req.target_equipment:
                effective_prompt = f"Extract all specifications for equipment '{req.target_equipment}'."
            else:
                effective_prompt = "Audit current OKF bundle status and recent extraction log."
        return resolved_model, effective_prompt

    def _run_interactive_extraction_pipeline(
        *,
        job_id: str,
        req: UnifiedExtractRequest,
        resolved_model: str,
        effective_prompt: str,
        emit_fn: Any,
        cancel_event: threading.Event | None = None,
    ) -> None:
        """Execute full interactive extraction (+ GCS & Spanner sync) inside a dedicated worker thread.

        Shared by both the decoupled background job API (`POST /api/extractor/interactive/start`)
        and the legacy SSE stream (`POST /api/extractor/chat/stream`), ensuring zero event-loop blocking.
        """
        t_start = time.perf_counter()
        t_cursor = t_start
        steps: list[dict[str, Any]] = []
        tool_calls: list[dict[str, Any]] = []
        spanner_counts: dict[str, int] = {}

        def _compact_args(raw_args: Any) -> dict[str, Any]:
            if not isinstance(raw_args, dict):
                return {}
            out: dict[str, Any] = {}
            for k, v in list(raw_args.items())[:5]:
                sv = str(v)
                out[str(k)] = sv if len(sv) <= 120 else sv[:117] + "..."
            return out

        def _summarize_ext_response(tname: str, raw_resp: Any) -> str:
            if isinstance(raw_resp, dict):
                if raw_resp.get("error"):
                    return f"Error: {str(raw_resp['error'])[:160]}"
                parts: list[str] = []
                for key in ("status", "concept_id", "match_count", "pages_extracted", "file_path", "message"):
                    if key in raw_resp and raw_resp[key] not in (None, "", []):
                        parts.append(f"{key}={raw_resp[key]}")
                if parts:
                    return " · ".join(parts)[:200]
            return f"Completed {tname}"

        try:
            # STEP 0: Pre-flight Guardrail
            blocked_err: str | None = None
            try:
                before_agent_callback(effective_prompt)
            except SecurityGuardrailError as exc:
                blocked_err = str(exc)

            t_now = time.perf_counter()
            step0 = {
                "step_id": "guardrail",
                "step_index": 0,
                "phase": "STEP 0 // GUARDRAIL",
                "title": "Model Armor & Prompt Injection Inspection",
                "status": "BLOCKED" if blocked_err else "COMPLETED",
                "duration_ms": round((t_now - t_cursor) * 1000, 1),
                "detail": blocked_err if blocked_err else f"Verified clean ({resolved_model}).",
            }
            t_cursor = t_now
            steps.append(step0)
            emit_fn("step", step0)

            if blocked_err:
                t_end = time.perf_counter()
                s_sum, tot = compute_telemetry_totals(steps, t_end - t_start)
                emit_fn(
                    "done",
                    {
                        "status": "blocked",
                        "verdict": "BLOCKED_BY_MODEL_ARMOR",
                        "model": resolved_model,
                        "error": blocked_err,
                        "reply_markdown": f"### Security Guardrail Intervention\n\n- **Reason:** {blocked_err}",
                        "steps": steps,
                        "tool_calls": tool_calls,
                        "steps_sum_ms": s_sum,
                        "total_duration_ms": tot,
                    },
                )
                return

            bundle_dir = ensure_bundle_seeded()
            before_hashes = {
                f["concept_id"]: f["content_hash"]
                for f in list_all_okf_files(bundle_dir)
            }

            pdf_sub = req.subfolder if req.subfolder in ALLOWED_RAW_SUBFOLDERS else "data_sheets"
            pdf_name = req.pdf_filename.strip()
            if req.target_pdf:
                clean_pdf = req.target_pdf.replace("reference/raw/", "").strip("/")
                if "/" in clean_pdf:
                    sub_p, name_p = clean_pdf.split("/", 1)
                    if sub_p in ALLOWED_RAW_SUBFOLDERS:
                        pdf_sub, pdf_name = sub_p, name_p
                else:
                    pdf_name = clean_pdf

            llm_summary = ""
            tool_counter = 0
            fast_mode = os.environ.get("EXTRACTOR_WEB_TEST_FAST_AGENT", "false").lower() in ("true", "1")

            if req.invoke_vertex_llm and not fast_mode:
                prev_out = os.environ.get("OUTPUT_BUNDLE_DIR")
                os.environ["OUTPUT_BUNDLE_DIR"] = str(bundle_dir)
                try:
                    if req.mode == "chat" and not req.target_pdf and not req.target_equipment:
                        t_cls0 = time.perf_counter()
                        cls_step = {
                            "step_id": "classify",
                            "step_index": len(steps),
                            "phase": "STEP 1 // COGNITIVE INTENT",
                            "title": f"CognitiveClassifier ({resolved_model})",
                            "status": "RUNNING",
                            "duration_ms": None,
                            "detail": "Classifying user intent...",
                        }
                        emit_fn("step", cls_step)
                        intent_res = CognitiveClassifier(model_name=resolved_model).classify_intent(effective_prompt)
                        t_cls1 = time.perf_counter()
                        cls_step.update(
                            {
                                "status": "COMPLETED",
                                "duration_ms": round((t_cls1 - t_cls0) * 1000, 1),
                                "detail": f"Intent={intent_res.intent.value}",
                            }
                        )
                        t_cursor = t_cls1
                        steps.append(cls_step)
                        emit_fn("step", cls_step)

                    def _on_pdf_progress(ev_dict: dict[str, Any]) -> None:
                        emit_fn("step", dict(ev_dict))

                    max_llm_calls = get_extracter_max_llm_calls()
                    slice_max_pages = get_extracter_slice_max_pages()

                    async def _worker_coro(
                        run_model: str,
                        run_prompt: str,
                        run_thinking_level: str | None = None,
                    ) -> str:
                        nonlocal tool_counter, t_cursor
                        runner = InMemoryRunner(
                            agent=create_extracter_agent(
                                model_name=run_model,
                                thinking_level=run_thinking_level,
                            ),
                            app_name="extracter_agent_v2_stream",
                        )
                        sess = await runner.session_service.create_session(
                            app_name="extracter_agent_v2_stream",
                            user_id="workbench_user",
                        )
                        msg = types.Content(role="user", parts=[types.Part.from_text(text=run_prompt)])
                        texts: list[str] = []
                        pending_by_id: dict[str, tuple[dict[str, Any], float]] = {}
                        pending_by_name: dict[str, list[tuple[dict[str, Any], float]]] = {}

                        saw_partial_text = False
                        async for ev in runner.run_async(
                            user_id="workbench_user",
                            session_id=sess.id,
                            new_message=msg,
                            run_config=RunConfig(
                                streaming_mode=StreamingMode.SSE,
                                max_llm_calls=max_llm_calls,
                            ),
                        ):
                            if cancel_event and cancel_event.is_set():
                                break
                            if not (ev.content and ev.content.parts):
                                continue
                            is_partial = bool(getattr(ev, "partial", False))
                            for part in ev.content.parts:
                                if is_partial:
                                    if getattr(part, "text", None) and not getattr(part, "thought", False):
                                        saw_partial_text = True
                                        texts.append(part.text)
                                        emit_fn("token", {"text": part.text})
                                    continue

                                fc = getattr(part, "function_call", None)
                                if fc is not None:
                                    tool_counter += 1
                                    t_call = time.perf_counter()
                                    tc_rec: dict[str, Any] = {
                                        "call_index": tool_counter,
                                        "tool_name": str(fc.name),
                                        "args": _compact_args(dict(fc.args or {})),
                                        "status": "RUNNING",
                                        "duration_ms": None,
                                        "summary": f"Running {fc.name}...",
                                    }
                                    tool_calls.append(tc_rec)
                                    fc_id = str(getattr(fc, "id", "") or "")
                                    if fc_id:
                                        pending_by_id[fc_id] = (tc_rec, t_call)
                                    pending_by_name.setdefault(str(fc.name), []).append((tc_rec, t_call))
                                    emit_fn("tool_call", dict(tc_rec))

                                fr = getattr(part, "function_response", None)
                                if fr is not None:
                                    t_done = time.perf_counter()
                                    fr_id = str(getattr(fr, "id", "") or "")
                                    fr_name = str(getattr(fr, "name", "") or "")
                                    matched: tuple[dict[str, Any], float] | None = None
                                    if fr_id and fr_id in pending_by_id:
                                        matched = pending_by_id.pop(fr_id)
                                        q_list = pending_by_name.get(fr_name, [])
                                        pending_by_name[fr_name] = [x for x in q_list if x[0] is not matched[0]]
                                    elif pending_by_name.get(fr_name):
                                        matched = pending_by_name[fr_name].pop(0)
                                    if matched is not None:
                                        tc_rec, t_call = matched
                                        dur = round((t_done - t_call) * 1000, 1)
                                        t_cursor = t_done
                                        resp_payload = getattr(fr, "response", None)
                                        tc_rec.update(
                                            {
                                                "status": "COMPLETED",
                                                "duration_ms": dur,
                                                "summary": _summarize_ext_response(fr_name, resp_payload),
                                            }
                                        )
                                        emit_fn("tool_call", dict(tc_rec))
                                        steps.append(
                                            {
                                                "step_id": f"tool-{tc_rec['call_index']}",
                                                "step_index": len(steps),
                                                "call_index": tc_rec["call_index"],
                                                "phase": f"ADK TOOL #{tc_rec['call_index']}",
                                                "title": fr_name,
                                                "status": "COMPLETED",
                                                "duration_ms": dur,
                                                "detail": tc_rec["summary"],
                                            }
                                        )

                                if getattr(part, "text", None) and not getattr(part, "thought", False):
                                    if not saw_partial_text:
                                        texts.append(part.text)
                                        emit_fn("token", {"text": part.text})
                            if not is_partial:
                                saw_partial_text = False

                        for leftover_list in pending_by_name.values():
                            for tc_rec, t_call in leftover_list:
                                if tc_rec.get("status") == "RUNNING":
                                    dur = round((time.perf_counter() - t_call) * 1000, 1)
                                    tc_rec.update({"status": "COMPLETED", "duration_ms": dur})
                                    emit_fn("tool_call", dict(tc_rec))

                        return "".join(texts).strip()

                    interactive_timeout_s = float(
                        os.getenv("EXTRACTER_INTERACTIVE_TIMEOUT_SECONDS", "1800")
                    )
                    per_slice_timeout_s = float(
                        os.getenv("EXTRACTER_SLICE_TIMEOUT_SECONDS", "720")
                    )

                    # R2/R7: Detect target PDF page count to trigger deterministic 20-page Map-Reduce slicing (>20p)
                    target_total_pages = 0
                    if pdf_name and pdf_name.lower().endswith(".pdf"):
                        try:
                            cfg_slice = get_extracter_config()
                            raw_root = cfg_slice.reference_raw_dir
                            if not raw_root.is_absolute():
                                raw_root = (REPO_ROOT / raw_root).resolve()
                            local_pdf = (raw_root / pdf_sub / pdf_name).resolve()
                            if not local_pdf.is_file() and cfg_slice.use_gcs_storage:
                                dl_path, _ = _download_pdf_from_gcs(pdf_name, pdf_sub)
                                if dl_path and dl_path.is_file():
                                    local_pdf = dl_path
                            if local_pdf.is_file():
                                target_total_pages = int(get_pdf_metadata(local_pdf).get("page_count") or 0)
                        except Exception as meta_exc:
                            logger.debug("Page count pre-check notice for %s/%s: %s", pdf_sub, pdf_name, meta_exc)

                    page_slices = (
                        compute_pdf_page_slices(target_total_pages, slice_max_pages)
                        if target_total_pages > slice_max_pages
                        else []
                    )

                    async def _run_single_slice_with_504_fallback(
                        slice_prompt: str,
                        slice_label: str = "",
                    ) -> str:
                        nonlocal resolved_model
                        try:
                            return await _worker_coro(resolved_model, slice_prompt)
                        except Exception as exc:
                            if cancel_event and cancel_event.is_set():
                                return ""
                            primary_thinking = (
                                os.getenv("EXTRACTER_THINKING_LEVEL", "MEDIUM").strip().upper()
                                or "MEDIUM"
                            )
                            can_fallback = (
                                resolved_model != EXTRACTER_FALLBACK_MODEL
                                or primary_thinking != EXTRACTER_FALLBACK_THINKING_LEVEL
                            )
                            if not (can_fallback and is_deadline_exceeded_error(exc)):
                                raise
                            logger.warning(
                                "Interactive ADK extractor (%s, %s) hit 504 DEADLINE_EXCEEDED %s; "
                                "retrying with %s (%s): %s",
                                resolved_model,
                                primary_thinking,
                                slice_label,
                                EXTRACTER_FALLBACK_MODEL,
                                EXTRACTER_FALLBACK_THINKING_LEVEL,
                                exc,
                            )
                            fb_step = {
                                "step_id": f"adk-fallback-{len(steps)}",
                                "step_index": len(steps),
                                "phase": "ADK // FALLBACK",
                                "title": (
                                    f"{resolved_model} ({primary_thinking}) -> "
                                    f"{EXTRACTER_FALLBACK_MODEL} ({EXTRACTER_FALLBACK_THINKING_LEVEL})"
                                    + (f" [{slice_label}]" if slice_label else "")
                                ),
                                "status": "COMPLETED",
                                "duration_ms": 0.0,
                                "detail": (
                                    f"Vertex AI returned 504 DEADLINE_EXCEEDED on {resolved_model}; "
                                    f"automatically retrying OKF synthesis with {EXTRACTER_FALLBACK_MODEL} "
                                    f"(thinking_level={EXTRACTER_FALLBACK_THINKING_LEVEL}). "
                                    "Cached vision pages remain in GCS."
                                ),
                            }
                            steps.append(fb_step)
                            emit_fn("step", dict(fb_step))
                            resolved_model = EXTRACTER_FALLBACK_MODEL
                            return await _worker_coro(
                                EXTRACTER_FALLBACK_MODEL,
                                slice_prompt,
                                EXTRACTER_FALLBACK_THINKING_LEVEL,
                            )

                    async def _run_all_slices() -> str:
                        if not page_slices:
                            return await _run_single_slice_with_504_fallback(effective_prompt)

                        slice_summaries: list[str] = []
                        total_s = len(page_slices)
                        rel_label = f"{pdf_sub}/{pdf_name}" if pdf_sub else str(pdf_name)
                        for s_idx, (s_start, s_count) in enumerate(page_slices, start=1):
                            if cancel_event and cancel_event.is_set():
                                break
                            s_end = min(target_total_pages, s_start + s_count - 1)
                            s_label = f"Slice {s_idx}/{total_s} (Pages {s_start}-{s_end}/{target_total_pages})"
                            t_sl0 = time.perf_counter()
                            sl_step = {
                                "step_id": f"mr-slice-{s_idx}",
                                "step_index": len(steps),
                                "phase": "MAP-REDUCE // SLICE",
                                "title": s_label,
                                "status": "RUNNING",
                                "duration_ms": None,
                                "detail": f"Extracting & checkpointing pages {s_start}-{s_end} via merge_existing=True...",
                            }
                            emit_fn("step", dict(sl_step))
                            s_prompt = build_pdf_slice_prompt(
                                base_prompt=effective_prompt,
                                rel_path=rel_label,
                                start_page=s_start,
                                max_pages=s_count,
                                total_pages=target_total_pages,
                                slice_index=s_idx,
                                total_slices=total_s,
                            )
                            part_summary = await asyncio.wait_for(
                                _run_single_slice_with_504_fallback(s_prompt, slice_label=s_label),
                                timeout=min(per_slice_timeout_s, interactive_timeout_s),
                            )
                            if part_summary:
                                slice_summaries.append(f"#### {s_label}\n{part_summary}")
                            sl_step.update(
                                {
                                    "status": "COMPLETED",
                                    "duration_ms": round((time.perf_counter() - t_sl0) * 1000, 1),
                                    "detail": f"Completed & checkpointed pages {s_start}-{s_end} ({resolved_model}).",
                                }
                            )
                            steps.append(sl_step)
                            emit_fn("step", dict(sl_step))
                        return "\n\n".join(slice_summaries).strip()

                    async def _run_bounded() -> str:
                        return await asyncio.wait_for(
                            _run_all_slices(), timeout=interactive_timeout_s
                        )

                    with multimodal_execution_context(
                        model_name=resolved_model,
                        progress_callback=_on_pdf_progress,
                    ):
                        try:
                            llm_summary = asyncio.run(_run_bounded())
                        except asyncio.TimeoutError:
                            emit_fn(
                                "error",
                                {
                                    "error": (
                                        f"Interactive extraction exceeded {int(interactive_timeout_s)}s watchdog budget. "
                                        "Any completed vision pages and slices remain cached in GCS — retry or use Batch Extract + Sync (Job)."
                                    ),
                                    "job_id": job_id,
                                },
                            )
                            return

                    if cancel_event and cancel_event.is_set():
                        return
                    if page_slices:
                        try:
                            generate_bundle_indexes(bundle_dir)
                        except Exception as idx_exc:
                            logger.debug("Post-Map-Reduce index build notice: %s", idx_exc)
                finally:
                    if prev_out is None:
                        os.environ.pop("OUTPUT_BUNDLE_DIR", None)
                    else:
                        os.environ["OUTPUT_BUNDLE_DIR"] = prev_out
            else:
                # Fast deterministic parser/discovery path
                tool_counter += 1
                t_t0 = time.perf_counter()
                tname = "process_raw_pdf_tool" if pdf_name else "find_raw_documents_tool"
                tc_rec = {
                    "call_index": tool_counter,
                    "tool_name": tname,
                    "args": {"pdf": f"{pdf_sub}/{pdf_name}"} if pdf_name else {"query": req.target_equipment or "document"},
                    "status": "RUNNING",
                    "duration_ms": None,
                    "summary": f"Running {tname}...",
                }
                tool_calls.append(tc_rec)
                emit_fn("tool_call", dict(tc_rec))
                if pdf_name:
                    parsed = process_raw_pdf_tool(
                        pdf_filename=pdf_name,
                        subfolder=pdf_sub,
                        max_pages=3,
                        enable_multimodal=False,
                    )
                    detail = f"Parsed {pdf_sub}/{pdf_name} (tags={len(parsed.get('tag_candidates', []))})"
                else:
                    disc = find_raw_documents_tool(
                        query=req.target_equipment or req.concept_id or "document",
                    )
                    detail = f"Matched {disc.get('match_count', 0)} raw document(s)"
                t_t1 = time.perf_counter()
                dur = round((t_t1 - t_t0) * 1000, 1)
                t_cursor = t_t1
                tc_rec.update({"status": "COMPLETED", "duration_ms": dur, "summary": detail})
                emit_fn("tool_call", dict(tc_rec))
                steps.append(
                    {
                        "step_id": f"tool-{tool_counter}",
                        "step_index": len(steps),
                        "call_index": tool_counter,
                        "phase": f"ADK TOOL #{tool_counter}",
                        "title": tname,
                        "status": "COMPLETED",
                        "duration_ms": dur,
                        "detail": detail,
                    }
                )

            # STEP: Rebuild Manifest & Publish to GCS (when sync_to_spanner or GCS enabled)
            if cancel_event and cancel_event.is_set():
                return
            t_m0 = time.perf_counter()
            cfg = get_extracter_config()
            gcs_step = {
                "step_id": "gcs-manifest",
                "step_index": len(steps),
                "phase": "SYNC // GCS & MANIFEST",
                "title": "Publish OKF Bundle & Refresh _manifest.json",
                "status": "RUNNING",
                "duration_ms": None,
                "detail": "Updating bundle manifest" + (" & uploading to GCS..." if cfg.use_gcs_storage else "..."),
            }
            emit_fn("step", dict(gcs_step))

            if cfg.use_gcs_storage and req.sync_to_spanner:
                from extracter_agent.gcs.exporter import GCSExporter

                GCSExporter(bucket_name=cfg.destination_gcs_bucket).export_bundle(
                    bundle_dir,
                    prefix=cfg.destination_gcs_prefix,
                    dry_run=False,
                )
            manifest = state.manifest_store.rebuild_manifest(
                force_gcs=False,
                persist_to_gcs=bool(cfg.use_gcs_storage),
            )
            t_m1 = time.perf_counter()
            gcs_step.update(
                {
                    "status": "COMPLETED",
                    "duration_ms": round((t_m1 - t_m0) * 1000, 1),
                    "detail": (
                        f"{manifest.get('okf_file_count', 0)} OKF concept(s) · "
                        f"digest {str(manifest.get('sync_version', ''))[:8]}"
                    ),
                }
            )
            steps.append(gcs_step)
            emit_fn("step", dict(gcs_step))

            after_files = manifest.get("okf_files", [])
            touched = [
                f["concept_id"]
                for f in after_files
                if before_hashes.get(f["concept_id"]) != f["content_hash"]
            ]

            # STEP: Optional Cloud Spanner Sync (Extract + Sync Interactive Mode)
            if req.sync_to_spanner:
                t_s0 = time.perf_counter()
                sync_mode_clean = (
                    req.sync_mode.strip().upper()
                    if req.sync_mode.strip().upper() in ("INCREMENTAL", "FULL_MIRROR")
                    else "INCREMENTAL"
                )
                sp_step: dict[str, Any] = {
                    "step_id": "spanner-sync",
                    "step_index": len(steps),
                    "phase": "SYNC // CLOUD SPANNER",
                    "title": f"Sync OKF -> Cloud Spanner ({sync_mode_clean})",
                    "status": "RUNNING",
                    "duration_ms": None,
                    "detail": "Upserting OKF concepts, graph edges & native ML.PREDICT embeddings...",
                }
                emit_fn("step", dict(sp_step))
                try:
                    repo_inst = state.get_repo()
                    sync_rep = repo_inst.sync_markdown_bundle_to_spanner(
                        md_source=bundle_dir,
                        sync_mode=sync_mode_clean,
                        compute_embeddings=True,
                        sync_dataplex_catalog=False,
                        force_reingest=False,
                        bundle_version="v2.2-interactive",
                    )
                    state.invalidate_spanner_caches()
                    spanner_counts = {
                        k: int(v) for k, v in (sync_rep.live_counts_after_sync or {}).items()
                    }
                    t_s1 = time.perf_counter()
                    sp_step.update(
                        {
                            "status": "COMPLETED",
                            "duration_ms": round((t_s1 - t_s0) * 1000, 1),
                            "detail": (
                                f"added={len(sync_rep.added_concepts)} · "
                                f"updated={len(sync_rep.updated_concepts)} · "
                                f"unchanged={len(sync_rep.unchanged_concepts)} · "
                                f"total={spanner_counts.get('total_concepts', 0)}"
                            ),
                        }
                    )
                except Exception as sync_exc:
                    logger.warning("Interactive Spanner sync degraded: %s", sync_exc)
                    t_s1 = time.perf_counter()
                    sp_step.update(
                        {
                            "status": "DEGRADED",
                            "duration_ms": round((t_s1 - t_s0) * 1000, 1),
                            "detail": f"UPSTREAM_UNAVAILABLE_DEGRADED: Extraction saved; Spanner sync error: {str(sync_exc)[:160]}",
                        }
                    )
                steps.append(sp_step)
                emit_fn("step", dict(sp_step))

            reply_md = llm_summary
            if not reply_md:
                target_label = f"`{pdf_sub}/{pdf_name}`" if pdf_name else "current bundle"
                reply_md = (
                    f"### Interactive Extract{' + Sync' if req.sync_to_spanner else ''} Complete (`{resolved_model}`)\n\n"
                    f"- **Target:** {target_label}\n"
                    f"- **Touched OKF Concepts:** `{len(touched)}`\n"
                    f"- **Total OKF Concepts:** `{manifest.get('okf_file_count', 0)}`"
                )
                if spanner_counts:
                    reply_md += (
                        f"\n- **Spanner Graph Live:** `{spanner_counts.get('total_concepts', 0)}` concepts · "
                        f"`{spanner_counts.get('total_entities', 0)}` entities"
                    )
                emit_fn("token", {"text": reply_md})

            t_end = time.perf_counter()
            s_sum, tot = compute_telemetry_totals(steps, t_end - t_start)
            emit_fn(
                "done",
                {
                    "status": "success",
                    "verdict": "PASS",
                    "model": resolved_model,
                    "reply_markdown": reply_md,
                    "touched_concepts": touched,
                    "sync_version": manifest.get("sync_version", ""),
                    "spanner_counts": spanner_counts,
                    "steps": steps,
                    "tool_calls": tool_calls,
                    "steps_sum_ms": s_sum,
                    "total_duration_ms": tot,
                },
            )
        except Exception as exc:
            logger.exception("Interactive extraction job %s failed", job_id)
            emit_fn("error", {"error": f"Extraction failed: {exc}", "job_id": job_id})

    def _prune_completed_interactive_jobs(max_keep: int = 30) -> None:
        with state._extract_jobs_lock:
            interactive_keys = [
                k for k, v in state.extract_jobs.items()
                if isinstance(v, dict) and v.get("_interactive_v2")
            ]
            if len(interactive_keys) <= max_keep:
                return
            completed = [
                (state.extract_jobs[k].get("started_at", ""), k)
                for k in interactive_keys
                if state.extract_jobs[k].get("status") != "RUNNING"
            ]
            completed.sort()
            excess = len(interactive_keys) - max_keep
            for _, old_key in completed[:excess]:
                state.extract_jobs.pop(old_key, None)

    @app.post("/api/extractor/interactive/start", status_code=202, response_class=JSONResponse)
    async def start_interactive_extraction_endpoint(
        req: UnifiedExtractRequest,
        request: Request,
    ) -> dict[str, Any]:
        """Start a decoupled background interactive extraction job immune to HTTP/proxy timeouts."""
        principal = getattr(request.state, "principal", None)
        state.query_rate_limiter.check(principal.email if principal else "local-dev")
        resolved_model, effective_prompt = _resolve_interactive_extract_params(req)

        job_id = f"ijob-{uuid.uuid4().hex[:10]}"
        started_at = datetime.now(timezone.utc).isoformat()
        job_lock = threading.Lock()
        cancel_event = threading.Event()
        job_rec: dict[str, Any] = {
            "_interactive_v2": True,
            "_lock": job_lock,
            "_cancel_event": cancel_event,
            "job_id": job_id,
            "status": "RUNNING",
            "model": resolved_model,
            "target_pdf": req.target_pdf,
            "sync_to_spanner": bool(req.sync_to_spanner),
            "prompt": effective_prompt,
            "started_at": started_at,
            "finished_at": None,
            "events": [
                {
                    "seq": 0,
                    "event": "start",
                    "data": {
                        "job_id": job_id,
                        "model": resolved_model,
                        "target_pdf": req.target_pdf,
                        "sync_to_spanner": bool(req.sync_to_spanner),
                    },
                    "ts": time.time(),
                }
            ],
            "reply_markdown": "",
            "spanner_counts": {},
            "total_duration_ms": None,
            "error": None,
        }

        def _record_event(ev_type: str, data: dict[str, Any]) -> None:
            with job_lock:
                if job_rec["status"] in ("CANCELLED", "COMPLETED", "ERROR", "BLOCKED"):
                    return
                seq = len(job_rec["events"])
                job_rec["events"].append(
                    {"seq": seq, "event": ev_type, "data": data, "ts": time.time()}
                )
                if ev_type == "done":
                    job_rec["status"] = "BLOCKED" if data.get("status") == "blocked" else "COMPLETED"
                    job_rec["reply_markdown"] = str(data.get("reply_markdown") or "")
                    job_rec["spanner_counts"] = dict(data.get("spanner_counts") or {})
                    job_rec["total_duration_ms"] = data.get("total_duration_ms")
                    job_rec["error"] = data.get("error")
                    job_rec["finished_at"] = datetime.now(timezone.utc).isoformat()
                elif ev_type == "error":
                    job_rec["status"] = "ERROR"
                    job_rec["error"] = str(data.get("error") or "Unknown extraction error")
                    job_rec["finished_at"] = datetime.now(timezone.utc).isoformat()

        with state._extract_jobs_lock:
            state.extract_jobs[job_id] = job_rec
        _prune_completed_interactive_jobs()

        threading.Thread(
            target=_run_interactive_extraction_pipeline,
            kwargs={
                "job_id": job_id,
                "req": req,
                "resolved_model": resolved_model,
                "effective_prompt": effective_prompt,
                "emit_fn": _record_event,
                "cancel_event": cancel_event,
            },
            daemon=True,
            name=f"okf-interactive-{job_id}",
        ).start()

        return {
            "job_id": job_id,
            "status": "RUNNING",
            "model": resolved_model,
            "target_pdf": req.target_pdf,
            "sync_to_spanner": bool(req.sync_to_spanner),
            "prompt": effective_prompt,
            "started_at": started_at,
        }

    @app.post("/api/extractor/interactive/{job_id}/cancel", response_class=JSONResponse)
    async def cancel_interactive_extraction_endpoint(job_id: str) -> JSONResponse:
        """Cancel a running or stalled interactive extraction job and release UI lockout."""
        with state._extract_jobs_lock:
            rec = state.extract_jobs.get(job_id)
        if not rec or not rec.get("_interactive_v2"):
            raise HTTPException(status_code=404, detail=f"Interactive extraction job '{job_id}' not found.")

        cancel_ev = rec.get("_cancel_event")
        if cancel_ev is not None:
            cancel_ev.set()

        with rec["_lock"]:
            if rec["status"] == "RUNNING":
                rec["status"] = "CANCELLED"
                rec["error"] = "Cancelled by user."
                rec["finished_at"] = datetime.now(timezone.utc).isoformat()
                seq = len(rec["events"])
                rec["events"].append(
                    {
                        "seq": seq,
                        "event": "error",
                        "data": {"error": "Cancelled by user.", "job_id": job_id, "cancelled": True},
                        "ts": time.time(),
                    }
                )
            status_out = rec["status"]

        return JSONResponse(
            content={"job_id": job_id, "status": status_out},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/extractor/interactive/active", response_class=JSONResponse)
    async def get_active_interactive_extraction_endpoint() -> JSONResponse:
        """Return the most recent RUNNING interactive extraction job so refreshed browsers auto-reconnect."""
        running: list[dict[str, Any]] = []
        with state._extract_jobs_lock:
            candidates = [
                v for v in state.extract_jobs.values()
                if isinstance(v, dict) and v.get("_interactive_v2")
            ]
        for rec in candidates:
            lock = rec.get("_lock")
            if lock:
                with lock:
                    if rec.get("status") == "RUNNING":
                        running.append(
                            {
                                "job_id": rec["job_id"],
                                "status": rec["status"],
                                "model": rec["model"],
                                "target_pdf": rec["target_pdf"],
                                "sync_to_spanner": rec["sync_to_spanner"],
                                "prompt": rec["prompt"],
                                "started_at": rec["started_at"],
                                "total_events": len(rec["events"]),
                            }
                        )
        running.sort(key=lambda r: r.get("started_at", ""), reverse=True)
        return JSONResponse(
            content={"active": running[0] if running else None},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/extractor/interactive/{job_id}/events", response_class=JSONResponse)
    async def poll_interactive_extraction_events_endpoint(
        job_id: str,
        after_seq: int = Query(default=-1, ge=-1),
    ) -> JSONResponse:
        """Return incremental sequenced telemetry events for a decoupled interactive extraction job."""
        with state._extract_jobs_lock:
            rec = state.extract_jobs.get(job_id)
        if not rec or not rec.get("_interactive_v2"):
            raise HTTPException(status_code=404, detail=f"Interactive extraction job '{job_id}' not found.")

        with rec["_lock"]:
            all_events = rec["events"]
            slice_events = [ev for ev in all_events if ev["seq"] > after_seq]
            next_seq = all_events[-1]["seq"] if all_events else after_seq
            payload = {
                "job_id": rec["job_id"],
                "status": rec["status"],
                "model": rec["model"],
                "target_pdf": rec["target_pdf"],
                "sync_to_spanner": rec["sync_to_spanner"],
                "prompt": rec["prompt"],
                "started_at": rec["started_at"],
                "finished_at": rec["finished_at"],
                "total_events": len(all_events),
                "next_seq": next_seq,
                "events": slice_events,
                "reply_markdown": rec["reply_markdown"],
                "spanner_counts": rec["spanner_counts"],
                "total_duration_ms": rec["total_duration_ms"],
                "error": rec["error"],
            }
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    @app.post("/api/extractor/chat/stream")
    @app.post("/api/chat/extract/stream")
    async def extractor_chat_stream_endpoint(
        req: UnifiedExtractRequest,
        request: Request,
    ) -> StreamingResponse:
        """Real-time SSE streaming extraction (+ optional GCS & Spanner sync) with live per-step latency."""
        principal = getattr(request.state, "principal", None)
        state.query_rate_limiter.check(principal.email if principal else "local-dev")
        resolved_model, effective_prompt = _resolve_interactive_extract_params(req)

        job_id = f"estream-{uuid.uuid4().hex[:10]}"
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        main_loop = asyncio.get_running_loop()

        def _emit_to_sse(ev_type: str, data: dict[str, Any]) -> None:
            main_loop.call_soon_threadsafe(queue.put_nowait, {"event": ev_type, "data": data})

        def _worker_and_close() -> None:
            try:
                _run_interactive_extraction_pipeline(
                    job_id=job_id,
                    req=req,
                    resolved_model=resolved_model,
                    effective_prompt=effective_prompt,
                    emit_fn=_emit_to_sse,
                )
            finally:
                main_loop.call_soon_threadsafe(queue.put_nowait, None)

        threading.Thread(target=_worker_and_close, daemon=True, name=f"okf-sse-{job_id}").start()

        async def _sse_gen() -> AsyncIterator[str]:
            init_payload = {
                "job_id": job_id,
                "model": resolved_model,
                "target_pdf": req.target_pdf,
                "sync_to_spanner": req.sync_to_spanner,
            }
            yield f"event: start\ndata: {json.dumps(init_payload)}\n\n"
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if item is None:
                    break
                yield f"event: {item['event']}\ndata: {json.dumps(item['data'], ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _sse_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    # ==========================================================================
    # Parameterized Cloud Run Pipeline Jobs (`okf-pipeline-job`)
    # ==========================================================================

    @app.post("/api/jobs/run", status_code=202, response_class=JSONResponse)
    async def trigger_pipeline_job(
        req: PipelineJobRequest,
        request: Request,
        x_confirm_purge: str | None = Header(default=None, alias=PURGE_CONFIRM_HEADER),
        x_idempotency_key: str | None = Header(default=None, alias=IDEMPOTENCY_HEADER),
    ) -> JSONResponse:
        principal = getattr(request.state, "principal", None)
        principal_email = principal.email if principal else "local-dev@workbench.local"
        state.jobs_rate_limiter.check(principal_email)

        # Deterministic SAIF RAC HITL Gate for destructive purge
        enforce_purge_hitl_gate(
            purge=req.purge,
            confirm_header=x_confirm_purge,
            idempotency_key=x_idempotency_key,
        )

        try:
            record, is_duplicate = await asyncio.to_thread(
                state.job_dispatcher.submit_job,
                req,
                triggered_by=principal_email,
                idempotency_key=x_idempotency_key,
            )
        except UpstreamJobServiceError as exc:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "UPSTREAM_UNAVAILABLE_DEGRADED",
                    "component": "cloud_run_jobs_v2",
                    "retryable": True,
                    "detail": str(exc),
                },
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        payload = record.model_dump()
        payload["idempotent_replay"] = is_duplicate
        return JSONResponse(status_code=200 if is_duplicate else 202, content=payload)

    @app.get("/api/jobs", response_class=JSONResponse)
    async def list_pipeline_jobs(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
        jobs = await asyncio.to_thread(state.job_dispatcher.list_jobs, limit)
        for j in jobs:
            if j.status == "SUCCEEDED" and j.job_mode in ("sync", "extract_and_sync"):
                if state._last_invalidated_sync_id != j.execution_id:
                    state.invalidate_spanner_caches()
                    state.manifest_store.invalidate()
                    state._last_invalidated_sync_id = j.execution_id
                break
        return {
            "status": "success",
            "jobs": [j.model_dump() for j in jobs],
        }

    @app.get("/api/jobs/{execution_id}", response_class=JSONResponse)
    async def get_pipeline_job(execution_id: str) -> dict[str, Any]:
        job = await asyncio.to_thread(state.job_dispatcher.get_job, execution_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Pipeline job '{execution_id}' not found.")
        if job.status == "SUCCEEDED" and state._last_invalidated_sync_id != job.execution_id:
            if job.job_mode in ("sync", "extract_and_sync"):
                state.invalidate_spanner_caches()
            state.manifest_store.invalidate()
            state._last_invalidated_sync_id = job.execution_id
        return job.model_dump()

    # ==========================================================================
    # Tab 2: Knowledge Graph & Query Workbench (Lazy Spanner + Parallel RPCs + SSE)
    # ==========================================================================

    @app.get("/api/spanner/hierarchy/summary", response_class=JSONResponse)
    async def api_spanner_hierarchy_summary(refresh: bool = Query(default=False)) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not refresh:
            cached = state.hierarchy_cache.get("summary")
            if cached is not None:
                out = dict(cached)
                out["cached"] = True
                out["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
                return out

        repo_inst = state.get_repo()
        data = await asyncio.to_thread(repo_inst.get_equipment_hierarchy_summary)
        data["cached"] = False
        data["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        state.hierarchy_cache.set("summary", data)
        return data

    @app.get("/api/spanner/hierarchy/items", response_class=JSONResponse)
    async def api_spanner_hierarchy_items(
        unit: str | None = Query(default=None),
        class_name: str | None = Query(default=None),
        category: str | None = Query(default=None),
        q: str | None = Query(default=None),
        conflicts_only: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        repo_inst = state.get_repo()
        data = await asyncio.to_thread(
            repo_inst.get_equipment_hierarchy_items,
            unit=unit,
            class_name=class_name,
            category=category,
            q=q,
            conflicts_only=conflicts_only,
            limit=limit,
            offset=offset,
        )
        data["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return data

    @app.get("/api/spanner/hierarchy", response_class=JSONResponse)
    async def api_spanner_hierarchy_compat(refresh: bool = Query(default=False)) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not refresh:
            cached = state.hierarchy_cache.get("full")
            if cached is not None:
                out = dict(cached)
                out["cached"] = True
                out["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
                return out
        repo_inst = state.get_repo()
        data = await asyncio.to_thread(repo_inst.get_equipment_hierarchy)
        data["cached"] = False
        data["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        state.hierarchy_cache.set("full", data)
        return data

    @app.get("/api/spanner/graph", response_class=JSONResponse)
    async def api_spanner_graph(
        center_tag: str = Query(..., min_length=1),
        max_hops: int = Query(default=2, ge=1, le=3),
        include_lineage: bool = Query(default=True),
        max_nodes: int = Query(default=120, ge=10, le=300),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        cache_key = (center_tag.strip(), max_hops, include_lineage, max_nodes)
        if not refresh:
            cached = state.graph_cache.get(cache_key)
            if cached is not None:
                out = dict(cached)
                out["cached"] = True
                out["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
                return out

        repo_inst = state.get_repo()
        graph_data = await asyncio.to_thread(
            repo_inst.get_interactive_graph,
            center_tag=center_tag,
            max_hops=max_hops,
            include_lineage=include_lineage,
        )
        # Bound graph node/edge count for responsive browser rendering at scale
        nodes = list(graph_data.get("nodes") or [])
        edges = list(graph_data.get("edges") or [])
        truncated = False
        if len(nodes) > max_nodes:
            nodes.sort(key=lambda n: (int(n.get("hop_distance", 99)), str(n.get("id", ""))))
            kept = nodes[:max_nodes]
            kept_ids = {n["id"] for n in kept}
            edges = [e for e in edges if e.get("source") in kept_ids and e.get("target") in kept_ids]
            graph_data["nodes"] = kept
            graph_data["edges"] = edges
            truncated = True
        graph_data["truncated"] = truncated
        graph_data["max_nodes"] = max_nodes
        graph_data["cached"] = False
        graph_data["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        state.graph_cache.set(cache_key, graph_data)
        return graph_data

    def _resolve_spanner_node_sync(
        repo_inst: SpannerGraphRepository,
        node_ref: str,
    ) -> dict[str, Any] | None:
        """Resolve any equipment, instrument, or concept node strictly from Cloud Spanner (Zero GCS reads)."""
        clean_ref = (node_ref or "").strip()
        if not clean_ref:
            return None

        doc = repo_inst.read_full_concept(concept_id_or_tag=clean_ref)
        lookup_tag = clean_ref.split("/", 1)[-1] if "/" in clean_ref else clean_ref
        lookup_res = repo_inst.lookup_entity_and_parameters(entity_tag_or_id=lookup_tag)
        raw_entities = (
            lookup_res.get("matching_entities")
            or lookup_res.get("entities")
            or ([lookup_res["primary_entity"]] if lookup_res.get("primary_entity") else [])
        )
        entities_list = list(raw_entities)[:10]
        parameters_list = list(lookup_res.get("parameters") or [])[:50]

        # If concept not found directly (e.g., an instrument graph node like PSV-101), resolve via entity's concept_id
        if (not doc or doc.get("found") is False) and entities_list:
            parent_cid = str(entities_list[0].get("concept_id") or "").strip()
            if parent_cid:
                parent_doc = repo_inst.read_full_concept(concept_id_or_tag=parent_cid)
                if parent_doc and parent_doc.get("found") is not False:
                    doc = parent_doc

        if (not doc or doc.get("found") is False) and not entities_list:
            return None

        if not doc or doc.get("found") is False:
            ent = entities_list[0]
            ent_tag = str(ent.get("canonical_tag") or lookup_tag)
            ent_type = str(ent.get("entity_type") or "INSTRUMENT").lower()
            cat_prefix = "instruments" if "instrument" in ent_type else "equipment"
            doc = {
                "found": True,
                "concept_id": str(ent.get("concept_id") or f"{cat_prefix}/{ent_tag}"),
                "category": cat_prefix,
                "name": str(ent.get("name") or ent_tag),
                "title": str(ent.get("name") or ent_tag),
                "canonical_tag": ent_tag,
                "unit": str(ent.get("unit") or ""),
                "trust_tier": "human-reviewed",
                "has_conflict": any(bool(p.get("has_conflict")) for p in parameters_list),
                "conflict_count": sum(1 for p in parameters_list if p.get("has_conflict")),
                "frontmatter": {"type": ent.get("entity_type") or "Entity", "unit": ent.get("unit") or ""},
                "body_markdown": f"### {ent_tag} ({ent.get('entity_type') or 'Entity'})\n\nResolved directly from Cloud Spanner `EngineeringEntities`.",
            }

        resolved_cid = str(doc.get("concept_id") or clean_ref)
        target_tag = (
            str(entities_list[0].get("canonical_tag") or lookup_tag)
            if entities_list
            else (
                resolved_cid.split("/", 1)[-1]
                if "/" in resolved_cid
                else str(doc.get("canonical_tag") or resolved_cid)
            )
        )

        lineage = repo_inst.trace_lineage_gql(
            target_id=target_tag,
            direction="BACKWARD_TO_PDF",
            conflicts_only=False,
        )
        lineage_list = [t.model_dump() for t in lineage[:25]]

        catalog_dossier = repo_inst.build_catalog_dossier(
            concept_doc=doc,
            lineage_traces=lineage_list,
            parameters=parameters_list,
            fallback_tag=target_tag,
            fallback_unit=str(doc.get("unit") or ""),
        )
        return {
            "concept": doc,
            "entities": entities_list,
            "parameters": parameters_list,
            "lineage_traces": lineage_list,
            "catalog_dossier": catalog_dossier,
            "target_tag": target_tag,
        }

    @app.get("/api/spanner/concept/{concept_id:path}", response_class=JSONResponse)
    async def api_spanner_concept(concept_id: str, refresh: bool = Query(default=False)) -> dict[str, Any]:
        """Resolve any equipment, instrument, or concept dossier strictly from Cloud Spanner (Zero GCS reads)."""
        t0 = time.perf_counter()
        cache_key = concept_id.strip()
        if not refresh:
            cached = state.concept_cache.get(cache_key)
            if cached is not None:
                out = dict(cached)
                out["cached"] = True
                out["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
                return out

        repo_inst = state.get_repo()
        resolved = await asyncio.to_thread(_resolve_spanner_node_sync, repo_inst, concept_id)
        if resolved is None:
            raise HTTPException(status_code=404, detail=f"Concept or entity '{concept_id}' not found in Spanner.")

        payload = {
            "status": "OK",
            "cached": False,
            "execution_time_ms": round((time.perf_counter() - t0) * 1000, 2),
            "concept": resolved["concept"],
            "entities": resolved["entities"],
            "parameters": resolved["parameters"],
            "lineage_traces": resolved["lineage_traces"],
            "catalog_dossier": resolved["catalog_dossier"],
        }
        state.concept_cache.set(cache_key, payload)
        return payload

    def _build_node_focused_catalog_payload(
        repo_inst: SpannerGraphRepository,
        *,
        focus_tag: str | None,
        force_sync: bool,
    ) -> dict[str, Any]:
        """Query Dataplex Universal Catalog + Spanner-only node governance & lineage (Zero GCS/Raw PDF reads)."""
        data = _fetch_catalog_payload(repo_inst, force_sync)
        clean_focus = (focus_tag or "").strip()
        if not clean_focus:
            data["focused_node"] = None
            return data

        resolved = _resolve_spanner_node_sync(repo_inst, clean_focus)
        if resolved is None:
            data["focused_node"] = {
                "found": False,
                "tag": clean_focus,
                "message": f"No Spanner concept or entity found for '{clean_focus}'.",
            }
            return data

        dossier = resolved.get("catalog_dossier") or {}
        gov = dict(dossier.get("governance") or {})
        doc = resolved.get("concept") or {}
        gov["has_conflict"] = bool(doc.get("has_conflict") or any(p.get("has_conflict") for p in resolved["parameters"]))
        gov["conflict_count"] = int(
            doc.get("conflict_count")
            or sum(1 for p in resolved["parameters"] if p.get("has_conflict"))
        )
        gov["canonical_tag"] = resolved["target_tag"]

        # Pull 1-hop Spanner graph degree strictly from Spanner for node lineage summary
        connected_nodes = 0
        connected_edges = 0
        try:
            g = repo_inst.get_interactive_graph(
                center_tag=resolved["target_tag"],
                max_hops=1,
                include_lineage=False,
            )
            connected_nodes = max(0, len(g.get("nodes") or []) - 1)
            connected_edges = len(g.get("edges") or [])
        except Exception:
            pass

        spanner_entry = next(
            (e for e in (data.get("dataplex_entries") or []) if e.get("entry_id") == "okf_spanner_knowledge_graph"),
            None,
        )
        data["focused_node"] = {
            "found": True,
            "tag": resolved["target_tag"],
            "governance": gov,
            "source_documents": dossier.get("source_documents") or [],
            "lineage_traces": resolved.get("lineage_traces") or [],
            "wiki_links": dossier.get("wiki_links") or [],
            "metrics": {
                "parameter_count": len(resolved.get("parameters") or []),
                "entity_count": len(resolved.get("entities") or []),
                "conflict_count": gov["conflict_count"],
                "source_doc_count": len(dossier.get("source_documents") or []),
                "connected_nodes": connected_nodes,
                "connected_edges": connected_edges,
            },
            "dataplex_binding": {
                "entry_group": data.get("entry_group", ""),
                "aspect_type": (data.get("dataplex_aspect_type") or {}).get("aspect_type_id", "okf-governance-template"),
                "spanner_entry_name": spanner_entry.get("dataplex_entry_name", "") if spanner_entry else "",
                "spanner_linked_resource": spanner_entry.get("linked_resource", "") if spanner_entry else "",
                "status": data.get("status", "SYNCED_LIVE"),
            },
        }
        return data

    @app.get("/api/catalog", response_class=JSONResponse)
    async def api_catalog_inspect(
        focus_tag: str | None = Query(default=None),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Inspect Dataplex Universal Catalog + optional node-scoped Spanner governance (Zero GCS reads)."""
        t0 = time.perf_counter()
        cache_key = ("catalog", (focus_tag or "").strip())
        if not refresh:
            cached = state.catalog_cache.get(cache_key)
            if cached is not None:
                out = dict(cached)
                out["cached"] = True
                out["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
                return out
        repo_inst = state.get_repo()
        data = await asyncio.to_thread(
            _build_node_focused_catalog_payload,
            repo_inst,
            focus_tag=focus_tag,
            force_sync=False,
        )
        data["cached"] = False
        data["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        state.catalog_cache.set(cache_key, data)
        return data

    @app.post("/api/catalog/sync", response_class=JSONResponse)
    async def api_catalog_sync(focus_tag: str | None = Query(default=None)) -> dict[str, Any]:
        t0 = time.perf_counter()
        repo_inst = state.get_repo()
        state.catalog_cache.clear()
        data = await asyncio.to_thread(
            _build_node_focused_catalog_payload,
            repo_inst,
            focus_tag=focus_tag,
            force_sync=True,
        )
        data["cached"] = False
        data["execution_time_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        state.catalog_cache.set(("catalog", (focus_tag or "").strip()), data)
        return data

    async def _get_or_create_query_session(
        session_id: str | None = None,
        *,
        force_new: bool = False,
    ) -> dict[str, Any]:
        clean_id = (session_id or "").strip()
        if not force_new and clean_id and clean_id in state.sessions_meta:
            existing = await state.session_service.get_session(
                app_name="okf_unified_query",
                user_id="workbench_user",
                session_id=clean_id,
            )
            if existing is None:
                await state.session_service.create_session(
                    app_name="okf_unified_query",
                    user_id="workbench_user",
                    session_id=clean_id,
                )
            return state.sessions_meta[clean_id]

        target_id = clean_id if (clean_id and not force_new) else f"qsess-{uuid.uuid4().hex[:10]}"
        adk_sess = await state.session_service.create_session(
            app_name="okf_unified_query",
            user_id="workbench_user",
            session_id=target_id,
        )
        meta: dict[str, Any] = {
            "session_id": adk_sess.id,
            "user_id": "workbench_user",
            "turn_count": 0,
            "history": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        state.sessions_meta[adk_sess.id] = meta
        return meta

    async def _execute_query_turn(
        *,
        job: dict[str, Any],
        session_id: str,
        question: str,
        focus_tag: str | None,
        category: str | None,
        model_name: str,
        event_queue: asyncio.Queue[dict[str, Any] | None] | None = None,
    ) -> None:
        sess_meta = state.sessions_meta.get(session_id) or await _get_or_create_query_session(session_id)
        t_start = time.perf_counter()
        t_cursor = t_start

        def _emit(ev_type: str, data: dict[str, Any]) -> None:
            if event_queue is not None:
                event_queue.put_nowait({"event": ev_type, "data": data})

        try:
            raw_focus = focus_tag if isinstance(focus_tag, str) else ""
            has_ctrl = any(ch in raw_focus for ch in ("\r", "\n", "\x00"))
            clean_focus = raw_focus.strip() or None
            focus_ok = not has_ctrl and (clean_focus is None or bool(_FOCUS_TAG_SAFE_RE.match(clean_focus)))
            effective_focus = clean_focus if focus_ok else None
            prompt_ctx = (
                f"[Active Equipment/Concept Selection in Workbench: {effective_focus}]\n{question}"
                if effective_focus
                else question
            )
            sec = check_query_prompt_security(f"{raw_focus}\n{category or ''}\n{prompt_ctx}")
            blocked = sec.get("filterMatchState") == "MATCH_FOUND" or not focus_ok
            threat_cat = (
                sec.get("violation_type") or "POLICY_VIOLATION"
                if sec.get("filterMatchState") == "MATCH_FOUND"
                else "INVALID_FOCUS_TAG"
            )
            reason = (
                sec.get("matched_pattern") or "Adversarial directive detected"
                if sec.get("filterMatchState") == "MATCH_FOUND"
                else "focus_tag contains disallowed syntax"
            )

            t_now = time.perf_counter()
            step0 = {
                "step_index": 0,
                "phase": "STEP 0 // GUARDRAIL",
                "title": "Model Armor & Prompt Injection Inspection",
                "status": "BLOCKED" if blocked else "COMPLETED",
                "duration_ms": round((t_now - t_cursor) * 1000, 1),
                "detail": f"Blocked ({threat_cat}): {reason}" if blocked else "Input verified clean.",
            }
            t_cursor = t_now
            job["steps"].append(step0)
            _emit("step", step0)

            if blocked:
                t_end = time.perf_counter()
                s_sum, tot = compute_telemetry_totals(job["steps"], t_end - t_start)
                job.update(
                    {
                        "status": "COMPLETED",
                        "blocked_by_guardrail": True,
                        "answer_markdown": (
                            f"### Security Guardrail Intervention\n\n"
                            f"Request blocked by pre-flight guardrail (`{threat_cat}`): {reason}"
                        ),
                        "steps_sum_ms": s_sum,
                        "total_duration_ms": tot,
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                _emit("done", job)
                return

            if os.environ.get("QUERY_WEB_TEST_FAST_AGENT", "false").lower() in ("true", "1"):
                target_tag = effective_focus or ""
                if target_tag:
                    raw_lookup = lookup_entity_and_parameters(target_tag)
                    summary = _summarize_tool_output("lookup_entity_and_parameters", raw_lookup)
                    tname = "lookup_entity_and_parameters"
                    targs = {"entity_tag_or_id": target_tag}
                else:
                    raw_lookup = hybrid_search_okf_spanner(query=question, top_k=5)
                    summary = _summarize_tool_output("hybrid_search_okf_spanner", raw_lookup)
                    tname = "hybrid_search_okf_spanner"
                    targs = {"query": question, "top_k": 5}
                t_tool = time.perf_counter()
                tc = {
                    "call_index": 1,
                    "tool_name": tname,
                    "description": TOOL_DESCRIPTIONS[tname],
                    "args": targs,
                    "status": "COMPLETED",
                    "duration_ms": round((t_tool - t_cursor) * 1000, 1),
                    "summary": summary["summary"],
                    "metrics": summary["metrics"],
                }
                job["tool_calls"].append(tc)
                _emit("tool_call", tc)
                st1 = {
                    "step_index": 1,
                    "phase": "STEP 1 // ADK TOOL CALL #1",
                    "title": f"{tname} ({model_name})",
                    "status": "COMPLETED",
                    "duration_ms": tc["duration_ms"],
                    "detail": summary["summary"],
                }
                job["steps"].append(st1)
                _emit("step", st1)

                scope_label = target_tag or "All Spanner Concepts"
                answer_md = (
                    f"### Grounded Spanner Retrieval (`{scope_label}` · `{model_name}`)\n\n"
                    f"- **Summary:** {summary['summary']}\n"
                    f"- **Model:** `{model_name}`"
                )
                _emit("token", {"text": answer_md})
                t_end = time.perf_counter()
                s_sum, tot = compute_telemetry_totals(job["steps"], t_end - t_start)
                job.update(
                    {
                        "status": "COMPLETED",
                        "answer_markdown": answer_md,
                        "referenced_tags": [target_tag] if target_tag else [],
                        "steps_sum_ms": s_sum,
                        "total_duration_ms": tot,
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                sess_meta.setdefault("history", []).append(
                    {"turn": job.get("turn_count", 1), "question": question, "model": model_name}
                )
                _emit("done", job)
                return

            tool_counter = 0

            def _wrap_tool(fn: Any) -> Any:
                import functools

                tname = fn.__name__

                @functools.wraps(fn)
                def _wrapped(*args: Any, **kwargs: Any) -> Any:
                    nonlocal tool_counter, t_cursor
                    tool_counter += 1
                    idx = tool_counter
                    t_ts = time.perf_counter()
                    tc = {
                        "call_index": idx,
                        "tool_name": tname,
                        "description": TOOL_DESCRIPTIONS.get(tname, tname),
                        "args": kwargs or {"args": list(args)},
                        "status": "RUNNING",
                        "duration_ms": None,
                        "summary": f"Running {tname} against Cloud Spanner...",
                        "metrics": {},
                    }
                    job["tool_calls"].append(tc)
                    _emit("tool_call", tc)
                    try:
                        res = fn(*args, **kwargs)
                        t_te = time.perf_counter()
                        dur = round((t_te - t_ts) * 1000, 1)
                        t_cursor = t_te
                        sinfo = _summarize_tool_output(tname, res)
                        tc.update({"status": "COMPLETED", "duration_ms": dur, **sinfo})
                        st_rec = {
                            "step_index": len(job["steps"]),
                            "call_index": idx,
                            "phase": f"STEP {len(job['steps'])} // ADK TOOL #{idx}",
                            "title": tname,
                            "status": "COMPLETED",
                            "duration_ms": dur,
                            "detail": sinfo["summary"],
                        }
                        job["steps"].append(st_rec)
                        _emit("tool_call", tc)
                        _emit("step", st_rec)
                        return res
                    except Exception as exc:
                        t_te = time.perf_counter()
                        tc.update(
                            {
                                "status": "ERROR",
                                "duration_ms": round((t_te - t_ts) * 1000, 1),
                                "summary": f"Error: {exc}",
                            }
                        )
                        _emit("tool_call", tc)
                        raise

                return _wrapped

            agent = _create_instrumented_query_agent(model_name=model_name, wrap_tool=_wrap_tool)
            runner = Runner(
                agent=agent,
                app_name="okf_unified_query",
                session_service=state.session_service,
            )
            await _get_or_create_query_session(session_id, force_new=False)
            content = types.Content(role="user", parts=[types.Part.from_text(text=prompt_ctx)])
            parts_out: list[str] = []
            saw_partial_q = False
            async for event in runner.run_async(
                user_id="workbench_user",
                session_id=session_id,
                new_message=content,
                run_config=RunConfig(streaming_mode=StreamingMode.SSE),
            ):
                is_partial = bool(getattr(event, "partial", False))
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if getattr(part, "text", None) and not getattr(part, "thought", False):
                            if is_partial:
                                saw_partial_q = True
                                parts_out.append(part.text)
                                _emit("token", {"text": part.text})
                            elif not saw_partial_q:
                                parts_out.append(part.text)
                                _emit("token", {"text": part.text})
                if not is_partial:
                    saw_partial_q = False

            answer_md = "".join(parts_out).strip() or "No response text generated."
            t_end = time.perf_counter()
            synth_step = {
                "step_index": len(job["steps"]),
                "phase": "FINAL // SYNTHESIS",
                "title": f"Grounded Answer ({model_name})",
                "status": "COMPLETED",
                "duration_ms": round(max(0.0, (t_end - t_cursor) * 1000), 1),
                "detail": f"Synthesized {len(answer_md)} chars across {len(job['tool_calls'])} Spanner tool call(s).",
            }
            job["steps"].append(synth_step)
            _emit("step", synth_step)
            ref_tags = _extract_referenced_tags(answer_md)
            if effective_focus and effective_focus not in ref_tags:
                ref_tags.insert(0, effective_focus)
            s_sum, tot = compute_telemetry_totals(job["steps"], t_end - t_start)
            job.update(
                {
                    "status": "COMPLETED",
                    "answer_markdown": answer_md,
                    "referenced_tags": ref_tags,
                    "steps_sum_ms": s_sum,
                    "total_duration_ms": tot,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            sess_meta.setdefault("history", []).append(
                {"turn": job.get("turn_count", 1), "question": question, "model": model_name}
            )
            _emit("done", job)
        except QuerySecurityGuardrailError as exc:
            t_end = time.perf_counter()
            s_sum, tot = compute_telemetry_totals(job["steps"], t_end - t_start)
            job.update(
                {
                    "status": "COMPLETED",
                    "blocked_by_guardrail": True,
                    "answer_markdown": f"### Security Guardrail Intervention\n\n- **Reason:** {exc}",
                    "steps_sum_ms": s_sum,
                    "total_duration_ms": tot,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            _emit("done", job)
        except Exception as exc:
            logger.exception("Unified query job %s failed", job["job_id"])
            t_end = time.perf_counter()
            s_sum, tot = compute_telemetry_totals(job["steps"], t_end - t_start)
            job.update(
                {
                    "status": "ERROR",
                    "error": "Query execution failed due to an upstream error.",
                    "steps_sum_ms": s_sum,
                    "total_duration_ms": tot,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            _emit("error", {"error": job["error"], "job_id": job["job_id"]})
        finally:
            if event_queue is not None:
                event_queue.put_nowait(None)

    @app.post("/api/query/session/new", response_class=JSONResponse)
    async def api_query_session_new() -> dict[str, Any]:
        meta = await _get_or_create_query_session(force_new=True)
        return {
            "session_id": meta["session_id"],
            "user_id": meta["user_id"],
            "turn_count": meta["turn_count"],
            "created_at": meta["created_at"],
        }

    @app.get("/api/query/session/{session_id}", response_class=JSONResponse)
    async def api_query_session_inspect(session_id: str) -> dict[str, Any]:
        meta = state.sessions_meta.get(session_id)
        if not meta:
            raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
        return meta

    def _init_query_job(req: UnifiedQueryChatRequest, sess_meta: dict[str, Any], resolved_model: str) -> dict[str, Any]:
        sess_meta["turn_count"] = int(sess_meta.get("turn_count") or 0) + 1
        job_id = f"qjob-{uuid.uuid4().hex[:12]}"
        job: dict[str, Any] = {
            "job_id": job_id,
            "session_id": sess_meta["session_id"],
            "turn_count": sess_meta["turn_count"],
            "question": req.question.strip(),
            "focus_tag": req.focus_tag,
            "category": req.category,
            "model": resolved_model,
            "status": "RUNNING",
            "blocked_by_guardrail": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "completed_at": None,
            "steps_sum_ms": None,
            "total_duration_ms": None,
            "steps": [],
            "tool_calls": [],
            "answer_markdown": None,
            "referenced_tags": [req.focus_tag] if req.focus_tag else [],
            "error": None,
        }
        state.query_jobs[job_id] = job
        return job

    @app.post("/api/query/chat", response_class=JSONResponse)
    async def api_query_chat(req: UnifiedQueryChatRequest, request: Request) -> dict[str, Any]:
        principal = getattr(request.state, "principal", None)
        state.query_rate_limiter.check(principal.email if principal else "local-dev")
        try:
            resolved_model = validate_gemini_model(req.model, default=get_default_query_model())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        question = req.question.strip()
        if not question:
            raise HTTPException(status_code=400, detail="Question must not be empty.")

        sess_meta = await _get_or_create_query_session(req.session_id, force_new=False)
        job = _init_query_job(req, sess_meta, resolved_model)
        asyncio.create_task(
            _execute_query_turn(
                job=job,
                session_id=sess_meta["session_id"],
                question=question,
                focus_tag=req.focus_tag,
                category=req.category,
                model_name=resolved_model,
                event_queue=None,
            )
        )
        return {
            "job_id": job["job_id"],
            "session_id": job["session_id"],
            "turn_count": job["turn_count"],
            "status": "RUNNING",
            "question": question,
            "focus_tag": req.focus_tag,
            "model": resolved_model,
        }

    @app.post("/api/query/chat/stream")
    async def api_query_chat_stream(req: UnifiedQueryChatRequest, request: Request) -> StreamingResponse:
        principal = getattr(request.state, "principal", None)
        state.query_rate_limiter.check(principal.email if principal else "local-dev")
        try:
            resolved_model = validate_gemini_model(req.model, default=get_default_query_model())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        question = req.question.strip()
        if not question:
            raise HTTPException(status_code=400, detail="Question must not be empty.")

        sess_meta = await _get_or_create_query_session(req.session_id, force_new=False)
        job = _init_query_job(req, sess_meta, resolved_model)
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        asyncio.create_task(
            _execute_query_turn(
                job=job,
                session_id=sess_meta["session_id"],
                question=question,
                focus_tag=req.focus_tag,
                category=req.category,
                model_name=resolved_model,
                event_queue=queue,
            )
        )

        async def _sse_generator() -> AsyncIterator[str]:
            init_payload = {
                "job_id": job["job_id"],
                "session_id": job["session_id"],
                "model": resolved_model,
                "turn_count": job["turn_count"],
            }
            yield f"event: start\ndata: {json.dumps(init_payload)}\n\n"
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield f"event: {item['event']}\ndata: {json.dumps(item['data'], ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @app.get("/api/query/jobs/{job_id}", response_class=JSONResponse)
    async def api_query_job_status(job_id: str) -> dict[str, Any]:
        job = state.query_jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Query job '{job_id}' not found.")
        return job

    # ==========================================================================
    # Live Digital Twin APIs (SPEC-20261202-LIVE-DIGITAL-TWIN-V1)
    # ==========================================================================

    @app.get("/api/twin/trains", response_class=JSONResponse)
    async def api_twin_trains(refresh: bool = Query(default=False)) -> dict[str, Any]:
        twin = state.get_twin_engine()
        try:
            trains = await asyncio.to_thread(twin.list_trains, refresh=refresh)
        except Exception as exc:
            logger.warning("api_twin_trains degraded: %s", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "status": "UPSTREAM_UNAVAILABLE_DEGRADED",
                    "detail": "Cloud Spanner unavailable while discovering Digital Twin trains.",
                },
            )
        return {
            "trains": [t.model_dump(mode="json") for t in trains],
            "default_train_id": trains[0].train_id if trains else "",
            "scenarios": list(ALLOWED_FAULT_SCENARIOS),
            "storage_status": twin.store.storage_status,
            "default_model": get_default_twin_model(),
            "default_thinking_level": get_twin_thinking_level(),
            "fallback_model": TWIN_FALLBACK_MODEL,
            "fallback_thinking_level": TWIN_FALLBACK_THINKING_LEVEL,
        }

    @app.get("/api/twin/assets/search", response_class=JSONResponse)
    async def api_twin_assets_search(
        q: str = Query(default="", max_length=128),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> Any:
        twin = state.get_twin_engine()
        try:
            results = await asyncio.to_thread(twin.search_assets, q, limit=limit)
        except Exception as exc:
            logger.warning("api_twin_assets_search degraded: %s", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "status": "UPSTREAM_UNAVAILABLE_DEGRADED",
                    "detail": "Cloud Spanner unavailable while searching Digital Twin assets.",
                },
            )
        return {"query": q, "count": len(results), "assets": results}

    @app.get("/api/twin/topology", response_class=JSONResponse)
    async def api_twin_topology(
        train_id: str = Query(..., min_length=1, max_length=128),
        refresh: bool = Query(default=False),
    ) -> Any:
        twin = state.get_twin_engine()
        try:
            topo = await asyncio.to_thread(twin.get_topology, train_id.strip(), refresh=refresh)
            return topo.model_dump(mode="json")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("api_twin_topology degraded for train=%s: %s", train_id, exc)
            return JSONResponse(
                status_code=503,
                content={
                    "status": "UPSTREAM_UNAVAILABLE_DEGRADED",
                    "detail": f"Cloud Spanner unavailable while compiling topology for '{train_id}'.",
                },
            )

    @app.put("/api/twin/rules", response_class=JSONResponse)
    async def api_twin_update_rule(req: TwinRuleUpdateRequest, request: Request) -> dict[str, Any]:
        twin = state.get_twin_engine()
        principal = getattr(request.state, "principal", None)
        operator = principal.email if principal else "local-dev"
        try:
            updated = await asyncio.to_thread(twin.update_sensor_rule, req, operator_email=operator)
            return updated.model_dump(mode="json")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/twin/history", response_class=JSONResponse)
    async def api_twin_history(
        train_id: str = Query(..., min_length=1, max_length=128),
        sensor_id: str = Query(..., min_length=1, max_length=128),
        window: str = Query(default="15m", pattern="^(60s|15m|1h|24h)$"),
        data_source: DataSourceMode = Query(default=DataSourceMode.SIMULATED),
    ) -> dict[str, Any]:
        twin = state.get_twin_engine()
        try:
            return await asyncio.to_thread(
                twin.get_sensor_history,
                train_id=train_id.strip(),
                sensor_id=sensor_id.strip(),
                window=window,
                data_source=data_source,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/twin/stream")
    async def api_twin_stream(
        request: Request,
        train_id: str = Query(..., min_length=1, max_length=128),
        interval_ms: int = Query(default=1000, ge=500, le=5000),
        max_ticks: int = Query(default=0, ge=0, le=3600),
    ) -> StreamingResponse:
        twin = state.get_twin_engine()
        principal = getattr(request.state, "principal", None)
        operator = principal.email if principal else "local-dev"
        try:
            tr, queue = await twin.subscribe_stream(train_id.strip(), interval_ms=interval_ms)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Cloud Spanner unavailable while initializing Digital Twin stream.",
            ) from exc

        # FIFO evict-oldest cap (<= 5 concurrent streams per user): preserves SAIF DMS bound
        # without locking users out with 429 when proxies delay closing refreshed SSE tabs.
        twin.register_sse_stream(operator, queue, max_streams_per_user=5)
        max_duration = float(os.getenv("TWIN_SSE_MAX_DURATION_SECONDS", "300"))

        async def _twin_sse_gen() -> AsyncIterator[str]:
            started = time.monotonic()
            sent = 0
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    if (time.monotonic() - started) >= max_duration:
                        yield f"event: reconnect\ndata: {json.dumps({'reason': 'max_stream_duration_reached', 'train_id': tr.train_id})}\n\n"
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=5.0)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if msg.get("event") == "__evict__":
                        break
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'], ensure_ascii=False)}\n\n"
                    sent += 1
                    if max_ticks > 0 and sent >= max_ticks:
                        break
            finally:
                twin.unsubscribe_stream(tr, queue)
                twin.unregister_sse_stream(operator, queue)

        return StreamingResponse(
            _twin_sse_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @app.post("/api/twin/scenario", response_class=JSONResponse)
    async def api_twin_scenario(req: FaultScenarioRequest, request: Request) -> dict[str, Any]:
        twin = state.get_twin_engine()
        idem_key = request.headers.get(IDEMPOTENCY_HEADER)
        cached = twin.check_idempotency(idem_key)
        if cached is not None:
            return cached
        principal = getattr(request.state, "principal", None)
        operator = principal.email if principal else "local-dev"
        try:
            res = await asyncio.to_thread(
                twin.set_fault_scenario,
                train_id=req.train_id,
                scenario=req.scenario,
                intensity=req.intensity,
                operator_email=operator,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        twin.store_idempotency(idem_key, res)
        return res

    @app.post("/api/twin/what-if/isolate", response_class=JSONResponse)
    async def api_twin_what_if_isolate(req: WhatIfIsolationRequest, request: Request) -> dict[str, Any]:
        twin = state.get_twin_engine()
        idem_key = request.headers.get(IDEMPOTENCY_HEADER)
        cached = twin.check_idempotency(idem_key)
        if cached is not None:
            return cached
        principal = getattr(request.state, "principal", None)
        operator = principal.email if principal else "local-dev"
        try:
            res = await asyncio.to_thread(
                twin.toggle_what_if_isolation,
                train_id=req.train_id,
                asset_tag=req.asset_tag,
                isolated=req.isolated,
                operator_email=operator,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        twin.store_idempotency(idem_key, res)
        return res

    @app.post("/api/twin/telemetry", status_code=202, response_class=JSONResponse)
    async def api_twin_ingest_telemetry(request: Request) -> dict[str, Any]:
        twin = state.get_twin_engine()
        principal = getattr(request.state, "principal", None)
        caller = principal.email if principal else "local-dev"
        if not twin.check_ingest_rate_limit(caller, max_per_minute=60):
            raise HTTPException(status_code=429, detail="Telemetry ingest rate limit (60 req/min) exceeded.")
        idem_key = request.headers.get(IDEMPOTENCY_HEADER)
        cached = twin.check_idempotency(idem_key)
        if cached is not None:
            return cached
        try:
            raw_body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc
        try:
            res = await asyncio.to_thread(twin.ingest_live_telemetry, raw_body, ingested_by=caller)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Invalid telemetry payload: {exc}") from exc
        twin.store_idempotency(idem_key, res)
        return res

    @app.post("/api/twin/alarms/{alarm_id}/ack", response_class=JSONResponse)
    async def api_twin_ack_alarm(alarm_id: str, req: AlarmAckRequest, request: Request) -> dict[str, Any]:
        twin = state.get_twin_engine()
        idem_key = request.headers.get(IDEMPOTENCY_HEADER)
        cached = twin.check_idempotency(idem_key)
        if cached is not None:
            return cached
        principal = getattr(request.state, "principal", None)
        operator = principal.email if principal else "local-dev"
        try:
            res = await asyncio.to_thread(
                twin.acknowledge_alarm,
                train_id=req.train_id,
                alarm_id=alarm_id,
                data_source=req.data_source,
                acknowledged_by=operator,
                ack_note=req.ack_note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        twin.store_idempotency(idem_key, res)
        return res

    @app.post("/api/twin/diagnose/stream")
    async def api_twin_diagnose_stream(req: TwinDiagnoseRequest, request: Request) -> StreamingResponse:
        twin = state.get_twin_engine()
        principal = getattr(request.state, "principal", None)
        operator = principal.email if principal else "local-dev"
        allowed_cd, wait_sec = twin.check_diagnose_cooldown(operator)
        if not allowed_cd:
            raise HTTPException(
                status_code=429,
                detail=f"AI diagnosis cooldown active (SAIF DMS protection). Retry in {wait_sec}s.",
            )
        try:
            resolved_model = validate_gemini_model(req.model, default=get_default_twin_model())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        try:
            prompt_text = await asyncio.to_thread(
                twin.build_twin_diagnosis_prompt,
                train_id=req.train_id,
                asset_tag=req.asset_tag,
                alarm_id=req.alarm_id,
                question=req.question,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        thinking_primary = get_twin_thinking_level()

        async def _diagnose_sse() -> AsyncIterator[str]:
            yield f"event: start\ndata: {json.dumps({'train_id': req.train_id, 'asset_tag': req.asset_tag, 'model': resolved_model, 'thinking_level': thinking_primary, 'advisory_mode': 'READ_ONLY_ADVISORY'})}\n\n"

            # Pre-flight Model Armor / prompt security check
            try:
                check_query_prompt_security(prompt_text)
            except QuerySecurityGuardrailError as exc:
                yield f"event: error\ndata: {json.dumps({'detail': str(exc), 'blocked_by_guardrail': True})}\n\n"
                return

            async def _run_adk_diagnose(run_model: str, run_thinking: str) -> AsyncIterator[tuple[str, dict[str, Any]]]:
                sess_id = f"twin-diag-{uuid.uuid4().hex[:10]}"
                await state.session_service.create_session(
                    app_name="okf_twin_diagnose",
                    user_id=operator,
                    session_id=sess_id,
                )

                def _noop_wrap(fn: Any) -> Any:
                    return fn

                agent = _create_instrumented_query_agent(
                    model_name=run_model,
                    wrap_tool=_noop_wrap,
                    thinking_level=run_thinking,
                )
                runner = Runner(
                    agent=agent,
                    app_name="okf_twin_diagnose",
                    session_service=state.session_service,
                )
                content = types.Content(role="user", parts=[types.Part.from_text(text=prompt_text)])
                saw_partial = False
                async for ev in runner.run_async(
                    user_id=operator,
                    session_id=sess_id,
                    new_message=content,
                    run_config=RunConfig(streaming_mode=StreamingMode.SSE),
                ):
                    is_partial = bool(getattr(ev, "partial", False))
                    if ev.content and ev.content.parts:
                        for part in ev.content.parts:
                            if getattr(part, "text", None) and not getattr(part, "thought", False):
                                if is_partial:
                                    saw_partial = True
                                    yield ("token", {"text": part.text})
                                elif not saw_partial:
                                    yield ("token", {"text": part.text})
                    if not is_partial:
                        saw_partial = False

            used_model = resolved_model
            used_thinking = thinking_primary
            emitted_tokens: list[str] = []
            try:
                async for ev_name, ev_data in _run_adk_diagnose(resolved_model, thinking_primary):
                    if ev_name == "token":
                        emitted_tokens.append(ev_data["text"])
                    yield f"event: {ev_name}\ndata: {json.dumps(ev_data, ensure_ascii=False)}\n\n"
            except Exception as primary_exc:
                # Automatic failover to Gemini 4 Hydrogen (LOW thinking) per user requirement
                logger.warning(
                    "Twin AI diagnosis primary (%s/%s) failed (%s); failing over to %s/%s.",
                    resolved_model,
                    thinking_primary,
                    primary_exc,
                    TWIN_FALLBACK_MODEL,
                    TWIN_FALLBACK_THINKING_LEVEL,
                )
                used_model = TWIN_FALLBACK_MODEL
                used_thinking = TWIN_FALLBACK_THINKING_LEVEL
                yield f"event: fallback\ndata: {json.dumps({'from_model': resolved_model, 'to_model': used_model, 'thinking_level': used_thinking, 'reason': str(primary_exc)[:180]})}\n\n"
                try:
                    async for ev_name, ev_data in _run_adk_diagnose(used_model, used_thinking):
                        if ev_name == "token":
                            emitted_tokens.append(ev_data["text"])
                        yield f"event: {ev_name}\ndata: {json.dumps(ev_data, ensure_ascii=False)}\n\n"
                except Exception as fallback_exc:
                    yield f"event: error\ndata: {json.dumps({'status': 'UPSTREAM_UNAVAILABLE_DEGRADED', 'detail': f'AI Diagnosis unavailable after Hydrogen (LOW) failover: {fallback_exc}'})}\n\n"
                    return

            yield f"event: done\ndata: {json.dumps({'model': used_model, 'thinking_level': used_thinking, 'advisory_mode': 'READ_ONLY_ADVISORY', 'chars': len(''.join(emitted_tokens))})}\n\n"

        return StreamingResponse(
            _diagnose_sse(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    return app


app = create_unified_app()


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run("unified_web.server:app", host="0.0.0.0", port=port, reload=False)
