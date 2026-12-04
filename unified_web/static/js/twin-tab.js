/**
 * Live Digital Twin 3rd Tab Controller (`twin-tab.js`).
 *
 * Implements SPEC-20261202-LIVE-DIGITAL-TWIN-V1:
 * - Dynamic Spanner train discovery + ISA-101 live 2D SVG schematic
 * - Shared multi-user 1 Hz SSE stream with auto-pause on hidden/inactive tab & jittered reconnect
 * - Fault scenario injection, What-If 2-hop isolation, dynamic Spanner TwinSensorRules editor
 * - Live 60s | 15m | 1h | 24h Spanner historical sparkline strip (SIMULATED vs LIVE_INGEST filter)
 * - ISA-18.2 Alarm Feed + Operator Ack + Read-Only Gemini 4 ADK RCA (Hydrogen MEDIUM -> LOW fallback)
 */

import { fetchJson, postJson } from "./api.js";
import { escapeHtml, renderMarkdown } from "./markdown.js";
import { getActiveModel, showToast, state } from "./state.js";
import { TwinSchematicCanvas, renderSensorSparkline } from "./twin-schematic.js";

let schematicCanvas = null;
let eventSource = null;
let reconnectTimer = null;
let reconnectAttempts = 0;
let onJumpToGraphCb = null;
let streamPaused = false;
let whatIfMode = false;
let activeHistoryWindow = "60s";
let activeSourceFilter = "auto"; // "auto" | "LIVE_INGEST" | "SIMULATED"
let selectedSensorId = null;
let plantSearchTimer = null;
let plantSearchQuery = "";
let plantSearchResults = [];
const liveSensorHistory = new Map(); // sensor_id -> [{value, recorded_at}]

function setText(id, text) {
  const el = document.getElementById(id);
  if (el) el.textContent = text;
}

function severityBadgeClass(sev) {
  switch (String(sev || "OK").toUpperCase()) {
    case "CRITICAL":
      return "twin-sev-crit";
    case "HIGH":
      return "twin-sev-high";
    case "WARNING":
      return "twin-sev-warn";
    case "DRIFT":
      return "twin-sev-drift";
    default:
      return "twin-sev-ok";
  }
}

function updateProvenanceBadges(dataSource, storageStatus, tier2Mode, subCount) {
  const pill = document.getElementById("twin-provenance-pill");
  if (pill) {
    const ds = String(dataSource || "SIMULATED").toUpperCase();
    pill.className = "twin-prov-pill";
    if (ds === "LIVE_INGEST") {
      pill.classList.add("is-live");
      pill.textContent = "LIVE INGEST · 30d TTL";
    } else if (ds === "STALE") {
      pill.classList.add("is-stale");
      pill.textContent = "FEED STALE · EXTERNAL SILENT";
    } else {
      pill.classList.add("is-sim");
      pill.textContent = "SIMULATED · SPANNER 24h TTL";
    }
  }
  setText(
    "twin-storage-meta",
    `${storageStatus || "SPANNER_CONNECTED"} · T2: ${tier2Mode || "SPANNER_ML_PREDICT"} · ${subCount || 1} viewer(s)`
  );
}

export function stopTwinStream() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
}

export function startTwinStream() {
  stopTwinStream();
  if (streamPaused || state.activeTab !== "twin" || document.hidden) return;
  const trainId = state.twin.trainId;
  if (!trainId) return;

  const url = `/api/twin/stream?train_id=${encodeURIComponent(trainId)}&interval_ms=1000`;
  setText("twin-stream-status", "Connecting...");

  const es = new EventSource(url);
  eventSource = es;

  es.addEventListener("tick", (ev) => {
    reconnectAttempts = 0;
    setText("twin-stream-status", "1 Hz Live");
    try {
      const tick = JSON.parse(ev.data);
      handleTick(tick);
    } catch {
      /* ignore malformed frame */
    }
  });

  es.addEventListener("reconnect", () => {
    stopTwinStream();
    reconnectTimer = setTimeout(() => startTwinStream(), 400);
  });

  es.onerror = () => {
    stopTwinStream();
    if (streamPaused || state.activeTab !== "twin" || document.hidden) return;
    reconnectAttempts += 1;
    const delayMs = Math.min(15000, 1000 * Math.pow(2, Math.min(4, reconnectAttempts - 1)) + Math.floor(Math.random() * 400));
    setText("twin-stream-status", `Reconnecting (${Math.round(delayMs / 1000)}s)...`);
    reconnectTimer = setTimeout(() => startTwinStream(), delayMs);
  };
}

function handleTick(tick) {
  state.twin.lastTick = tick;

  // Record 60s rolling sparkline history in client
  for (const s of tick.sensors || []) {
    let arr = liveSensorHistory.get(s.sensor_id);
    if (!arr) {
      arr = [];
      liveSensorHistory.set(s.sensor_id, arr);
    }
    arr.push({ value: s.value, recorded_at: s.timestamp });
    if (arr.length > 60) arr.shift();
  }

  // Sync fault scenario dropdown with shared multi-user TwinControlState
  const scenEl = document.getElementById("twin-scenario-select");
  if (scenEl && tick.active_scenario && scenEl.value !== tick.active_scenario) {
    scenEl.value = tick.active_scenario;
  }

  updateProvenanceBadges(
    tick.data_source_summary,
    tick.storage_status,
    tick.tier2_mode,
    tick.subscriber_count
  );

  schematicCanvas?.applyTick(tick);
  renderAssetHealthList();
  renderAlarmsPanel(tick.alarms || [], tick.ml_verdict);
  renderFaceplatePanel();
  if (activeHistoryWindow === "60s") {
    renderSparklineStrip();
  }
}

