/**
 * Tab 1 (Default): Knowledge Graph & Query Workbench
 * Industrial Blueprint 3-Pane Studio:
 * - Option 5A Flat 2-Tab Color-Coded Plant Registry (Equipment | Concepts + Unit/Category Filter)
 * - Dynamic Portable Startup Auto-Selection (`recommended_focus` from live Spanner DB, zero hardcoding)
 * - Unified 6 Node-Type-Relevant Focus-Required Queries (Welcome Hero + Demo Queries Menu, zero Quick Chips duplication)
 * - 3-Tab Synchronized Context Studio (Knowledge Graph | Dossier | Dataplex & Lineage)
 */

import { fetchJson, streamSSE } from "./api.js";
import {
  adjustGraphZoom,
  isPdfNode,
  normalizeNodeType,
  renderInteractiveGraph,
  resetGraphViewport,
} from "./graph-canvas.js";
import { escapeHtml, renderMarkdown } from "./markdown.js";
import { showToast, state } from "./state.js";
import { createTelemetryCard } from "./telemetry-card.js";

let searchTimer = null;

/**
 * Build the canonical 6 engineering queries tailored to the active graph node's tag AND node type
 * (`EQUIPMENT` | `INSTRUMENT` | `CONCEPT`). Returns [] if no node is selected (strict focus enforcement).
 */
