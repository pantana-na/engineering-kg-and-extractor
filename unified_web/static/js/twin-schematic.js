/**
 * ISA-101 High-Performance 2D Interactive SVG P&ID Schematic Renderer (`twin-schematic.js`).
 *
 * Implements SPEC-20261202-LIVE-DIGITAL-TWIN-V1:
 * - ISA-101 "Gray is Normal" palette across Light & Dark Industrial Blueprint themes.
 * - Semantic amber/crimson halos and badges appear ONLY on abnormal/alarm/isolated assets.
 * - Custom P&ID vector glyphs (Heat Exchanger, Pump, Vessel, Filter, Valve, Fan, Breaker, Boundary).
 * - Animated process flow pipes (`CONNECTS_TO`) with velocity proportional to live `flow_factor`.
 * - Pure SVG DOM attribute patching on 1 Hz ticks (< 8 ms frame budget, zero full re-renders).
 */

const SVG_NS = "http://www.w3.org/2000/svg";
const ZOOM_MIN = 0.45;
const ZOOM_MAX = 2.4;

export function clampTwinZoom(val) {
  const n = Number(val);
  if (Number.isNaN(n)) return 1;
  return Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, n));
}

function el(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) node.setAttribute(k, String(v));
  }
  if (text !== null && text !== undefined) {
    node.textContent = String(text);
  }
  return node;
}

function getThemePalette() {
  const dark = document.documentElement.getAttribute("data-theme") === "dark";
  return {
    dark,
    normalFill: dark ? "#162032" : "#f8fafc",
    normalStroke: dark ? "#64748b" : "#64748b",
    pipeNormal: dark ? "#475569" : "#94a3b8",
    pipeFlow: dark ? "#38bdf8" : "#2563eb",
    pipeStarved: dark ? "#64748b" : "#cbd5e1",
    pipeOverpressure: "#dc2626",
    textPrimary: dark ? "#f1f5f9" : "#0f172a",
    textMuted: dark ? "#94a3b8" : "#475569",
    pillBg: dark ? "#0f172a" : "#ffffff",
    pillBorder: dark ? "#334155" : "#cbd5e1",
    driftColor: "#6366f1",
    warnColor: "#d97706",
    highColor: "#ea580c",
    critColor: "#dc2626",
    isoColor: "#7c3aed",
  };
}

function severityStroke(sev, isolated, palette) {
  if (isolated) return palette.isoColor;
  switch (String(sev || "OK").toUpperCase()) {
    case "CRITICAL":
      return palette.critColor;
    case "HIGH":
      return palette.highColor;
    case "WARNING":
      return palette.warnColor;
    case "DRIFT":
      return palette.driftColor;
    default:
      return palette.normalStroke;
  }
}