export async function loadTwinTrains({ refresh = false } = {}) {
  try {
    const res = await fetchJson(`/api/twin/trains?refresh=${refresh ? "true" : "false"}`);
    state.twin.trains = res.trains || [];
    const sel = document.getElementById("twin-train-select");
    if (sel) {
      const featured = state.twin.trains.filter((t) => t.is_featured);
      const units = state.twin.trains.filter((t) => !t.is_featured);
      let html = "";
      if (featured.length) {
        html += `<optgroup label="Flagship Plant Trains">`;
        html += featured
          .map((t) => `<option value="${escapeHtml(t.train_id)}">${escapeHtml(t.display_name)} (${t.equipment_count} eq · ${t.instrument_count} inst)</option>`)
          .join("");
        html += `</optgroup>`;
      }
      if (units.length) {
        html += `<optgroup label="All Spanner Plant Systems (Canonical)">`;
        html += units
          .map((t) => `<option value="${escapeHtml(t.train_id)}">${escapeHtml(t.display_name)} (${t.equipment_count} eq)</option>`)
          .join("");
        html += `</optgroup>`;
      }
      sel.innerHTML = html || `<option value="">No units in Spanner</option>`;
    }

    const nextTrain = state.twin.trainId || res.default_train_id || state.twin.trains[0]?.train_id || "";
    if (nextTrain) {
      if (sel) sel.value = nextTrain;
      await selectTwinTrain(nextTrain, { refresh });
    }
  } catch (err) {
    showToast(`Live Digital Twin load degraded: ${err.message}`, "err");
  }
}

export async function selectTwinTrain(trainId, { refresh = false } = {}) {
  if (!trainId) return;
  stopTwinStream();
  liveSensorHistory.clear();
  state.twin.trainId = trainId;
  state.twin.lastTick = null;
  selectedSensorId = null;

  try {
    const topo = await fetchJson(
      `/api/twin/topology?train_id=${encodeURIComponent(trainId)}&refresh=${refresh ? "true" : "false"}`
    );
    state.twin.topology = topo;
    const defaultAsset = topo.seed_tag || topo.nodes?.[0]?.tag || null;
    state.twin.selectedAssetTag = defaultAsset;

    setText(
      "twin-canvas-meta",
      `${topo.display_name} · ${topo.nodes?.length || 0} physical assets · ${topo.edges?.length || 0} pipes · ${topo.rules?.length || 0} Spanner rules (${topo.layout_mode})`
    );
    updateProvenanceBadges("SIMULATED", topo.storage_status, topo.tier2_mode, 1);

    schematicCanvas?.renderTopology(topo);
    schematicCanvas?.setSelectedTag(defaultAsset);
    renderAssetHealthList();
    renderAlarmsPanel(topo.active_alarms || [], null);
    renderFaceplatePanel();
    await refreshSparklineHistory();

    if (state.activeTab === "twin" && !streamPaused) {
      startTwinStream();
    }
  } catch (err) {
    showToast(`Failed to compile train '${trainId}': ${err.message}`, "err");
  }
}

function ensureTrainSelectOption(trainId, label) {
  const sel = document.getElementById("twin-train-select");
  if (!sel || !trainId) return;
  const existing = Array.from(sel.options).find((opt) => opt.value === trainId);
  if (existing) {
    sel.value = trainId;
    return;
  }
  let dynGroup = sel.querySelector("optgroup[data-dynamic-focus='true']");
  if (!dynGroup) {
    dynGroup = document.createElement("optgroup");
    dynGroup.setAttribute("label", "Focused Plant Asset");
    dynGroup.setAttribute("data-dynamic-focus", "true");
    sel.prepend(dynGroup);
  }
  dynGroup.innerHTML = `<option value="${escapeHtml(trainId)}">${escapeHtml(label || trainId)}</option>`;
  sel.value = trainId;
}

function schedulePlantWideAssetSearch(rawQuery) {
  if (plantSearchTimer) {
    clearTimeout(plantSearchTimer);
    plantSearchTimer = null;
  }
  const q = (rawQuery || "").trim();
  plantSearchQuery = q;
  if (q.length < 2) {
    plantSearchResults = [];
    renderAssetHealthList();
    return;
  }
  plantSearchTimer = setTimeout(async () => {
    try {
      const res = await fetchJson(`/api/twin/assets/search?q=${encodeURIComponent(q)}&limit=20`);
      if (plantSearchQuery !== q) return;
      plantSearchResults = res.assets || [];
      renderAssetHealthList();
    } catch {
      /* ignore transient search error; local filter still works */
    }
  }, 180);
}