export function buildDynamicPromptsForNode(tag, nodeType = "EQUIPMENT") {
  const cleanTag = tag ? String(tag).trim() : "";
  if (!cleanTag) return [];

  const normType = normalizeNodeType({ type: nodeType || "EQUIPMENT" });

  if (normType === "INSTRUMENT") {
    return [
      {
        id: `inst_specs_${cleanTag}`,
        badge: "Instrument Spec",
        badgeClass: "teal",
        title: `Specs & Setpoints (${cleanTag})`,
        desc: `Retrieve calibrated range, alarm/trip setpoints, and fail-safe action for ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Retrieve the complete grounded instrument specification for ${cleanTag} from Cloud Spanner: ` +
          `include measurement/control function, calibrated range, normal operating value, high/low alarm and trip setpoints, ` +
          `fail-safe position, and authoritative source citations.`,
      },
      {
        id: `inst_trips_${cleanTag}`,
        badge: "MONITORS_OR_TRIPS",
        badgeClass: "",
        title: `Protected Equipment & Trip Chain (${cleanTag})`,
        desc: `Trace what equipment ${cleanTag} monitors or trips and downstream process consequences.`,
        focus_tag: cleanTag,
        question:
          `Traverse Cloud Spanner Property Graph (OkfKnowledgeGraph) around instrument ${cleanTag}: ` +
          `list all equipment and safety interlocks linked via MONITORS_OR_TRIPS and CONNECTS_TO edges, ` +
          `exact trip actions, and downstream operational impact when ${cleanTag} actuates.`,
      },
      {
        id: `inst_hazop_${cleanTag}`,
        badge: "5-Stage HAZOP",
        badgeClass: "rose",
        title: `Failure Mode & Bypass HAZOP (${cleanTag})`,
        desc: `Evaluate Pre-Mitigation vs. Post-Mitigation Risk if ${cleanTag} fails, drifts, or is bypassed.`,
        focus_tag: cleanTag,
        question:
          `Perform a 5-stage HAZOP study focused on instrument ${cleanTag} using Cloud Spanner: ` +
          `evaluate instrument failure, signal drift, spurious trip, and maintenance bypass deviations, ` +
          `and output a structured HAZOP table clearly showing both Pre-Mitigation Risk (unmitigated Severity x Likelihood = Risk Tier) ` +
          `and Post-Mitigation Risk (residual Severity x Likelihood = Risk Tier after independent safeguards/SIS/PSVs) with Spanner citations.`,
      },
      {
        id: `inst_conflicts_${cleanTag}`,
        badge: "Conflicts & MOC",
        badgeClass: "amber",
        title: `Setpoint Conflicts & MOC Audit (${cleanTag})`,
        desc: `Compare conflicting setpoints and MOC_AUTHORITY vs. PENDING_REDRAFT documents for ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Audit cross-document conflicts and revision governance for instrument ${cleanTag} in Cloud Spanner: ` +
          `compare any conflicting setpoints or ranges side-by-side and list governing source documents ` +
          `(PRIMARY, MOC_AUTHORITY, PENDING_REDRAFT, CONFLICTING) with revisions.`,
      },
      {
        id: `inst_sops_${cleanTag}`,
        badge: "768-d Vector RRF",
        badgeClass: "violet",
        title: `Calibration & Operating SOPs (${cleanTag})`,
        desc: `Hybrid semantic + full-text search across operating manuals & standards referencing ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Use hybrid semantic + full-text search in Cloud Spanner to find operating procedures, alarm response actions, ` +
          `testing/calibration intervals, and engineering standards governing ${cleanTag}, citing exact document sources.`,
      },
      {
        id: `inst_lineage_${cleanTag}`,
        badge: "Dataplex Lineage",
        badgeClass: "",
        title: `Dataplex & PDF Lineage (${cleanTag})`,
        desc: `Verify Dataplex catalog governance, trust tier, and backward PDF provenance for ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Inspect the Dataplex Knowledge Catalog governance metadata and trace backward data lineage for ${cleanTag} ` +
          `from Cloud Spanner facts back to all governing source PDFs, revisions, custodians, and trust tier.`,
      },
    ];
  }

  if (normType === "CONCEPT") {
    return [
      {
        id: `con_summary_${cleanTag}`,
        badge: "OKF Concept",
        badgeClass: "violet",
        title: `Concept Summary & Scope (${cleanTag})`,
        desc: `Summarize engineering scope, criteria, and mandatory requirements in ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Read the full OKF concept ${cleanTag} from Cloud Spanner and summarize its engineering scope, ` +
          `key technical criteria, limits, and governing requirements with exact citations.`,
      },
      {
        id: `con_assets_${cleanTag}`,
        badge: "Linked Assets",
        badgeClass: "",
        title: `Linked Plant Equipment & Loops (${cleanTag})`,
        desc: `List equipment, instruments, and plant systems governed by or linked to ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Identify all plant equipment tags, instruments, and process systems in Cloud Spanner that are linked to, ` +
          `governed by, or reference concept ${cleanTag}, along with key affected parameters.`,
      },
      {
        id: `con_hazop_${cleanTag}`,
        badge: "5-Stage HAZOP",
        badgeClass: "rose",
        title: `Safety & HAZOP Risk Impact (${cleanTag})`,
        desc: `Assess Pre-Mitigation vs. Post-Mitigation Risk and safeguards tied to ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Evaluate process safety and HAZOP implications of ${cleanTag} using Cloud Spanner: ` +
          `output a structured risk table showing Pre-Mitigation Risk (unmitigated Severity x Likelihood = Risk Tier) ` +
          `and Post-Mitigation Risk (residual Severity x Likelihood = Risk Tier after safeguards/SIS/PSVs) with source citations.`,
      },
      {
        id: `con_conflicts_${cleanTag}`,
        badge: "Governance Audit",
        badgeClass: "amber",
        title: `Compliance & Conflict Audit (${cleanTag})`,
        desc: `Audit cross-document conflicts and MOC_AUTHORITY vs. PENDING_REDRAFT status for ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Audit compliance discrepancies and cross-document conflicts related to ${cleanTag} in Cloud Spanner: ` +
          `list all governing sources (PRIMARY, MOC_AUTHORITY, PENDING_REDRAFT, CONFLICTING) and highlight conflicting values side-by-side.`,
      },
      {
        id: `con_rrf_${cleanTag}`,
        badge: "768-d Vector RRF",
        badgeClass: "teal",
        title: `Related Standards & SOPs (${cleanTag})`,
        desc: `Run hybrid semantic + full-text RRF search to find related engineering docs for ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Use hybrid semantic + full-text search (RRF) in Cloud Spanner to find related operating procedures, ` +
          `engineering standards, and design guides connected to ${cleanTag}, summarizing key cross-references.`,
      },
      {
        id: `con_lineage_${cleanTag}`,
        badge: "Dataplex Lineage",
        badgeClass: "",
        title: `Dataplex & PDF Lineage (${cleanTag})`,
        desc: `Verify Dataplex catalog aspects, trust tier, and source PDF lineage for ${cleanTag}.`,
        focus_tag: cleanTag,
        question:
          `Inspect the Dataplex Knowledge Catalog status and trace backward PDF lineage for concept ${cleanTag} in Cloud Spanner, ` +
          `including governing authority, trust tier, revisions, and source documents.`,
      },
    ];
  }

  // Default: EQUIPMENT (Pumps, Exchangers, Vessels, Tanks, Piping, Systems)
  return [
    {
      id: `eq_dossier_${cleanTag}`,
      badge: "Equipment Dossier",
      badgeClass: "",
      title: `Dossier & Design Specs (${cleanTag})`,
      desc: `Grounded Spanner design/operating pressures, temperatures, materials, and duty for ${cleanTag}.`,
      focus_tag: cleanTag,
      question:
        `Retrieve the full grounded engineering dossier for equipment ${cleanTag} from Cloud Spanner: ` +
        `summarize design vs. operating pressure/temperature, fluid service, capacity/duty, metallurgy, and authoritative source citations.`,
    },
    {
      id: `eq_flow_${cleanTag}`,
      badge: "ISO GQL • 2-Hop",
      badgeClass: "teal",
      title: `Multi-Hop P&ID Flow Trace (${cleanTag})`,
      desc: `Traverse upstream feeding assets, downstream receivers, and blast radius around ${cleanTag}.`,
      focus_tag: cleanTag,
      question:
        `Traverse the Cloud Spanner Property Graph (OkfKnowledgeGraph) around ${cleanTag} up to 2 hops: ` +
        `list all upstream feeding nodes and downstream receiving nodes across CONNECTS_TO edges, ` +
        `stream/line IDs, fluid services, and operational blast radius if ${cleanTag} trips or isolates.`,
    },
    {
      id: `eq_hazop_${cleanTag}`,
      badge: "5-Stage HAZOP",
      badgeClass: "rose",
      title: `5-Stage HAZOP Risk Study (${cleanTag})`,
      desc: `Pre-Mitigation vs. Post-Mitigation Risk across pressure, temp, flow & level deviations for ${cleanTag}.`,
      focus_tag: cleanTag,
      question:
        `Perform a 5-stage HAZOP study for ${cleanTag} using Cloud Spanner: ` +
        `evaluate all relevant guideword deviations for ${cleanTag} (such as High Pressure, High/Low Temperature, ` +
        `No/Low/Reverse Flow, High/Low Level, or Loss of Containment as applicable), and output a structured ` +
        `HAZOP table clearly showing both Pre-Mitigation Risk (unmitigated Severity x Likelihood = Risk Tier) ` +
        `and Post-Mitigation Risk (residual Severity x Likelihood = Risk Tier after safeguards/SIS/PSVs), ` +
        `along with upstream/downstream impact and Spanner source citations.`,
    },
    {
      id: `eq_safety_${cleanTag}`,
      badge: "MONITORS_OR_TRIPS",
      badgeClass: "teal",
      title: `Safety Interlocks & Relief (${cleanTag})`,
      desc: `Inspect linked alarms, SIS trip setpoints, and pressure relief devices protecting ${cleanTag}.`,
      focus_tag: cleanTag,
      question:
        `Identify all safety instruments, interlocks, alarm/trip setpoints, and pressure relief devices ` +
        `(MONITORS_OR_TRIPS) protecting or linked to ${cleanTag} in Cloud Spanner, including governing relief cases, ` +
        `trip actions, and any unverified or conflicting setpoints.`,
    },
    {
      id: `eq_conflicts_${cleanTag}`,
      badge: "Conflicts & MOC",
      badgeClass: "amber",
      title: `Conflicts & MOC Authority (${cleanTag})`,
      desc: `Compare conflicting values and MOC_AUTHORITY vs. PENDING_REDRAFT documents for ${cleanTag}.`,
      focus_tag: cleanTag,
      question:
        `Audit backward data lineage and cross-document conflicts for ${cleanTag} in Cloud Spanner: ` +
        `list all governing source documents (PRIMARY, MOC_AUTHORITY, PENDING_REDRAFT, CONFLICTING), ` +
        `revisions, and any conflicting design or operating parameters side-by-side.`,
    },
    {
      id: `eq_lineage_${cleanTag}`,
      badge: "Dataplex & RRF",
      badgeClass: "violet",
      title: `Dataplex Lineage & SOPs (${cleanTag})`,
      desc: `Verify Dataplex governance, source PDFs, and hybrid RRF operating procedures for ${cleanTag}.`,
      focus_tag: cleanTag,
      question:
        `Inspect Dataplex Knowledge Catalog governance and trace backward PDF lineage for ${cleanTag}, ` +
        `and use hybrid semantic + full-text search (RRF) to summarize key startup or emergency procedures referencing ${cleanTag}.`,
    },
  ];
}

function renderRoleBadge(role) {
  const r = String(role || "PRIMARY").toUpperCase();
  const cls =
    r === "MOC_AUTHORITY"
      ? "role-moc"
      : r === "PENDING_REDRAFT"
        ? "role-redraft"
        : r === "CONFLICTING"
          ? "role-conflict"
          : "role-primary";
  return `<span class="wb-role-badge ${cls}">${escapeHtml(r)}</span>`;
}

function syncFocusQueryGuard() {
  const hasFocus = Boolean(state.query.focusTag);
  const input = document.getElementById("qry-chat-input");
  const sendBtn = document.getElementById("qry-send-btn");
  const menuBtn = document.getElementById("btn-demo-queries-menu");
  const statusEl = document.getElementById("qry-stream-status");

  if (input) {
    input.disabled = !hasFocus;
    input.placeholder = hasFocus
      ? `Ask about ${state.query.focusTag} (${normalizeNodeType({ type: state.query.focusNodeType })}) — specs, P&ID flow, HAZOP, conflicts, or lineage...`
      : "Select an equipment or concept from the OKF Plant Registry on the left to enable queries...";
  }
  if (sendBtn) sendBtn.disabled = !hasFocus;
  if (menuBtn) menuBtn.disabled = !hasFocus;
  if (statusEl && !statusEl.textContent.startsWith("Streaming")) {
    statusEl.textContent = hasFocus
      ? `Ready · Focused on ${state.query.focusTag} · SSE Streaming enabled`
      : "Select a graph node on the left to run queries";
  }
}