function buildEquipmentGlyph(symbolType, stroke, fill) {
  const g = el("g", { class: "twin-glyph" });
  switch (symbolType) {
    case "HEAT_EXCHANGER": {
      // Classic ISA Shell-and-Tube Heat Exchanger circle with internal serpentine coil
      g.appendChild(el("circle", { cx: 0, cy: 0, r: 28, fill, stroke, "stroke-width": 2.4 }));
      g.appendChild(
        el("path", {
          d: "M -20 0 L -10 -10 L 0 10 L 10 -10 L 20 0",
          fill: "none",
          stroke,
          "stroke-width": 2.2,
          "stroke-linecap": "round",
          "stroke-linejoin": "round",
        })
      );
      break;
    }
    case "PUMP": {
      // Centrifugal pump circle + tangential discharge nozzle + triangle impeller
      g.appendChild(el("circle", { cx: 0, cy: 0, r: 25, fill, stroke, "stroke-width": 2.4 }));
      g.appendChild(
        el("polygon", {
          points: "-9,-11 13,0 -9,11",
          fill: "none",
          stroke,
          "stroke-width": 2.1,
          "stroke-linejoin": "round",
        })
      );
      g.appendChild(el("line", { x1: 0, y1: -25, x2: 24, y2: -25, stroke, "stroke-width": 2.4 }));
      break;
    }
    case "VESSEL": {
      // Rounded industrial tank/vessel with level sight mark
      g.appendChild(el("rect", { x: -24, y: -28, width: 48, height: 56, rx: 14, fill, stroke, "stroke-width": 2.4 }));
      g.appendChild(el("line", { x1: -14, y1: 6, x2: 14, y2: 6, stroke, "stroke-width": 1.6, "stroke-dasharray": "4 3" }));
      break;
    }
    case "FILTER": {
      // Vertical filter / demineralizer column with diagonal mesh
      g.appendChild(el("rect", { x: -20, y: -28, width: 40, height: 56, rx: 6, fill, stroke, "stroke-width": 2.4 }));
      g.appendChild(el("line", { x1: -18, y1: -12, x2: 18, y2: -12, stroke, "stroke-width": 1.5, "stroke-dasharray": "3 3" }));
      g.appendChild(el("line", { x1: -18, y1: 12, x2: 18, y2: 12, stroke, "stroke-width": 1.5, "stroke-dasharray": "3 3" }));
      break;
    }
    case "VALVE": {
      // ISA bowtie valve symbol
      g.appendChild(
        el("polygon", {
          points: "-22,-14 0,0 -22,14 22,-14 0,0 22,14",
          fill,
          stroke,
          "stroke-width": 2.2,
          "stroke-linejoin": "round",
        })
      );
      g.appendChild(el("line", { x1: 0, y1: 0, x2: 0, y2: -22, stroke, "stroke-width": 2 }));
      g.appendChild(el("line", { x1: -10, y1: -22, x2: 10, y2: -22, stroke, "stroke-width": 2.2 }));
      break;
    }
    case "FAN": {
      g.appendChild(el("circle", { cx: 0, cy: 0, r: 24, fill, stroke, "stroke-width": 2.4 }));
      g.appendChild(el("path", { d: "M -12,-6 L 12,6 M -12,6 L 12,-6", stroke, "stroke-width": 2.2 }));
      break;
    }
    case "BREAKER": {
      g.appendChild(el("rect", { x: -24, y: -20, width: 48, height: 40, rx: 4, fill, stroke, "stroke-width": 2.4 }));
      g.appendChild(el("path", { d: "M -12,0 L -2,0 L 8,-10 M 8,0 L 14,0", fill: "none", stroke, "stroke-width": 2.2 }));
      break;
    }
    case "BOUNDARY": {
      // Compact hexagonal tie-in boundary pill
      g.appendChild(
        el("polygon", {
          points: "-38,0 -28,-16 28,-16 38,0 28,16 -28,16",
          fill,
          stroke,
          "stroke-width": 2,
          "stroke-dasharray": "5 3",
        })
      );
      break;
    }
    default: {
      g.appendChild(el("rect", { x: -28, y: -22, width: 56, height: 44, rx: 8, fill, stroke, "stroke-width": 2.2 }));
      break;
    }
  }
  return g;
}

export class TwinSchematicCanvas {
  constructor(svgEl, { onSelectAsset } = {}) {
    this.svg = svgEl;
    this.onSelectAsset = onSelectAsset || (() => {});
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.topology = null;
    this.selectedTag = null;
    this.viewportG = null;
    this.nodeEls = new Map();
    this.edgeEls = new Map();
    this._dragging = false;
    this._dragStart = { x: 0, y: 0, px: 0, py: 0 };
    this._bindPanZoom();
  }

  _bindPanZoom() {
    if (!this.svg) return;
    this.svg.addEventListener(
      "wheel",
      (ev) => {
        ev.preventDefault();
        const factor = ev.deltaY < 0 ? 1.12 : 0.89;
        this.setZoom(this.zoom * factor);
      },
      { passive: false }
    );
    this.svg.addEventListener("mousedown", (ev) => {
      if (ev.target.closest?.(".twin-node")) return;
      this._dragging = true;
      this._dragStart = { x: ev.clientX, y: ev.clientY, px: this.panX, py: this.panY };
      this.svg.style.cursor = "grabbing";
    });
    window.addEventListener("mousemove", (ev) => {
      if (!this._dragging) return;
      this.panX = this._dragStart.px + (ev.clientX - this._dragStart.x);
      this.panY = this._dragStart.py + (ev.clientY - this._dragStart.y);
      this._applyTransform();
    });
    window.addEventListener("mouseup", () => {
      if (!this._dragging) return;
      this._dragging = false;
      this.svg.style.cursor = "grab";
    });
  }

  setZoom(nextZoom) {
    this.zoom = clampTwinZoom(nextZoom);
    this._applyTransform();
    return this.zoom;
  }

  resetView() {
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this._applyTransform();
  }

