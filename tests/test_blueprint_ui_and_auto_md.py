"""Unit and Property-Based Tests for SPEC-20261129-BLUEPRINT-UI-AND-AUTO-MD-LOAD.

Verifies:
1. Cold-start zero-reload extracted `.md` loading via on-demand GCS fallback (`GET /api/okf/{concept_id}`),
   atomic local caching, 404 on missing blob, explicit 503 UPSTREAM_UNAVAILABLE_DEGRADED on GCS outage,
   and strict anti-path-traversal validation (Unit + Hypothesis PBT).
2. Singleflight concurrency locking in `BundleManifestStore.get_manifest()`.
3. Parallel atomic GCS `.md` download in `sync_bundle_from_gcs()`.
4. Industrial Blueprint Light/Dark UI contracts, Query-first default tab, 2x3 scenario cards,
   interactive Blueprint SVG graph controls, and Node.js ESM checks (`normalizeTheme`, `clampZoom`).
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from query_agent.spanner.repository import SpannerGraphRepository
from unified_web.manifest import BundleManifestStore
from unified_web.server import (
    OkfGcsHydrationError,
    _validate_okf_concept_id,
    create_unified_app,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "unified_web" / "static"


def _make_sample_okf_md(tag: str, title: str) -> str:
    return (
        "---\n"
        f"concept_id: equipment/{tag}\n"
        f"title: {title}\n"
        "sources:\n"
        "  - resource: data_sheets/sample_ds.pdf\n"
        "    role: PRIMARY\n"
        "---\n\n"
        f"# {title}\n\n"
        f"Operating pressure for **{tag}** is 42.5 barg.\n"
    )


def test_cold_start_okf_md_hydrates_from_gcs_on_demand_without_reload(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """When /tmp/okf_bundle is empty on Cloud Run cold start, GET /api/okf/{id} hydrates from GCS immediately."""
    bundle_dir = tmp_path / "empty_cold_bundle"
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("USE_GCS_STORAGE", "true")
    monkeypatch.setenv("DESTINATION_GCS_BUCKET", "test-okf-bucket")
    monkeypatch.setenv("DESTINATION_GCS_PREFIX", "okf_bundle")
    monkeypatch.setenv("IAP_JWT_ENFORCEMENT", "false")
    monkeypatch.setenv("OUTPUT_BUNDLE_DIR", str(bundle_dir))
    monkeypatch.setenv("REFERENCE_RAW_DIR", str(raw_dir))

    sample_md = _make_sample_okf_md("RH-E-9A", "RHR Heat Exchanger RH-E-9A")
    download_calls: list[str] = []

    def fake_download_from_gcs(concept_id: str, bdir: Path) -> Path | None:
        download_calls.append(concept_id)
        if concept_id == "equipment/RH-E-9A":
            target = bdir / "equipment" / "RH-E-9A.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sample_md, encoding="utf-8")
            return target
        return None

    monkeypatch.setattr("unified_web.server._download_okf_md_from_gcs", fake_download_from_gcs)

    store = BundleManifestStore()
    monkeypatch.setattr(
        store,
        "get_manifest",
        lambda force_refresh=False: {
            "raw_pdfs": [],
            "okf_files": [],
            "raw_pdf_count": 0,
            "okf_file_count": 1,
            "conflict_count": 0,
            "sync_version": "abc123",
        },
    )

    app = create_unified_app(
        repo=SpannerGraphRepository(use_in_memory=True),
        manifest_store=store,
    )
    client = TestClient(app)

    # First click on cold start: local disk is empty -> hydrates from GCS automatically!
    r1 = client.get("/api/okf/equipment/RH-E-9A")
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["status"] == "success"
    assert body1["concept_id"] == "equipment/RH-E-9A"
    assert body1["cache_source"] == "gcs_on_demand"
    assert "42.5 barg" in body1["raw_markdown"]
    assert download_calls == ["equipment/RH-E-9A"]

    # Second click: served directly from local cache with zero GCS calls
    r2 = client.get("/api/okf/equipment/RH-E-9A")
    assert r2.status_code == 200
    assert r2.json()["cache_source"] == "local"
    assert len(download_calls) == 1

    # Missing blob in GCS returns clean 404
    r_missing = client.get("/api/okf/equipment/DOES-NOT-EXIST")
    assert r_missing.status_code == 404


def test_okf_md_gcs_outage_returns_explicit_503_degraded_zero_mockups(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """WAF Pillar 3 + Rule 13: GCS outage returns explicit 503 UPSTREAM_UNAVAILABLE_DEGRADED, never fake data."""
    monkeypatch.setenv("USE_GCS_STORAGE", "true")
    monkeypatch.setenv("DESTINATION_GCS_BUCKET", "test-okf-bucket")
    monkeypatch.setenv("IAP_JWT_ENFORCEMENT", "false")
    monkeypatch.setenv("OUTPUT_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setenv("REFERENCE_RAW_DIR", str(tmp_path / "raw"))

    def failing_download(concept_id: str, bdir: Path) -> Path | None:
        raise OkfGcsHydrationError("Simulated GCS timeout")

    monkeypatch.setattr("unified_web.server._download_okf_md_from_gcs", failing_download)

    app = create_unified_app(
        repo=SpannerGraphRepository(use_in_memory=True),
        manifest_store=BundleManifestStore(),
    )
    client = TestClient(app)

    res = client.get("/api/okf/equipment/P-101")
    assert res.status_code == 503
    payload = res.json()
    assert payload["status"] == "UPSTREAM_UNAVAILABLE_DEGRADED"
    assert payload["retryable"] is True
    assert "raw_markdown" not in payload


@settings(max_examples=50)
@given(
    candidate=st.one_of(
        # Arbitrary-prefix traversal / backslash / control-character payloads
        st.builds(
            lambda p, bad: f"{p}{bad}",
            st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-/", min_size=0, max_size=12),
            st.sampled_from(["..", "../etc/passwd", "..\\secret", "a\x00b", "a\nb", "foo\\bar"]),
        ),
        # True leading-slash absolute-path payloads
        st.builds(
            lambda suffix: f"/{suffix}",
            st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-/", min_size=1, max_size=24),
        ),
    )
)
def test_pbt_okf_concept_id_traversal_always_rejected(candidate: str) -> None:
    """Property-Based Test: traversal, absolute paths, or control characters in concept_id are 100% rejected."""
    bundle_dir = REPO_ROOT / "tmp_pbt_bundle"
    try:
        _validate_okf_concept_id(candidate, bundle_dir)
    except ValueError:
        return
    raise AssertionError(f"Expected ValueError for malicious concept_id={candidate!r}")


@settings(max_examples=40)
@given(
    category=st.sampled_from(["equipment", "instruments", "standards", "procedures"]),
    tag=st.from_regex(r"[A-Z]{1,4}-[0-9]{1,4}[A-Z]?", fullmatch=True),
)
def test_pbt_valid_nested_concept_ids_resolve_inside_bundle_root(category: str, tag: str) -> None:
    """Property-Based Test: valid engineering concept IDs always resolve strictly inside bundle_dir."""
    bundle_dir = REPO_ROOT / "tmp_pbt_bundle"
    clean_id, target = _validate_okf_concept_id(f"{category}/{tag}.md", bundle_dir)
    assert clean_id == f"{category}/{tag}"
    assert target.is_relative_to(bundle_dir.resolve())
    assert target.name == f"{tag}.md"


def test_manifest_store_singleflight_prevents_concurrent_startup_rebuild_race(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """Concurrent startup calls to get_manifest() share one single GCS/manifest load."""
    monkeypatch.setenv("USE_GCS_STORAGE", "true")
    monkeypatch.setenv("OUTPUT_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setenv("REFERENCE_RAW_DIR", str(tmp_path / "raw"))

    store = BundleManifestStore(ttl_seconds=60.0)
    gcs_load_calls = 0
    call_lock = threading.Lock()

    def slow_gcs_manifest() -> dict[str, Any]:
        nonlocal gcs_load_calls
        time.sleep(0.08)
        with call_lock:
            gcs_load_calls += 1
        return {
            "schema_version": "2.2",
            "generated_at": "2026-11-29T00:00:00Z",
            "sync_version": "singleflight123",
            "raw_pdf_count": 3,
            "okf_file_count": 335,
            "conflict_count": 10,
            "raw_subfolders": {},
            "okf_categories": {"equipment": 335},
            "raw_pdfs": [],
            "okf_files": [],
        }

    monkeypatch.setattr(store, "_try_load_gcs_manifest", slow_gcs_manifest)

    results: list[dict[str, Any]] = []
    threads = [
        threading.Thread(target=lambda: results.append(store.get_manifest(force_refresh=False)))
        for _ in range(6)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 6
    assert gcs_load_calls == 1
    assert all(r["sync_version"] == "singleflight123" for r in results)


def test_blueprint_ui_theme_query_first_and_scenario_contracts() -> None:
    """Verify Light Industrial Blueprint default, Dark toggle, Query-first startup, 3-tab Studio & 6 Scenario Cards."""
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "css" / "workbench.css").read_text(encoding="utf-8")
    qry_js = (STATIC_DIR / "js" / "query-tab.js").read_text(encoding="utf-8")
    ext_js = (STATIC_DIR / "js" / "extractor-tab.js").read_text(encoding="utf-8")
    state_js = (STATIC_DIR / "js" / "state.js").read_text(encoding="utf-8")
    graph_js = (STATIC_DIR / "js" / "graph-canvas.js").read_text(encoding="utf-8")

    # Light Industrial Blueprint default + Dark toggle + Left rail toggle
    assert 'data-theme="light"' in index_html
    assert 'id="btn-theme-toggle"' in index_html
    assert 'id="btn-toggle-sidebar"' in index_html
    assert '[data-theme="light"]' in css
    assert '[data-theme="dark"]' in css
    assert "--bg-graph-dots" in css

    # Query-first default active tab & panel
    assert 'id="tab-btn-query" class="wb-tab active"' in index_html
    assert 'id="panel-query" class="wb-panel active"' in index_html
    assert ': "query"' in state_js

    # 3-tab Right Context Studio + Blueprint Graph Controls + Inspector Dock
    assert 'data-insp="graph"' in index_html
    assert 'data-insp="dossier"' in index_html
    assert 'data-insp="catalog"' in index_html
    assert 'id="btn-zoom-in"' in index_html
    assert 'id="btn-zoom-out"' in index_html
    assert 'id="btn-zoom-reset"' in index_html
    assert 'id="graph-inspector-dock"' in index_html
    assert "CONNECTS_TO" in index_html
    assert "MONITORS_OR_TRIPS" in index_html
    assert "DERIVED_FROM" in index_html

    # Q1 Quick Chips removed (deduplicated), Q3 Demo Queries Menu, Q5 Flat 2-Tab Color-Coded Registry, Option 1A Legend & Option 3A Mode Banner
    assert 'id="btn-toggle-quick-chips"' not in index_html
    assert 'id="qry-prompt-tray"' not in index_html
    assert 'id="btn-demo-queries-menu"' in index_html
    assert 'id="demo-queries-popover"' in index_html
    assert 'id="qry-rail-tab-equipment"' in index_html
    assert 'id="qry-rail-tab-concepts"' in index_html
    assert 'id="qry-group-filter"' in index_html
    assert "wb-registry-item" in css
    assert 'id="graph-mode-banner"' in index_html
    assert 'id="edge-count-CONNECTS_TO"' in index_html
    assert 'id="edge-count-MONITORS_OR_TRIPS"' in index_html
    assert 'id="edge-count-DERIVED_FROM"' in index_html
    assert "wb-node-legend-row" in index_html
    assert "wb-edge-flow-anim" in css
    assert "wb-blast-pulse" in css
    assert "syncFocusQueryGuard" in qry_js
    assert "/api/raw-pdf" not in qry_js
    assert "/api/gcs/" not in qry_js

    # Extractor auto-retry, degraded 503 handling & interactive Cancel button
    assert "UPSTREAM_UNAVAILABLE_DEGRADED" not in ext_js or "503" in ext_js
    assert "firstErr?.status === 503" in ext_js
    assert "btn-retry-okf-concept" in ext_js
    assert 'id="btn-banner-cancel-extract"' in index_html
    assert "/cancel" in ext_js
    assert "clampZoom" in graph_js
    assert "filterGraphElements" in graph_js
    assert "computeOverlayAnalysis" in graph_js


def test_adk_extracter_agent_sets_bounded_http_timeout_and_interactive_cancel_works(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """RCA-20261130-04: Verify ADK Gemini sets HttpOptions(timeout) and interactive Cancel unlocks UI."""
    from extracter_agent.agent.orchestrator import create_extracter_agent

    monkeypatch.setenv("EXTRACTER_LLM_HTTP_TIMEOUT_MS", "150000")
    agent = create_extracter_agent(model_name="gemini-4-carbon")
    http_opts = (agent.model.client_kwargs or {}).get("http_options")
    assert http_opts is not None
    assert http_opts.timeout == 150000

    monkeypatch.setenv("USE_GCS_STORAGE", "false")
    monkeypatch.setenv("IAP_JWT_ENFORCEMENT", "false")
    monkeypatch.setenv("OUTPUT_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setenv("REFERENCE_RAW_DIR", str(tmp_path / "raw"))

    app = create_unified_app(
        repo=SpannerGraphRepository(use_in_memory=True),
        manifest_store=BundleManifestStore(),
    )
    wb_state = app.state.workbench
    cancel_ev = threading.Event()
    wb_state.extract_jobs["ijob-testcancel"] = {
        "_interactive_v2": True,
        "_lock": threading.Lock(),
        "_cancel_event": cancel_ev,
        "job_id": "ijob-testcancel",
        "status": "RUNNING",
        "model": "gemini-4-carbon",
        "target_pdf": "data_sheets/sample.pdf",
        "sync_to_spanner": True,
        "prompt": "test",
        "started_at": "2026-11-30T00:00:00Z",
        "finished_at": None,
        "events": [{"seq": 0, "event": "start", "data": {}, "ts": 0.0}],
        "reply_markdown": "",
        "spanner_counts": {},
        "total_duration_ms": None,
        "error": None,
    }

    client = TestClient(app)
    assert client.get("/api/extractor/interactive/active").json()["active"]["job_id"] == "ijob-testcancel"

    cancel_res = client.post("/api/extractor/interactive/ijob-testcancel/cancel")
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "CANCELLED"
    assert cancel_ev.is_set()
    assert client.get("/api/extractor/interactive/active").json()["active"] is None

    ev_res = client.get("/api/extractor/interactive/ijob-testcancel/events?after_seq=0")
    assert ev_res.status_code == 200
    assert ev_res.json()["status"] == "CANCELLED"
    assert any(ev["data"].get("cancelled") for ev in ev_res.json()["events"])


def test_all_6_gemini_components_enforce_standardized_thinking_levels_and_fallbacks(
    monkeypatch,
) -> None:
    """Verify standardized ThinkingConfig(MEDIUM) across all 6 Gemini components + Vision Hydrogen(LOW) fallback."""
    from types import SimpleNamespace

    from extracter_agent.agent.classifier import CognitiveClassifier
    from extracter_agent.agent.orchestrator import create_extracter_agent
    from extracter_agent.pdf import processor as proc
    from query_agent.classifier import CognitiveQueryClassifier
    from query_agent.orchestrator import create_query_agent
    from unified_web.server import _create_instrumented_query_agent

    monkeypatch.delenv("VISION_PRIMARY_THINKING_LEVEL", raising=False)
    monkeypatch.delenv("VISION_FALLBACK_THINKING_LEVEL", raising=False)
    monkeypatch.delenv("EXTRACTER_THINKING_LEVEL", raising=False)
    monkeypatch.delenv("EXTRACTER_CLASSIFIER_THINKING_LEVEL", raising=False)
    monkeypatch.delenv("QUERY_THINKING_LEVEL", raising=False)
    monkeypatch.delenv("QUERY_CLASSIFIER_THINKING_LEVEL", raising=False)

    # 1. PDF Vision: Primary MEDIUM -> Fallback gemini-4-hydrogen LOW
    assert proc.VISION_PRIMARY_THINKING_LEVEL == "MEDIUM"
    assert proc.VISION_FALLBACK_MODEL == "gemini-4-hydrogen"
    assert proc.VISION_FALLBACK_THINKING_LEVEL == "LOW"

    # 2. ADK Extractor Orchestrator: default Carbon (or selected UI model) + MEDIUM
    ext_agent = create_extracter_agent(model_name="gemini-4-carbon")
    assert str(ext_agent.generate_content_config.thinking_config.thinking_level).endswith("MEDIUM")

    # 3. Extractor Intent Classifier: default Carbon (or selected UI model) + MEDIUM
    captured_ext_cls: list[Any] = []

    class _FakeClsClient:
        def __init__(self, sink: list[Any]) -> None:
            self.models = SimpleNamespace(
                generate_content=lambda **kw: (sink.append(kw), SimpleNamespace(parsed=None, text='{"intent":"OTHERS","confidence":0.9,"reasoning":"ok","target_entities":[],"raw_sources":[]}'))[1]
            )

    ext_cls = CognitiveClassifier(client=_FakeClsClient(captured_ext_cls), model_name="gemini-4-carbon")
    ext_cls.classify_intent("Audit bundle")
    assert captured_ext_cls[0]["model"] == "gemini-4-carbon"
    assert str(captured_ext_cls[0]["config"].thinking_config.thinking_level).endswith("MEDIUM")

    # 4. ADK Query Orchestrator (Web): Hydrogen (or selected UI model) + MEDIUM
    web_q_agent = _create_instrumented_query_agent(model_name="gemini-4-hydrogen", wrap_tool=lambda f: f)
    assert str(web_q_agent.generate_content_config.thinking_config.thinking_level).endswith("MEDIUM")

    # 5. ADK Query Orchestrator (Standalone): Hydrogen (or selected UI model) + MEDIUM
    sa_q_agent = create_query_agent(model_name="gemini-4-hydrogen")
    assert str(sa_q_agent.generate_content_config.thinking_config.thinking_level).endswith("MEDIUM")

    # 6. Query Intent Classifier: default Hydrogen (or selected UI model) + MEDIUM
    captured_q_cls: list[Any] = []
    q_cls = CognitiveQueryClassifier(client=_FakeClsClient(captured_q_cls))
    assert q_cls.model_name == "gemini-4-hydrogen"
    q_cls.classify_query("Check HAZOP")
    assert str(captured_q_cls[0]["config"].thinking_config.thinking_level).endswith("MEDIUM")


def test_all_7_adk_runner_run_async_sites_use_streaming_mode_sse() -> None:
    """RCA-20261130-06 + SPEC-20261202-LIVE-DIGITAL-TWIN-V1: Every ADK runner.run_async() call site across Extractor, Query, Twin Diagnosis & Batch Jobs must use StreamingMode.SSE."""
    targets = [
        (REPO_ROOT / "unified_web" / "server.py", 4),
        (REPO_ROOT / "scripts" / "pipeline_job_runner.py", 1),
        (REPO_ROOT / "extracter_agent" / "web_server.py", 2),
        (REPO_ROOT / "query_agent" / "web_server.py", 1),
    ]
    for path, expected_count in targets:
        src = path.read_text(encoding="utf-8")
        run_count = src.count("runner.run_async(")
        sse_count = src.count("StreamingMode.SSE")
        assert run_count == expected_count, f"{path.name}: expected {expected_count} run_async, found {run_count}"
        assert sse_count >= expected_count, f"{path.name}: missing StreamingMode.SSE on runner.run_async"


def test_normalize_and_list_okf_ignore_hidden_temp_files_during_cold_warmup(
    tmp_path: Path,
) -> None:
    """Q2 Regression (RCA-20261130-03): hidden .tmp_okf_* files must never trigger FileNotFoundError."""
    from extracter_agent.web_server import _normalize_seeded_bundle, list_all_okf_files

    eq_dir = tmp_path / "equipment"
    eq_dir.mkdir(parents=True, exist_ok=True)
    (eq_dir / "P-101.md").write_text(_make_sample_okf_md("P-101", "Feed Pump P-101"), encoding="utf-8")
    # Simulate in-flight atomic temp files from concurrent GCS warmup
    (eq_dir / ".tmp_okf_inflight1.tmp").write_text("partial", encoding="utf-8")
    (eq_dir / ".tmp_okf_inflight2.md").write_text("partial", encoding="utf-8")

    _normalize_seeded_bundle(tmp_path)
    listed = list_all_okf_files(tmp_path)
    assert [item["concept_id"] for item in listed] == ["equipment/P-101"]


def test_spanner_hierarchy_summary_dynamically_computes_portable_recommended_focus(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """Q4/Q5 Regression: summary computes recommended_focus dynamically from live DB (zero hardcoded tags) and supports category=concepts."""
    from query_agent.models.schemas import EngineeringEntityNode, OkfConceptNode

    monkeypatch.setenv("USE_GCS_STORAGE", "false")
    monkeypatch.setenv("IAP_JWT_ENFORCEMENT", "false")
    monkeypatch.setenv("OUTPUT_BUNDLE_DIR", str(tmp_path / "bundle"))
    monkeypatch.setenv("REFERENCE_RAW_DIR", str(tmp_path / "raw"))

    repo = SpannerGraphRepository(use_in_memory=True)
    repo._mem_concepts["equipment/C-900"] = OkfConceptNode(
        concept_id="equipment/C-900",
        name="Custom Compressor C-900",
        category="equipment",
        unit="Unit 9",
        body_markdown="# C-900",
        has_conflict=True,
        conflict_count=1,
        md5_hash="md5-c900",
    )
    repo._mem_entities["EQ:C-900"] = EngineeringEntityNode(
        entity_id="EQ:C-900",
        entity_type="EQUIPMENT",
        canonical_tag="C-900",
        name="Custom Compressor C-900",
        unit="Unit 9",
        concept_id="equipment/C-900",
    )
    repo._mem_concepts["standards/API-520"] = OkfConceptNode(
        concept_id="standards/API-520",
        name="API 520 Relief Sizing",
        category="standards",
        body_markdown="# API 520",
        has_conflict=False,
        md5_hash="md5-api520",
    )

    app = create_unified_app(repo=repo, manifest_store=BundleManifestStore())
    client = TestClient(app)

    sum_res = client.get("/api/spanner/hierarchy/summary?refresh=true")
    assert sum_res.status_code == 200
    body = sum_res.json()
    assert body["recommended_focus"] is not None
    assert body["recommended_focus"]["canonical_tag"] == "C-900"
    assert body["recommended_focus"]["node_type"] == "EQUIPMENT"

    # Flat Concepts tab query returns non-equipment knowledge concepts
    con_res = client.get("/api/spanner/hierarchy/items?category=concepts")
    assert con_res.status_code == 200
    con_items = con_res.json()["items"]
    assert any(i["concept_id"] == "standards/API-520" for i in con_items)
    assert all(i.get("canonical_tag") != "C-900" for i in con_items)


def test_js_unified_6_queries_by_node_type_and_focus_requirement_in_node() -> None:
    """Q3 Regression: buildDynamicPromptsForNode returns [] without focus and 6 tailored queries per node type."""
    node_bin = shutil.which("node")
    if not node_bin:
        return

    qry_url = (STATIC_DIR / "js" / "query-tab.js").resolve().as_uri()
    script = f"""