function renderWelcomeHero() {
  const msgContainer = document.getElementById("qry-chat-messages");
  if (!msgContainer) return;

  const focusTag = state.query.focusTag;
  const normType = normalizeNodeType({ type: state.query.focusNodeType || "EQUIPMENT" });
  const queries = buildDynamicPromptsForNode(focusTag, normType);

  if (!focusTag || !queries.length) {
    msgContainer.innerHTML = `
      <div class="wb-welcome-hero" id="qry-welcome-hero">
        <div class="wb-hero-kicker">Spanner Graph-RAG • 768-d Vector RRF • Dataplex Lineage</div>
        <h2>Select a Plant Asset to Begin</h2>
        <p>
          Choose any <strong>Equipment</strong>, <strong>Instrument</strong>, or <strong>Concept</strong> from the
          <strong>OKF Plant Registry</strong> on the left. Once selected, the Blueprint Knowledge Graph, Grounded Dossier,
          Dataplex Lineage, and 6 tailored engineering queries will synchronize automatically.
        </p>
      </div>
    `;
    return;
  }

  const cardsHtml = queries
    .map(
      (q) => `
        <button type="button" class="wb-scenario-card" data-scenario-id="${escapeHtml(q.id)}" data-scenario-q="${escapeHtml(q.question)}">
          <div class="wb-scenario-top">
            <span class="wb-scenario-badge ${escapeHtml(q.badgeClass || "")}">${escapeHtml(q.badge || normType)}</span>
            <span class="wb-muted wb-xs">&rarr;</span>
          </div>
          <div class="wb-scenario-title">${escapeHtml(q.title)}</div>
          <div class="wb-scenario-desc">${escapeHtml(q.desc || "")}</div>
        </button>
      `
    )
    .join("");

  msgContainer.innerHTML = `
    <div class="wb-welcome-hero" id="qry-welcome-hero">
      <div class="wb-hero-kicker">Active Focus: ${escapeHtml(focusTag)} · ${escapeHtml(normType)}</div>
      <h2>OKF Engineering Queries for ${escapeHtml(focusTag)}</h2>
      <p>
        All 6 queries below are tailored to <strong>${escapeHtml(focusTag)}</strong> (<code>${escapeHtml(normType)}</code>)
        and stay accessible anytime from the <strong>&#x26A1; Demo Queries &#x25BE;</strong> menu above.
        Pick another node from the left Plant Registry or Graph to refocus.
      </p>
      <div class="wb-scenario-grid">
        ${cardsHtml}
      </div>
    </div>
  `;

  msgContainer.querySelectorAll("[data-scenario-q]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.getAttribute("data-scenario-q");
      if (q) sendQueryQuestion(q);
    });
  });
}

function updateGraphInspectorDock(nodeObj) {
  const dock = document.getElementById("graph-inspector-dock");
  if (!dock) return;
  if (!nodeObj) {
    dock.innerHTML = `
      <div class="wb-dock-meta">
        <div class="wb-dock-title">Graph Inspector</div>
        <div class="wb-dock-sub">Click any node in the Blueprint Graph to inspect connections, dossier, or query it</div>
      </div>
    `;
    return;
  }

  const label = nodeObj.label || nodeObj.id || "Node";
  const normType = nodeObj.normalizedType || normalizeNodeType(nodeObj);
  const pdf = isPdfNode(nodeObj) || normType === "RAW_PDF";
  const subtitle = nodeObj.subtitle || (nodeObj.hop_distance === 0 ? "Center Focus Node" : `Hop ${nodeObj.hop_distance ?? 1}`);
  const conflictHtml = nodeObj.has_conflict ? `<span class="wb-badge-conflict">CONFLICT</span>` : "";

  dock.innerHTML = `
    <div class="wb-dock-meta">
      <div class="wb-dock-title">
        <span>${escapeHtml(label)}</span>
        <span class="wb-pill">${escapeHtml(normType)}</span>
        ${conflictHtml}
      </div>
      <div class="wb-dock-sub">${escapeHtml(subtitle)}</div>
    </div>
    <div class="wb-dock-actions">
      ${
        pdf
          ? `<button type="button" class="wb-btn wb-btn-secondary wb-btn-sm" id="dock-btn-lineage">View Lineage</button>`
          : `<button type="button" class="wb-btn wb-btn-ghost wb-btn-sm" id="dock-btn-dossier">Dossier</button>
             <button type="button" class="wb-btn wb-btn-secondary wb-btn-sm" id="dock-btn-ask">Ask Agent</button>`
      }
    </div>
  `;

  dock.querySelector("#dock-btn-lineage")?.addEventListener("click", () => {
    switchInspectorTab("catalog");
  });
  dock.querySelector("#dock-btn-dossier")?.addEventListener("click", () => {
    switchInspectorTab("dossier");
  });
  dock.querySelector("#dock-btn-ask")?.addEventListener("click", () => {
    if (label && label !== state.query.focusTag) {
      setFocusTag(label, normType);
    }
    sendQueryQuestion(
      `Summarize all grounded parameters, upstream/downstream connections, safety instruments, and active conflicts for ${label} from Cloud Spanner.`
    );
  });
}

function updateGraphLegendAndModeUI(renderMeta) {
  if (!renderMeta) return;
  const counts = renderMeta.countsByType || {};
  for (const key of ["CONNECTS_TO", "MONITORS_OR_TRIPS", "DERIVED_FROM"]) {
    const badge = document.getElementById(`edge-count-${key}`);
    if (badge) badge.textContent = String(counts[key] ?? 0);
  }

  const banner = document.getElementById("graph-mode-banner");
  if (banner) {
    if (state.query.graphOverlay === "topology" || !renderMeta.overlaySummary) {
      banner.classList.add("hidden");
      banner.classList.remove("mode-flow", "mode-blast");
      banner.textContent = "";
    } else {
      banner.classList.remove("hidden", "mode-flow", "mode-blast");
      banner.classList.add(state.query.graphOverlay === "flow" ? "mode-flow" : "mode-blast");
      banner.textContent = renderMeta.overlaySummary;
    }
  }

  const pill = document.getElementById("graph-status-pill");
  const countEl = document.getElementById("badge-graph-count");
  if (countEl) countEl.textContent = `${renderMeta.visibleNodeCount}N`;
  if (pill && state.query.focusTag && state.query.graphData) {
    const ms = state.query.graphData.execution_time_ms ?? 0;
    pill.textContent = `${state.query.focusTag} · ${renderMeta.visibleNodeCount} nodes · ${renderMeta.visibleEdgeCount} edges (${ms} ms)`;
  }
}

