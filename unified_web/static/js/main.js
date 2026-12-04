/**
 * Main Bootstrapper for Unified OKF Engineering Knowledge Workbench.
 * Handles Industrial Blueprint Light/Dark theming, collapsible left rail,
 * Query-first startup, zero-reload Extractor pre-hydration, and Gemini 4 model routing.
 */

import { fetchJson } from "./api.js";
import { initExtractorTab, loadExtractorFiles } from "./extractor-tab.js";
import { initJobsDrawer, refreshJobs, triggerPipelineJob } from "./jobs-drawer.js";
import {
  focusEquipmentInQuery,
  initQueryTab,
  loadSpannerSummary,
  refreshGraphForThemeChange,
  renderPreBuiltPrompts,
} from "./query-tab.js";
import {
  getActiveModel,
  setActiveModel,
  setActiveTab,
  setTheme,
  showToast,
  state,
} from "./state.js";
import {
  initTwinTab,
  loadTwinTrains,
  refreshTwinForThemeChange,
  startTwinStream,
  stopTwinStream,
} from "./twin-tab.js";

function applyTheme(theme) {
  const resolved = setTheme(theme);
  document.documentElement.setAttribute("data-theme", resolved);
  const label = document.getElementById("theme-toggle-text");
  if (label) {
    label.textContent = resolved === "dark" ? "☀️ Light Blueprint" : "🌙 Dark Blueprint";
  }
  refreshGraphForThemeChange();
  refreshTwinForThemeChange();
}

function syncSidebarCollapseUI() {
  document.getElementById("panel-query")?.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
  document.getElementById("panel-extractor")?.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
  document.getElementById("panel-twin")?.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
}

function syncModelSelectorUI() {
  const selectEl = document.getElementById("model-select");
  const labelEl = document.getElementById("model-context-label");
  const extPill = document.getElementById("ext-chat-model-pill");
  if (!selectEl) return;

  selectEl.innerHTML = state.allowedModels
    .map((m) => `<option value="${m.id}">${m.label}</option>`)
    .join("");
  selectEl.value = getActiveModel();

  if (labelEl) {
    labelEl.textContent =
      state.activeTab === "query"
        ? "Query Model"
        : state.activeTab === "twin"
        ? "Twin Model"
        : "Extractor Model";
  }
  if (extPill) {
    extPill.textContent = state.selectedModels.extractor;
  }
}

function activateTab(tabName) {
  setActiveTab(tabName);
  const isQuery = state.activeTab === "query";
  const isExtractor = state.activeTab === "extractor";
  const isTwin = state.activeTab === "twin";

  document.getElementById("tab-btn-extractor")?.classList.toggle("active", isExtractor);
  document.getElementById("tab-btn-extractor")?.setAttribute("aria-selected", String(isExtractor));
  document.getElementById("tab-btn-query")?.classList.toggle("active", isQuery);
  document.getElementById("tab-btn-query")?.setAttribute("aria-selected", String(isQuery));
  document.getElementById("tab-btn-twin")?.classList.toggle("active", isTwin);
  document.getElementById("tab-btn-twin")?.setAttribute("aria-selected", String(isTwin));

  document.getElementById("panel-extractor")?.classList.toggle("active", isExtractor);
  document.getElementById("panel-query")?.classList.toggle("active", isQuery);
  document.getElementById("panel-twin")?.classList.toggle("active", isTwin);

  syncModelSelectorUI();
  syncSidebarCollapseUI();

  if (isExtractor && !state.extractor.initialized) {
    state.extractor.initialized = true;
    loadExtractorFiles({ append: false });
  }
  if (isQuery && !state.query.initialized) {
    state.query.initialized = true;
    loadSpannerSummary(false);
  }
  if (isTwin) {
    if (!state.twin.initialized) {
      state.twin.initialized = true;
      loadTwinTrains({ refresh: false });
    } else {
      startTwinStream();
    }
  } else {
    stopTwinStream();
  }
}