import {{ buildDynamicPromptsForNode }} from "{qry_url}";

// 1. Strict focus enforcement: no selected node -> 0 queries
if (buildDynamicPromptsForNode(null, "EQUIPMENT").length !== 0) throw new Error("Expected [] for null tag");
if (buildDynamicPromptsForNode("", "INSTRUMENT").length !== 0) throw new Error("Expected [] for empty tag");

// 2. Exactly 6 node-type-relevant queries for EQUIPMENT, INSTRUMENT, and CONCEPT
const eqQ = buildDynamicPromptsForNode("C-900", "EQUIPMENT");
const instQ = buildDynamicPromptsForNode("PSV-901", "INSTRUMENT");
const conQ = buildDynamicPromptsForNode("standards/API-520", "CONCEPT");

if (eqQ.length !== 6) throw new Error("Expected 6 EQUIPMENT queries, got " + eqQ.length);
if (instQ.length !== 6) throw new Error("Expected 6 INSTRUMENT queries, got " + instQ.length);
if (conQ.length !== 6) throw new Error("Expected 6 CONCEPT queries, got " + conQ.length);

for (const q of eqQ) {{
  if (!q.title.includes("C-900") || !q.question.includes("C-900")) throw new Error("EQ query missing focus tag");
}}
for (const q of instQ) {{
  if (!q.title.includes("PSV-901") || !q.question.includes("PSV-901")) throw new Error("INST query missing focus tag");
}}
for (const q of conQ) {{
  if (!q.title.includes("standards/API-520") || !q.question.includes("standards/API-520")) throw new Error("CONCEPT query missing focus tag");
}}