function repaintGraph({ preserveViewport = true } = {}) {
  const svgEl = document.getElementById("graph-svg");
  if (!svgEl || !state.query.graphData) return;
  const meta = renderInteractiveGraph(svgEl, state.query.graphData, {
    overlay: state.query.graphOverlay,
    edgeFilters: state.query.edgeFilters,
    selectedNodeId: state.query.selectedGraphNode?.id || null,
    preserveViewport,
    onNodeSelect: (nodeObj) => {
      state.query.selectedGraphNode = nodeObj;
      updateGraphInspectorDock(nodeObj);
    },
    onNodeClick: (label, nodeType) => {
      if (label && nodeType !== "RAW_PDF" && label !== state.query.focusTag) {
        setFocusTag(label, nodeType);
      }
    },
  });
  updateGraphLegendAndModeUI(meta);
}

export function refreshGraphForThemeChange() {
  if (state.query.graphData) {
    repaintGraph({ preserveViewport: true });
  }
}

function switchInspectorTab(target) {
  state.query.inspectorTab = target;
  document.querySelectorAll("[data-insp]").forEach((b) => {
    const active = b.getAttribute("data-insp") === target;
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".wb-inspector-body").forEach((p) => p.classList.remove("active"));
  document.getElementById(`insp-pane-${target}`)?.classList.add("active");
  if (target === "catalog" && (!state.query.catalogLoaded || state.query.lastCatalogFocus !== (state.query.focusTag || null))) {
    loadDataplexCatalog(false, state.query.focusTag);
  }
}

function highlightActiveRegistryItem() {
  const listEl = document.getElementById("qry-hierarchy-tree");
  if (!listEl) return;
  const activeTag = state.query.focusTag || "";
  listEl.querySelectorAll("[data-spanner-tag]").forEach((el) => {
    el.classList.toggle("active", el.getAttribute("data-spanner-tag") === activeTag);
  });
}

function setFocusTag(tag, nodeType = null) {
  const cleanTag = tag ? String(tag).trim() : null;
  const normType = cleanTag ? normalizeNodeType({ type: nodeType || "EQUIPMENT" }) : null;
  state.query.focusTag = cleanTag || null;
  state.query.focusNodeType = normType;

  const pill = document.getElementById("qry-focus-pill");
  if (pill) {
    pill.textContent = cleanTag ? `Focus: ${cleanTag} (${normType})` : "Focus: None";
  }

  const centerLbl = document.getElementById("graph-center-label");
  if (centerLbl) centerLbl.textContent = cleanTag || "None";

  syncFocusQueryGuard();
  renderDemoQueriesPopover();
  highlightActiveRegistryItem();

  // If still on Welcome Hero (no messages sent yet), update the 2x3 hero cards live to reflect the newly selected node!
  if (document.getElementById("qry-welcome-hero")) {
    renderWelcomeHero();
  }

  if (cleanTag) {
    loadGraph(cleanTag);
    loadConceptDossier(cleanTag);
    loadDataplexCatalog(false, cleanTag);
  } else {
    state.query.graphData = null;
    state.query.selectedGraphNode = null;
    const svgEl = document.getElementById("graph-svg");
    const gPill = document.getElementById("graph-status-pill");
    const dEl = document.getElementById("dossier-content");
    const gCount = document.getElementById("badge-graph-count");
    const dCount = document.getElementById("badge-dossier-count");
    const emptyMeta = svgEl ? renderInteractiveGraph(svgEl, { nodes: [], edges: [] }) : null;
    if (emptyMeta) updateGraphLegendAndModeUI(emptyMeta);
    if (gPill) gPill.textContent = "Select a tag to visualize graph";
    if (gCount) gCount.textContent = "0N";
    if (dCount) dCount.textContent = "—";
    updateGraphInspectorDock(null);
    if (dEl) dEl.innerHTML = `<div class="wb-empty">Select an equipment tag, instrument, or concept from the left Plant Registry to inspect Spanner parameters &amp; lineage.</div>`;
    loadDataplexCatalog(false, null);
  }
}

function populateGroupFilterDropdown() {
  const sel = document.getElementById("qry-group-filter");
  const summary = state.query.summary;
  if (!sel || !summary) return;

  const isEquip = state.query.railMode === "equipment";
  if (isEquip) {
    const opts = [`<option value="">All Units (${summary.total_equipment ?? 0})</option>`];
    for (const u of summary.units || []) {
      opts.push(
        `<option value="${escapeHtml(u.unit)}">${escapeHtml(u.unit)} (${u.equipment_count})</option>`
      );
    }
    sel.innerHTML = opts.join("");
  } else {
    const totalC = summary.total_knowledge_concepts ?? (summary.knowledge_categories || []).reduce((a, c) => a + (c.count || 0), 0);
    const opts = [`<option value="">All Categories (${totalC})</option>`];
    for (const cat of summary.knowledge_categories || []) {
      opts.push(
        `<option value="${escapeHtml(cat.category)}">${escapeHtml(cat.category)} (${cat.count})</option>`
      );
    }
    sel.innerHTML = opts.join("");
  }
  sel.value = state.query.groupFilter || "";
}

export async function loadSpannerSummary(refresh = false) {
  const treeEl = document.getElementById("qry-hierarchy-tree");
  const statsEl = document.getElementById("qry-summary-stats");
  const eqCountEl = document.getElementById("qry-eq-count");
  const conCountEl = document.getElementById("qry-concept-count");
  if (!treeEl) return;

  try {
    const data = await fetchJson(`/api/spanner/hierarchy/summary?refresh=${refresh ? "true" : "false"}`);
    state.query.summary = data;
    const totalConceptOnly =
      data.total_knowledge_concepts ??
      (data.knowledge_categories || []).reduce((acc, c) => acc + Number(c.count || 0), 0);

    if (eqCountEl) eqCountEl.textContent = String(data.total_equipment ?? 0);
    if (conCountEl) conCountEl.textContent = String(totalConceptOnly);
    if (statsEl) {
      statsEl.textContent = `${data.total_equipment} equip · ${totalConceptOnly} concepts · ${data.total_conflicts} conflicts`;
    }

    populateGroupFilterDropdown();
    await loadRegistryList(0);

    // Dynamic Portable Auto-Selection (Q4): pre-select richest node from live DB with zero hardcoding
    if (!state.query.focusTag && data.recommended_focus?.canonical_tag) {
      const rf = data.recommended_focus;
      setFocusTag(rf.canonical_tag, rf.node_type || "EQUIPMENT");
    } else {
      syncFocusQueryGuard();
    }
  } catch (err) {
    treeEl.innerHTML = `<div class="wb-empty">Spanner unavailable: ${escapeHtml(err.message)}</div>`;
    syncFocusQueryGuard();
  }
}

async function loadRegistryList(offset = 0) {
  const listEl = document.getElementById("qry-hierarchy-tree");
  if (!listEl) return;

  const isEquip = state.query.railMode === "equipment";
  const params = new URLSearchParams({
    limit: "80",
    offset: String(offset),
    conflicts_only: state.query.conflictsOnly ? "true" : "false",
  });

  if (isEquip) {
    params.set("category", "equipment");
    if (state.query.groupFilter) params.set("unit", state.query.groupFilter);
  } else {
    params.set("category", state.query.groupFilter || "concepts");
  }
  if (state.query.searchQ) params.set("q", state.query.searchQ);

  if (offset === 0) {
    listEl.innerHTML = `<div class="wb-empty">Loading ${isEquip ? "equipment" : "concepts"}...</div>`;
  }

  try {
    const data = await fetchJson(`/api/spanner/hierarchy/items?${params.toString()}`);
    const items = data.items || [];
    const activeTag = state.query.focusTag || "";

    const itemsHtml = items
      .map((item) => {
        const tag = item.canonical_tag || item.concept_id;
        const normType = normalizeNodeType({
          type:
            item.entity_type ||
            (isEquip
              ? "EQUIPMENT"
              : String(item.category || "").toLowerCase().includes("instrument")
                ? "INSTRUMENT"
                : "CONCEPT"),
        });
        const typeCls =
          normType === "INSTRUMENT"
            ? "type-instrument"
            : normType === "CONCEPT"
              ? "type-concept"
              : "type-equipment";
        const isActive = tag === activeTag ? "active" : "";
        const hasConflict = Boolean(item.has_conflict || Number(item.conflict_count || 0) > 0);
        const badge = hasConflict ? `<span class="wb-badge-conflict">CONFLICT</span>` : "";
        const groupLabel = isEquip
          ? item.unit || item.equipment_group || "Equipment"
          : item.category || "Concept";
        const subText = item.name && item.name !== tag
          ? item.name
          : item.equipment_group || item.concept_id || "";

        return `
          <button
            type="button"
            class="wb-list-item wb-registry-item ${typeCls} ${isActive}"
            data-spanner-tag="${escapeHtml(tag)}"
            data-spanner-type="${escapeHtml(normType)}"
            data-spanner-cid="${escapeHtml(item.concept_id || "")}"
          >
            <div class="wb-item-top">
              <span class="wb-item-title">${escapeHtml(tag)}</span>
              ${badge}
            </div>
            <div class="wb-reg-meta-row">
              <span class="wb-unit-tag ${typeCls}">${escapeHtml(groupLabel)}</span>
              <span class="wb-item-sub" style="flex:1">${escapeHtml(subText)}</span>
            </div>
          </button>
        `;
      })
      .join("");

    if (offset === 0) {
      listEl.innerHTML =
        itemsHtml ||
        `<div class="wb-empty">No matching ${isEquip ? "equipment" : "concepts"} found.</div>`;
    } else {
      listEl.querySelector(".wb-more-wrap")?.remove();
      listEl.insertAdjacentHTML("beforeend", itemsHtml);
    }

    if (data.has_more) {
      const moreBtn = document.createElement("button");
      moreBtn.type = "button";
      moreBtn.className = "wb-btn wb-btn-ghost wb-btn-sm wb-more-wrap";
      moreBtn.textContent = `Load more (${data.total - (offset + items.length)} left)`;
      moreBtn.addEventListener("click", () => loadRegistryList(offset + items.length));
      listEl.appendChild(moreBtn);
    }

    listEl.querySelectorAll("[data-spanner-tag]").forEach((btn) => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = "1";
      btn.addEventListener("click", () => {
        setFocusTag(
          btn.getAttribute("data-spanner-tag"),
          btn.getAttribute("data-spanner-type")
        );
      });
    });

    // Fallback dynamic focus if summary didn't provide one yet and items exist
    if (!state.query.focusTag && items.length > 0 && offset === 0) {
      const first = items[0];
      const firstTag = first.canonical_tag || first.concept_id;
      const firstType = first.entity_type || (isEquip ? "EQUIPMENT" : "CONCEPT");
      if (firstTag) setFocusTag(firstTag, firstType);
    }
  } catch (err) {
    listEl.innerHTML = `<div class="wb-empty" style="color:var(--rose)">${escapeHtml(err.message)}</div>`;
  }
}