function renderAssetHealthList() {
  const listEl = document.getElementById("twin-asset-list");
  if (!listEl) return;
  const topo = state.twin.topology;
  const tick = state.twin.lastTick;
  const nodes = topo?.nodes || [];

  const q = (document.getElementById("twin-asset-search")?.value || "").trim().toLowerCase();
  const filtered = nodes.filter(
    (n) => !q || n.tag.toLowerCase().includes(q) || (n.name || "").toLowerCase().includes(q) || (n.symbol_type || "").toLowerCase().includes(q)
  );
  const activeTagSet = new Set(nodes.map((n) => String(n.tag || "").toUpperCase()));
  const remoteMatches =
    q.length >= 2
      ? (plantSearchResults || []).filter((hit) => !activeTagSet.has(String(hit.tag || "").toUpperCase()))
      : [];

  if (!filtered.length && !remoteMatches.length) {
    listEl.innerHTML = `<div class="wb-empty-note">${
      q ? `No plant assets matching "${escapeHtml(q)}" in Cloud Spanner.` : "No physical assets in this train."
    }</div>`;
    return;
  }

  let html = "";
  if (q && filtered.length && remoteMatches.length) {
    html += `<div class="twin-asset-section-hdr">In Active Train (${filtered.length})</div>`;
  }
  html += filtered
    .map((n) => {
      const stInfo = tick?.assets?.[n.tag] || {};
      const sev = stInfo.isolated ? "ISOLATED" : String(stInfo.severity || "OK");
      const badgeCls = stInfo.isolated ? "twin-sev-iso" : severityBadgeClass(sev);
      const activeCls = n.tag === state.twin.selectedAssetTag ? " active" : "";
      const valStr =
        stInfo.primary_value !== null && stInfo.primary_value !== undefined
          ? `${Number(stInfo.primary_value).toFixed(1)} ${stInfo.primary_unit || ""}`
          : n.symbol_type;
      return `
        <button type="button" class="twin-asset-item${activeCls}" data-twin-asset="${escapeHtml(n.tag)}">
          <div class="twin-asset-row-top">
            <span class="twin-asset-tag">${escapeHtml(n.tag)}</span>
            <span class="twin-sev-badge ${badgeCls}">${escapeHtml(sev)}</span>
          </div>
          <div class="twin-asset-row-sub">
            <span>${escapeHtml((n.equipment_class || n.symbol_type || "").slice(0, 26))}</span>
            <span class="twin-mono-val">${escapeHtml(valStr)}</span>
          </div>
        </button>
      `;
    })
    .join("");

  if (remoteMatches.length) {
    html += `<div class="twin-asset-section-hdr">Other Spanner Plant Units · Click to Open (${remoteMatches.length})</div>`;
    html += remoteMatches
      .map((hit) => {
        const subLeft = hit.matched_instrument
          ? `Sensor ${hit.matched_instrument}`
          : (hit.equipment_class || hit.symbol_type || "").slice(0, 22);
        return `
          <button type="button" class="twin-asset-item twin-asset-remote" data-twin-jump-tag="${escapeHtml(hit.tag)}" title="Compile & open live Digital Twin centered on ${escapeHtml(hit.tag)} (${escapeHtml(hit.unit_display || '')})">
            <div class="twin-asset-row-top">
              <span class="twin-asset-tag">${escapeHtml(hit.tag)}</span>
              <span class="twin-jump-chip">↗ Open Twin</span>
            </div>
            <div class="twin-asset-row-sub">
              <span>${escapeHtml(subLeft)}</span>
              <span class="wb-xs wb-muted">${escapeHtml((hit.unit_display || "").slice(0, 24))}</span>
            </div>
          </button>
        `;
      })
      .join("");
  }

  listEl.innerHTML = html;

  listEl.querySelectorAll("[data-twin-asset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      handleAssetClick(btn.getAttribute("data-twin-asset"));
    });
  });
  listEl.querySelectorAll("[data-twin-jump-tag]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const targetTag = btn.getAttribute("data-twin-jump-tag");
      if (!targetTag) return;
      const searchEl = document.getElementById("twin-asset-search");
      if (searchEl) searchEl.value = "";
      plantSearchQuery = "";
      plantSearchResults = [];
      ensureTrainSelectOption(targetTag, `Focused Asset: ${targetTag}`);
      await selectTwinTrain(targetTag, { refresh: false });
      showToast(`Compiled Live Digital Twin centered on ${targetTag} from Cloud Spanner.`, "ok");
    });
  });
}

const SEV_PRIORITY = { CRITICAL: 4, HIGH: 3, WARNING: 2, DRIFT: 1, OK: 0 };

function pickDefaultSensorForAsset(sensors) {
  if (!sensors || !sensors.length) return null;
  let best = sensors[0];
  let bestRank = SEV_PRIORITY[String(best.severity || "OK").toUpperCase()] ?? 0;
  for (const s of sensors) {
    const r = SEV_PRIORITY[String(s.severity || "OK").toUpperCase()] ?? 0;
    if (r > bestRank) {
      best = s;
      bestRank = r;
    }
  }
  return best.sensor_id;
}