// Ensure node-type differentiation (titles differ across EQUIPMENT vs INSTRUMENT vs CONCEPT)
if (eqQ[0].title.replace("C-900", "") === instQ[0].title.replace("PSV-901", "")) {{
  throw new Error("EQUIPMENT and INSTRUMENT queries should be tailored by node type");
}}
if (eqQ[0].title.replace("C-900", "") === conQ[0].title.replace("standards/API-520", "")) {{
  throw new Error("EQUIPMENT and CONCEPT queries should be tailored by node type");
}}

console.log("UNIFIED_6_NODE_TYPE_QUERIES_OK");
"""
    res = subprocess.run(
        [node_bin, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "UNIFIED_6_NODE_TYPE_QUERIES_OK" in res.stdout


def test_js_graph_color_normalization_edge_filters_and_flow_blast_overlays_in_node() -> None:
    """Execute graph-canvas.js normalization, edge filtering, Flow Trace & Blast Radius invariants in Node.js."""
    node_bin = shutil.which("node")
    if not node_bin:
        return

    graph_url = (STATIC_DIR / "js" / "graph-canvas.js").resolve().as_uri()
    script = f"""
import {{
  normalizeEdgeType,
  normalizeNodeType,
  isPdfNode,
  filterGraphElements,
  computeOverlayAnalysis,
}} from "{graph_url}";