export async function loadGraph(centerTag) {
  const pill = document.getElementById("graph-status-pill");
  const hops = document.getElementById("graph-hops-select")?.value || "2";
  if (pill) pill.textContent = `Loading graph for ${centerTag}...`;

  try {
    const data = await fetchJson(
      `/api/spanner/graph?center_tag=${encodeURIComponent(centerTag)}&max_hops=${hops}&include_lineage=true`
    );
    state.query.graphData = data;
    const centerNode =
      (data.nodes || []).find((n) => Number(n.hop_distance ?? 1) === 0) ||
      (data.nodes || [])[0] ||
      null;
    state.query.selectedGraphNode = centerNode;

    // Refine node type from live Spanner graph center node if more specific (e.g., INSTRUMENT vs EQUIPMENT)
    if (centerNode?.type) {
      const resolvedType = normalizeNodeType(centerNode);
      if (resolvedType !== "RAW_PDF" && resolvedType !== state.query.focusNodeType) {
        state.query.focusNodeType = resolvedType;
        const focusPill = document.getElementById("qry-focus-pill");
        if (focusPill && state.query.focusTag) {
          focusPill.textContent = `Focus: ${state.query.focusTag} (${resolvedType})`;
        }
        renderDemoQueriesPopover();
        if (document.getElementById("qry-welcome-hero")) {
          renderWelcomeHero();
        }
      }
    }

    repaintGraph({ preserveViewport: false });
    updateGraphInspectorDock(centerNode);
  } catch (err) {
    if (pill) pill.textContent = `Graph error: ${err.message}`;
  }
}