function pillDotClass(sev) {
  const s = String(sev || "OK").toUpperCase();
  if (s === "CRITICAL" || s === "HIGH") return "crit";
  if (s === "WARNING") return "warn";
  if (s === "DRIFT") return "drift";
  return "ok";
}

async function handleAssetClick(assetTag, { focusSensorId = null } = {}) {
  if (!assetTag) return;
  if (whatIfMode && !focusSensorId) {
    await triggerWhatIfIsolation(assetTag);
    return;
  }
  state.twin.selectedAssetTag = assetTag;
  selectedSensorId = focusSensorId || null;
  schematicCanvas?.setSelectedTag(assetTag);
  renderAssetHealthList();
  renderFaceplatePanel();
  await refreshSparklineHistory();
}

function getFilteredSensorsForAsset(assetTag) {
  const tick = state.twin.lastTick;
  const topo = state.twin.topology;
  const allSensors = tick?.sensors || [];
  let list = allSensors.filter((s) => s.asset_tag === assetTag);
  if (activeSourceFilter !== "auto") {
    const narrowed = list.filter((s) => s.data_source === activeSourceFilter);
    if (narrowed.length) list = narrowed;
  }
  if (!list.length && topo?.rules) {
    return topo.rules
      .filter((r) => r.asset_tag === assetTag)
      .map((r) => ({
        sensor_id: r.sensor_id,
        tag: r.tag,
        asset_tag: r.asset_tag,
        label: r.label,
        value: r.nominal,
        unit: r.unit,
        nominal: r.nominal,
        lo_lo: r.lo_lo,
        lo: r.lo,
        hi: r.hi,
        hi_hi: r.hi_hi,
        ewma: r.nominal,
        z_score: 0,
        rate_of_change: 0,
        envelope_low: r.nominal * 0.96,
        envelope_high: r.nominal * 1.04,
        severity: "OK",
        data_source: "SIMULATED",
        limit_source: r.limit_source,
        source_citation: r.source_citation,
      }));
  }
  return list;
}

function renderFaceplatePanel() {
  const el = document.getElementById("twin-faceplate-body");
  if (!el) return;
  const topo = state.twin.topology;
  const tag = state.twin.selectedAssetTag;
  const node = topo?.nodes?.find((n) => n.tag === tag);
  if (!node) {
    el.innerHTML = `<div class="wb-empty-note">Select an asset on the ISA-101 schematic to inspect its Spanner Faceplate.</div>`;
    return;
  }

  const sensors = getFilteredSensorsForAsset(tag);
  const isolated = Boolean(state.twin.lastTick?.isolated_tags?.includes(tag));
  const citations = (node.source_citations || []).map((c) => `<code>${escapeHtml(c)}</code>`).join(" · ") || "Spanner OkfKnowledgeGraph";

  const rowsHtml = sensors.length
    ? sensors
        .map((s) => {
          const limTxt = [
            s.lo !== null && s.lo !== undefined ? `LO:${s.lo}` : "",
            s.hi !== null && s.hi !== undefined ? `HI:${s.hi}` : "",
            s.hi_hi !== null && s.hi_hi !== undefined ? `HH:${s.hi_hi}` : "",
          ]
            .filter(Boolean)
            .join(" / ");
          return `
            <div class="twin-fp-sensor-card">
              <div class="twin-fp-sensor-head">
                <strong>${escapeHtml(s.tag)}</strong>
                <span class="twin-sev-badge ${severityBadgeClass(s.severity)}">${escapeHtml(s.severity)}</span>
              </div>
              <div class="twin-fp-sensor-metrics">
                <span class="twin-fp-val">${Number(s.value).toFixed(2)} ${escapeHtml(s.unit || "")}</span>
                <span class="wb-xs wb-muted">Z=${Number(s.z_score || 0).toFixed(2)}σ · ${escapeHtml(s.data_source)}</span>
              </div>
              <div class="twin-fp-sensor-foot">
                <span class="wb-xs wb-muted">${escapeHtml(limTxt || "Dynamic Rule")} · <em>${escapeHtml(s.limit_source || "CLASS_DERIVED")}</em></span>
                <button type="button" class="wb-btn wb-btn-xs wb-btn-ghost" data-edit-rule="${escapeHtml(s.sensor_id)}">Edit Limit</button>
              </div>
            </div>
          `;
        })
        .join("")
    : `<div class="wb-empty-note">Boundary / passive component (no direct sensors attached).</div>`;

  el.innerHTML = `
    <div class="twin-fp-header">
      <div>
        <div class="twin-fp-title">${escapeHtml(node.tag)} ${node.has_conflict ? '<span class="twin-sev-badge twin-sev-warn">⚠️ CONFLICT</span>' : ""}</div>
        <div class="wb-xs wb-muted">${escapeHtml(node.name)} · ${escapeHtml(node.equipment_class || node.symbol_type)}</div>
      </div>
      <div class="twin-fp-actions">
        <button type="button" class="wb-btn wb-btn-xs wb-btn-ghost" id="btn-twin-fp-isolate">
          ${isolated ? "Restore Flow" : "What-If Isolate"}
        </button>
        <button type="button" class="wb-btn wb-btn-xs wb-btn-primary" id="btn-twin-fp-jump-kg">
          ↗ Knowledge Graph
        </button>
      </div>
    </div>
    <div class="twin-fp-meta wb-xs wb-muted">Provenance: ${citations}</div>
    <div class="twin-fp-sensors">${rowsHtml}</div>
  `;

  document.getElementById("btn-twin-fp-isolate")?.addEventListener("click", () => triggerWhatIfIsolation(tag));
  document.getElementById("btn-twin-fp-jump-kg")?.addEventListener("click", () => {
    if (onJumpToGraphCb) onJumpToGraphCb(tag);
  });
  el.querySelectorAll("[data-edit-rule]").forEach((btn) => {
    btn.addEventListener("click", () => promptEditRule(btn.getAttribute("data-edit-rule")));
  });
}

