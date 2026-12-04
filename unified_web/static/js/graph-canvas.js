/**
 * Interactive Industrial Blueprint SVG Property Graph Renderer (`graph-canvas.js`).
 *
 * Implements SPEC-20261129-BLUEPRINT-UI-AND-AUTO-MD-LOAD (Option 1A + Fix 2 + Option 3A):
 * - Standardized Node & Edge Color Codes matching Cloud Spanner `/api/spanner/graph` schema
 *   (`edge.edge_type` + `node.type === "RAW_PDF"` / `"EQUIPMENT"` / `"INSTRUMENT"` / `"CONCEPT"`)
 * - Accurate client-side Edge Filtering (`CONNECTS_TO`, `MONITORS_OR_TRIPS`, `DERIVED_FROM`)
 *   with orphaned non-center satellite hiding
 * - Full Visual & Layout Differentiation across:
 *     * Topology    — Concentric radial blueprint + typed arrows & stream labels
 *     * Flow Trace  — Left-to-right Upstream -> Center -> Downstream layout + animated flow paths
 *     * Blast Radius — BFS impact tiers (Origin Crimson Pulse -> Tier 1 Direct Red -> Tier 2 Amber)
 *                      with shaded blast zone rings & live impact summary
 */

import { escapeHtml } from "./markdown.js";

const ZOOM_MIN = 0.45;
const ZOOM_MAX = 2.6;

let panX = 0;
let panY = 0;
let zoom = 1;
let controlsBound = false;
let activeSvgEl = null;

export function clampZoom(val) {
  const num = Number(val);
  if (Number.isNaN(num)) return 1;
  return Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, num));
}

export function normalizeEdgeType(edge) {
  const raw = String(edge?.edge_type || edge?.type || "LINKS_TO_CONCEPT").trim().toUpperCase();
  if (raw === "CONNECTS_TO" || raw === "PROCESS") return "CONNECTS_TO";
  if (raw === "MONITORS_OR_TRIPS" || raw === "INSTRUMENT" || raw === "CONTROL") return "MONITORS_OR_TRIPS";
  if (raw === "DERIVED_FROM" || raw === "LINEAGE" || raw === "SOURCE") return "DERIVED_FROM";
  return raw || "LINKS_TO_CONCEPT";
}

export function normalizeNodeType(node) {
  const raw = String(node?.type || node?.node_type || "CONCEPT").trim().toUpperCase();
  if (raw === "RAW_PDF" || raw === "SOURCE_DOCUMENT" || raw === "DOCUMENT" || raw === "PDF") {
    return "RAW_PDF";
  }
  if (
    raw === "INSTRUMENT" ||
    raw === "SAFETY_INSTRUMENT" ||
    raw === "SENSOR" ||
    raw === "VALVE" ||
    raw === "PSV" ||
    raw === "TRANSMITTER" ||
    raw === "CONTROLLER" ||
    raw === "INTERLOCK"
  ) {
    return "INSTRUMENT";
  }
  if (
    raw === "EQUIPMENT" ||
    raw === "PUMP" ||
    raw === "VESSEL" ||
    raw === "HEAT_EXCHANGER" ||
    raw === "EXCHANGER" ||
    raw === "COMPRESSOR" ||
    raw === "TANK" ||
    raw === "REACTOR" ||
    raw === "COLUMN" ||
    raw === "TURBINE" ||
    raw === "PIPE" ||
    raw === "SYSTEM"
  ) {
    return "EQUIPMENT";
  }
  return "CONCEPT";
}

export function isPdfNode(node) {
  return normalizeNodeType(node) === "RAW_PDF";
}

/**
 * Filter edges by active checkboxes and prune non-center satellite nodes whose
 * connecting edges were all toggled off.
 */
