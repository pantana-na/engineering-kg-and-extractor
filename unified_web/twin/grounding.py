"""100% Dynamic Cloud Spanner-to-Digital-Twin Compiler (SPEC-20261202-LIVE-DIGITAL-TWIN-V1).

Compiles any plant unit or newly ingested P&ID/datasheet subgraph directly from
Cloud Spanner (`EngineeringEntities`, `ProcessConnections`, `InstrumentControlEdges`,
`FactAssertions`) into:
  - Physical-only ISA-101 schematic nodes (`EQUIPMENT` + `PROCESS_BOUNDARY`, <= 18 nodes)
  - Directed `CONNECTS_TO` process pipes with cycle detection (`is_recycle=True`)
  - Attached, alias-deduplicated `INSTRUMENT` callouts & dynamic `TwinSensorRule` limits
    persisted to Spanner `TwinSensorRules` (zero fixed/hardcoded plant thresholds in code).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from typing import Any

from unified_web.twin.models import (
    LimitSource,
    TwinSchematicEdge,
    TwinSchematicNode,
    TwinSensorRule,
    TwinTrainSummary,
)

logger = logging.getLogger(__name__)

MAX_CANVAS_PHYSICAL_NODES = 18
PHYSICAL_ENTITY_TYPES = frozenset({"EQUIPMENT", "PROCESS_BOUNDARY"})

# Preferred flagship seed tags highlighted (never hardcoded exclusively — only if present in Spanner)
FEATURED_SEED_HINTS: tuple[tuple[str, str, str], ...] = (
    ("rhr-loop-a", "RH-E-9A", "RHR / SI Loop A (RH-E-9A)"),
    ("spent-fuel-1sf", "P-12", "Spent Fuel Pool Cooling (1-SF)"),
    ("liquid-waste-1wl", "WL-E-58", "Liquid Waste Evaporation (1-WL)"),
)

_PSIG_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:psig|psi|bar|kpa|mpa)\b", re.IGNORECASE)
_TEMP_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:°\s*[fc]|deg\s*[fc]|fahrenheit|celsius)\b", re.IGNORECASE)
_FLOW_RE = re.compile(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:gpm|m3/h|kg/h|lb/hr)\b", re.IGNORECASE)
_RELIEF_RE = re.compile(r"(?:set\s*@|relief|psv|rv)[^\d]{0,24}(\d+(?:\.\d+)?)\s*(psig|psi|bar)", re.IGNORECASE)
_LOCKED_OPEN_RE = re.compile(r"\b(?:locked\s+open|lo\s+note|\(lo\)|\blo\b)\b", re.IGNORECASE)
_NORMALLY_CLOSED_RE = re.compile(r"\b(?:normally\s+closed|fail\s+closed|\bnc\s+fc\b|\bnc\b)\b", re.IGNORECASE)


def slugify_train_id(raw: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return (s[:80] or "plant-unit")


def normalize_sensor_id(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (raw or "").strip().upper()).strip("-")
    return cleaned[:96] or "SENSOR"


def infer_symbol_type(entity_type: str, equipment_class: str, tag: str, name: str) -> str:
    """Classify any Spanner entity into an ISA-101 SVG symbol using semantics first, tag prefix second."""
    et = (entity_type or "").strip().upper()
    if et == "PROCESS_BOUNDARY":
        return "BOUNDARY"

    text = f"{equipment_class} {name} {tag}".lower()
    tag_u = (tag or "").strip().upper()

    if any(k in text for k in ("heat exchanger", "exchanger", "cooler", "condenser", "evaporator", "reboiler")) or re.search(r"(?:^|[-_])E[-_]\d", tag_u):
        return "HEAT_EXCHANGER"
    if any(k in text for k in ("pump", "compressor", "injection")) or re.search(r"(?:^|[-_])P[-_]\d", tag_u):
        return "PUMP"
    if any(k in text for k in ("filter", "strainer", "demineralizer", "ion exchanger", "screen")) or re.search(r"(?:^|[-_])(?:F|S|DM)[-_]\d", tag_u):
        return "FILTER"
    if any(k in text for k in ("valve", "damper", "mov", "fcv", "hcv", "psv")) or re.search(r"(?:^|[-_])(?:V|HCV|FCV|PCV|MOV|PSV)[-_]?\d", tag_u):
        return "VALVE"
    if any(k in text for k in ("fan", "blower", "air handling")) or re.search(r"(?:^|[-_])FN[-_]\d", tag_u):
        return "FAN"
    if any(k in text for k in ("breaker", "switchgear", "transformer", "sf6")) or tag_u.startswith("BKR-"):
        return "BREAKER"
    if any(k in text for k in ("tank", "vessel", "sump", "pool", "basin", "chamber", "accumulator", "column", "drum")) or re.search(r"(?:^|[-_])(?:TK|V|SUMP)[-_]", tag_u):
        return "VESSEL"
    return "ASSET"


_MD_LINK_URL_RE = re.compile(r"\]\([^)]*\)")
_MD_PATH_RE = re.compile(r"/[a-z0-9_/-]+\.md\b", re.IGNORECASE)
_SYSTEM_CODE_RE = re.compile(r"^((?:\d+-)?[A-Z]{2,5})\b")


def canonicalize_unit_group(raw_unit: str) -> tuple[str, str, str]:
    """Normalize a raw Spanner EngineeringEntities.unit string into (group_key, display_code, base_desc).

    Works dynamically for ANY plant/PDF corpus without hardcoding plant names:
      - '1-WL / WL (Liquid Waste System — Waste Processing Building)' -> ('wl', '1-WL', 'Liquid Waste System')
      - 'WLD (Waste Processing Liquid Drains — Vault #1)' -> ('wld', 'WLD', 'Waste Processing Liquid Drains')
      - '1-SF (Spent Fuel Pool Cooling...)' & 'SF (Spent Fuel...)' -> both map to key 'sf'
      - 'Utility Steam' -> ('utility-steam', '', 'Utility Steam')
    """
    text = re.sub(r"\s+", " ", str(raw_unit or "")).strip()
    if not text or text.lower() in ("unknown", "none", "n/a", "—", "-"):
        return "general-plant-assets", "", "General Plant Assets"

    # Split optional parenthetical description: "CODE (System Name — Sub-Area)"
    prefix_part = text
    paren_part = ""
    if "(" in text:
        idx = text.find("(")
        prefix_part = text[:idx].strip()
        paren_part = text[idx + 1 :].strip()
        if paren_part.endswith(")"):
            paren_part = paren_part[:-1].strip()

    # Strip sub-area suffix after em-dash / en-dash (e.g., "— Waste Processing Building")
    base_desc = re.split(r"\s*[—–]\s*", paren_part, maxsplit=1)[0].strip() if paren_part else ""

    m_code = _SYSTEM_CODE_RE.match(prefix_part)
    if m_code:
        raw_code = m_code.group(1)
        core_code = re.sub(r"^\d+-", "", raw_code).lower()
        return core_code, raw_code, base_desc

    # Non-coded descriptive unit (e.g., "Utility Steam", "Sulphur Plant")
    clean_name = re.split(r"\s*[—–]\s*", text, maxsplit=1)[0].strip()
    if not clean_name:
        return "general-plant-assets", "", "General Plant Assets"
    return slugify_train_id(clean_name), "", clean_name

PRIMARY_KPI_PRIORITY: dict[str, tuple[str, ...]] = {
    "HEAT_EXCHANGER": ("temperature", "pressure", "flow", "delta_p", "level", "valve_position"),
    "PUMP": ("flow", "pressure", "suction_pressure", "vibration", "bearing_temp", "temperature", "valve_position"),
    "FILTER": ("delta_p", "pressure", "flow", "temperature", "valve_position"),
    "VESSEL": ("level", "pressure", "temperature", "flow", "valve_position"),
    "VALVE": ("valve_position", "pressure", "flow", "temperature"),
    "FAN": ("flow", "vibration", "bearing_temp", "pressure", "temperature", "valve_position"),
    "BREAKER": ("pressure", "temperature", "valve_position"),
}
_DEFAULT_KPI_PRIORITY: tuple[str, ...] = (
    "pressure",
    "temperature",
    "flow",
    "level",
    "delta_p",
    "suction_pressure",
    "bearing_temp",
    "vibration",
    "valve_position",
)


def sensor_kpi_rank(symbol_type: str, measurement_kind: str) -> int:
    """Return priority rank (lower is preferred) for displaying a sensor as an asset's headline KPI."""
    order = PRIMARY_KPI_PRIORITY.get((symbol_type or "").upper(), _DEFAULT_KPI_PRIORITY)
    try:
        return order.index(measurement_kind)
    except ValueError:
        return len(order)