async function promptEditRule(sensorId) {
  const rule = state.twin.topology?.rules?.find((r) => r.sensor_id === sensorId);
  if (!rule) return;
  const hiRaw = window.prompt(
    `Update Spanner TwinSensorRules HI warning limit for ${rule.tag} (${rule.unit || "units"}):`,
    rule.hi !== null && rule.hi !== undefined ? String(rule.hi) : ""
  );
  if (hiRaw === null || !hiRaw.trim()) return;
  const hiVal = Number(hiRaw);
  if (!Number.isFinite(hiVal)) {
    showToast("Threshold must be a valid finite number.", "err");
    return;
  }
  const hiHiRaw = window.prompt(
    `Update HI-HI critical limit for ${rule.tag} (leave blank to keep ${rule.hi_hi ?? "unchanged"}):`,
    rule.hi_hi !== null && rule.hi_hi !== undefined ? String(rule.hi_hi) : ""
  );
  const payload = { train_id: state.twin.trainId, sensor_id: sensorId, hi: hiVal };
  if (hiHiRaw !== null && hiHiRaw.trim() && Number.isFinite(Number(hiHiRaw))) {
    payload.hi_hi = Number(hiHiRaw);
  }
  try {
    const resp = await fetch("/api/twin/rules", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const updated = await resp.json();
    const idx = state.twin.topology.rules.findIndex((r) => r.sensor_id === sensorId);
    if (idx >= 0) state.twin.topology.rules[idx] = updated;
    showToast(`Saved dynamic threshold for ${rule.tag} into Spanner TwinSensorRules (OPERATOR_OVERRIDE).`, "ok");
    renderFaceplatePanel();
    renderSparklineStrip();
  } catch (err) {
    showToast(`Failed to update Spanner rule: ${err.message}`, "err");
  }
}

function renderAlarmsPanel(alarms, mlVerdict) {
  const el = document.getElementById("twin-alarms-body");
  if (!el) return;

  const badgeEl = document.getElementById("twin-alarm-count");
  const unacked = (alarms || []).filter((a) => !a.acknowledged).length;
  if (badgeEl) badgeEl.textContent = String(unacked);

  let mlHtml = "";
  if (mlVerdict) {
    const mlCls = mlVerdict.is_anomaly ? "twin-ml-banner is-alert" : "twin-ml-banner";
    mlHtml = `
      <div class="${mlCls}">
        <div class="twin-ml-head">
          <strong>Tier 2 Spanner ML.PREDICT (${escapeHtml(mlVerdict.mode)})</strong>
          <span class="twin-sev-badge ${severityBadgeClass(mlVerdict.severity)}">${escapeHtml(mlVerdict.anomaly_pattern || "NORMAL")}</span>
        </div>
        <div class="wb-xs">${escapeHtml(mlVerdict.reason || "")}</div>
      </div>
    `;
  }

  if (!alarms || !alarms.length) {
    el.innerHTML = `${mlHtml}<div class="wb-empty-note">All sensors operating within Spanner-grounded ISA-18.2 limits & statistical envelopes.</div>`;
    return;
  }

  el.innerHTML =
    mlHtml +
    alarms
      .map((a) => {
        const tierLabel =
          a.tier === "TIER_2_SPANNER_ML_PREDICT"
            ? "T2 AI (ML.PREDICT)"
            : a.tier === "TIER_2_STATISTICAL"
            ? "T2 DRIFT"
            : "T1 SPANNER LIMIT";
        return `
          <div class="twin-alarm-card${a.acknowledged ? " is-acked" : ""}" data-focus-asset="${escapeHtml(a.asset_tag)}" data-focus-sensor="${escapeHtml(a.sensor_id)}" title="Click to focus ${escapeHtml(a.asset_tag)} on schematic & trend graph">
            <div class="twin-alarm-head">
              <span class="twin-sev-badge ${severityBadgeClass(a.severity)}">${escapeHtml(a.severity)}</span>
              <span class="twin-tier-chip">${escapeHtml(tierLabel)}</span>
              <span class="twin-mono-val">${escapeHtml(a.asset_tag)} · ${escapeHtml(a.sensor_id)}</span>
            </div>
            <div class="twin-alarm-title">${escapeHtml(a.rule_name)}</div>
            <div class="wb-xs wb-muted">${escapeHtml(a.message)}</div>
            <div class="twin-alarm-foot">
              <span class="wb-xs wb-muted">${escapeHtml(a.data_source)}${a.source_citation ? ` · ${escapeHtml(a.source_citation)}` : ""}</span>
              <div class="twin-alarm-btns">
                ${
                  a.acknowledged
                    ? `<span class="wb-xs wb-muted">Ack: ${escapeHtml(a.acknowledged_by || "op")}</span>`
                    : `<button type="button" class="wb-btn wb-btn-xs wb-btn-ghost" data-ack-alarm="${escapeHtml(a.alarm_id)}" data-ack-ds="${escapeHtml(a.data_source)}">Ack</button>`
                }
                <button type="button" class="wb-btn wb-btn-xs wb-btn-primary" data-diag-alarm="${escapeHtml(a.alarm_id)}" data-diag-asset="${escapeHtml(a.asset_tag)}">✨ Diagnose</button>
              </div>
            </div>
          </div>
        `;
      })
      .join("");

  el.querySelectorAll(".twin-alarm-card[data-focus-asset]").forEach((card) => {
    card.addEventListener("click", (ev) => {
      if (ev.target.closest?.("button")) return;
      const focusAsset = card.getAttribute("data-focus-asset");
      const focusSensor = card.getAttribute("data-focus-sensor");
      if (focusAsset) {
        handleAssetClick(focusAsset, { focusSensorId: focusSensor || null });
      }
    });
  });
  el.querySelectorAll("[data-ack-alarm]").forEach((btn) => {
    btn.addEventListener("click", () =>
      acknowledgeAlarm(btn.getAttribute("data-ack-alarm"), btn.getAttribute("data-ack-ds"))
    );
  });
  el.querySelectorAll("[data-diag-alarm]").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchStudioSubtab("advisory");
      runReadOnlyAiDiagnosis({
        assetTag: btn.getAttribute("data-diag-asset"),
        alarmId: btn.getAttribute("data-diag-alarm"),
      });
    });
  });
}