export function filterGraphElements(allNodes, allEdges, edgeFilters = null, centerNodeId = null) {
  const nodesArr = Array.isArray(allNodes) ? allNodes : [];
  const edgesArr = Array.isArray(allEdges) ? allEdges : [];

  const countsByType = {
    CONNECTS_TO: 0,
    MONITORS_OR_TRIPS: 0,
    DERIVED_FROM: 0,
  };
  for (const e of edgesArr) {
    const et = normalizeEdgeType(e);
    if (Object.prototype.hasOwnProperty.call(countsByType, et)) {
      countsByType[et] += 1;
    }
  }

  const resolvedCenterId =
    centerNodeId ||
    nodesArr.find((n) => Number(n.hop_distance ?? 1) === 0)?.id ||
    nodesArr[0]?.id ||
    null;

  const hasAnyFilterDisabled = Boolean(
    edgeFilters &&
      Object.values(edgeFilters).some((v) => v === false)
  );

  const visibleEdges = edgesArr.filter((e) => {
    if (!edgeFilters) return true;
    const et = normalizeEdgeType(e);
    if (Object.prototype.hasOwnProperty.call(edgeFilters, et)) {
      return Boolean(edgeFilters[et]);
    }
    return true;
  });

  const connectedIds = new Set();
  if (resolvedCenterId) connectedIds.add(String(resolvedCenterId));
  for (const e of visibleEdges) {
    connectedIds.add(String(e.source));
    connectedIds.add(String(e.target));
  }

  const hideDocs = Boolean(edgeFilters && edgeFilters.DERIVED_FROM === false);
  const visibleNodes = nodesArr.filter((n) => {
    const nid = String(n.id);
    if (nid === String(resolvedCenterId)) return true;
    if (hideDocs && isPdfNode(n)) return false;
    if (hasAnyFilterDisabled && !connectedIds.has(nid)) return false;
    return true;
  });

  const visibleNodeIdSet = new Set(visibleNodes.map((n) => String(n.id)));
  const finalEdges = visibleEdges.filter(
    (e) => visibleNodeIdSet.has(String(e.source)) && visibleNodeIdSet.has(String(e.target))
  );

  return {
    centerNodeId: resolvedCenterId ? String(resolvedCenterId) : null,
    nodes: visibleNodes,
    edges: finalEdges,
    countsByType,
  };
}

/**
 * Compute directional Flow Trace & BFS Blast Radius metadata for Option 3A overlays.
 */
export function computeOverlayAnalysis(nodes, edges, centerNodeId) {
  const cid = centerNodeId ? String(centerNodeId) : null;
  const nodeById = new Map(nodes.map((n) => [String(n.id), n]));

  // 1. Directional Process Flow BFS across CONNECTS_TO edges
  const outFlow = new Map();
  const inFlow = new Map();
  const processEdges = [];
  for (const e of edges) {
    if (normalizeEdgeType(e) !== "CONNECTS_TO") continue;
    processEdges.push(e);
    const s = String(e.source);
    const t = String(e.target);
    if (!outFlow.has(s)) outFlow.set(s, []);
    if (!inFlow.has(t)) inFlow.set(t, []);
    outFlow.get(s).push(t);
    inFlow.get(t).push(s);
  }

  const upstreamDepth = new Map();
  const downstreamDepth = new Map();
  if (cid) {
    const qUp = [[cid, 0]];
    const seenUp = new Set([cid]);
    while (qUp.length) {
      const [cur, d] = qUp.shift();
      for (const prev of inFlow.get(cur) || []) {
        if (!seenUp.has(prev)) {
          seenUp.add(prev);
          upstreamDepth.set(prev, d + 1);
          qUp.push([prev, d + 1]);
        }
      }
    }

    const qDown = [[cid, 0]];
    const seenDown = new Set([cid]);
    while (qDown.length) {
      const [cur, d] = qDown.shift();
      for (const nxt of outFlow.get(cur) || []) {
        if (!seenDown.has(nxt)) {
          seenDown.add(nxt);
          downstreamDepth.set(nxt, d + 1);
          qDown.push([nxt, d + 1]);
        }
      }
    }
  }

  // 2. Blast Radius BFS across CONNECTS_TO + MONITORS_OR_TRIPS (undirected fault propagation)
  const blastAdj = new Map();
  for (const e of edges) {
    const et = normalizeEdgeType(e);
    if (et !== "CONNECTS_TO" && et !== "MONITORS_OR_TRIPS") continue;
    const s = String(e.source);
    const t = String(e.target);
    if (!blastAdj.has(s)) blastAdj.set(s, []);
    if (!blastAdj.has(t)) blastAdj.set(t, []);
    blastAdj.get(s).push(t);
    blastAdj.get(t).push(s);
  }

  const blastTier = new Map();
  if (cid) {
    blastTier.set(cid, 0);
    const qBlast = [[cid, 0]];
    while (qBlast.length) {
      const [cur, tier] = qBlast.shift();
      if (tier >= 3) continue;
      for (const nxt of blastAdj.get(cur) || []) {
        if (!blastTier.has(nxt)) {
          const nObj = nodeById.get(nxt);
          if (nObj && isPdfNode(nObj)) continue;
          blastTier.set(nxt, tier + 1);
          qBlast.push([nxt, tier + 1]);
        }
      }
    }
  }

  let tier1Equip = 0;
  let tier1Inst = 0;
  let tier2Plus = 0;
  for (const [nid, tier] of blastTier.entries()) {
    if (tier === 0) continue;
    const nObj = nodeById.get(nid);
    const nt = normalizeNodeType(nObj);
    if (tier === 1) {
      if (nt === "INSTRUMENT") tier1Inst += 1;
      else tier1Equip += 1;
    } else {
      tier2Plus += 1;
    }
  }

  return {
    upstreamDepth,
    downstreamDepth,
    processEdgeCount: processEdges.length,
    blastTier,
    stats: {
      upstreamCount: upstreamDepth.size,
      downstreamCount: downstreamDepth.size,
      tier1Equip,
      tier1Inst,
      tier2Plus,
    },
  };
}