async function bootstrap() {
  // Apply persisted Light/Dark Industrial Blueprint theme immediately
  applyTheme(state.theme);

  // Wire Light/Dark Blueprint toggle
  document.getElementById("btn-theme-toggle")?.addEventListener("click", () => {
    applyTheme(state.theme === "dark" ? "light" : "dark");
  });

  // Wire collapsible left rail toggle
  document.getElementById("btn-toggle-sidebar")?.addEventListener("click", () => {
    state.sidebarCollapsed = !state.sidebarCollapsed;
    syncSidebarCollapseUI();
  });

  // Wire primary tabs
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => activateTab(btn.getAttribute("data-tab")));
  });

  // Wire model selector
  document.getElementById("model-select")?.addEventListener("change", (e) => {
    setActiveModel(e.target.value);
    syncModelSelectorUI();
    showToast(
      `Switched ${state.activeTab === "query" ? "Query" : state.activeTab === "twin" ? "Live Digital Twin" : "Extractor"} model to ${e.target.value}.`,
      "ok"
    );
  });

  initExtractorTab({
    onJumpToGraph: (tag) => {
      activateTab("query");
      focusEquipmentInQuery(tag);
    },
    onSpannerMutated: () => {
      if (state.query.initialized) loadSpannerSummary(true);
      if (state.twin.initialized) loadTwinTrains({ refresh: true });
    },
    onQuickSyncSpanner: () => {
      triggerPipelineJob("sync", { targetSubfolder: null });
    },
  });
  initQueryTab();
  initTwinTab({
    onJumpToGraph: (tag) => {
      activateTab("query");
      focusEquipmentInQuery(tag);
    },
  });
  initJobsDrawer({
    onSyncCompleted: () => {
      loadExtractorFiles({ append: false });
      if (state.query.initialized) loadSpannerSummary(true);
      if (state.twin.initialized) loadTwinTrains({ refresh: true });
    },
  });

  try {
    const [modelsRes, statusRes] = await Promise.all([
      fetchJson("/api/models"),
      fetchJson("/api/status"),
    ]);
    if (Array.isArray(modelsRes.allowed_models) && modelsRes.allowed_models.length) {
      state.allowedModels = modelsRes.allowed_models;
    }
    if (modelsRes.defaults) {
      state.defaults = modelsRes.defaults;
      if (!localStorage.getItem("okf_v2_extractor_model")) {
        state.selectedModels.extractor = modelsRes.defaults.extractor;
      }
      if (!localStorage.getItem("okf_v2_query_model")) {
        state.selectedModels.query = modelsRes.defaults.query;
      }
      if (!localStorage.getItem("okf_v2_twin_model") && modelsRes.defaults.twin) {
        state.selectedModels.twin = modelsRes.defaults.twin;
      }
    }
    state.status = statusRes;

    const metaEl = document.getElementById("topbar-project-meta");
    if (metaEl) {
      metaEl.textContent = `${statusRes.project_id} · ${statusRes.region} · ${statusRes.spanner_database}`;
    }
    const jobSub = document.getElementById("jobs-drawer-subtitle");
    if (jobSub && statusRes.pipeline_job?.job_name) {
      jobSub.textContent = `${statusRes.pipeline_job.job_name} (${statusRes.pipeline_job.backend})`;
    }
    renderPreBuiltPrompts(statusRes.pre_built_prompts || []);
  } catch (err) {
    showToast(`Status init notice: ${err.message}`, "err");
  }

  // Activate default tab (Query first) & pre-hydrate Extractor manifest cleanly in background
  activateTab(state.activeTab);
  if (!state.extractor.initialized) {
    state.extractor.initialized = true;
    loadExtractorFiles({ append: false });
  }
  refreshJobs();

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.jobs.drawerOpen) {
      refreshJobs();
    }
  });
}

bootstrap();