async function acknowledgeAlarm(alarmId, dataSource) {
  const note = window.prompt("Optional ISA-18.2 operator acknowledgement note:", "Verified on board");
  if (note === null) return;
  try {
    await postJson(`/api/twin/alarms/${encodeURIComponent(alarmId)}/ack`, {
      train_id: state.twin.trainId,
      data_source: dataSource || "SIMULATED",
      ack_note: note,
    });
    showToast(`Alarm ${alarmId} acknowledged and audited in Spanner TwinAlarmEvents.`, "ok");
  } catch (err) {
    showToast(`Ack failed: ${err.message}`, "err");
  }
}

async function triggerWhatIfIsolation(assetTag) {
  try {
    const res = await postJson("/api/twin/what-if/isolate", {
      train_id: state.twin.trainId,
      asset_tag: assetTag,
    });
    const blastEl = document.getElementById("twin-whatif-blast-summary");
    if (blastEl) {
      const onC = (res.on_canvas_impacted || []).map((x) => `<code>${escapeHtml(x.tag)}</code>`).join(", ") || "None";
      const offC = (res.off_canvas_hop2_impacted || []).map((x) => `<code>${escapeHtml(x.tag)}</code>`).join(", ") || "None";
      const ints = (res.interlocks_impacted || []).map((x) => `<code>${escapeHtml(x.tag)}</code>`).join(", ") || "None";
      blastEl.innerHTML = `
        <div class="twin-blast-card">
          <div class="wb-xs"><strong>What-If Isolation (${escapeHtml(assetTag)}):</strong> ${res.isolated ? "ISOLATED (Flow Blocked)" : "RESTORED"}</div>
          <div class="wb-xs wb-muted"><strong>On-Canvas Impact:</strong> ${onC}</div>
          <div class="wb-xs wb-muted"><strong>Off-Canvas Hop-2 Impact:</strong> ${offC}</div>
          <div class="wb-xs wb-muted"><strong>Safety Interlocks:</strong> ${ints}</div>
        </div>
      `;
    }
    showToast(
      res.isolated
        ? `What-If Isolated ${assetTag} — Spanner 2-hop blast radius computed.`
        : `Restored ${assetTag} to normal flow.`,
      "info"
    );
  } catch (err) {
    showToast(`What-If Isolation failed: ${err.message}`, "err");
  }
}

async function refreshSparklineHistory() {
  const sensors = getFilteredSensorsForAsset(state.twin.selectedAssetTag);
  if (!selectedSensorId || !sensors.some((s) => s.sensor_id === selectedSensorId)) {
    selectedSensorId = pickDefaultSensorForAsset(sensors);
  }
  renderSparklineSensorPills(sensors);

  if (!selectedSensorId || activeHistoryWindow === "60s") {
    renderSparklineStrip();
    return;
  }
  const ds =
    activeSourceFilter === "LIVE_INGEST"
      ? "LIVE_INGEST"
      : activeSourceFilter === "SIMULATED"
      ? "SIMULATED"
      : state.twin.lastTick?.data_source_summary === "LIVE_INGEST"
      ? "LIVE_INGEST"
      : "SIMULATED";
  try {
    const res = await fetchJson(
      `/api/twin/history?train_id=${encodeURIComponent(state.twin.trainId)}&sensor_id=${encodeURIComponent(selectedSensorId)}&window=${encodeURIComponent(activeHistoryWindow)}&data_source=${encodeURIComponent(ds)}`
    );
    renderSparklineStrip(res.points || []);
  } catch {
    renderSparklineStrip();
  }
}