// 1. Backend schema compatibility: Spanner returns `edge_type` (not `type`) and `RAW_PDF` (not `SOURCE_DOCUMENT`)
if (normalizeEdgeType({{ edge_type: "CONNECTS_TO" }}) !== "CONNECTS_TO") throw new Error("CONNECTS_TO mismatch");
if (normalizeEdgeType({{ edge_type: "MONITORS_OR_TRIPS" }}) !== "MONITORS_OR_TRIPS") throw new Error("MONITORS_OR_TRIPS mismatch");
if (normalizeEdgeType({{ edge_type: "DERIVED_FROM" }}) !== "DERIVED_FROM") throw new Error("DERIVED_FROM mismatch");
if (normalizeNodeType({{ type: "RAW_PDF" }}) !== "RAW_PDF") throw new Error("RAW_PDF mismatch");
if (!isPdfNode({{ type: "RAW_PDF" }})) throw new Error("isPdfNode must recognize RAW_PDF");
if (normalizeNodeType({{ type: "HEAT_EXCHANGER" }}) !== "EQUIPMENT") throw new Error("HEAT_EXCHANGER -> EQUIPMENT");
if (normalizeNodeType({{ type: "VALVE" }}) !== "INSTRUMENT") throw new Error("VALVE -> INSTRUMENT");