function readCssVar(name, fallback) {
  if (typeof window === "undefined" || !window.getComputedStyle) return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

function applyViewportTransform(svgEl) {
  const vp = svgEl?.querySelector("#graph-viewport");
  if (!vp) return;
  vp.setAttribute("transform", `translate(${panX.toFixed(1)}, ${panY.toFixed(1)}) scale(${zoom.toFixed(3)})`);
}

export function resetGraphViewport(svgEl = activeSvgEl) {
  panX = 0;
  panY = 0;
  zoom = 1;
  applyViewportTransform(svgEl);
}

export function adjustGraphZoom(delta, svgEl = activeSvgEl) {
  zoom = clampZoom(zoom + delta);
  applyViewportTransform(svgEl);
}

function ensurePanZoomBindings(svgEl) {
  activeSvgEl = svgEl;
  if (controlsBound || !svgEl) return;
  controlsBound = true;

  let dragging = false;
  let startX = 0;
  let startY = 0;
  let basePanX = 0;
  let basePanY = 0;

  svgEl.addEventListener("mousedown", (e) => {
    if (e.target.closest(".wb-g-node")) return;
    dragging = true;
    startX = e.clientX;
    startY = e.clientY;
    basePanX = panX;
    basePanY = panY;
    svgEl.classList.add("is-panning");
  });

  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    panX = basePanX + (e.clientX - startX);
    panY = basePanY + (e.clientY - startY);
    applyViewportTransform(activeSvgEl);
  });

  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false;
    activeSvgEl?.classList.remove("is-panning");
  });

  svgEl.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      const step = e.deltaY < 0 ? 0.14 : -0.14;
      adjustGraphZoom(step, svgEl);
    },
    { passive: false }
  );
}