function renderSparklineSensorPills(sensors) {
  const badgeEl = document.getElementById("twin-sparkline-asset-badge");
  const node = state.twin.topology?.nodes?.find((n) => n.tag === state.twin.selectedAssetTag);
  if (badgeEl) {
    if (node) {
      const cls = node.equipment_class || node.symbol_type || "Asset";
      badgeEl.textContent = `${node.tag} (${cls}) · ${(sensors || []).length} sensor${(sensors || []).length === 1 ? "" : "s"}`;
    } else {
      badgeEl.textContent = "No Equipment Selected";
    }
  }
  const pillsEl = document.getElementById("twin-sparkline-pills");
  if (!pillsEl) return;
  pillsEl.innerHTML = (sensors || [])
    .map(
      (s) => `
      <button type="button" class="twin-pill-btn${s.sensor_id === selectedSensorId ? " active" : ""}" data-spark-sid="${escapeHtml(s.sensor_id)}" title="${escapeHtml(s.tag)}: ${Number(s.value).toFixed(2)} ${escapeHtml(s.unit || "")} (${escapeHtml(s.severity || "OK")})">
        <i class="twin-pill-dot ${pillDotClass(s.severity)}"></i>${escapeHtml(s.tag)}
      </button>
    `
    )
    .join("");
  pillsEl.querySelectorAll("[data-spark-sid]").forEach((btn) => {
    btn.addEventListener("click", () => {
      selectedSensorId = btn.getAttribute("data-spark-sid");
      refreshSparklineHistory();
    });
  });
}

function renderSparklineStrip(overridePoints = null) {
  const svgEl = document.getElementById("twin-sparkline-svg");
  const sensors = getFilteredSensorsForAsset(state.twin.selectedAssetTag);
  if (!selectedSensorId && sensors.length) {
    selectedSensorId = pickDefaultSensorForAsset(sensors);
  }
  renderSparklineSensorPills(sensors);
  const latest = sensors.find((s) => s.sensor_id === selectedSensorId) || sensors[0];
  const rule = state.twin.topology?.rules?.find((r) => r.sensor_id === latest?.sensor_id);
  const pts = overridePoints || (latest ? liveSensorHistory.get(latest.sensor_id) || [{ value: latest.value }] : []);

  if (latest) {
    setText(
      "twin-sparkline-title",
      `${latest.tag} (${latest.asset_tag}) · ${Number(latest.value).toFixed(2)} ${latest.unit || ""} · Z=${Number(latest.z_score || 0).toFixed(2)}σ · EWMA=${Number(latest.ewma || latest.value).toFixed(2)}`
    );
  } else {
    setText("twin-sparkline-title", "Select an equipment node to view ±2σ live trend envelope");
  }
  renderSensorSparkline(svgEl, pts, rule, latest);
}

async function runReadOnlyAiDiagnosis({ assetTag = "", alarmId = "" } = {}) {
  const outEl = document.getElementById("twin-advisory-output");
  const statusEl = document.getElementById("twin-advisory-status");
  if (!outEl) return;

  const modelId = getActiveModel() || "gemini-4-hydrogen";
  const customQ = (document.getElementById("twin-advisory-question")?.value || "").trim();
  const focusAsset = assetTag || state.twin.selectedAssetTag || "";

  outEl.innerHTML = `<div class="wb-muted wb-xs">Streaming grounded Spanner Graph-RAG diagnosis (${escapeHtml(modelId)})...</div>`;
  if (statusEl) statusEl.textContent = `Running ${modelId} (MEDIUM → LOW fallback)...`;

  try {
    const resp = await fetch("/api/twin/diagnose/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        train_id: state.twin.trainId,
        asset_tag: focusAsset,
        alarm_id: alarmId,
        model: modelId,
        question: customQ,
      }),
    });
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({ detail: `HTTP ${resp.status}` }));
      throw new Error(errData.detail || `HTTP ${resp.status}`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let accText = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() || "";
      for (const frame of frames) {
        let evName = "message";
        let dataStr = "";
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) evName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        let parsed = null;
        try {
          parsed = JSON.parse(dataStr);
        } catch {
          continue;
        }
        if (evName === "token" && parsed.text) {
          accText += parsed.text;
          outEl.innerHTML = renderMarkdown(accText);
        } else if (evName === "fallback") {
          if (statusEl) {
            statusEl.textContent = `Failover: ${parsed.to_model} (${parsed.thinking_level})`;
          }
        } else if (evName === "error") {
          outEl.innerHTML = `<div class="wb-alert wb-alert-err">${escapeHtml(parsed.detail || "Diagnosis degraded.")}</div>`;
          if (statusEl) statusEl.textContent = "Degraded";
        } else if (evName === "done") {
          if (statusEl) {
            statusEl.textContent = `Completed · ${parsed.model} (${parsed.thinking_level}) · READ-ONLY ADVISORY`;
          }
        }
      }
    }
  } catch (err) {
    outEl.innerHTML = `<div class="wb-alert wb-alert-err">${escapeHtml(err.message)}</div>`;
    if (statusEl) statusEl.textContent = "Error / Cooldown";
  }
}