const sampleNodes = [
  {{ id: "NODE:RH-E-9A", label: "RH-E-9A", type: "EQUIPMENT", hop_distance: 0 }},
  {{ id: "NODE:RH-P-8A", label: "RH-P-8A", type: "EQUIPMENT", hop_distance: 1 }},
  {{ id: "NODE:SI-P-6A", label: "SI-P-6A", type: "EQUIPMENT", hop_distance: 1 }},
  {{ id: "NODE:CC-E-17A", label: "CC-E-17A", type: "EQUIPMENT", hop_distance: 2 }},
  {{ id: "NODE:PT-101", label: "PT-101", type: "INSTRUMENT", hop_distance: 1 }},
  {{ id: "PDF:DS-1", label: "DS-RH-E-9A.pdf", type: "RAW_PDF", hop_distance: 1 }},
];
const sampleEdges = [
  {{ id: "e1", source: "NODE:RH-P-8A", target: "NODE:RH-E-9A", edge_type: "CONNECTS_TO", label: "L-101" }},
  {{ id: "e2", source: "NODE:RH-E-9A", target: "NODE:SI-P-6A", edge_type: "CONNECTS_TO", label: "L-102" }},
  {{ id: "e3", source: "NODE:SI-P-6A", target: "NODE:CC-E-17A", edge_type: "CONNECTS_TO", label: "L-103" }},
  {{ id: "e4", source: "NODE:PT-101", target: "NODE:RH-E-9A", edge_type: "MONITORS_OR_TRIPS", label: "TRIP-HI" }},
  {{ id: "e5", source: "NODE:RH-E-9A", target: "PDF:DS-1", edge_type: "DERIVED_FROM", label: "PRIMARY" }},
];