function computePositions({ nodes, centerNodeId, overlay, analysis, width, height }) {
  const pos = new Map();
  const cx = width / 2;
  const cy = height / 2;

  if (overlay === "flow") {
    // Left-to-right directional Flow Trace columns: Upstream (left) -> Center -> Downstream (right)
    // Non-flow nodes (instruments, PDFs) placed cleanly along bottom reference strip
    const columns = new Map(); // colIndex -> node[]
    const sideNodes = [];

    for (const n of nodes) {
      const nid = String(n.id);
      if (nid === centerNodeId) {
        if (!columns.has(0)) columns.set(0, []);
        columns.get(0).push(n);
      } else if (analysis.upstreamDepth.has(nid)) {
        const col = -Math.min(2, analysis.upstreamDepth.get(nid));
        if (!columns.has(col)) columns.set(col, []);
        columns.get(col).push(n);
      } else if (analysis.downstreamDepth.has(nid)) {
        const col = Math.min(2, analysis.downstreamDepth.get(nid));
        if (!columns.has(col)) columns.set(col, []);
        columns.get(col).push(n);
      } else {
        sideNodes.push(n);
      }
    }

    const activeCols = Array.from(columns.keys()).sort((a, b) => a - b);
    const colSpan = Math.max(2, activeCols.length);
    const padX = 76;
    const usableW = Math.max(260, width - padX * 2);
    const flowH = sideNodes.length ? height * 0.72 : height * 0.86;
    const flowTop = 44;

    activeCols.forEach((colKey) => {
      const list = columns.get(colKey);
      let x = cx;
      if (colKey < 0) {
        x = cx - (Math.abs(colKey) / Math.max(1, colSpan / 2)) * (usableW * 0.44);
      } else if (colKey > 0) {
        x = cx + (colKey / Math.max(1, colSpan / 2)) * (usableW * 0.44);
      }
      const stepY = flowH / (list.length + 1);
      list.forEach((n, idx) => {
        pos.set(String(n.id), { x, y: flowTop + stepY * (idx + 1) });
      });
    });

    if (sideNodes.length) {
      const yBottom = height - 42;
      const stepX = usableW / (sideNodes.length + 1);
      sideNodes.forEach((n, idx) => {
        pos.set(String(n.id), { x: padX + stepX * (idx + 1), y: yBottom });
      });
    }
    return { pos, ringRadii: null };
  }

  // Radial concentric layout for Topology & Blast Radius
  const rings = new Map();
  for (const n of nodes) {
    const nid = String(n.id);
    let ringIdx = 1;
    if (nid === centerNodeId) {
      ringIdx = 0;
    } else if (overlay === "blast") {
      if (analysis.blastTier.has(nid)) {
        ringIdx = Math.min(2, analysis.blastTier.get(nid));
      } else {
        ringIdx = 3; // unaffected / PDF outer rim
      }
    } else {
      ringIdx = Math.max(1, Math.min(3, Number(n.hop_distance ?? 1)));
    }
    if (!rings.has(ringIdx)) rings.set(ringIdx, []);
    rings.get(ringIdx).push(n);
  }

  const maxRadius = Math.min(width, height) * 0.41;
  const maxRing = Math.max(1, ...Array.from(rings.keys()));
  const ringRadii = {
    tier1: maxRadius * (maxRing >= 2 ? 0.52 : 0.78),
    tier2: maxRadius * 0.92,
  };

  for (const [ringIdx, list] of rings.entries()) {
    if (ringIdx === 0 && list.length === 1) {
      pos.set(String(list[0].id), { x: cx, y: cy });
      continue;
    }
    const r =
      overlay === "blast"
        ? ringIdx === 1
          ? ringRadii.tier1
          : ringIdx === 2
            ? ringRadii.tier2
            : maxRadius * 1.06
        : ringIdx === 0
          ? 34
          : (maxRadius * ringIdx) / Math.max(1, maxRing);

    list.forEach((node, idx) => {
      const angle = (2 * Math.PI * idx) / list.length - Math.PI / 2;
      pos.set(String(node.id), {
        x: cx + r * Math.cos(angle),
        y: cy + r * Math.sin(angle),
      });
    });
  }

  return { pos, ringRadii };
}