function switchStudioSubtab(subtab) {
  document.querySelectorAll("[data-twin-studio-tab]").forEach((btn) => {
    const active = btn.getAttribute("data-twin-studio-tab") === subtab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll("[data-twin-studio-panel]").forEach((panel) => {
    panel.classList.toggle("active", panel.getAttribute("data-twin-studio-panel") === subtab);
  });
}

export function refreshTwinForThemeChange() {
  if (state.twin.topology && schematicCanvas) {
    schematicCanvas.renderTopology(state.twin.topology);
    schematicCanvas.setSelectedTag(state.twin.selectedAssetTag);
    if (state.twin.lastTick) schematicCanvas.applyTick(state.twin.lastTick);
    renderSparklineStrip();
  }
}

export function initTwinTab({ onJumpToGraph } = {}) {
  onJumpToGraphCb = onJumpToGraph || null;
  const svgEl = document.getElementById("twin-schematic-svg");
  schematicCanvas = new TwinSchematicCanvas(svgEl, {
    onSelectAsset: (tag) => handleAssetClick(tag),
  });

  document.getElementById("twin-train-select")?.addEventListener("change", (e) => {
    selectTwinTrain(e.target.value, { refresh: false });
  });
  document.getElementById("twin-refresh-btn")?.addEventListener("click", () => {
    loadTwinTrains({ refresh: true });
  });
  document.getElementById("twin-asset-search")?.addEventListener("input", (e) => {
    renderAssetHealthList();
    schedulePlantWideAssetSearch(e.target.value);
  });

  document.getElementById("twin-btn-play-pause")?.addEventListener("click", (e) => {
    streamPaused = !streamPaused;
    e.currentTarget.textContent = streamPaused ? "▶ Resume" : "⏸ Pause";
    if (streamPaused) {
      stopTwinStream();
      setText("twin-stream-status", "Paused");
    } else {
      startTwinStream();
    }
  });

  document.getElementById("twin-scenario-select")?.addEventListener("change", async (e) => {
    const scenario = e.target.value;
    if (!state.twin.trainId) return;
    try {
      await postJson("/api/twin/scenario", {
        train_id: state.twin.trainId,
        scenario,
        intensity: 0.85,
      });
      showToast(`Shared simulation scenario switched to: ${scenario.replace(/_/g, " ")}.`, "info");
    } catch (err) {
      showToast(`Scenario update failed: ${err.message}`, "err");
    }
  });

  document.getElementById("twin-btn-reset-nominal")?.addEventListener("click", async () => {
    if (!state.twin.trainId) return;
    try {
      await postJson("/api/twin/scenario", {
        train_id: state.twin.trainId,
        scenario: "normal",
        intensity: 0.75,
      });
      const scenEl = document.getElementById("twin-scenario-select");
      if (scenEl) scenEl.value = "normal";
      const blastEl = document.getElementById("twin-whatif-blast-summary");
      if (blastEl) blastEl.innerHTML = "";
      showToast("Reset train to nominal healthy baseline.", "ok");
    } catch (err) {
      showToast(`Reset failed: ${err.message}`, "err");
    }
  });

  document.getElementById("twin-btn-whatif-mode")?.addEventListener("click", (e) => {
    whatIfMode = !whatIfMode;
    e.currentTarget.classList.toggle("active", whatIfMode);
    showToast(
      whatIfMode
        ? "What-If Isolation Mode ON: click any equipment on the schematic to simulate isolating it."
        : "What-If Isolation Mode OFF: clicking equipment inspects its Faceplate.",
      "info"
    );
  });

  document.getElementById("twin-source-filter")?.addEventListener("change", (e) => {
    activeSourceFilter = e.target.value;
    renderFaceplatePanel();
    refreshSparklineHistory();
  });

  document.querySelectorAll("[data-twin-window]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeHistoryWindow = btn.getAttribute("data-twin-window") || "60s";
      document.querySelectorAll("[data-twin-window]").forEach((b) =>
        b.classList.toggle("active", b.getAttribute("data-twin-window") === activeHistoryWindow)
      );
      refreshSparklineHistory();
    });
  });

  document.querySelectorAll("[data-twin-studio-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchStudioSubtab(btn.getAttribute("data-twin-studio-tab")));
  });

  document.getElementById("twin-btn-run-diagnose")?.addEventListener("click", () => {
    runReadOnlyAiDiagnosis({ assetTag: state.twin.selectedAssetTag || "" });
  });

  document.getElementById("twin-zoom-in")?.addEventListener("click", () => schematicCanvas?.setZoom(schematicCanvas.zoom * 1.18));
  document.getElementById("twin-zoom-out")?.addEventListener("click", () => schematicCanvas?.setZoom(schematicCanvas.zoom * 0.85));
  document.getElementById("twin-zoom-reset")?.addEventListener("click", () => schematicCanvas?.resetView());

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopTwinStream();
    } else if (state.activeTab === "twin" && !streamPaused) {
      startTwinStream();
    }
  });
  window.addEventListener("beforeunload", () => stopTwinStream());
}