// 2. Edge filter toggles: unchecking each type removes its edges and orphaned satellites while preserving center
const noConnect = filterGraphElements(sampleNodes, sampleEdges, {{
  CONNECTS_TO: false,
  MONITORS_OR_TRIPS: true,
  DERIVED_FROM: true,
}}, "NODE:RH-E-9A");
if (noConnect.edges.some((e) => e.edge_type === "CONNECTS_TO")) throw new Error("CONNECTS_TO not filtered");
if (noConnect.nodes.some((n) => n.id === "NODE:RH-P-8A")) throw new Error("Orphaned upstream equip should hide");
if (!noConnect.nodes.some((n) => n.id === "NODE:PT-101")) throw new Error("Instrument node should stay");
if (!noConnect.nodes.some((n) => n.id === "PDF:DS-1")) throw new Error("PDF node should stay");

const noTrips = filterGraphElements(sampleNodes, sampleEdges, {{
  CONNECTS_TO: true,
  MONITORS_OR_TRIPS: false,
  DERIVED_FROM: true,
}}, "NODE:RH-E-9A");
if (noTrips.edges.some((e) => e.edge_type === "MONITORS_OR_TRIPS")) throw new Error("MONITORS_OR_TRIPS not filtered");
if (noTrips.nodes.some((n) => n.id === "NODE:PT-101")) throw new Error("Orphaned instrument should hide");

const noDerived = filterGraphElements(sampleNodes, sampleEdges, {{
  CONNECTS_TO: true,
  MONITORS_OR_TRIPS: true,
  DERIVED_FROM: false,
}}, "NODE:RH-E-9A");
if (noDerived.edges.some((e) => e.edge_type === "DERIVED_FROM")) throw new Error("DERIVED_FROM not filtered");
if (noDerived.nodes.some((n) => n.id === "PDF:DS-1")) throw new Error("RAW_PDF should hide when DERIVED_FROM off");

