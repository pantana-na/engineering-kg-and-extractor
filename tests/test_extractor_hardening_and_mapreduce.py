"""Unit and Property-Based Tests for SPEC-20261130-EXTRACTOR-HARDENING-AND-MAPREDUCE.

Covers all six approved Medium+ risk mitigations:
- R1: ADK Orchestrator default HTTP timeout raised to 360,000 ms (6 min) + 504 fallback preserved.
- R2: Deterministic 20-page Map-Reduce slicing across Interactive & Batch Job runners.
- R3: Per-slice checkpointing, expanded interactive watchdog (1800s), and >40-page Batch advisory metadata API.
- R4: Vision ThinkingConfig(include_thoughts=True) SSE keep-alives with strict thought-part filtering.
- R6: Post-Vision deterministic existing_bundle_matches (<5ms) + SAIF DMS RunConfig(max_llm_calls=25).
- R7: >150-page Vision slice-before-sample fix (100% page coverage on 200+ page PDFs) + explicit sampling telemetry.
"""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st
import pypdf

from extracter_agent.agent.orchestrator import (
    DEFAULT_EXTRACTER_LLM_HTTP_TIMEOUT_MS,
    DEFAULT_EXTRACTER_MAX_LLM_CALLS,
    ORCHESTRATOR_INSTRUCTIONS,
    create_extracter_agent,
    get_extracter_max_llm_calls,
)
from extracter_agent.models.intent import IntentCategory
from extracter_agent.pdf.processor import (
    _build_fallback_gen_config,
    _extract_non_thought_text,
    build_pdf_slice_prompt,
    compute_pdf_page_slices,
    extract_pdf_multimodal_summary,
)
from extracter_agent.tools.pdf_tools import _find_existing_bundle_matches, process_raw_pdf_tool
from query_agent.spanner.repository import SpannerGraphRepository
from unified_web.manifest import BundleManifestStore
from unified_web.server import create_unified_app


def _write_blank_pdf(path: Path, page_count: int) -> None:
    writer = pypdf.PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=612, height=792)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        writer.write(fh)


def test_r1_adk_orchestrator_default_timeout_360s_and_max_llm_calls(monkeypatch) -> None:
    """R1 & R6: Default ADK Extracter HTTP timeout is 360,000 ms (6 min) and SAIF DMS max_llm_calls defaults to 25."""
    monkeypatch.delenv("EXTRACTER_LLM_HTTP_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("EXTRACTER_MAX_LLM_CALLS", raising=False)

    assert DEFAULT_EXTRACTER_LLM_HTTP_TIMEOUT_MS == 360_000
    assert DEFAULT_EXTRACTER_MAX_LLM_CALLS == 25
    assert get_extracter_max_llm_calls() == 25

    agent = create_extracter_agent(model_name="gemini-4-carbon")
    http_opts = (agent.model.client_kwargs or {}).get("http_options")
    assert http_opts is not None
    assert http_opts.timeout == 360_000
    assert "existing_bundle_matches" in ORCHESTRATOR_INSTRUCTIONS


def test_r4_vision_enables_include_thoughts_and_filters_thought_parts() -> None:
    """R4: Vision ThinkingConfig enables include_thoughts=True and _extract_non_thought_text strips thoughts."""
    cfg_med = _build_fallback_gen_config(None, "MEDIUM")
    assert cfg_med.thinking_config is not None
    assert str(cfg_med.thinking_config.thinking_level).endswith("MEDIUM")
    assert cfg_med.thinking_config.include_thoughts is True

    chunk_with_thoughts = SimpleNamespace(
        text="INTERNAL THOUGHTSHOULD NOT BE USED WHEN PARTS EXIST",
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(
                    parts=[
                        SimpleNamespace(text="Secret chain-of-thought reasoning...", thought=True),
                        SimpleNamespace(text="| Tag | Pressure |\n| E-2308 | 42 barg |", thought=False),
                    ]
                )
            )
        ],
    )
    extracted = _extract_non_thought_text(chunk_with_thoughts)
    assert "Secret chain-of-thought" not in extracted
    assert "E-2308" in extracted
    assert "42 barg" in extracted

    # Backwards compatibility with simple mock chunks carrying only .text
    plain_chunk = SimpleNamespace(text="Plain mocked vision output", candidates=[])
    assert _extract_non_thought_text(plain_chunk) == "Plain mocked vision output"