async function loadConceptDossier(tagOrId) {
  const el = document.getElementById("dossier-content");
  const countEl = document.getElementById("badge-dossier-count");
  if (!el) return;
  el.innerHTML = `<div class="wb-empty">Loading Cloud Spanner dossier for ${escapeHtml(tagOrId)}...</div>`;
  try {
    const data = await fetchJson(`/api/spanner/concept/${encodeURI(tagOrId)}`);
    const params = (data.parameters || []).slice(0, 30);
    if (countEl) countEl.textContent = `${params.length}P`;
    const paramRows = params
      .map(
        (p) =>
          `<tr><td>${escapeHtml(p.parameter_name)}</td><td><code>${escapeHtml(p.parameter_value)} ${escapeHtml(p.parameter_unit || "")}</code></td><td>${p.has_conflict ? '<span class="wb-badge-conflict">CONFLICT</span>' : '<span class="wb-health-ok">OK</span>'}</td></tr>`
      )
      .join("");
    const dossierDocs = Array.isArray(data.catalog_dossier?.source_documents)
      ? data.catalog_dossier.source_documents
      : [];
    const lineageSourceList = dossierDocs.length ? dossierDocs : (data.lineage_traces || []);
    const seenLineage = new Set();
    const dedupLineage = [];
    for (const l of lineageSourceList) {
      const fname = String(l.filename || l.document_name || l.source_id || "unknown");
      const rev = String(l.revision || "");
      const key = `${fname.toLowerCase()}|${rev.toLowerCase()}`;
      if (seenLineage.has(key)) continue;
      seenLineage.add(key);
      dedupLineage.push(l);
    }
    const lineageHtml = dedupLineage
      .slice(0, 12)
      .map((l) => {
        const fname = l.filename || l.document_name || l.source_id || "unknown";
        const rev = l.revision ? ` · Rev ${l.revision}` : "";
        const fc = Number(l.fact_count || 0) > 0 ? ` · ${l.fact_count} fact${l.fact_count === 1 ? "" : "s"}` : "";
        return `<li><code>${escapeHtml(fname)}</code>${escapeHtml(rev)}${escapeHtml(fc)} ${renderRoleBadge(l.source_role)}</li>`;
      })
      .join("");

    el.innerHTML = `
      <div class="wb-dp-section">
        <div class="wb-item-top">
          <h3 style="margin:0">${escapeHtml(data.concept?.title || data.concept?.name || tagOrId)}</h3>
          <span class="wb-pill">${data.execution_time_ms} ms ${data.cached ? "cached" : "live"}</span>
        </div>
        <span class="wb-muted wb-xs mono">${escapeHtml(data.concept?.concept_id || tagOrId)} · Cloud Spanner Grounded Dossier</span>
      </div>
      ${paramRows ? `<div class="wb-dp-section"><strong>Grounded Parameters (${params.length})</strong><div class="wb-md"><table><thead><tr><th>Parameter</th><th>Value</th><th>Status</th></tr></thead><tbody>${paramRows}</tbody></table></div></div>` : ""}
      ${lineageHtml ? `<div class="wb-dp-section"><strong>Document Lineage (Cloud Spanner)</strong><ul style="margin:4px 0 0;padding-left:18px;font-size:12px">${lineageHtml}</ul></div>` : ""}
      ${data.concept?.body_markdown ? `<div class="wb-dp-section"><strong>OKF Specification Notes</strong><div class="wb-md">${renderMarkdown(data.concept.body_markdown)}</div></div>` : ""}
    `;
  } catch (err) {
    if (countEl) countEl.textContent = "—";
    el.innerHTML = `<div class="wb-empty">Dossier not found in Spanner: ${escapeHtml(err.message)}</div>`;
  }
}

async function loadDataplexCatalog(forceSync = false, focusTag = undefined) {
  const el = document.getElementById("catalog-content");
  const countEl = document.getElementById("badge-catalog-count");
  if (!el) return;
  const activeTag = focusTag !== undefined ? focusTag : state.query.focusTag;
  const qs = activeTag ? `?focus_tag=${encodeURIComponent(activeTag)}` : "";
  el.innerHTML = `<div class="wb-empty">Querying Cloud Spanner &amp; Dataplex Universal Catalog${activeTag ? ` for ${escapeHtml(activeTag)}` : ""}...</div>`;
  try {
    const data = forceSync
      ? await fetchJson(`/api/catalog/sync${qs}`, { method: "POST" })
      : await fetchJson(`/api/catalog${qs}`);
    state.query.catalogLoaded = true;
    state.query.lastCatalogFocus = activeTag || null;

    const focused = data.focused_node;
    let focusedHtml = "";
    if (focused && focused.found) {
      const g = focused.governance || {};
      const m = focused.metrics || {};
      const b = focused.dataplex_binding || {};
      const healthBadge = g.has_conflict
        ? `<span class="wb-health-warn">${g.conflict_count || 1} CONFLICT(S)</span>`
        : `<span class="wb-health-ok">VERIFIED · NO CONFLICTS</span>`;
      const srcDocs = Array.isArray(focused.source_documents) ? focused.source_documents : [];
      const traces = Array.isArray(focused.lineage_traces) ? focused.lineage_traces : [];
      const rawDocs = srcDocs.length ? srcDocs : traces;
      const seenDocs = new Set();
      const uniqueDocs = [];
      for (const d of rawDocs) {
        const fname = String(d.filename || d.document_name || d.source_id || "unknown");
        const rev = String(d.revision || "");
        const key = `${fname.toLowerCase()}|${rev.toLowerCase()}`;
        if (seenDocs.has(key)) continue;
        seenDocs.add(key);
        uniqueDocs.push(d);
      }
      if (countEl) countEl.textContent = `${uniqueDocs.length} PDFs`;
      const docRows = uniqueDocs
        .slice(0, 12)
        .map((d) => {
          const fname = d.filename || d.document_name || d.source_id || "unknown";
          const rev = d.revision ? ` · Rev ${d.revision}` : "";
          const fc = Number(d.fact_count || 0) > 0 ? ` · ${d.fact_count} fact${d.fact_count === 1 ? "" : "s"}` : "";
          const role = d.source_role || d.role || "PRIMARY";
          return `<li><code>${escapeHtml(fname)}</code>${escapeHtml(rev)}${escapeHtml(fc)} ${renderRoleBadge(role)}</li>`;
        })
        .join("");

      focusedHtml = `
        <div class="wb-dp-section">
          <div class="wb-item-top">
            <strong>1. Asset Governance &amp; Trust (${escapeHtml(focused.tag)})</strong>
            ${healthBadge}
          </div>
          <div class="wb-dp-kv">
            <span class="wb-dp-k">Concept ID</span><span class="wb-dp-v">${escapeHtml(g.concept_id || focused.tag)}</span>
            <span class="wb-dp-k">Class / Unit</span><span class="wb-dp-v">${escapeHtml(g.concept_type || "—")} · ${escapeHtml(g.unit || "—")}</span>
            <span class="wb-dp-k">Trust Tier</span><span class="wb-dp-v">${escapeHtml(g.trust_tier || "human-reviewed")} (${escapeHtml(g.status || "stable")})</span>
            <span class="wb-dp-k">Custodian</span><span class="wb-dp-v">${escapeHtml(g.governing_authority || (g.approved_by || []).join(", ") || "—")}</span>
            <span class="wb-dp-k">Provenance</span><span class="wb-dp-v">${escapeHtml(g.extracted_by || "—")} · ${escapeHtml(g.bundle_version || "—")}</span>
            <span class="wb-dp-k">Content MD5</span><span class="wb-dp-v">${escapeHtml((g.content_md5 || "—").slice(0, 16))}</span>
          </div>
        </div>

        <div class="wb-dp-section">
          <strong>2. Node Data Lineage &amp; Fact Coverage (Spanner)</strong>
          <div class="wb-lineage-chain">
            <span>RawSourceDocs (${m.source_doc_count ?? 0})</span>
            <span>&rarr;</span>
            <span>OKF Concept</span>
            <span>&rarr;</span>
            <span>${escapeHtml(focused.tag)} (${m.parameter_count ?? 0} facts)</span>
          </div>
          <div class="wb-dp-metrics">
            <span class="wb-pill">${m.parameter_count ?? 0} params</span>
            <span class="wb-pill">${m.connected_nodes ?? 0} linked nodes</span>
            <span class="wb-pill">${m.connected_edges ?? 0} edges</span>
            <span class="wb-pill">${m.conflict_count ?? 0} conflicts</span>
          </div>
          ${docRows ? `<ul style="margin:4px 0 0;padding-left:18px;font-size:12px">${docRows}</ul>` : `<div class="wb-muted wb-xs">No backward document lineage edges recorded for this node in Spanner.</div>`}
        </div>

        <div class="wb-dp-section">
          <div class="wb-item-top">
            <strong>3. Dataplex Universal Catalog Aspect Binding</strong>
            <span class="wb-pill">${escapeHtml(b.status || data.status || "SYNCED_LIVE")}</span>
          </div>
          <div class="wb-dp-kv">
            <span class="wb-dp-k">Entry Group</span><span class="wb-dp-v">${escapeHtml(b.entry_group || data.entry_group || "—")}</span>
            <span class="wb-dp-k">Aspect Type</span><span class="wb-dp-v">${escapeHtml(b.aspect_type || "okf-governance-template")}</span>
            <span class="wb-dp-k">Spanner Asset</span><span class="wb-dp-v">${escapeHtml(b.spanner_linked_resource || "—")}</span>
          </div>
        </div>
      `;
    } else if (focused && !focused.found) {
      if (countEl) countEl.textContent = "0";
      focusedHtml = `<div class="wb-empty">${escapeHtml(focused.message || "Selected node not found in Spanner.")}</div>`;
    } else {
      if (countEl) countEl.textContent = "Live";
      const spannerEntries = (data.dataplex_entries || []).filter(
        (e) => e.entry_id === "okf_spanner_knowledge_graph"
      );
      const entriesHtml = (spannerEntries.length ? spannerEntries : data.dataplex_entries || [])
        .map(
          (e) => `
            <div class="wb-job-card">
              <div class="wb-item-top"><strong>${escapeHtml(e.display_name || e.entry_id)}</strong><span class="wb-pill">${escapeHtml(e.status)}</span></div>
              <div class="wb-muted wb-xs"><code>${escapeHtml(e.linked_resource || "")}</code></div>
            </div>
          `
        )
        .join("");
      focusedHtml = `
        <div class="wb-dp-section">
          <div class="wb-muted wb-xs">Select an equipment, instrument, or graph node on the left to inspect node-specific Spanner governance &amp; Dataplex lineage.</div>
          <div class="wb-muted wb-xs">Entry Group: <code>${escapeHtml(data.entry_group || "")}</code></div>
          ${entriesHtml}
        </div>
      `;
    }

    el.innerHTML = `
      <div class="wb-dp-section">
        <div class="wb-item-top">
          <strong>Dataplex &amp; Governance ${activeTag ? `· ${escapeHtml(activeTag)}` : ""}</strong>
          <button id="btn-sync-dataplex" class="wb-btn wb-btn-secondary wb-btn-sm">Sync Catalog</button>
        </div>
      </div>
      ${focusedHtml}
    `;
    el.querySelector("#btn-sync-dataplex")?.addEventListener("click", () => loadDataplexCatalog(true, activeTag));
  } catch (err) {
    el.innerHTML = `<div class="wb-empty">Catalog error: ${escapeHtml(err.message)}</div>`;
  }
}