// 3. Flow Trace & Blast Radius overlay analysis
const analysis = computeOverlayAnalysis(sampleNodes, sampleEdges, "NODE:RH-E-9A");
if (analysis.stats.upstreamCount !== 1) throw new Error("Expected 1 upstream, got " + analysis.stats.upstreamCount);
if (analysis.stats.downstreamCount !== 2) throw new Error("Expected 2 downstream, got " + analysis.stats.downstreamCount);
if (analysis.stats.tier1Equip !== 2) throw new Error("Expected 2 tier1Equip, got " + analysis.stats.tier1Equip);
if (analysis.stats.tier1Inst !== 1) throw new Error("Expected 1 tier1Inst, got " + analysis.stats.tier1Inst);
if (analysis.stats.tier2Plus !== 1) throw new Error("Expected 1 tier2Plus, got " + analysis.stats.tier2Plus);
if (analysis.blastTier.has("PDF:DS-1")) throw new Error("RAW_PDF must not be included in Blast Radius tiers");

console.log("GRAPH_FILTERS_AND_OVERLAYS_OK");
"""
    res = subprocess.run(
        [node_bin, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "GRAPH_FILTERS_AND_OVERLAYS_OK" in res.stdout


def test_js_theme_normalizer_and_graph_zoom_clamp_in_node() -> None:
    """Execute state.js normalizeTheme and graph-canvas.js clampZoom invariants in Node.js."""
    node_bin = shutil.which("node")
    if not node_bin:
        return

    state_url = (STATIC_DIR / "js" / "state.js").resolve().as_uri()
    graph_url = (STATIC_DIR / "js" / "graph-canvas.js").resolve().as_uri()
    script = f"""
import {{ normalizeTheme }} from "{state_url}";
import {{ clampZoom }} from "{graph_url}";

for (const sample of [null, undefined, "", "light", "solarized", "DARK", "123", {{}}]) {{
  const res = normalizeTheme(sample);
  if (res !== "light") throw new Error("Expected light for " + String(sample) + ", got " + res);
}}
if (normalizeTheme("dark") !== "dark") throw new Error("Expected dark for 'dark'");

for (const z of [-10, 0, 0.1, 0.45, 1, 1.8, 2.6, 50, NaN]) {{
  const cz = clampZoom(z);
  if (cz < 0.45 || cz > 2.6 || Number.isNaN(cz)) {{
    throw new Error("clampZoom out of bounds: " + cz);
  }}
}}
console.log("BLUEPRINT_JS_INVARIANTS_OK");
"""
    res = subprocess.run(
        [node_bin, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "BLUEPRINT_JS_INVARIANTS_OK" in res.stdout


def test_extracter_agent_enables_include_thoughts_and_thinking_level_override() -> None:
    """RCA #07 Option A: ADK Extracter Orchestrator enables include_thoughts=True and supports thinking_level override."""
    from extracter_agent.agent.orchestrator import (
        EXTRACTER_FALLBACK_MODEL,
        EXTRACTER_FALLBACK_THINKING_LEVEL,
        create_extracter_agent,
    )

    primary = create_extracter_agent(model_name="gemini-4-carbon")
    tc_primary = primary.generate_content_config.thinking_config
    assert tc_primary is not None
    assert str(tc_primary.thinking_level).endswith("MEDIUM")
    assert tc_primary.include_thoughts is True

    fallback = create_extracter_agent(
        model_name=EXTRACTER_FALLBACK_MODEL,
        thinking_level=EXTRACTER_FALLBACK_THINKING_LEVEL,
    )
    tc_fb = fallback.generate_content_config.thinking_config
    assert tc_fb is not None
    assert str(tc_fb.thinking_level).endswith("LOW")
    assert tc_fb.include_thoughts is True


def test_is_deadline_exceeded_error_detection() -> None:
    """RCA #07 Option A: Detect direct and chained 504 DEADLINE_EXCEEDED / TimeoutError without false positives."""
    from extracter_agent.agent.orchestrator import is_deadline_exceeded_error

    class FakeServerError(Exception):
        def __init__(self, code: int, msg: str) -> None:
            super().__init__(msg)
            self.code = code

    raw_504 = FakeServerError(
        504,
        "504 DEADLINE_EXCEEDED. {'error': {'code': 504, 'message': 'Deadline expired before operation could complete.'}}",
    )
    assert is_deadline_exceeded_error(raw_504) is True

    try:
        try:
            raise raw_504
        except Exception as inner:
            raise RuntimeError("Dynamic node extracter_orchestrator failed") from inner
    except Exception as wrapped:
        assert is_deadline_exceeded_error(wrapped) is True

    assert is_deadline_exceeded_error(TimeoutError("read timed out")) is True
    assert is_deadline_exceeded_error(ValueError("400 INVALID_ARGUMENT")) is False
    assert is_deadline_exceeded_error(PermissionError("403 PERMISSION_DENIED")) is False