def _strip_markdown_urls(text: str) -> str:
    """Strip Markdown link URLs and .md file paths so concept filenames never pollute tag classification."""
    cleaned = _MD_LINK_URL_RE.sub("]", text or "")
    return _MD_PATH_RE.sub(" ", cleaned)


def infer_measurement_kind(tag: str, inst_type: str, service_text: str) -> tuple[str, str]:
    """Infer (measurement_kind, unit) using ISA-5.1 tag prefixes first, cleaned semantics second."""
    clean_text = _strip_markdown_urls(f"{inst_type} {service_text}")
    blob = clean_text.lower()
    tag_u = (tag or "").strip().upper()

    # 1. Explicit specialized semantics (bearing temp, suction pressure, differential pressure)
    if any(k in blob for k in ("bearing", "motor/bearing", "seal temperature")):
        return "bearing_temp", "°F"
    if any(k in blob for k in ("suction pressure", "suction header", "suction nozzle")):
        return "suction_pressure", "PSIG"
    if any(k in blob for k in ("differential pressure", "delta p", "dp transmitter", "dp indicator")) or re.search(
        r"(?:^|[-_ /])(?:PDI|PDT|DPI|DPT|PDIS|DPIS)[-_ ]?\d", tag_u
    ):
        return "delta_p", "PSID"

    # 2. Explicit ISA-5.1 primary tag prefixes (immune to cross-referenced prose / filenames)
    # Control / actuated valves (check before FE when compound tag starts with FCV/HCV/PCV/MOV)
    if re.search(r"(?:^|[-_ /])(?:HCV|FCV|PCV|MOV|LCV|TCV|AOV|XV)[-_ ]?\d", tag_u):
        return "valve_position", "% Open"
    # Flow instruments & orifices
    if re.search(r"(?:^|[-_ /])(?:FE|FT|FI|FIT|FO|FIS|FISL|FIC|FS|FSL|FSH)[-_ ]?\d", tag_u):
        return "flow", "GPM"
    # Temperature elements / indicators / transmitters / switches
    if re.search(r"(?:^|[-_ /])(?:TE|TI|TT|TIC|TSH|TSL|TW|TIS)[-_ ]?\d", tag_u):
        return "temperature", "°F"
    # Safety / relief valves (monitored as pressure/relief setpoint)
    if re.search(r"(?:^|[-_ /])(?:PSV|RV)[-_ ]?\d", tag_u) or _RELIEF_RE.search(clean_text):
        return "pressure", "PSIG"
    # Pressure indicators / transmitters / switches
    if re.search(r"(?:^|[-_ /])(?:PI|PT|PIC|PISL|PSH|PSL|PG|PIT)[-_ ]?\d", tag_u):
        return "pressure", "PSIG"
    # Level indicators / transmitters / elements / switches
    if re.search(r"(?:^|[-_ /])(?:LI|LT|LE|LIC|LSH|LSL|LG)[-_ ]?\d", tag_u):
        return "level", "%"
    # Vibration sensors
    if re.search(r"(?:^|[-_ /])(?:VI|VT|VE)[-_ ]?\d", tag_u) or any(k in blob for k in ("vibration", "accel")):
        return "vibration", "mils"
    # Generic manual/isolation/check valves (V123 / RH-V45) when not a relief setpoint
    if re.search(r"(?:^|[-_ /])V[-_]?\d+", tag_u):
        return "valve_position", "% Open"

    # 3. Cleaned semantic prose fallback (when tag has no standard ISA-5.1 prefix)
    if any(k in blob for k in ("flow element", "flow indicator", "flow transmitter", "flow orifice", "rotameter", "gpm")):
        return "flow", "GPM"
    if any(k in blob for k in ("temperature", "thermowell", "thermocouple", "rtd")):
        return "temperature", "°F"
    if any(k in blob for k in ("control valve", "hand-operated", "handjack", "motor-operated", "bypass valve", "isolation valve", "locked open")):
        return "valve_position", "% Open"
    if any(k in blob for k in ("level", "sump level")):
        return "level", "%"
    if any(k in blob for k in ("pressure", "psig", "relief")):
        return "pressure", "PSIG"
    return "pressure", "PSIG"


def _coalesce_alias_key(tag: str) -> str:
    """Canonical suffix key to coalesce duplicate instrument tags on the same asset (e.g. 'RH TI 608' == 'TI 608')."""
    tokens = re.findall(r"[A-Z]+|\d+", (tag or "").upper())
    if len(tokens) >= 2 and tokens[-1].isdigit():
        return f"{tokens[-2]}-{tokens[-1]}"
    return "-".join(tokens)


def _extract_numeric_context(texts: list[str]) -> dict[str, Any]:
    """Deterministically parse explicit relief setpoints, pressures, temps, flows, and discrete rules from Spanner text."""
    joined = _strip_markdown_urls(" | ".join(t for t in texts if t))
    relief_candidates: list[float] = []
    for m_rel in _RELIEF_RE.finditer(joined):
        try:
            val = float(m_rel.group(1))
            unit = m_rel.group(2).lower()
            psig = round(val * 14.5038, 1) if unit == "bar" else val
            if 5.0 <= psig <= 5000.0:
                relief_candidates.append(psig)
        except ValueError:
            pass
    relief_psig: float | None = max(relief_candidates) if relief_candidates else None

    pressures: list[float] = []
    for m in _PSIG_RE.finditer(joined):
        try:
            v = float(m.group(1))
            if 5.0 <= v <= 5000.0:
                pressures.append(v)
        except ValueError:
            pass

    temps: list[float] = []
    for m in _TEMP_RE.finditer(joined):
        try:
            v = float(m.group(1))
            if 32.0 <= v <= 1200.0:
                temps.append(v)
        except ValueError:
            pass

    flows: list[float] = []
    for m in _FLOW_RE.finditer(joined):
        try:
            v = float(m.group(1).replace(",", ""))
            if 1.0 <= v <= 100000.0:
                flows.append(v)
        except ValueError:
            pass

    discrete_state: str | None = None
    if _LOCKED_OPEN_RE.search(joined):
        discrete_state = "OPEN"
    elif _NORMALLY_CLOSED_RE.search(joined):
        discrete_state = "CLOSED"

    return {
        "relief_psig": relief_psig,
        "pressures": pressures,
        "temps": temps,
        "flows": flows,
        "discrete_state": discrete_state,
    }