export function renderInteractiveGraph(
  svgEl,
  graphData,
  {
    onNodeClick,
    onNodeSelect,
    overlay = "topology",
    edgeFilters = null,
    selectedNodeId = null,
    preserveViewport = false,
  } = {}
) {
  if (!svgEl) return null;
  ensurePanZoomBindings(svgEl);
  if (!preserveViewport) {
    panX = 0;
    panY = 0;
    zoom = 1;
  }

  const allNodes = Array.isArray(graphData?.nodes) ? graphData.nodes : [];
  const allEdges = Array.isArray(graphData?.edges) ? graphData.edges : [];
  const width = Math.max(480, svgEl.clientWidth || 560);
  const height = Math.max(360, svgEl.clientHeight || 430);
  const cx = width / 2;
  const cy = height / 2;

  const palette = {
    nodeBg: readCssVar("--g-node-bg", "#ffffff"),
    nodeText: readCssVar("--g-node-text", "#0f172a"),
    mutedText: readCssVar("--text-muted", "#64748b"),
    surface: readCssVar("--bg-surface", "#ffffff"),
    conflict: readCssVar("--rose", "#dc2626"),
    conflictAmber: readCssVar("--amber", "#d97706"),
    blast: readCssVar("--g-edge-blast", "#dc2626"),
    blastWarn: readCssVar("--amber", "#d97706"),
    flowUp: readCssVar("--g-inst-stroke", "#0f766e"),
    flowUpFill: readCssVar("--g-inst-fill", "#f0fdfa"),
    flowDown: readCssVar("--g-concept-stroke", "#4f46e5"),
    flowDownFill: readCssVar("--g-concept-fill", "#eef2ff"),
    nodes: {
      EQUIPMENT: {
        fill: readCssVar("--g-equip-fill", "#eff6ff"),
        stroke: readCssVar("--g-equip-stroke", "#1d4ed8"),
      },
      INSTRUMENT: {
        fill: readCssVar("--g-inst-fill", "#f0fdfa"),
        stroke: readCssVar("--g-inst-stroke", "#0f766e"),
      },
      RAW_PDF: {
        fill: readCssVar("--g-doc-fill", "#fffbeb"),
        stroke: readCssVar("--g-doc-stroke", "#d97706"),
      },
      CONCEPT: {
        fill: readCssVar("--g-concept-fill", "#f5f3ff"),
        stroke: readCssVar("--g-concept-stroke", "#6d28d9"),
      },
    },
    edges: {
      CONNECTS_TO: readCssVar("--g-edge-connect", "#2563eb"),
      MONITORS_OR_TRIPS: readCssVar("--g-edge-trip", "#0d9488"),
      DERIVED_FROM: readCssVar("--g-edge-derived", "#d97706"),
      LINKS_TO_CONCEPT: readCssVar("--g-edge-concept", "#64748b"),
    },
  };

  if (!allNodes.length) {
    svgEl.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svgEl.innerHTML = `<text x="50%" y="50%" text-anchor="middle" fill="${palette.mutedText}" font-size="12.5" font-family="Inter, sans-serif">Select an equipment tag from the Plant Registry or run a Query to visualize the graph.</text>`;
    return {
      visibleNodeCount: 0,
      visibleEdgeCount: 0,
      countsByType: { CONNECTS_TO: 0, MONITORS_OR_TRIPS: 0, DERIVED_FROM: 0 },
      overlaySummary: "",
    };
  }

  const filtered = filterGraphElements(allNodes, allEdges, edgeFilters, graphData?.center_node_id);
  const { nodes, edges: visibleEdges, centerNodeId, countsByType } = filtered;
  const analysis = computeOverlayAnalysis(nodes, visibleEdges, centerNodeId);
  const { pos, ringRadii } = computePositions({
    nodes,
    centerNodeId,
    overlay,
    analysis,
    width,
    height,
  });

  const defsSvg = `
    <defs>
      <marker id="wb-arr-connect" viewBox="0 0 10 10" refX="21" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
        <path d="M 0 1.2 L 9.2 5 L 0 8.8 z" fill="${palette.edges.CONNECTS_TO}" />
      </marker>
      <marker id="wb-arr-trip" viewBox="0 0 10 10" refX="19" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
        <path d="M 0 1.2 L 9.2 5 L 0 8.8 z" fill="${palette.edges.MONITORS_OR_TRIPS}" />
      </marker>
      <marker id="wb-arr-derived" viewBox="0 0 10 10" refX="19" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1.2 L 9.2 5 L 0 8.8 z" fill="${palette.edges.DERIVED_FROM}" />
      </marker>
      <marker id="wb-arr-blast" viewBox="0 0 10 10" refX="21" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
        <path d="M 0 1.2 L 9.2 5 L 0 8.8 z" fill="${palette.blast}" />
      </marker>
      <marker id="wb-arr-blast-amber" viewBox="0 0 10 10" refX="21" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1.2 L 9.2 5 L 0 8.8 z" fill="${palette.blastWarn}" />
      </marker>
    </defs>
  `;

  // Overlay backdrop annotations (Flow columns or Blast Radius impact zones)
  let backdropSvg = "";
  if (overlay === "blast" && ringRadii) {
    backdropSvg = `
      <g class="wb-g-backdrop">
        <circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${ringRadii.tier2.toFixed(1)}" fill="${palette.blastWarn}" fill-opacity="0.05" stroke="${palette.blastWarn}" stroke-opacity="0.35" stroke-dasharray="6 4" stroke-width="1.2" />
        <circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${ringRadii.tier1.toFixed(1)}" fill="${palette.blast}" fill-opacity="0.08" stroke="${palette.blast}" stroke-opacity="0.45" stroke-dasharray="5 3" stroke-width="1.4" />
        <text x="${cx.toFixed(1)}" y="${(cy - ringRadii.tier1 + 14).toFixed(1)}" text-anchor="middle" fill="${palette.blast}" font-size="9.5" font-weight="700" font-family="IBM Plex Mono, monospace" opacity="0.85">TIER 1 · DIRECT IMPACT &amp; TRIPS</text>
        <text x="${cx.toFixed(1)}" y="${(cy - ringRadii.tier2 + 14).toFixed(1)}" text-anchor="middle" fill="${palette.blastWarn}" font-size="9.5" font-weight="700" font-family="IBM Plex Mono, monospace" opacity="0.85">TIER 2 · SECONDARY PROPAGATION</text>
      </g>
    `;
  } else if (overlay === "flow") {
    backdropSvg = `
      <g class="wb-g-backdrop">
        <text x="${(width * 0.16).toFixed(1)}" y="24" text-anchor="middle" fill="${palette.flowUp}" font-size="10" font-weight="700" font-family="IBM Plex Mono, monospace">UPSTREAM FEED &rarr;</text>
        <text x="${cx.toFixed(1)}" y="24" text-anchor="middle" fill="${palette.edges.CONNECTS_TO}" font-size="10" font-weight="700" font-family="IBM Plex Mono, monospace">FOCUS ASSET</text>
        <text x="${(width * 0.84).toFixed(1)}" y="24" text-anchor="middle" fill="${palette.flowDown}" font-size="10" font-weight="700" font-family="IBM Plex Mono, monospace">&rarr; DOWNSTREAM RECEIVERS</text>
      </g>
    `;
  }

  const edgeSvg = visibleEdges
    .map((e) => {
      const a = pos.get(String(e.source));
      const b = pos.get(String(e.target));
      if (!a || !b) return "";

      const et = normalizeEdgeType(e);
      let color = palette.edges[et] || palette.edges.LINKS_TO_CONCEPT;
      let strokeW = et === "CONNECTS_TO" ? 2.0 : 1.7;
      let opacity = 0.85;
      let dash = et === "DERIVED_FROM" ? 'stroke-dasharray="5 3"' : "";
      let animClass = "";
      let markerEnd =
        et === "CONNECTS_TO"
          ? 'marker-end="url(#wb-arr-connect)"'
          : et === "MONITORS_OR_TRIPS"
            ? 'marker-end="url(#wb-arr-trip)"'
            : et === "DERIVED_FROM"
              ? 'marker-end="url(#wb-arr-derived)"'
              : "";
      let showLabel = et === "CONNECTS_TO" && Boolean(e.label) && visibleEdges.length <= 26;

      if (overlay === "flow") {
        if (et === "CONNECTS_TO") {
          color = palette.edges.CONNECTS_TO;
          strokeW = 2.8;
          opacity = 0.96;
          dash = 'stroke-dasharray="7 4"';
          animClass = 'class="wb-edge-flow-anim"';
          showLabel = Boolean(e.label);
        } else {
          opacity = 0.16;
          strokeW = 1.1;
          markerEnd = "";
          showLabel = false;
        }
      } else if (overlay === "blast") {
        const sTier = analysis.blastTier.get(String(e.source));
        const tTier = analysis.blastTier.get(String(e.target));
        const maxT = sTier !== undefined && tTier !== undefined ? Math.max(sTier, tTier) : 99;
        if ((et === "CONNECTS_TO" || et === "MONITORS_OR_TRIPS") && maxT <= 1) {
          color = palette.blast;
          strokeW = 2.6;
          opacity = 0.95;
          markerEnd = 'marker-end="url(#wb-arr-blast)"';
          showLabel = Boolean(e.label) && visibleEdges.length <= 26;
        } else if ((et === "CONNECTS_TO" || et === "MONITORS_OR_TRIPS") && maxT === 2) {
          color = palette.blastWarn;
          strokeW = 2.1;
          opacity = 0.88;
          markerEnd = 'marker-end="url(#wb-arr-blast-amber)"';
          showLabel = false;
        } else {
          opacity = 0.14;
          strokeW = 1.0;
          markerEnd = "";
          showLabel = false;
        }
      }

      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const edgeLabel =
        showLabel && e.label && e.label !== et
          ? `<text x="${mx.toFixed(1)}" y="${(my - 4).toFixed(1)}" text-anchor="middle" fill="${color}" font-size="8.5" font-weight="600" font-family="IBM Plex Mono, monospace" opacity="0.9">${escapeHtml(String(e.label).slice(0, 14))}</text>`
          : "";

      const edgeTitle = escapeHtml(`${et}: ${e.label || ""}${e.detail ? " — " + e.detail : ""}`);
      return `<g data-edge-type="${escapeHtml(et)}"><title>${edgeTitle}</title><line ${animClass} x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" stroke="${color}" stroke-opacity="${opacity}" stroke-width="${strokeW}" ${dash} ${markerEnd} />${edgeLabel}</g>`;
    })
    .join("");

  const nodeMap = new Map(nodes.map((n) => [String(n.id), n]));
  const nodeSvg = nodes
    .map((n) => {
      const nid = String(n.id);
      const p = pos.get(nid);
      if (!p) return "";
      const normType = normalizeNodeType(n);
      const baseStyle = palette.nodes[normType] || palette.nodes.CONCEPT;
      const isCenter = nid === centerNodeId;
      const isSelected = selectedNodeId && String(selectedNodeId) === nid;

      let fill = baseStyle.fill;
      let stroke = baseStyle.stroke;
      let nodeOpacity = 1;
      let rolePill = "";
      let pulseClass = "";

      if (overlay === "flow") {
        if (isCenter) {
          fill = palette.nodes.EQUIPMENT.fill;
          stroke = palette.edges.CONNECTS_TO;
          rolePill = "CENTER";
        } else if (analysis.upstreamDepth.has(nid)) {
          fill = palette.flowUpFill;
          stroke = palette.flowUp;
          rolePill = "UPSTREAM";
        } else if (analysis.downstreamDepth.has(nid)) {
          fill = palette.flowDownFill;
          stroke = palette.flowDown;
          rolePill = "DOWNSTREAM";
        } else {
          nodeOpacity = 0.28;
        }
      } else if (overlay === "blast") {
        const tier = analysis.blastTier.get(nid);
        if (tier === 0) {
          stroke = palette.blast;
          fill = readCssVar("--rose-soft", "#fef2f2");
          rolePill = "ORIGIN";
          pulseClass = 'class="wb-blast-pulse"';
        } else if (tier === 1) {
          stroke = palette.blast;
          fill = readCssVar("--rose-soft", "#fef2f2");
          rolePill = normType === "INSTRUMENT" ? "TRIP / SIS" : "DIRECT";
        } else if (tier === 2) {
          stroke = palette.blastWarn;
          fill = readCssVar("--accent-amber-soft", "#fffbeb");
          rolePill = "TIER 2";
        } else {
          nodeOpacity = 0.22;
        }
      }

      const radius = isCenter ? 21 : normType === "RAW_PDF" ? 13 : 15;
      const label = escapeHtml((n.label || nid).slice(0, 20));
      const fullTitle = escapeHtml(`${n.label || nid} (${normType})${n.subtitle ? " — " + n.subtitle : ""}${n.has_conflict ? " [CONFLICT]" : ""}`);

      const halo =
        isCenter || isSelected || (overlay === "blast" && analysis.blastTier.get(nid) <= 1)
          ? `<circle ${pulseClass} cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${radius + 5.5}" fill="none" stroke="${stroke}" stroke-opacity="0.34" stroke-width="3" />`
          : "";

      const conflictMarker = n.has_conflict
        ? `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${radius + 3}" fill="none" stroke="${palette.conflict}" stroke-dasharray="3 2" stroke-width="1.6" />
           <circle cx="${(p.x + radius * 0.72).toFixed(1)}" cy="${(p.y - radius * 0.72).toFixed(1)}" r="5.5" fill="${palette.conflict}" stroke="${palette.nodeBg}" stroke-width="1.2" />
           <text x="${(p.x + radius * 0.72).toFixed(1)}" y="${(p.y - radius * 0.72 + 3).toFixed(1)}" text-anchor="middle" fill="#ffffff" font-size="8" font-weight="800" font-family="Inter, sans-serif">!</text>`
        : "";

      const roleTagSvg = rolePill
        ? `<text x="${p.x.toFixed(1)}" y="${(p.y - radius - 6).toFixed(1)}" text-anchor="middle" fill="${stroke}" font-size="8.5" font-weight="700" font-family="IBM Plex Mono, monospace">${rolePill}</text>`
        : "";

      return `
        <g class="wb-g-node" opacity="${nodeOpacity}" data-node-id="${escapeHtml(nid)}" data-node-label="${escapeHtml(n.label || nid)}" data-node-type="${escapeHtml(normType)}" style="cursor:pointer">
          <title>${fullTitle}</title>
          ${halo}
          <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${radius}" fill="${palette.nodeBg}" />
          <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${radius}" fill="${fill}" stroke="${stroke}" stroke-width="${isCenter || isSelected ? 2.6 : 1.9}" />
          ${conflictMarker}
          ${roleTagSvg}
          <text x="${p.x.toFixed(1)}" y="${(p.y + radius + 13).toFixed(1)}" text-anchor="middle" fill="${palette.nodeText}" font-size="10.5" font-weight="${isCenter ? 700 : 600}" font-family="IBM Plex Mono, monospace">${label}</text>
        </g>
      `;
    })
    .join("");

  svgEl.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svgEl.innerHTML = `${defsSvg}<g id="graph-viewport">${backdropSvg}<g class="wb-g-edges">${edgeSvg}</g><g class="wb-g-nodes">${nodeSvg}</g></g>`;
  applyViewportTransform(svgEl);

  svgEl.querySelectorAll(".wb-g-node").forEach((el) => {
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = el.getAttribute("data-node-id") || "";
      const label = el.getAttribute("data-node-label") || "";
      const normType = el.getAttribute("data-node-type") || "";
      const nodeObj = nodeMap.get(id) || { id, label, type: normType };
      if (typeof onNodeSelect === "function") {
        onNodeSelect({ ...nodeObj, normalizedType: normType });
      }
      if (typeof onNodeClick === "function" && normType !== "RAW_PDF" && label) {
        onNodeClick(label, normType);
      }
    });
  });

  const centerLabel = graphData?.center_tag || nodeMap.get(centerNodeId)?.label || "";
  let overlaySummary = "";
  if (overlay === "flow") {
    overlaySummary = `Flow Trace · ${analysis.stats.upstreamCount} Upstream → ${centerLabel} → ${analysis.stats.downstreamCount} Downstream (${analysis.processEdgeCount} CONNECTS_TO lines)`;
  } else if (overlay === "blast") {
    overlaySummary = `Blast Radius · Origin: ${centerLabel} · ${analysis.stats.tier1Equip} Direct Equip · ${analysis.stats.tier1Inst} Safety Trips/Monitors · ${analysis.stats.tier2Plus} Tier-2 Secondary`;
  }

  return {
    visibleNodeCount: nodes.length,
    visibleEdgeCount: visibleEdges.length,
    countsByType,
    overlaySummary,
    analysisStats: analysis.stats,
  };
}