  _applyTransform() {
    if (this.viewportG) {
      this.viewportG.setAttribute("transform", `translate(${this.panX.toFixed(1)}, ${this.panY.toFixed(1)}) scale(${this.zoom.toFixed(3)})`);
    }
  }

  setSelectedTag(tag) {
    this.selectedTag = tag;
    for (const [t, refs] of this.nodeEls.entries()) {
      refs.group.classList.toggle("selected", t === tag);
    }
    for (const refs of this.edgeEls.values()) {
      const connected = Boolean(tag && (refs.sourceTag === tag || refs.targetTag === tag));
      refs.group.classList.toggle("is-focused", connected);
    }
  }

  renderTopology(topology) {
    this.topology = topology;
    this.nodeEls.clear();
    this.edgeEls.clear();
    if (!this.svg) return;

    const palette = getThemePalette();
    this.svg.innerHTML = "";
    this.svg.style.cursor = "grab";

    const nodes = topology?.nodes || [];
    const edges = topology?.edges || [];
    if (!nodes.length) {
      this.svg.setAttribute("viewBox", "0 0 800 400");
      this.svg.appendChild(
        el("text", { x: 400, y: 200, "text-anchor": "middle", fill: palette.textMuted, "font-size": 14 }, "No physical equipment entities found for this unit in Cloud Spanner.")
      );
      return;
    }

    // Compute dynamic viewBox fitting all nodes cleanly
    const maxX = Math.max(920, ...nodes.map((n) => Number(n.x || 0) + 170));
    const maxY = Math.max(460, ...nodes.map((n) => Number(n.y || 0) + 130));
    this.svg.setAttribute("viewBox", `0 0 ${maxX} ${maxY}`);

    const defs = el("defs");
    // Process flow arrowhead
    const arrow = el("marker", {
      id: "twin-arrow",
      viewBox: "0 0 10 10",
      refX: 8,
      refY: 5,
      markerWidth: 6,
      markerHeight: 6,
      orient: "auto-start-reverse",
    });
    arrow.appendChild(el("path", { d: "M 0 1 L 10 5 L 0 9 z", fill: palette.pipeFlow }));
    defs.appendChild(arrow);

    const arrowDanger = el("marker", {
      id: "twin-arrow-danger",
      viewBox: "0 0 10 10",
      refX: 8,
      refY: 5,
      markerWidth: 6,
      markerHeight: 6,
      orient: "auto-start-reverse",
    });
    arrowDanger.appendChild(el("path", { d: "M 0 1 L 10 5 L 0 9 z", fill: palette.pipeOverpressure }));
    defs.appendChild(arrowDanger);
    this.svg.appendChild(defs);

    this.viewportG = el("g", { class: "twin-viewport" });
    this.svg.appendChild(this.viewportG);

    const edgesLayer = el("g", { class: "twin-edges-layer" });
    const nodesLayer = el("g", { class: "twin-nodes-layer" });
    this.viewportG.appendChild(edgesLayer);
    this.viewportG.appendChild(nodesLayer);

    const nodeByTag = new Map(nodes.map((n) => [n.tag, n]));

    // 1. Render process pipes (`CONNECTS_TO`)
    for (const edge of edges) {
      const src = nodeByTag.get(edge.source_tag);
      const dst = nodeByTag.get(edge.target_tag);
      if (!src || !dst) continue;

      const x1 = Number(src.x);
      const y1 = Number(src.y);
      const x2 = Number(dst.x);
      const y2 = Number(dst.y);

      let d;
      if (edge.is_recycle || x2 <= x1) {
        // Curved return loop below/above
        const midX = (x1 + x2) / 2;
        const arcY = Math.max(y1, y2) + 88;
        d = `M ${x1} ${y1 + 24} Q ${midX} ${arcY} ${x2} ${y2 + 24}`;
      } else {
        const dx = Math.max(40, (x2 - x1) * 0.45);
        d = `M ${x1 + 30} ${y1} C ${x1 + 30 + dx} ${y1}, ${x2 - 30 - dx} ${y2}, ${x2 - 34} ${y2}`;
      }

      const eg = el("g", { class: `twin-edge${edge.is_recycle ? " is-recycle" : ""}` });
      eg.appendChild(
        el(
          "title",
          {},
          `${edge.source_tag} → ${edge.target_tag}${edge.stream_id ? ` (${edge.stream_id})` : ""}${edge.fluid_service ? ` · ${edge.fluid_service.slice(0, 120)}` : ""}`
        )
      );
      const basePipe = el("path", {
        d,
        fill: "none",
        stroke: palette.pipeNormal,
        "stroke-width": edge.is_recycle ? 2.2 : 4,
        "stroke-linecap": "round",
        opacity: edge.is_recycle ? 0.65 : 0.85,
      });
      const flowLine = el("path", {
        d,
        fill: "none",
        stroke: palette.pipeFlow,
        "stroke-width": edge.is_recycle ? 1.8 : 2.4,
        "stroke-dasharray": "8 10",
        "marker-end": "url(#twin-arrow)",
        class: "twin-flow-anim",
      });
      eg.appendChild(basePipe);
      eg.appendChild(flowLine);

      if (edge.stream_id) {
        const lx = (x1 + x2) / 2;
        const ly = edge.is_recycle || x2 <= x1 ? Math.max(y1, y2) + 60 : (y1 + y2) / 2 - 10;
        const lbl = el(
          "text",
          {
            x: lx,
            y: ly,
            "text-anchor": "middle",
            fill: palette.textMuted,
            "font-size": 9.5,
            "font-family": "var(--font-mono)",
            class: "twin-edge-label",
          },
          edge.stream_id.slice(0, 22)
        );
        eg.appendChild(lbl);
      }
      edgesLayer.appendChild(eg);
      this.edgeEls.set(edge.edge_id, {
        group: eg,
        basePipe,
        flowLine,
        sourceTag: edge.source_tag,
        targetTag: edge.target_tag,
      });
    }

    // 2. Render physical equipment & boundary nodes
    for (const node of nodes) {
      const ng = el("g", {
        class: `twin-node${node.tag === this.selectedTag ? " selected" : ""}`,
        transform: `translate(${Number(node.x)}, ${Number(node.y)})`,
        "data-asset-tag": node.tag,
        style: "cursor: pointer",
      });
      ng.appendChild(
        el(
          "title",
          {},
          `${node.tag} · ${node.name || node.equipment_class || node.symbol_type} (click to inspect sensors & trend below)`
        )
      );

      // Subtle status halo (hidden when OK per ISA-101 "Gray is Normal")
      const halo = el("circle", {
        cx: 0,
        cy: 0,
        r: node.symbol_type === "BOUNDARY" ? 32 : 37,
        fill: "none",
        stroke: "transparent",
        "stroke-width": 3,
        class: "twin-node-halo",
      });
      ng.appendChild(halo);

      const glyph = buildEquipmentGlyph(node.symbol_type, palette.normalStroke, palette.normalFill);
      ng.appendChild(glyph);

      // Equipment tag label above symbol
      const tagLabel = el(
        "text",
        {
          x: 0,
          y: node.symbol_type === "BOUNDARY" ? -24 : -36,
          "text-anchor": "middle",
          fill: palette.textPrimary,
          "font-size": 11.5,
          "font-weight": 700,
          "font-family": "var(--font-mono)",
        },
        node.tag
      );
      ng.appendChild(tagLabel);

      // Live numeric readout pill below symbol
      const pillY = node.symbol_type === "BOUNDARY" ? 22 : 34;
      const pillBg = el("rect", {
        x: -56,
        y: pillY,
        width: 112,
        height: 22,
        rx: 6,
        fill: palette.pillBg,
        stroke: palette.pillBorder,
        "stroke-width": 1.2,
        class: "twin-sensor-pill-bg",
      });
      const pillText = el(
        "text",
        {
          x: 0,
          y: pillY + 14.5,
          "text-anchor": "middle",
          fill: palette.textPrimary,
          "font-size": 10.5,
          "font-weight": 600,
          "font-family": "var(--font-mono)",
        },
        node.sensor_ids?.length ? "—" : node.symbol_type === "BOUNDARY" ? "TIE-IN" : "OK"
      );
      ng.appendChild(pillBg);
      ng.appendChild(pillText);

      // Conflict indicator badge (from Spanner OkfConcepts.has_conflict)
      if (node.has_conflict) {
        const badge = el("circle", { cx: 26, cy: -24, r: 7, fill: "#d97706" });
        const bText = el(
          "text",
          { x: 26, y: -20.5, "text-anchor": "middle", fill: "#ffffff", "font-size": 9.5, "font-weight": 800 },
          "!"
        );
        ng.appendChild(badge);
        ng.appendChild(bText);
      }

      // Isolated badge (hidden unless What-If isolated)
      const isoBadge = el(
        "text",
        {
          x: 0,
          y: pillY + 36,
          "text-anchor": "middle",
          fill: palette.isoColor,
          "font-size": 9.5,
          "font-weight": 700,
          "font-family": "var(--font-mono)",
          opacity: 0,
        },
        "ISOLATED"
      );
      ng.appendChild(isoBadge);

      ng.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.onSelectAsset(node.tag);
      });

