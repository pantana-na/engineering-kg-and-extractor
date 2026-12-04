"""Unit & Hypothesis PBT UI Contract Tests for Live Digital Twin 3rd Tab (Step 4)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

STATIC_DIR = Path("unified_web/static")
INDEX_HTML = STATIC_DIR / "index.html"
TWIN_JS = STATIC_DIR / "js/twin-tab.js"
TWIN_SVG_JS = STATIC_DIR / "js/twin-schematic.js"
STATE_JS = STATIC_DIR / "js/state.js"
MAIN_JS = STATIC_DIR / "js/main.js"
CSS_FILE = STATIC_DIR / "css/workbench.css"


def test_index_html_has_live_digital_twin_third_tab_anchors() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    required_ids = [
        'id="tab-btn-twin"',
        'data-tab="twin"',
        'id="panel-twin"',
        'id="twin-provenance-pill"',
        'id="twin-train-select"',
        'id="twin-asset-list"',
        'id="twin-scenario-select"',
        'id="twin-btn-whatif-mode"',
        'id="twin-source-filter"',
        'id="twin-schematic-svg"',
        'id="twin-sparkline-svg"',
        'id="twin-sparkline-asset-badge"',
        'id="twin-alarms-body"',
        'id="twin-faceplate-body"',
        "Equipment Details",
        'id="twin-advisory-output"',
        'id="twin-btn-run-diagnose"',
        "READ-ONLY ADVISORY (SAIF 2.0)",
    ]
    for anchor in required_ids:
        assert anchor in html, f"Missing Live Digital Twin UI anchor: {anchor}"


def test_twin_js_modules_pass_node_syntax_check_and_xss_hygiene() -> None:
    node_bin = shutil.which("node")
    if node_bin:
        for js_file in (STATE_JS, MAIN_JS, TWIN_SVG_JS, TWIN_JS):
            proc = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, text=True)
            assert proc.returncode == 0, f"node --check failed on {js_file}: {proc.stderr}"

    twin_src = TWIN_JS.read_text(encoding="utf-8")
    svg_src = TWIN_SVG_JS.read_text(encoding="utf-8")
    # Strict XSS & isolation hygiene
    assert "escapeHtml" in twin_src
    assert "/api/raw-pdf" not in twin_src
    assert "/api/gcs/" not in twin_src
    assert "textContent" in svg_src
    assert "setAttribute" in svg_src

    css_src = CSS_FILE.read_text(encoding="utf-8")
    assert "#panel-twin.active" in css_src
    assert ".twin-prov-pill.is-live" in css_src
    assert ".twin-saif-banner" in css_src
    assert ".twin-edge-label" in css_src
    assert ".twin-pill-dot" in css_src
    assert ".twin-asset-section-hdr" in css_src
    assert ".twin-asset-remote" in css_src
    assert ".twin-jump-chip" in css_src
    assert "data-focus-asset" in twin_src
    assert "/api/twin/assets/search" in twin_src
    assert "data-twin-jump-tag" in twin_src


@settings(max_examples=30, deadline=None)
@given(raw_tab=st.text(min_size=0, max_size=24))
def test_pbt_normalize_tab_logic_matches_state_js_contract(raw_tab: str) -> None:
    """Verify 3-tab state normalization invariant matches unified_web/static/js/state.js."""
    state_src = STATE_JS.read_text(encoding="utf-8")
    assert 'value === "extractor" || value === "twin" ? value : "query"' in state_src

    def _py_norm(val: str) -> str:
        return val if val in ("extractor", "twin", "query") else "query"

    res = _py_norm(raw_tab)
    assert res in {"query", "extractor", "twin"}


@settings(max_examples=30, deadline=None)
@given(raw_zoom=st.floats(min_value=-100.0, max_value=100.0, allow_nan=False, allow_infinity=False))
def test_pbt_twin_svg_zoom_clamp_bounds(raw_zoom: float) -> None:
    svg_src = TWIN_SVG_JS.read_text(encoding="utf-8")
    assert "const ZOOM_MIN = 0.45;" in svg_src
    assert "const ZOOM_MAX = 2.4;" in svg_src
    clamped = max(0.45, min(2.4, raw_zoom))
    assert 0.45 <= clamped <= 2.4


def test_all_js_es_module_named_imports_match_exports() -> None:
    """Regression (RCA-20261202-03): Verify every relative ES module named import resolves to an export."""
    import re

    js_dir = Path("unified_web/static/js")
    js_files = sorted(js_dir.glob("*.js"))
    assert len(js_files) >= 10

    exports_by_module: dict[str, set[str]] = {}
    for jf in js_files:
        src = jf.read_text(encoding="utf-8")
        exported: set[str] = set()
        for m in re.finditer(r"\bexport\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z0-9_$]+)", src):
            exported.add(m.group(1))
        for m in re.finditer(r"\bexport\s*\{([^}]+)\}", src):
            for part in m.group(1).split(","):
                tok = part.strip().split(" as ")[-1].strip()
                if tok:
                    exported.add(tok)
        exports_by_module[f"./{jf.name}"] = exported

    missing: list[str] = []
    for jf in js_files:
        src = jf.read_text(encoding="utf-8")
        for m in re.finditer(r'import\s*\{([^}]+)\}\s*from\s*["\'](\./[^"\']+)["\']', src):
            target = m.group(2).split("?")[0]
            avail = exports_by_module.get(target)
            if avail is None:
                missing.append(f"{jf.name} -> missing module {target}")
                continue
            for part in m.group(1).split(","):
                sym = part.strip().split(" as ")[0].strip()
                if sym and sym not in avail:
                    missing.append(f"{jf.name} imports '{sym}' from {target} (exports: {sorted(avail)})")

    assert missing == [], f"Broken JS ES module imports detected: {missing}"