def test_inspect_existing_okf_concept_source_filter_compacts_output(tmp_path: Path) -> None:
    """RCA #07 Option A: inspect_existing_okf_concept_tool(source_filter=...) caps matches at 25 with compact source labels."""
    from extracter_agent.tools.okf_tools import inspect_existing_okf_concept_tool

    eq_dir = tmp_path / "equipment"
    eq_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(30):
        sources_yaml = "\n".join(
            f"  - id: src-{s}\n    resource: reference/raw/data_sheets/14780-PS-DOC-{s}.pdf\n    title: 14780-PS-DOC-{s}.pdf"
            for s in range(10)
        )
        (eq_dir / f"E-{2300 + idx}.md").write_text(
            (
                "---\n"
                "type: Equipment\n"
                f"title: E-{2300 + idx} Heat Exchanger\n"
                "sources:\n"
                f"{sources_yaml}\n"
                "---\n"
                f"# E-{2300 + idx}\n"
            ),
            encoding="utf-8",
        )

    res = inspect_existing_okf_concept_tool(
        source_filter="PS-",
        output_bundle_dir=str(tmp_path),
    )
    assert res["status"] == "success"
    assert res["total_matches"] == 30
    assert res["truncated"] is True
    assert len(res["matches"]) == 25
    first = res["matches"][0]
    assert first["sources_count"] == 10
    assert len(first["sources"]) == 5
    assert all(isinstance(s, str) and s.endswith(".pdf") for s in first["sources"])


def test_interactive_extractor_falls_back_to_hydrogen_low_on_504_deadline_exceeded(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """RCA #07 Option A: Interactive ADK runner falls back to gemini-4-hydrogen (LOW) on 504 DEADLINE_EXCEEDED."""
    import google.adk.runners as adk_runners
    import unified_web.server as srv
    from types import SimpleNamespace

    bundle_dir = tmp_path / "bundle"
    raw_dir = tmp_path / "raw"
    (raw_dir / "data_sheets").mkdir(parents=True, exist_ok=True)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "data_sheets" / "14780-8120-PS-E2308.pdf").write_bytes(b"%PDF-1.4\n")

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("USE_GCS_STORAGE", "false")
    monkeypatch.setenv("IAP_JWT_ENFORCEMENT", "false")
    monkeypatch.setenv("OUTPUT_BUNDLE_DIR", str(bundle_dir))
    monkeypatch.setenv("REFERENCE_RAW_DIR", str(raw_dir))

    created_calls: list[tuple[str | None, str | None]] = []

    def fake_create_agent(model_name: str | None = None, thinking_level: str | None = None) -> SimpleNamespace:
        created_calls.append((model_name, thinking_level))
        return SimpleNamespace(model_name=model_name, thinking_level=thinking_level)

    class FakeSessionService:
        async def create_session(self, **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(id="sess-fallback-test")

    class FakeInMemoryRunner:
        def __init__(self, agent: SimpleNamespace, app_name: str) -> None:
            self.agent = agent
            self.app_name = app_name
            self.session_service = FakeSessionService()

        async def run_async(self, **kwargs: object):
            if self.agent.model_name == "gemini-4-carbon":
                raise RuntimeError("504 DEADLINE_EXCEEDED. Deadline expired before operation could complete.")
            yield SimpleNamespace(
                partial=False,
                content=SimpleNamespace(
                    parts=[SimpleNamespace(text="Fallback synthesis succeeded for E-2308.", thought=False)]
                ),
            )

    from extracter_agent.models.intent import IntentCategory

    monkeypatch.setattr(srv, "create_extracter_agent", fake_create_agent)
    monkeypatch.setattr(srv, "InMemoryRunner", FakeInMemoryRunner)
    monkeypatch.setattr(
        srv.CognitiveClassifier,
        "classify_intent",
        lambda self, prompt: SimpleNamespace(intent=IntentCategory.FILE_EXTRACTION),
    )

    repo = SpannerGraphRepository(use_in_memory=True)
    store = BundleManifestStore()
    app = create_unified_app(repo=repo, manifest_store=store)
    client = TestClient(app)

    start_res = client.post(
        "/api/extractor/interactive/start",
        json={
            "mode": "by_pdf",
            "target_pdf": "data_sheets/14780-8120-PS-E2308.pdf",
            "model": "gemini-4-carbon",
            "invoke_vertex_llm": True,
            "sync_to_spanner": False,
        },
    )
    assert start_res.status_code == 202
    job_id = start_res.json()["job_id"]

    job_payload: dict[str, Any] = {}
    for _ in range(50):
        poll = client.get(f"/api/extractor/interactive/{job_id}/events?after_seq=-1")
        assert poll.status_code == 200
        job_payload = poll.json()
        if job_payload.get("status") in ("COMPLETED", "FAILED", "ERROR", "CANCELLED"):
            break
        time.sleep(0.05)

    assert job_payload.get("status") == "COMPLETED", f"Unexpected job state: {job_payload}"
    assert created_calls == [("gemini-4-carbon", None), ("gemini-4-hydrogen", "LOW")]
    events = job_payload.get("events", [])
    assert not any(ev.get("event") == "error" for ev in events)
    fallback_steps = [
        ev["data"]
        for ev in events
        if ev.get("event") == "step" and ev.get("data", {}).get("phase") == "ADK // FALLBACK"
    ]
    assert len(fallback_steps) == 1
    assert "gemini-4-hydrogen" in fallback_steps[0]["title"]
    done_events = [ev["data"] for ev in events if ev.get("event") == "done"]
    assert len(done_events) == 1
    assert done_events[0]["model"] == "gemini-4-hydrogen"
    assert "Fallback synthesis succeeded" in done_events[0]["reply_markdown"]