      nodesLayer.appendChild(ng);
      this.nodeEls.set(node.tag, {
        group: ng,
        halo,
        glyph,
        pillBg,
        pillText,
        isoBadge,
        symbolType: node.symbol_type,
      });
    }

    this._applyTransform();
  }

  /**
   * Fast 1 Hz SVG attribute patch (< 8 ms, zero full re-render).
   */
  applyTick(tick) {
    if (!tick) return;
    const palette = getThemePalette();
    const assets = tick.assets || {};
    const edges = tick.edges || {};

    for (const [tag, refs] of this.nodeEls.entries()) {
      const a = assets[tag];
      if (!a) continue;
      const sev = String(a.severity || "OK").toUpperCase();
      const iso = Boolean(a.isolated);
      const stroke = severityStroke(sev, iso, palette);
      const isAbnormal = sev !== "OK" || iso;

      refs.halo.setAttribute("stroke", isAbnormal ? stroke : "transparent");
      refs.halo.setAttribute("opacity", isAbnormal ? "0.75" : "0");
      refs.group.classList.toggle("is-critical", sev === "CRITICAL" || sev === "HIGH");
      refs.group.classList.toggle("is-warning", sev === "WARNING" || sev === "DRIFT");
      refs.group.classList.toggle("is-isolated", iso);

      refs.pillBg.setAttribute("stroke", isAbnormal ? stroke : palette.pillBorder);
      if (a.primary_value !== null && a.primary_value !== undefined) {
        const valNum = Number(a.primary_value);
        const fmt = Math.abs(valNum) >= 100 ? valNum.toFixed(0) : valNum.toFixed(1);
        refs.pillText.textContent = `${fmt} ${a.primary_unit || ""}`.trim();
      } else if (iso) {
        refs.pillText.textContent = "ISOLATED";
      }
      refs.isoBadge.setAttribute("opacity", iso ? "1" : "0");
    }

    for (const [eid, refs] of this.edgeEls.entries()) {
      const eState = edges[eid];
      if (!eState) continue;
      const ff = Number(eState.flow_factor ?? 1.0);
      const starved = Boolean(eState.starved) || ff <= 0.05;
      const overp = Boolean(eState.overpressured);

      if (overp) {
        refs.flowLine.setAttribute("stroke", palette.pipeOverpressure);
        refs.flowLine.setAttribute("marker-end", "url(#twin-arrow-danger)");
        refs.flowLine.style.animationDuration = "0.55s";
      } else if (starved) {
        refs.flowLine.setAttribute("stroke", palette.pipeStarved);
        refs.flowLine.setAttribute("marker-end", "url(#twin-arrow)");
        refs.flowLine.style.animationDuration = "0s";
      } else {
        refs.flowLine.setAttribute("stroke", palette.pipeFlow);
        refs.flowLine.setAttribute("marker-end", "url(#twin-arrow)");
        const dur = Math.max(0.45, Math.min(2.8, 1.35 / Math.max(0.2, ff)));
        refs.flowLine.style.animationDuration = `${dur.toFixed(2)}s`;
      }
    }
  }
}