async function sendQueryQuestion(question) {
  if (!state.query.focusTag) {
    showToast("Please select a graph node from the OKF Plant Registry before running a query.", "err");
    return;
  }

  const msgContainer = document.getElementById("qry-chat-messages");
  const statusEl = document.getElementById("qry-stream-status");
  const sendBtn = document.getElementById("qry-send-btn");
  if (!msgContainer) return;

  msgContainer.querySelector("#qry-welcome-hero")?.remove();

  const model = state.selectedModels.query;
  const userDiv = document.createElement("div");
  userDiv.className = "wb-msg user";
  userDiv.textContent = question;
  msgContainer.appendChild(userDiv);

  const botDiv = document.createElement("div");
  botDiv.className = "wb-msg assistant";
  const telemetry = createTelemetryCard({ model, modeLabel: "Spanner Query" });
  const answerEl = document.createElement("div");
  answerEl.className = "wb-answer-body";
  answerEl.innerHTML = `<span class="wb-muted">Querying Cloud Spanner for ${escapeHtml(state.query.focusTag)} &amp; reasoning...</span>`;
  botDiv.appendChild(telemetry.element);
  botDiv.appendChild(answerEl);
  msgContainer.appendChild(botDiv);
  msgContainer.scrollTop = msgContainer.scrollHeight;

  let streamedText = "";
  if (sendBtn) sendBtn.disabled = true;
  if (statusEl) statusEl.textContent = `Streaming from ${model}...`;

  try {
    await streamSSE(
      "/api/query/chat/stream",
      {
        question,
        session_id: state.query.sessionId,
        focus_tag: state.query.focusTag,
        model,
      },
      (evType, payload) => {
        if (evType === "start") {
          state.query.sessionId = payload.session_id;
        } else if (evType === "step") {
          telemetry.onStep(payload);
          msgContainer.scrollTop = msgContainer.scrollHeight;
        } else if (evType === "tool_call") {
          telemetry.onToolCall(payload);
          msgContainer.scrollTop = msgContainer.scrollHeight;
        } else if (evType === "token") {
          streamedText += payload.text || "";
          answerEl.innerHTML = renderMarkdown(streamedText);
          msgContainer.scrollTop = msgContainer.scrollHeight;
        } else if (evType === "done") {
          telemetry.onDone(payload);
          answerEl.innerHTML = renderMarkdown(payload.answer_markdown || streamedText || "Done.");
          const tags = payload.referenced_tags || [];
          if (tags.length) {
            const pills = document.createElement("div");
            pills.className = "wb-filter-row";
            pills.style.marginTop = "10px";
            pills.innerHTML = tags
              .map((t) => `<button type="button" class="wb-chip" data-jump-tag="${escapeHtml(t)}">Focus ${escapeHtml(t)}</button>`)
              .join("");
            pills.querySelectorAll("[data-jump-tag]").forEach((b) =>
              b.addEventListener("click", () => setFocusTag(b.getAttribute("data-jump-tag")))
            );
            botDiv.appendChild(pills);
          }
          msgContainer.scrollTop = msgContainer.scrollHeight;
        } else if (evType === "error") {
          telemetry.onError(payload.error || "Unknown error");
          answerEl.innerHTML = `<span style="color:var(--rose)">Error: ${escapeHtml(payload.error || "Unknown error")}</span>`;
        }
      }
    );
  } catch (err) {
    telemetry.onError(err.message);
    answerEl.innerHTML = `<span style="color:var(--rose)">Stream error: ${escapeHtml(err.message)}</span>`;
    showToast(`Query failed: ${err.message}`, "err");
  } finally {
    telemetry.destroy();
    if (sendBtn) sendBtn.disabled = !state.query.focusTag;
    if (statusEl) {
      statusEl.textContent = state.query.focusTag
        ? `Ready · Focused on ${state.query.focusTag} · SSE Streaming enabled`
        : "Select a graph node on the left to run queries";
    }
  }
}

function setDemoPopoverOpen(open) {
  const pop = document.getElementById("demo-queries-popover");
  const btn = document.getElementById("btn-demo-queries-menu");
  if (!pop) return;
  pop.classList.toggle("hidden", !open);
  btn?.setAttribute("aria-expanded", String(Boolean(open)));
}