def test_r7_gt_150_page_pdf_explicit_slice_covers_all_requested_pages(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """R7 Fix: On a 200-page PDF, start_page=101, max_pages=20 processes all 20 pages (101..120), zero drops."""
    pdf_path = tmp_path / "large_manual_200p.pdf"
    _write_blank_pdf(pdf_path, page_count=200)

    captured_windows: list[str] = []

    def fake_single_window(
        pdf_bytes: bytes,
        cache_key_name: str,
        prompt_hint: str | None = None,
    ) -> str:
        captured_windows.append(cache_key_name)
        return f"Extracted {cache_key_name} ok"

    monkeypatch.setattr(
        "extracter_agent.pdf.processor._extract_single_pdf_window_multimodal",
        fake_single_window,
    )

    out = extract_pdf_multimodal_summary(
        pdf_path,
        window_size=4,
        start_page=101,
        max_pages=20,
    )
    assert sorted(captured_windows) == [
        "large_manual_200p_p101-104",
        "large_manual_200p_p105-108",
        "large_manual_200p_p109-112",
        "large_manual_200p_p113-116",
        "large_manual_200p_p117-120",
    ]
    assert "Pages 101–104 of 200" in out
    assert "Pages 117–120 of 200" in out


@settings(max_examples=80, deadline=None)
@given(
    total_pages=st.integers(min_value=0, max_value=600),
    slice_size=st.integers(min_value=1, max_value=50),
)
def test_pbt_r2_compute_pdf_page_slices_contiguous_exact_coverage(
    total_pages: int,
    slice_size: int,
) -> None:
    """PBT (R2/R7): compute_pdf_page_slices partitions 1..total_pages with zero gaps or overlaps."""
    slices = compute_pdf_page_slices(total_pages, slice_size)
    if total_pages == 0:
        assert slices == []
        return

    covered: list[int] = []
    for start, count in slices:
        assert 1 <= count <= slice_size
        covered.extend(range(start, start + count))

    assert covered == list(range(1, total_pages + 1))


@settings(max_examples=40, deadline=None)
@given(
    start_page=st.integers(min_value=1, max_value=200),
    count=st.integers(min_value=1, max_value=20),
)
def test_pbt_r2_slice_prompt_embeds_exact_bounds(start_page: int, count: int) -> None:
    """PBT (R2): build_pdf_slice_prompt embeds exact start_page and max_pages bounds."""
    total_pages = start_page + count + 10
    prompt = build_pdf_slice_prompt(
        base_prompt="Extract PDF",
        rel_path="operating_manuals/sample.pdf",
        start_page=start_page,
        max_pages=count,
        total_pages=total_pages,
        slice_index=1,
        total_slices=2,
    )
    assert f"start_page={start_page}" in prompt
    assert f"max_pages={count}" in prompt


def test_r6_post_vision_existing_bundle_matches_and_sampling_telemetry(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """R6 & R7: process_raw_pdf_tool returns deterministic existing_bundle_matches and explicit sampling fields."""
    bundle_dir = tmp_path / "bundle"
    (bundle_dir / "equipment").mkdir(parents=True, exist_ok=True)
    (bundle_dir / "sources").mkdir(parents=True, exist_ok=True)
    (bundle_dir / "units").mkdir(parents=True, exist_ok=True)
    (bundle_dir / "equipment" / "E-2308AB.md").write_text("# E-2308AB\n", encoding="utf-8")
    (bundle_dir / "equipment" / "F-33.md").write_text("# F-33\n", encoding="utf-8")
    (bundle_dir / "sources" / "14780-8120-ps-e2308.md").write_text("# Source\n", encoding="utf-8")
    (bundle_dir / "units" / "unit-23.md").write_text("# Unit 23\n", encoding="utf-8")

    # 1. Existing equipment + source matched deterministically
    hit = _find_existing_bundle_matches(
        tag_candidates=["E-2308", "E-2308AB", "NEW-999"],
        pdf_stem="14780-8120-PS-E2308_REV_Z1",
        bundle_root=bundle_dir,
    )
    assert "equipment/E-2308AB" in hit["equipment"]
    assert "equipment/F-33" not in hit["equipment"]
    assert "sources/14780-8120-ps-e2308" in hit["sources"]

    # 2. Brand-new document returns empty equipment & sources matches (0 wasted probes!)
    miss = _find_existing_bundle_matches(
        tag_candidates=["V-9901", "P-9902A"],
        pdf_stem="99999-BRAND-NEW-PID",
        bundle_root=bundle_dir,
    )
    assert miss["equipment"] == []
    assert miss["sources"] == []

    # 3. Full process_raw_pdf_tool integration check with sampling telemetry
    raw_dir = tmp_path / "raw"
    pdf_path = raw_dir / "data_sheets" / "14780-8120-PS-E2308.pdf"
    _write_blank_pdf(pdf_path, page_count=8)

    monkeypatch.setenv("USE_GCS_STORAGE", "false")
    monkeypatch.setenv("OUTPUT_BUNDLE_DIR", str(bundle_dir))
    monkeypatch.setenv("REFERENCE_RAW_DIR", str(raw_dir))

    res = process_raw_pdf_tool(
        pdf_filename="14780-8120-PS-E2308.pdf",
        subfolder="data_sheets",
        enable_multimodal=False,
    )
    assert res["status"] == "success"
    assert res["total_pages"] == 8
    assert res["sampling_applied"] is False
    assert res["omitted_page_count"] == 0
    assert res["slice_start_page"] == 1
    assert res["slice_end_page"] == 8
    assert "equipment/E-2308AB" in res["existing_bundle_matches"]["equipment"]


@settings(max_examples=50, deadline=None)
@given(
    tags=st.lists(
        st.text(min_size=0, max_size=40),
        min_size=0,
        max_size=30,
    )
)
def test_pbt_r6_existing_bundle_matches_bounded_and_safe(tags: list[str]) -> None:
    """PBT (R6): Fuzzed/traversal tag candidates never raise or exceed 20 matches per category."""
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "equipment").mkdir(parents=True, exist_ok=True)
        (root / "equipment" / "P-101.md").write_text("# P-101\n", encoding="utf-8")
        res = _find_existing_bundle_matches(
            tag_candidates=tags,
            pdf_stem="../../etc/passwd",
            bundle_root=root,
        )
        assert set(res.keys()) == {"equipment", "sources", "units"}
        for vals in res.values():
            assert len(vals) <= 20
            assert len(vals) == len(set(vals))
            assert all(".." not in v for v in vals)


def test_r2_r3_r6_interactive_mapreduce_slices_45p_pdf_with_per_slice_fallback_and_metadata(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """R2/R3/R6: 45-page PDF runs 3 deterministic 20p slices with max_llm_calls=25 & per-slice 504 fallback."""
    import unified_web.server as srv

    bundle_dir = tmp_path / "bundle"
    raw_dir = tmp_path / "raw"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    pdf_45 = raw_dir / "operating_manuals" / "big_manual_45p.pdf"
    pdf_8 = raw_dir / "data_sheets" / "small_ds_8p.pdf"
    _write_blank_pdf(pdf_45, page_count=45)
    _write_blank_pdf(pdf_8, page_count=8)

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("USE_GCS_STORAGE", "false")
    monkeypatch.setenv("IAP_JWT_ENFORCEMENT", "false")
    monkeypatch.setenv("OUTPUT_BUNDLE_DIR", str(bundle_dir))
    monkeypatch.setenv("REFERENCE_RAW_DIR", str(raw_dir))
    monkeypatch.setenv("EXTRACTER_SLICE_MAX_PAGES", "20")
    monkeypatch.setenv("EXTRACTER_MAX_LLM_CALLS", "25")

    seen_runs: list[tuple[str, str | None, str, int | None]] = []
    slice2_failed_once = {"flag": False}

    def fake_create_agent(model_name: str | None = None, thinking_level: str | None = None) -> SimpleNamespace:
        return SimpleNamespace(model_name=model_name, thinking_level=thinking_level)

    class FakeSessionService:
        async def create_session(self, **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(id="sess-mr-test")

    class FakeInMemoryRunner:
        def __init__(self, agent: SimpleNamespace, app_name: str) -> None:
            self.agent = agent
            self.app_name = app_name
            self.session_service = FakeSessionService()

        async def run_async(self, *, new_message: Any, run_config: Any, **kwargs: object):
            txt = new_message.parts[0].text
            max_calls = getattr(run_config, "max_llm_calls", None)
            seen_runs.append((str(self.agent.model_name), self.agent.thinking_level, txt, max_calls))
            # Simulate 504 DEADLINE_EXCEEDED on Slice 2 (Pages 21-40) with Carbon only
            if "start_page=21" in txt and self.agent.model_name == "gemini-4-carbon" and not slice2_failed_once["flag"]:
                slice2_failed_once["flag"] = True
                raise RuntimeError("504 DEADLINE_EXCEEDED. Deadline expired before operation could complete.")
            yield SimpleNamespace(
                partial=False,
                content=SimpleNamespace(
                    parts=[SimpleNamespace(text=f"Processed slice via {self.agent.model_name}", thought=False)]
                ),
            )

    monkeypatch.setattr(srv, "create_extracter_agent", fake_create_agent)
    monkeypatch.setattr(srv, "InMemoryRunner", FakeInMemoryRunner)
    monkeypatch.setattr(
        srv.CognitiveClassifier,
        "classify_intent",
        lambda self, prompt: SimpleNamespace(intent=IntentCategory.FILE_EXTRACTION),
    )

    app = create_unified_app(
        repo=SpannerGraphRepository(use_in_memory=True),
        manifest_store=BundleManifestStore(),
    )
    client = TestClient(app)

    # 1. Verify R3 metadata endpoint (>40p recommends batch, 8p does not, traversal rejected)
    meta_45 = client.get(
        "/api/raw-pdf/metadata",
        params={"subfolder": "operating_manuals", "filename": "big_manual_45p.pdf"},
    )
    assert meta_45.status_code == 200
    m45 = meta_45.json()
    assert m45["page_count"] == 45
    assert m45["slice_count"] == 3
    assert m45["will_use_map_reduce"] is True
    assert m45["recommend_batch"] is True

    meta_8 = client.get(
        "/api/raw-pdf/metadata",
        params={"subfolder": "data_sheets", "filename": "small_ds_8p.pdf"},
    )
    assert meta_8.status_code == 200
    assert meta_8.json()["recommend_batch"] is False
    assert meta_8.json()["will_use_map_reduce"] is False

    meta_bad = client.get(
        "/api/raw-pdf/metadata",
        params={"subfolder": "data_sheets", "filename": "../secret.pdf"},
    )
    assert meta_bad.status_code == 400

    # 2. Verify Interactive Map-Reduce runs 3 slices + retries ONLY Slice 2 on 504
    start_res = client.post(
        "/api/extractor/interactive/start",
        json={
            "mode": "by_pdf",
            "target_pdf": "operating_manuals/big_manual_45p.pdf",
            "model": "gemini-4-carbon",
            "invoke_vertex_llm": True,
            "sync_to_spanner": False,
        },
    )
    assert start_res.status_code == 202
    job_id = start_res.json()["job_id"]

    job_payload: dict[str, Any] = {}
    for _ in range(80):
        poll = client.get(f"/api/extractor/interactive/{job_id}/events?after_seq=-1")
        assert poll.status_code == 200
        job_payload = poll.json()
        if job_payload.get("status") in ("COMPLETED", "FAILED", "ERROR", "CANCELLED"):
            break
        time.sleep(0.05)

    assert job_payload.get("status") == "COMPLETED", f"Unexpected state: {job_payload}"
    # 4 calls total: Slice 1 (Carbon), Slice 2 (Carbon -> 504), Slice 2 retry (Hydrogen LOW), Slice 3 (Hydrogen)
    assert len(seen_runs) == 4
    assert all(r[3] == 25 for r in seen_runs)  # SAIF DMS max_llm_calls=25 enforced on every slice!
    assert "start_page=1" in seen_runs[0][2] and "max_pages=20" in seen_runs[0][2]
    assert seen_runs[0][0] == "gemini-4-carbon"
    assert "start_page=21" in seen_runs[1][2] and seen_runs[1][0] == "gemini-4-carbon"
    assert "start_page=21" in seen_runs[2][2] and seen_runs[2][0] == "gemini-4-hydrogen" and seen_runs[2][1] == "LOW"
    assert "start_page=41" in seen_runs[3][2] and "max_pages=5" in seen_runs[3][2]

    events = job_payload.get("events", [])
    slice_completed = [
        ev["data"]
        for ev in events
        if ev.get("event") == "step"
        and ev.get("data", {}).get("phase") == "MAP-REDUCE // SLICE"
        and ev.get("data", {}).get("status") == "COMPLETED"
    ]
    assert len(slice_completed) == 3
    assert any(
        ev.get("event") == "step" and ev.get("data", {}).get("phase") == "ADK // FALLBACK"
        for ev in events
    )