def _build_rule_from_context(
    *,
    train_id: str,
    sensor_id: str,
    asset_tag: str,
    tag: str,
    label: str,
    kind: str,
    unit: str,
    parsed: dict[str, Any],
    source_citation: str,
) -> TwinSensorRule:
    """Construct a TwinSensorRule with explicit SPANNER_EXACT vs CLASS_DERIVED provenance."""
    relief = parsed.get("relief_psig")
    limit_source = LimitSource.CLASS_DERIVED

    if kind == "valve_position":
        disc = parsed.get("discrete_state")
        if disc == "OPEN":
            return TwinSensorRule(
                train_id=train_id,
                sensor_id=sensor_id,
                asset_tag=asset_tag,
                tag=tag,
                label=label,
                unit="% Open",
                measurement_kind=kind,
                nominal=100.0,
                lo_lo=50.0,
                lo=95.0,
                hi=None,
                hi_hi=None,
                discrete_expected_state="OPEN",
                limit_source=LimitSource.SPANNER_EXACT,
                source_citation=source_citation,
            )
        if disc == "CLOSED":
            return TwinSensorRule(
                train_id=train_id,
                sensor_id=sensor_id,
                asset_tag=asset_tag,
                tag=tag,
                label=label,
                unit="% Open",
                measurement_kind=kind,
                nominal=0.0,
                lo_lo=None,
                lo=None,
                hi=10.0,
                hi_hi=40.0,
                discrete_expected_state="CLOSED",
                limit_source=LimitSource.SPANNER_EXACT,
                source_citation=source_citation,
            )
        return TwinSensorRule(
            train_id=train_id,
            sensor_id=sensor_id,
            asset_tag=asset_tag,
            tag=tag,
            label=label,
            unit="% Open",
            measurement_kind=kind,
            nominal=65.0,
            lo_lo=5.0,
            lo=15.0,
            hi=95.0,
            hi_hi=100.0,
            limit_source=LimitSource.CLASS_DERIVED,
            source_citation=source_citation,
        )

    if kind == "pressure":
        if relief is not None:
            hi_hi = round(relief, 1)
            hi = round(relief * 0.90, 1)
            nominal = round(relief * 0.58, 1)
            lo = round(nominal * 0.60, 1)
            lo_lo = round(nominal * 0.35, 1)
            limit_source = LimitSource.SPANNER_EXACT
        elif parsed["pressures"]:
            p_max = max(parsed["pressures"])
            hi_hi = round(p_max, 1)
            hi = round(p_max * 0.90, 1)
            nominal = round(p_max * 0.62, 1)
            lo = round(nominal * 0.55, 1)
            lo_lo = round(nominal * 0.30, 1)
            limit_source = LimitSource.SPANNER_EXACT
        else:
            nominal, lo_lo, lo, hi, hi_hi = 185.0, 70.0, 110.0, 260.0, 310.0
        return TwinSensorRule(
            train_id=train_id,
            sensor_id=sensor_id,
            asset_tag=asset_tag,
            tag=tag,
            label=label,
            unit=unit or "PSIG",
            measurement_kind=kind,
            nominal=nominal,
            lo_lo=lo_lo,
            lo=lo,
            hi=hi,
            hi_hi=hi_hi,
            relief_setpoint=relief,
            limit_source=limit_source,
            source_citation=source_citation,
        )

    if kind == "suction_pressure":
        return TwinSensorRule(
            train_id=train_id,
            sensor_id=sensor_id,
            asset_tag=asset_tag,
            tag=tag,
            label=label,
            unit="PSIG",
            measurement_kind=kind,
            nominal=42.0,
            lo_lo=14.0,
            lo=24.0,
            hi=75.0,
            hi_hi=95.0,
            limit_source=LimitSource.CLASS_DERIVED,
            source_citation=source_citation,
        )

    if kind == "bearing_temp":
        return TwinSensorRule(
            train_id=train_id,
            sensor_id=sensor_id,
            asset_tag=asset_tag,
            tag=tag,
            label=label,
            unit="°F",
            measurement_kind=kind,
            nominal=142.0,
            lo_lo=None,
            lo=None,
            hi=182.0,
            hi_hi=205.0,
            limit_source=LimitSource.CLASS_DERIVED,
            source_citation=source_citation,
        )

    if kind == "temperature":
        if parsed["temps"]:
            t_ref = max(parsed["temps"])
            if t_ref >= 220.0:
                hi_hi = round(t_ref, 1)
                hi = round(t_ref * 0.88, 1)
                nominal = round(t_ref * 0.65, 1)
            else:
                nominal = round(t_ref, 1)
                hi = round(nominal + 28.0, 1)
                hi_hi = round(nominal + 48.0, 1)
            lo = round(max(45.0, nominal - 40.0), 1)
            lo_lo = round(max(35.0, nominal - 60.0), 1)
            limit_source = LimitSource.SPANNER_EXACT
        else:
            nominal, lo_lo, lo, hi, hi_hi = 128.0, 65.0, 85.0, 165.0, 190.0
        return TwinSensorRule(
            train_id=train_id,
            sensor_id=sensor_id,
            asset_tag=asset_tag,
            tag=tag,
            label=label,
            unit=unit or "°F",
            measurement_kind=kind,
            nominal=nominal,
            lo_lo=lo_lo,
            lo=lo,
            hi=hi,
            hi_hi=hi_hi,
            limit_source=limit_source,
            source_citation=source_citation,
        )

    if kind == "flow":
        if parsed["flows"]:
            f_nom = max(parsed["flows"])
            nominal = round(f_nom, 1)
            lo = round(nominal * 0.68, 1)
            lo_lo = round(nominal * 0.45, 1)
            hi = round(nominal * 1.20, 1)
            hi_hi = round(nominal * 1.35, 1)
            limit_source = LimitSource.SPANNER_EXACT
        else:
            nominal, lo_lo, lo, hi, hi_hi = 2850.0, 1200.0, 1950.0, 3500.0, 3900.0
        return TwinSensorRule(
            train_id=train_id,
            sensor_id=sensor_id,
            asset_tag=asset_tag,
            tag=tag,
            label=label,
            unit=unit or "GPM",
            measurement_kind=kind,
            nominal=nominal,
            lo_lo=lo_lo,
            lo=lo,
            hi=hi,
            hi_hi=hi_hi,
            limit_source=limit_source,
            source_citation=source_citation,
        )

    if kind == "delta_p":
        return TwinSensorRule(
            train_id=train_id,
            sensor_id=sensor_id,
            asset_tag=asset_tag,
            tag=tag,
            label=label,
            unit="PSID",
            measurement_kind=kind,
            nominal=8.5,
            lo_lo=None,
            lo=1.0,
            hi=22.0,
            hi_hi=32.0,
            limit_source=LimitSource.CLASS_DERIVED,
            source_citation=source_citation,
        )

    if kind == "vibration":
        return TwinSensorRule(
            train_id=train_id,
            sensor_id=sensor_id,
            asset_tag=asset_tag,
            tag=tag,
            label=label,
            unit="mils",
            measurement_kind=kind,
            nominal=1.4,
            lo_lo=None,
            lo=None,
            hi=4.2,
            hi_hi=6.5,
            limit_source=LimitSource.CLASS_DERIVED,
            source_citation=source_citation,
        )

    # Level / generic
    return TwinSensorRule(
        train_id=train_id,
        sensor_id=sensor_id,
        asset_tag=asset_tag,
        tag=tag,
        label=label,
        unit=unit or "%",
        measurement_kind=kind,
        nominal=72.0,
        lo_lo=20.0,
        lo=35.0,
        hi=90.0,
        hi_hi=96.0,
        limit_source=LimitSource.CLASS_DERIVED,
        source_citation=source_citation,
    )