function renderDemoQueriesPopover() {
  const pop = document.getElementById("demo-queries-popover");
  const countBadge = document.getElementById("demo-queries-count");
  if (!pop) return;

  const focusTag = state.query.focusTag;
  const normType = normalizeNodeType({ type: state.query.focusNodeType || "EQUIPMENT" });
  const queries = buildDynamicPromptsForNode(focusTag, normType);

  if (countBadge) countBadge.textContent = String(queries.length);

  if (!focusTag || !queries.length) {
    pop.innerHTML = `<div class="wb-empty">Select a plant asset on the left to view its 6 tailored engineering queries.</div>`;
    return;
  }

  pop.innerHTML = `
    <div class="wb-demo-popover-section">Focused Queries · ${escapeHtml(focusTag)} (${escapeHtml(normType)})</div>
    ${queries
      .map(
        (q) => `
          <button type="button" class="wb-demo-popover-item" role="menuitem" data-pop-q="${escapeHtml(q.question)}">
            <div class="wb-demo-popover-item-top">
              <span class="wb-demo-popover-item-title">${escapeHtml(q.title)}</span>
              <span class="wb-scenario-badge ${escapeHtml(q.badgeClass || "")}">${escapeHtml(q.badge || normType)}</span>
            </div>
            <div class="wb-demo-popover-item-desc">${escapeHtml(q.desc || "")}</div>
          </button>
        `
      )
      .join("")}
  `;

  pop.querySelectorAll("[data-pop-q]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.getAttribute("data-pop-q");
      setDemoPopoverOpen(false);
      if (q) sendQueryQuestion(q);
    });
  });
}

// Preserved export for main.js bootstrap compatibility
export function renderPreBuiltPrompts(prompts) {
  state.query.defaultPrompts = Array.isArray(prompts) ? prompts : [];
  renderDemoQueriesPopover();
}

export function focusEquipmentInQuery(tag, nodeType = "EQUIPMENT") {
  setFocusTag(tag, nodeType);
}

export function initQueryTab() {
  renderWelcomeHero();
  renderDemoQueriesPopover();
  syncFocusQueryGuard();

  // Left Plant Registry 2-Tab Switcher (Option 5A: Equipment | Concepts)
  document.querySelectorAll("[data-qry-rail-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-qry-rail-mode") === "concepts" ? "concepts" : "equipment";
      if (state.query.railMode === mode) return;
      state.query.railMode = mode;
      state.query.groupFilter = "";
      document.querySelectorAll("[data-qry-rail-mode]").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      populateGroupFilterDropdown();
      loadRegistryList(0);
    });
  });

  // Unit / Category inline filter dropdown
  document.getElementById("qry-group-filter")?.addEventListener("change", (e) => {
    state.query.groupFilter = e.target.value || "";
    loadRegistryList(0);
  });

  // Dedicated Demo Queries Popover Menu (Single unified source of truth — no Quick Chips duplication)
  document.getElementById("btn-demo-queries-menu")?.addEventListener("click", (e) => {
    e.stopPropagation();
    if (!state.query.focusTag) {
      showToast("Select a graph node from the OKF Plant Registry first.", "err");
      return;
    }
    const pop = document.getElementById("demo-queries-popover");
    setDemoPopoverOpen(pop?.classList.contains("hidden"));
  });

  document.addEventListener("click", (e) => {
    const wrap = document.querySelector(".wb-demo-menu-wrap");
    if (wrap && !wrap.contains(e.target)) {
      setDemoPopoverOpen(false);
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") setDemoPopoverOpen(false);
  });

  document.getElementById("qry-refresh-btn")?.addEventListener("click", () => {
    loadSpannerSummary(true);
    showToast("Refreshed Spanner Plant Registry.", "ok");
  });

  document.getElementById("qry-conflicts-toggle")?.addEventListener("click", (e) => {
    state.query.conflictsOnly = !state.query.conflictsOnly;
    e.target.classList.toggle("active", state.query.conflictsOnly);
    loadRegistryList(0);
  });

  document.getElementById("qry-search-input")?.addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query.searchQ = e.target.value.trim();
      loadRegistryList(0);
    }, 260);
  });

  document.getElementById("qry-new-session-btn")?.addEventListener("click", async () => {
    try {
      const res = await fetchJson("/api/query/session/new", { method: "POST" });
      state.query.sessionId = res.session_id;
    } catch {
      state.query.sessionId = null;
    }
    renderWelcomeHero();
  });

  document.getElementById("qry-chat-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const input = document.getElementById("qry-chat-input");
    const q = input?.value.trim();
    if (!q) return;
    if (!state.query.focusTag) {
      showToast("Select a graph node from the OKF Plant Registry before running a query.", "err");
      return;
    }
    input.value = "";
    sendQueryQuestion(q);
  });

  document.getElementById("qry-chat-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      document.getElementById("qry-chat-form")?.requestSubmit();
    }
  });

  // Right Studio Tabs (Knowledge Graph | Dossier | Dataplex & Lineage)
  document.querySelectorAll("[data-insp]").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchInspectorTab(btn.getAttribute("data-insp"));
    });
  });

  // Hop depth segmented buttons (synced with #graph-hops-select)
  document.querySelectorAll("#graph-hop-buttons [data-hop]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const hop = btn.getAttribute("data-hop") || "2";
      document.querySelectorAll("#graph-hop-buttons [data-hop]").forEach((b) =>
        b.classList.toggle("active", b === btn)
      );
      const sel = document.getElementById("graph-hops-select");
      if (sel) sel.value = hop;
      if (state.query.focusTag) loadGraph(state.query.focusTag);
    });
  });

  document.getElementById("graph-hops-select")?.addEventListener("change", () => {
    if (state.query.focusTag) loadGraph(state.query.focusTag);
  });

  // Visualization overlay segmented buttons (Topology | Flow Trace | Blast Radius)
  document.querySelectorAll("#graph-overlay-buttons [data-gmode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.query.graphOverlay = btn.getAttribute("data-gmode") || "topology";
      document.querySelectorAll("#graph-overlay-buttons [data-gmode]").forEach((b) =>
        b.classList.toggle("active", b === btn)
      );
      repaintGraph({ preserveViewport: false });
    });
  });

  // Edge filter checkboxes (instant client-side filtering across CONNECTS_TO, MONITORS_OR_TRIPS, DERIVED_FROM)
  document.querySelectorAll(".edge-filter-cb").forEach((cb) => {
    cb.addEventListener("change", () => {
      const edgeType = cb.value;
      state.query.edgeFilters[edgeType] = Boolean(cb.checked);
      repaintGraph({ preserveViewport: true });
    });
  });

  // Graph zoom/reset buttons
  document.getElementById("btn-zoom-in")?.addEventListener("click", () => adjustGraphZoom(0.2));
  document.getElementById("btn-zoom-out")?.addEventListener("click", () => adjustGraphZoom(-0.2));
  document.getElementById("btn-zoom-reset")?.addEventListener("click", () => resetGraphViewport());
}