/**
 * Render an ISA-101 SVG sparkline with shaded +-2sigma operating envelope and dashed HI/HI-HI limits.
 */
export function renderSensorSparkline(svgEl, points, rule, latestReading) {
  if (!svgEl) return;
  const palette = getThemePalette();
  svgEl.innerHTML = "";

  const W = 520;
  const H = 112;
  const padL = 44;
  const padR = 14;
  const padT = 12;
  const padB = 22;
  svgEl.setAttribute("viewBox", `0 0 ${W} ${H}`);

  const vals = (points || []).map((p) => Number(p.value)).filter((v) => Number.isFinite(v));
  if (!vals.length) {
    svgEl.appendChild(
      el("text", { x: W / 2, y: H / 2, "text-anchor": "middle", fill: palette.textMuted, "font-size": 12 }, "Waiting for telemetry samples...")
    );
    return;
  }

  const refNums = [...vals];
  if (rule?.hi !== null && rule?.hi !== undefined) refNums.push(Number(rule.hi));
  if (rule?.lo !== null && rule?.lo !== undefined) refNums.push(Number(rule.lo));
  if (latestReading?.envelope_low !== undefined) refNums.push(Number(latestReading.envelope_low));
  if (latestReading?.envelope_high !== undefined) refNums.push(Number(latestReading.envelope_high));

  let minV = Math.min(...refNums);
  let maxV = Math.max(...refNums);
  if (Math.abs(maxV - minV) < 1e-3) {
    minV -= 5;
    maxV += 5;
  }
  const margin = (maxV - minV) * 0.12;
  minV -= margin;
  maxV += margin;

  const xOf = (idx) => {
    if (vals.length <= 1) return padL + (W - padL - padR) / 2;
    return padL + (idx / (vals.length - 1)) * (W - padL - padR);
  };
  const yOf = (v) => padT + (1 - (v - minV) / (maxV - minV)) * (H - padT - padB);

  // Shaded +-2sigma normal operating envelope
  if (latestReading && Number.isFinite(latestReading.envelope_low) && Number.isFinite(latestReading.envelope_high)) {
    const yTop = yOf(latestReading.envelope_high);
    const yBot = yOf(latestReading.envelope_low);
    svgEl.appendChild(
      el("rect", {
        x: padL,
        y: Math.min(yTop, yBot),
        width: W - padL - padR,
        height: Math.max(2, Math.abs(yBot - yTop)),
        fill: palette.dark ? "rgba(56, 189, 248, 0.12)" : "rgba(37, 99, 235, 0.10)",
      })
    );
  }

  // Dashed ISA-18.2 limit lines
  const drawLimit = (val, color, label) => {
    if (val === null || val === undefined || !Number.isFinite(Number(val))) return;
    const y = yOf(Number(val));
    if (y < padT - 4 || y > H - padB + 4) return;
    svgEl.appendChild(
      el("line", {
        x1: padL,
        y1: y,
        x2: W - padR,
        y2: y,
        stroke: color,
        "stroke-width": 1.1,
        "stroke-dasharray": "4 3",
        opacity: 0.85,
      })
    );
    svgEl.appendChild(
      el("text", { x: W - padR - 2, y: y - 3, "text-anchor": "end", fill: color, "font-size": 9, "font-family": "var(--font-mono)" }, label)
    );
  };
  drawLimit(rule?.hi_hi, palette.critColor, `HI-HI ${rule?.hi_hi}`);
  drawLimit(rule?.hi, palette.warnColor, `HI ${rule?.hi}`);
  drawLimit(rule?.lo, palette.warnColor, `LO ${rule?.lo}`);

  // Y-axis min/max labels
  svgEl.appendChild(el("text", { x: padL - 6, y: padT + 8, "text-anchor": "end", fill: palette.textMuted, "font-size": 9, "font-family": "var(--font-mono)" }, maxV.toFixed(0)));
  svgEl.appendChild(el("text", { x: padL - 6, y: H - padB, "text-anchor": "end", fill: palette.textMuted, "font-size": 9, "font-family": "var(--font-mono)" }, minV.toFixed(0)));

  // Polyline trend
  const ptsStr = vals.map((v, i) => `${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
  const lineColor = severityStroke(latestReading?.severity || "OK", false, palette);
  svgEl.appendChild(
    el("polyline", {
      points: ptsStr,
      fill: "none",
      stroke: lineColor === palette.normalStroke ? palette.pipeFlow : lineColor,
      "stroke-width": 2.2,
      "stroke-linejoin": "round",
      "stroke-linecap": "round",
    })
  );

  // Latest sample dot
  const lastX = xOf(vals.length - 1);
  const lastY = yOf(vals[vals.length - 1]);
  svgEl.appendChild(
    el("circle", {
      cx: lastX,
      cy: lastY,
      r: 3.8,
      fill: lineColor === palette.normalStroke ? palette.pipeFlow : lineColor,
      stroke: palette.pillBg,
      "stroke-width": 1.5,
    })
  );
}