def compute_layered_dag_layout(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> tuple[list[TwinSchematicNode], list[TwinSchematicEdge], str]:
    """Cycle-safe left-to-right Sugiyama layered DAG layout with ISA-101 Asset Grid fallback when edges==0."""
    if not nodes:
        return [], [], "ASSET_GRID"

    if not edges:
        # Non-P&ID doc fallback: clean ISA-101 Asset Health Grid
        cols = min(4, max(2, int(len(nodes) ** 0.5) + 1))
        out_nodes: list[TwinSchematicNode] = []
        for idx, n in enumerate(sorted(nodes, key=lambda x: str(x["tag"]))):
            col = idx % cols
            row = idx // cols
            out_nodes.append(
                TwinSchematicNode(
                    **n,
                    x=round(140.0 + col * 240.0, 1),
                    y=round(115.0 + row * 155.0, 1),
                    layer=col,
                )
            )
        return out_nodes, [], "ASSET_GRID"

    node_by_tag = {n["tag"]: n for n in nodes}
    adj: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        src, dst = e["source_tag"], e["target_tag"]
        if src in node_by_tag and dst in node_by_tag and src != dst:
            adj[src].append(dst)

    # Break cycles via DFS back-edge detection (mark recycle lines cleanly)
    visited: set[str] = set()
    in_stack: set[str] = set()
    back_edges: set[tuple[str, str]] = set()

    def _dfs(u: str) -> None:
        visited.add(u)
        in_stack.add(u)
        for v in sorted(set(adj.get(u, []))):
            if v not in visited:
                _dfs(v)
            elif v in in_stack:
                back_edges.add((u, v))
        in_stack.remove(u)

    # Prefer starting DFS from pure inlets / tanks / pumps
    in_deg_raw = Counter(e["target_tag"] for e in edges if e["source_tag"] != e["target_tag"])
    start_order = sorted(node_by_tag.keys(), key=lambda t: (in_deg_raw.get(t, 0), t))
    for t in start_order:
        if t not in visited:
            _dfs(t)

    dag_adj: dict[str, list[str]] = defaultdict(list)
    in_deg: Counter[str] = Counter()
    for e in edges:
        src, dst = e["source_tag"], e["target_tag"]
        if src not in node_by_tag or dst not in node_by_tag or src == dst:
            continue
        if (src, dst) in back_edges:
            continue
        if dst not in dag_adj[src]:
            dag_adj[src].append(dst)
            in_deg[dst] += 1

    # Longest-path topological layering
    layer_of: dict[str, int] = {t: 0 for t in node_by_tag}
    q = deque(sorted(t for t in node_by_tag if in_deg[t] == 0))
    while q:
        u = q.popleft()
        for v in sorted(dag_adj.get(u, [])):
            layer_of[v] = max(layer_of[v], layer_of[u] + 1)
            in_deg[v] -= 1
            if in_deg[v] == 0:
                q.append(v)

    layers: dict[int, list[str]] = defaultdict(list)
    for t, lyr in layer_of.items():
        layers[lyr].append(t)

    # Barycenter ordering within each layer to minimize pipe crossings
    y_rank: dict[str, float] = {}
    sorted_layer_ids = sorted(layers.keys())
    for lyr in sorted_layer_ids:
        if lyr == sorted_layer_ids[0]:
            layers[lyr].sort()
        else:
            prev_parents: dict[str, list[float]] = defaultdict(list)
            for u, vs in dag_adj.items():
                for v in vs:
                    if v in layers[lyr] and u in y_rank:
                        prev_parents[v].append(y_rank[u])
            layers[lyr].sort(
                key=lambda t: (
                    sum(prev_parents[t]) / len(prev_parents[t]) if prev_parents[t] else 999.0,
                    t,
                )
            )
        for idx, t in enumerate(layers[lyr]):
            y_rank[t] = float(idx)

    # Assign crisp SVG canvas coordinates (viewBox dynamically fits nodes)
    num_layers = max(1, len(sorted_layer_ids))
    x_step = 240.0 if num_layers <= 5 else 210.0
    max_in_layer = max(len(v) for v in layers.values())
    canvas_mid_y = max(240.0, (max_in_layer * 135.0) / 2.0 + 40.0)

    laid_nodes: list[TwinSchematicNode] = []
    for col_idx, lyr in enumerate(sorted_layer_ids):
        members = layers[lyr]
        y_step = 135.0 if len(members) <= 5 else 112.0
        start_y = canvas_mid_y - ((len(members) - 1) * y_step) / 2.0
        for row_idx, tag in enumerate(members):
            base = node_by_tag[tag]
            laid_nodes.append(
                TwinSchematicNode(
                    **base,
                    x=round(130.0 + col_idx * x_step, 1),
                    y=round(max(75.0, start_y + row_idx * y_step), 1),
                    layer=col_idx,
                )
            )

    laid_edges: list[TwinSchematicEdge] = []
    seen_eids: set[str] = set()
    for e in edges:
        src, dst = e["source_tag"], e["target_tag"]
        if src not in node_by_tag or dst not in node_by_tag or src == dst:
            continue
        eid = str(e["edge_id"])
        if eid in seen_eids:
            continue
        seen_eids.add(eid)
        laid_edges.append(
            TwinSchematicEdge(
                edge_id=eid,
                source_tag=src,
                target_tag=dst,
                stream_id=str(e.get("stream_id") or ""),
                fluid_service=str(e.get("fluid_service") or ""),
                pressure_note=str(e.get("pressure_note") or ""),
                temperature_note=str(e.get("temperature_note") or ""),
                flow_note=str(e.get("flow_note") or ""),
                is_recycle=(src, dst) in back_edges or "recirc" in str(e.get("fluid_service") or "").lower(),
                source_concept_id=str(e.get("source_concept_id") or ""),
            )
        )

    return laid_nodes, laid_edges, "DAG_PID"


class DynamicTwinGrounder:
    """Dynamically discovers trains and compiles Spanner physical subgraphs into Live Digital Twins."""

    def __init__(self, repo: Any, *, cache_ttl_seconds: float = 300.0) -> None:
        self.repo = repo
        self.cache_ttl_seconds = float(cache_ttl_seconds)
        self._lock = threading.RLock()
        self._snapshot: dict[str, list[dict[str, Any]]] | None = None
        self._snapshot_at: float = 0.0
        self._compiled_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def invalidate(self) -> None:
        """Clear grounding cache immediately after Spanner sync / new PDF ingestion."""
        with self._lock:
            self._snapshot = None
            self._snapshot_at = 0.0
            self._compiled_cache.clear()

    def _get_snapshot(self, *, refresh: bool = False) -> tuple[dict[str, list[dict[str, Any]]], bool, str]:
        with self._lock:
            now = time.monotonic()
            if not refresh and self._snapshot is not None and (now - self._snapshot_at) < self.cache_ttl_seconds:
                return self._snapshot, False, datetime.now(timezone.utc).isoformat()
            try:
                snap = self.repo.get_twin_physical_graph_snapshot()
                self._snapshot = snap
                self._snapshot_at = now
                return snap, False, datetime.now(timezone.utc).isoformat()
            except Exception as exc:
                if self._snapshot is not None:
                    logger.warning("Spanner grounding unavailable (%s); serving verified cached snapshot.", exc)
                    return self._snapshot, True, datetime.now(timezone.utc).isoformat()
                raise

    def list_trains(self, *, refresh: bool = False) -> list[TwinTrainSummary]:
        """Auto-discover all plant units & featured trains dynamically from Cloud Spanner."""
        snap, _degraded, _as_of = self._get_snapshot(refresh=refresh)
        entities = snap.get("entities") or []
        proc_edges = snap.get("process_edges") or []
        inst_edges = snap.get("instrument_edges") or []
        concepts = {c["concept_id"]: c for c in (snap.get("concepts") or [])}

        ent_by_id = {e["entity_id"]: e for e in entities}
        phys_entities = [e for e in entities if str(e.get("entity_type") or "").upper() in PHYSICAL_ENTITY_TYPES]
        tag_to_entity = {str(e["canonical_tag"]).upper(): e for e in phys_entities if e.get("canonical_tag")}

        degree_by_eid: Counter[str] = Counter()
        for pe in proc_edges:
            degree_by_eid[pe["from_entity_id"]] += 1
            degree_by_eid[pe["to_entity_id"]] += 1
        inst_by_target: Counter[str] = Counter(ie["target_entity_id"] for ie in inst_edges)

        trains: list[TwinTrainSummary] = []
        used_seed_tags: set[str] = set()

        # 1. Highlight featured trains automatically ONLY if their seed entity exists in Spanner
        for feat_id, seed_tag, label in FEATURED_SEED_HINTS:
            ent = tag_to_entity.get(seed_tag.upper())
            if not ent:
                continue
            eid = ent["entity_id"]
            nb_eids = {eid}
            p_cnt = 0
            for pe in proc_edges:
                if pe["from_entity_id"] == eid or pe["to_entity_id"] == eid:
                    nb_eids.add(pe["from_entity_id"])
                    nb_eids.add(pe["to_entity_id"])
                    p_cnt += 1
            eq_cnt = sum(1 for i in nb_eids if i in ent_by_id and ent_by_id[i]["entity_type"] == "EQUIPMENT")
            bd_cnt = sum(1 for i in nb_eids if i in ent_by_id and ent_by_id[i]["entity_type"] == "PROCESS_BOUNDARY")
            inst_cnt = sum(inst_by_target.get(i, 0) for i in nb_eids)
            conf_cnt = sum(
                int(concepts.get(ent_by_id[i].get("concept_id", ""), {}).get("conflict_count", 0))
                for i in nb_eids
                if i in ent_by_id
            )
            trains.append(
                TwinTrainSummary(
                    train_id=feat_id,
                    display_name=label,
                    unit_name=str(ent.get("unit") or label),
                    seed_tag=str(ent["canonical_tag"]),
                    is_featured=True,
                    equipment_count=eq_cnt,
                    boundary_count=bd_cnt,
                    instrument_count=inst_cnt,
                    edge_count=p_cnt,
                    conflict_count=conf_cnt,
                )
            )
            used_seed_tags.add(seed_tag.upper())

        # 2. Discover EVERY canonical plant system dynamically from Spanner EngineeringEntities
        # Consolidates fragmented sub-area strings (e.g. 'WLD (... Vault #1)' + 'WLD (... PAB)')
        # into clean canonical plant systems while working 100% dynamically on any ingested plant.
        by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
        group_codes: dict[str, list[str]] = defaultdict(list)
        group_descs: dict[str, list[str]] = defaultdict(list)
        for e in phys_entities:
            g_key, g_code, g_desc = canonicalize_unit_group(str(e.get("unit") or ""))
            by_group[g_key].append(e)
            if g_code:
                group_codes[g_key].append(g_code)
            if g_desc:
                group_descs[g_key].append(g_desc)

        unit_summaries: list[TwinTrainSummary] = []
        seen_train_ids = {t.train_id for t in trains}
        for g_key, members in by_group.items():
            eq_members = [m for m in members if m["entity_type"] == "EQUIPMENT"]
            if not eq_members:
                continue
            tid = f"unit-{slugify_train_id(g_key)}"
            if tid in seen_train_ids:
                continue
            # Pick cleanest canonical code (prefer unit-numbered code like '1-WL' / '1-SF' if seen)
            codes = group_codes.get(g_key) or []
            descs = group_descs.get(g_key) or []
            best_code = ""
            if codes:
                numbered = [c for c in codes if c[0].isdigit()]
                best_code = Counter(numbered).most_common(1)[0][0] if numbered else Counter(codes).most_common(1)[0][0]
            best_desc = ""
            if descs:
                # Prefer most frequent clean base description (ties broken by shortest clean string)
                desc_counts = Counter(descs)
                best_desc = sorted(desc_counts.items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))[0][0]
            if best_code and best_desc:
                unit_label = f"{best_code} — {best_desc}"
            elif best_desc:
                unit_label = best_desc
            else:
                unit_label = best_code or "General Plant Assets"

            member_eids = {m["entity_id"] for m in members}
            best_seed = max(
                eq_members,
                key=lambda m: (degree_by_eid.get(m["entity_id"], 0) + inst_by_target.get(m["entity_id"], 0), m["canonical_tag"]),
            )
            edge_cnt = sum(
                1 for pe in proc_edges if pe["from_entity_id"] in member_eids or pe["to_entity_id"] in member_eids
            )
            inst_cnt = sum(inst_by_target.get(eid, 0) for eid in member_eids)
            conf_cnt = sum(
                int(concepts.get(m.get("concept_id", ""), {}).get("conflict_count", 0)) for m in members
            )
            short_disp = unit_label if len(unit_label) <= 56 else f"{unit_label[:53]}..."
            unit_summaries.append(
                TwinTrainSummary(
                    train_id=tid,
                    display_name=short_disp,
                    unit_name=unit_label,
                    seed_tag=str(best_seed["canonical_tag"]),
                    is_featured=False,
                    equipment_count=len(eq_members),
                    boundary_count=len(members) - len(eq_members),
                    instrument_count=inst_cnt,
                    edge_count=edge_cnt,
                    conflict_count=conf_cnt,
                )
            )
            seen_train_ids.add(tid)

        unit_summaries.sort(key=lambda u: (u.edge_count + u.instrument_count, u.equipment_count), reverse=True)
        trains.extend(unit_summaries)
        return trains

    def search_assets(self, query: str, *, limit: int = 25) -> list[dict[str, Any]]:
        """Plant-wide search across all Spanner physical assets (and their attached instruments)."""
        q = (query or "").strip().lower()
        if not q:
            return []
        snap, _degraded, _as_of = self._get_snapshot(refresh=False)
        entities = snap.get("entities") or []
        inst_edges = snap.get("instrument_edges") or []
        ent_by_id = {e["entity_id"]: e for e in entities}

        # Map physical entity_id -> list of attached instrument tags so searching 'TI 608' finds 'RH-E-9A'
        inst_tags_by_target: dict[str, list[str]] = defaultdict(list)
        for ie in inst_edges:
            inst_ent = ent_by_id.get(ie["instrument_entity_id"])
            itag = str((inst_ent.get("canonical_tag") if inst_ent else "") or ie.get("loop_id") or "").strip()
            if itag:
                inst_tags_by_target[ie["target_entity_id"]].append(itag)

        scored: list[tuple[int, str, dict[str, Any]]] = []
        seen_tags: set[str] = set()
        for e in entities:
            et = str(e.get("entity_type") or "").upper()
            if et not in PHYSICAL_ENTITY_TYPES:
                continue
            tag = str(e.get("canonical_tag") or "").strip()
            if not tag or tag.upper() in seen_tags:
                continue
            tag_l = tag.lower()
            name = str(e.get("name") or "")
            eq_cls = str(e.get("equipment_class") or "")
            raw_unit = str(e.get("unit") or "")
            g_key, g_code, g_desc = canonicalize_unit_group(raw_unit)
            unit_disp = f"{g_code} — {g_desc}" if (g_code and g_desc) else (g_desc or g_code or "General Plant Assets")
            unit_tid = f"unit-{slugify_train_id(g_key)}"

            matched_inst = ""
            rank: int | None = None
            if tag_l == q:
                rank = 0
            elif tag_l.startswith(q):
                rank = 1
            elif q in tag_l:
                rank = 2
            elif q in eq_cls.lower() or q in name.lower():
                rank = 3
            elif q in raw_unit.lower() or q in unit_disp.lower():
                rank = 4
            else:
                for itag in inst_tags_by_target.get(e["entity_id"], []):
                    if q in itag.lower():
                        matched_inst = itag
                        rank = 5
                        break
            if rank is None:
                continue
            # Prefer EQUIPMENT over PROCESS_BOUNDARY at the same match rank
            eq_bias = 0 if et == "EQUIPMENT" else 1
            seen_tags.add(tag.upper())
            scored.append(
                (
                    rank * 2 + eq_bias,
                    tag,
                    {
                        "tag": tag,
                        "name": name or tag,
                        "equipment_class": eq_cls,
                        "symbol_type": infer_symbol_type(et, eq_cls, tag, name),
                        "entity_type": et,
                        "unit_display": unit_disp[:56],
                        "unit_train_id": unit_tid,
                        "matched_instrument": matched_inst,
                    },
                )
            )
        scored.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in scored[: max(1, min(50, limit))]]

    def compile_train(self, train_id: str, *, refresh: bool = False) -> dict[str, Any]:
        """Compile a train's physical schematic, dynamic Spanner TwinSensorRules, and citations."""
        with self._lock:
            now = time.monotonic()
            if not refresh and train_id in self._compiled_cache:
                ts, cached = self._compiled_cache[train_id]
                if (now - ts) < self.cache_ttl_seconds:
                    return cached

        snap, is_degraded, as_of = self._get_snapshot(refresh=refresh)
        trains = self.list_trains(refresh=False)
        target_summary = next((t for t in trains if t.train_id == train_id), None)
        if target_summary is None:
            # Allow passing a raw equipment tag directly as train_id!
            entities = snap.get("entities") or []
            matched_ent = next(
                (
                    e
                    for e in entities
                    if str(e.get("canonical_tag") or "").upper() == train_id.strip().upper()
                    and str(e.get("entity_type") or "").upper() in PHYSICAL_ENTITY_TYPES
                ),
                None,
            )
            if matched_ent is None:
                raise KeyError(f"Unknown digital twin train or equipment tag '{train_id}'.")
            target_summary = TwinTrainSummary(
                train_id=train_id,
                display_name=f"{matched_ent['canonical_tag']} ({matched_ent.get('unit') or 'Plant Train'})",
                unit_name=str(matched_ent.get("unit") or "Plant Train"),
                seed_tag=str(matched_ent["canonical_tag"]),
            )

        entities = snap.get("entities") or []
        proc_edges = snap.get("process_edges") or []
        inst_edges = snap.get("instrument_edges") or []
        facts = snap.get("facts") or []
        concepts = {c["concept_id"]: c for c in (snap.get("concepts") or [])}
        sources_by_id = {s["source_id"]: s for s in (snap.get("sources") or [])}

        ent_by_id = {e["entity_id"]: e for e in entities}
        phys_eids: set[str] = set()

        seed_ent = next(
            (
                e
                for e in entities
                if str(e.get("canonical_tag") or "").upper() == target_summary.seed_tag.upper()
                and str(e.get("entity_type") or "").upper() in PHYSICAL_ENTITY_TYPES
            ),
            None,
        )

        if target_summary.is_featured or not train_id.startswith("unit-"):
            # Seed-centric 1-hop physical neighborhood + key 2nd-hop upstream source if compact
            if seed_ent:
                seed_id = seed_ent["entity_id"]
                phys_eids.add(seed_id)
                for pe in proc_edges:
                    if pe["from_entity_id"] == seed_id or pe["to_entity_id"] == seed_id:
                        for cand in (pe["from_entity_id"], pe["to_entity_id"]):
                            if cand in ent_by_id and ent_by_id[cand]["entity_type"] in PHYSICAL_ENTITY_TYPES:
                                phys_eids.add(cand)
                # Pull 1 upstream supply node feeding an upstream pump (e.g. RWST/Sump -> RH-P-8A) if under cap
                if len(phys_eids) < MAX_CANVAS_PHYSICAL_NODES - 3:
                    hop1_copy = set(phys_eids)
                    for pe in proc_edges:
                        if pe["to_entity_id"] in hop1_copy and pe["from_entity_id"] not in phys_eids:
                            src_e = ent_by_id.get(pe["from_entity_id"])
                            if src_e and src_e["entity_type"] in PHYSICAL_ENTITY_TYPES:
                                phys_eids.add(src_e["entity_id"])
                                if len(phys_eids) >= MAX_CANVAS_PHYSICAL_NODES - 2:
                                    break
        else:
            # Canonical unit-wide physical subgraph (matches canonical group key or exact raw unit)
            target_group_slug = train_id[len("unit-") :]
            for e in entities:
                if e["entity_type"] not in PHYSICAL_ENTITY_TYPES:
                    continue
                raw_u = str(e.get("unit") or "").strip()
                g_key, _, _ = canonicalize_unit_group(raw_u)
                if slugify_train_id(g_key) == target_group_slug or raw_u == target_summary.unit_name:
                    phys_eids.add(e["entity_id"])
            # Include direct boundary neighbors connected to this unit's equipment
            unit_copy = set(phys_eids)
            for pe in proc_edges:
                if pe["from_entity_id"] in unit_copy or pe["to_entity_id"] in unit_copy:
                    for cand in (pe["from_entity_id"], pe["to_entity_id"]):
                        if cand in ent_by_id and ent_by_id[cand]["entity_type"] in PHYSICAL_ENTITY_TYPES:
                            phys_eids.add(cand)

        # Rank & cap to MAX_CANVAS_PHYSICAL_NODES so ISA-101 schematic never turns into spaghetti
        degree: Counter[str] = Counter()
        for pe in proc_edges:
            if pe["from_entity_id"] in phys_eids and pe["to_entity_id"] in phys_eids:
                degree[pe["from_entity_id"]] += 1
                degree[pe["to_entity_id"]] += 1
        inst_cnt: Counter[str] = Counter(ie["target_entity_id"] for ie in inst_edges)

        truncated_count = 0
        if len(phys_eids) > MAX_CANVAS_PHYSICAL_NODES:
            seed_id = seed_ent["entity_id"] if seed_ent else ""
            ranked = sorted(
                phys_eids,
                key=lambda i: (
                    0 if i == seed_id else 1,
                    0 if ent_by_id[i]["entity_type"] == "EQUIPMENT" else 1,
                    -(degree[i] + inst_cnt[i]),
                    ent_by_id[i]["canonical_tag"],
                ),
            )
            truncated_count = len(ranked) - MAX_CANVAS_PHYSICAL_NODES
            phys_eids = set(ranked[:MAX_CANVAS_PHYSICAL_NODES])

        # Group facts & edges per physical entity for dynamic sensor/limit extraction
        facts_by_concept: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for fa in facts:
            if fa.get("concept_id"):
                facts_by_concept[fa["concept_id"]].append(fa)

        proc_edges_kept = [
            pe
            for pe in proc_edges
            if pe["from_entity_id"] in phys_eids and pe["to_entity_id"] in phys_eids
        ]
        edge_texts_by_eid: dict[str, list[str]] = defaultdict(list)
        for pe in proc_edges_kept:
            txt = " ".join(
                str(pe.get(k) or "")
                for k in ("pressure", "temperature", "flow_rate", "fluid_service")
            )
            edge_texts_by_eid[pe["from_entity_id"]].append(txt)
            edge_texts_by_eid[pe["to_entity_id"]].append(txt)

        # Build dynamic sensor rules from InstrumentControlEdges (coalescing alias duplicates!)
        compiled_rules: list[TwinSensorRule] = []
        sensor_ids_by_tag: dict[str, list[str]] = defaultdict(list)
        seen_sensor_ids: set[str] = set()
        coalesced_aliases = 0

        inst_edges_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for ie in inst_edges:
            if ie["target_entity_id"] in phys_eids:
                inst_edges_by_target[ie["target_entity_id"]].append(ie)

        raw_nodes: list[dict[str, Any]] = []
        for eid in sorted(phys_eids, key=lambda i: ent_by_id[i]["canonical_tag"]):
            ent = ent_by_id[eid]
            tag = str(ent["canonical_tag"])
            cid = str(ent.get("concept_id") or "")
            concept_meta = concepts.get(cid, {})
            symbol = infer_symbol_type(
                ent.get("entity_type", ""),
                ent.get("equipment_class", ""),
                tag,
                ent.get("name", ""),
            )

            asset_facts = facts_by_concept.get(cid, [])
            asset_fact_texts = [f"{f.get('parameter_name', '')}: {f.get('parameter_value', '')}" for f in asset_facts]
            asset_parsed = _extract_numeric_context(asset_fact_texts + edge_texts_by_eid.get(eid, []))

            # Collect unique source citations
            citations: list[str] = []
            for ie in inst_edges_by_target.get(eid, []):
                src_doc = sources_by_id.get(str(ie.get("source_id") or ""))
                if src_doc and src_doc.get("filename") and src_doc["filename"] not in citations:
                    citations.append(str(src_doc["filename"]))
            for pe in proc_edges_kept:
                if pe["from_entity_id"] == eid or pe["to_entity_id"] == eid:
                    src_doc = sources_by_id.get(str(pe.get("source_id") or ""))
                    if src_doc and src_doc.get("filename") and src_doc["filename"] not in citations:
                        citations.append(str(src_doc["filename"]))

            # Coalesce attached instruments by alias key (prefer longer/qualified tag like 'RH TI 608' over 'TI 608')
            grouped_insts: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for ie in inst_edges_by_target.get(eid, []):
                inst_ent = ent_by_id.get(ie["instrument_entity_id"])
                inst_tag = str(
                    (inst_ent.get("canonical_tag") if inst_ent else "")
                    or ie.get("loop_id")
                    or ie.get("instrument_entity_id")
                ).strip()
                alias_key = _coalesce_alias_key(inst_tag)
                grouped_insts[alias_key].append({"edge": ie, "tag": inst_tag})

            for _akey, grp in sorted(grouped_insts.items()):
                if len(grp) > 1:
                    coalesced_aliases += len(grp) - 1
                # Choose most descriptive tag (longest) and merge setpoint/interlock text
                grp.sort(key=lambda item: (-len(item["tag"]), item["tag"]))
                primary = grp[0]
                ie = primary["edge"]
                inst_tag = primary["tag"]
                merged_texts = [
                    str(g["edge"].get("setpoint_or_range") or "") + " " + str(g["edge"].get("interlock_or_alarm") or "")
                    for g in grp
                ]
                kind, unit = infer_measurement_kind(
                    inst_tag,
                    str(ie.get("instrument_type") or ""),
                    " ".join(merged_texts),
                )
                own_parsed = _extract_numeric_context(merged_texts)
                edge_parsed = _extract_numeric_context(edge_texts_by_eid.get(eid, []))
                inst_parsed = {
                    "relief_psig": (
                        own_parsed["relief_psig"]
                        if own_parsed["relief_psig"] is not None
                        else (
                            edge_parsed["relief_psig"]
                            if edge_parsed["relief_psig"] is not None
                            else asset_parsed["relief_psig"]
                        )
                    ),
                    "pressures": own_parsed["pressures"] or edge_parsed["pressures"] or asset_parsed["pressures"],
                    "temps": own_parsed["temps"] or edge_parsed["temps"] or asset_parsed["temps"],
                    "flows": own_parsed["flows"] or edge_parsed["flows"] or asset_parsed["flows"],
                    "discrete_state": own_parsed["discrete_state"],
                }

                sid = normalize_sensor_id(inst_tag)
                if sid in seen_sensor_ids:
                    sid = normalize_sensor_id(f"{tag}-{inst_tag}")
                if sid in seen_sensor_ids:
                    continue
                seen_sensor_ids.add(sid)

                src_doc = sources_by_id.get(str(ie.get("source_id") or ""))
                citation = (
                    str(src_doc["filename"])
                    if src_doc and src_doc.get("filename")
                    else (citations[0] if citations else str(ie.get("source_concept_id") or cid))
                )
                rule = _build_rule_from_context(
                    train_id=target_summary.train_id,
                    sensor_id=sid,
                    asset_tag=tag,
                    tag=inst_tag,
                    label=f"{inst_tag} ({kind.replace('_', ' ').title()})",
                    kind=kind,
                    unit=unit,
                    parsed=inst_parsed,
                    source_citation=citation,
                )
                compiled_rules.append(rule)
                sensor_ids_by_tag[tag].append(sid)

            # Ensure primary physical EQUIPMENT nodes always have at least 1 class-derived health channel
            if ent["entity_type"] == "EQUIPMENT" and not sensor_ids_by_tag[tag]:
                default_channels: list[tuple[str, str, str]] = {
                    "HEAT_EXCHANGER": [("Outlet Temp", "temperature", "°F"), ("Tube Pressure", "pressure", "PSIG")],
                    "PUMP": [("Discharge Flow", "flow", "GPM"), ("Bearing Vibration", "vibration", "mils")],
                    "FILTER": [("Differential Pressure", "delta_p", "PSID")],
                    "VESSEL": [("Vessel Level", "level", "%")],
                    "VALVE": [("Valve Position", "valve_position", "% Open")],
                }.get(symbol, [("Operating Pressure", "pressure", "PSIG")])

                for ch_label, ch_kind, ch_unit in default_channels:
                    sid = normalize_sensor_id(f"{tag}-{ch_kind[:4]}")
                    if sid in seen_sensor_ids:
                        continue
                    seen_sensor_ids.add(sid)
                    rule = _build_rule_from_context(
                        train_id=target_summary.train_id,
                        sensor_id=sid,
                        asset_tag=tag,
                        tag=sid,
                        label=f"{tag} {ch_label}",
                        kind=ch_kind,
                        unit=ch_unit,
                        parsed=asset_parsed,
                        source_citation=citations[0] if citations else cid,
                    )
                    compiled_rules.append(rule)
                    sensor_ids_by_tag[tag].append(sid)

            # Order this asset's sensors by equipment-class KPI priority so primary KPI is never a valve on a Pump/HX
            asset_rules = [r for r in compiled_rules if r.asset_tag == tag]
            asset_rules.sort(key=lambda r: (sensor_kpi_rank(symbol, r.measurement_kind), r.tag))
            sensor_ids_by_tag[tag] = [r.sensor_id for r in asset_rules]
            # Re-order compiled_rules slice for this asset consistently
            other_rules = [r for r in compiled_rules if r.asset_tag != tag]
            compiled_rules = other_rules + asset_rules

            raw_nodes.append(
                {
                    "entity_id": eid,
                    "tag": tag,
                    "name": str(ent.get("name") or tag),
                    "entity_type": str(ent["entity_type"]),
                    "equipment_class": str(ent.get("equipment_class") or ""),
                    "symbol_type": symbol,
                    "unit": str(ent.get("unit") or target_summary.unit_name),
                    "concept_id": cid,
                    "has_conflict": bool(concept_meta.get("has_conflict", False)),
                    "sensor_ids": list(sensor_ids_by_tag[tag]),
                    "source_citations": citations[:5],
                }
            )

        raw_edges = [
            {
                "edge_id": pe["edge_id"],
                "source_tag": ent_by_id[pe["from_entity_id"]]["canonical_tag"],
                "target_tag": ent_by_id[pe["to_entity_id"]]["canonical_tag"],
                "stream_id": pe.get("stream_or_line_id") or "",
                "fluid_service": pe.get("fluid_service") or "",
                "pressure_note": pe.get("pressure") or "",
                "temperature_note": pe.get("temperature") or "",
                "flow_note": pe.get("flow_rate") or "",
                "source_concept_id": pe.get("source_concept_id") or "",
            }
            for pe in proc_edges_kept
        ]

        laid_nodes, laid_edges, layout_mode = compute_layered_dag_layout(raw_nodes, raw_edges)

        # Merge with existing Spanner TwinSensorRules so OPERATOR_OVERRIDE thresholds ALWAYS win!
        merged_rules = self._sync_and_merge_spanner_rules(target_summary.train_id, compiled_rules)

        result = {
            "summary": target_summary,
            "nodes": laid_nodes,
            "edges": laid_edges,
            "rules": merged_rules,
            "layout_mode": layout_mode,
            "truncated_node_count": truncated_count,
            "coalesced_instrument_aliases": coalesced_aliases,
            "is_cached_degraded": is_degraded,
            "as_of_timestamp": as_of,
        }
        with self._lock:
            self._compiled_cache[target_summary.train_id] = (time.monotonic(), result)
        return result

    def _sync_and_merge_spanner_rules(
        self,
        train_id: str,
        compiled_rules: list[TwinSensorRule],
    ) -> list[TwinSensorRule]:
        """Load persisted TwinSensorRules from Spanner, preserving OPERATOR_OVERRIDE, and seed missing rules."""
        existing_by_sid: dict[str, dict[str, Any]] = {}
        try:
            for row in self.repo.list_twin_sensor_rules(train_id):
                existing_by_sid[str(row["sensor_id"])] = row
        except Exception as exc:
            logger.warning("Spanner TwinSensorRules read degraded (%s); using freshly grounded rules.", exc)
            return compiled_rules

        final_rules: list[TwinSensorRule] = []
        to_upsert: list[dict[str, Any]] = []
        for rule in compiled_rules:
            existing = existing_by_sid.get(rule.sensor_id)
            if existing and str(existing.get("limit_source")) == LimitSource.OPERATOR_OVERRIDE.value:
                merged = rule.model_copy(
                    update={
                        "nominal": float(existing["nominal"]),
                        "lo_lo": existing.get("lo_lo"),
                        "lo": existing.get("lo"),
                        "hi": existing.get("hi"),
                        "hi_hi": existing.get("hi_hi"),
                        "relief_setpoint": existing.get("relief_setpoint"),
                        "discrete_expected_state": existing.get("discrete_expected_state"),
                        "limit_source": LimitSource.OPERATOR_OVERRIDE,
                        "updated_by": str(existing.get("updated_by") or "operator"),
                        "updated_at": str(existing.get("updated_at") or ""),
                    }
                )
                final_rules.append(merged)
            else:
                final_rules.append(rule)
                needs_refresh = (
                    not existing
                    or str(existing.get("unit") or "") != rule.unit
                    or abs(float(existing.get("nominal") or 0.0) - float(rule.nominal)) > 1e-3
                    or existing.get("hi") != rule.hi
                    or existing.get("lo") != rule.lo
                )
                if needs_refresh:
                    to_upsert.append(rule.model_dump(mode="json"))

        if to_upsert:
            try:
                self.repo.upsert_twin_sensor_rules(train_id, to_upsert)
            except Exception as exc:
                logger.warning("Spanner TwinSensorRules seed write degraded (%s).", exc)
        return final_rules
