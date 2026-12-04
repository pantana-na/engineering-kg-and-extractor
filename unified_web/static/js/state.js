/**
 * Centralized UI state store with per-tab Gemini 4 model persistence,
 * Light/Dark Industrial Blueprint theme state, and Query-first startup default.
 */

const STORAGE_KEYS = {
  extractorModel: "okf_v2_extractor_model",
  queryModel: "okf_v2_query_model",
  twinModel: "okf_v2_twin_model",
  activeTab: "okf_v2_active_tab",
  theme: "okf_workbench_theme",
};

export function normalizeTab(value) {
  return value === "extractor" || value === "twin" ? value : "query";
}

export function normalizeTheme(value) {
  return value === "dark" ? "dark" : "light";
}

function safeGetStorage(key) {
  try {
    return typeof localStorage !== "undefined" ? localStorage.getItem(key) : null;
  } catch {
    return null;
  }
}

function safeSetStorage(key, value) {
  try {
    if (typeof localStorage !== "undefined") {
      localStorage.setItem(key, value);
    }
  } catch {
    /* ignore quota/privacy errors */
  }
}

export const state = {
  // Default startup tab is Knowledge Graph & Query (unless user previously switched)
  activeTab: normalizeTab(safeGetStorage(STORAGE_KEYS.activeTab)),
  theme: normalizeTheme(safeGetStorage(STORAGE_KEYS.theme)),
  sidebarCollapsed: false,
  allowedModels: [
    { id: "gemini-4-carbon", label: "Gemini 4 Carbon" },
    { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen" },
    { id: "gemini-4-argon", label: "Gemini 4 Argon" },
    { id: "gemini-4-neon", label: "Gemini 4 Neon" },
  ],
  defaults: {
    extractor: "gemini-4-carbon",
    query: "gemini-4-hydrogen",
    twin: "gemini-4-hydrogen",
  },
  selectedModels: {
    extractor: safeGetStorage(STORAGE_KEYS.extractorModel) || "gemini-4-carbon",
    query: safeGetStorage(STORAGE_KEYS.queryModel) || "gemini-4-hydrogen",
    twin: safeGetStorage(STORAGE_KEYS.twinModel) || "gemini-4-hydrogen",
  },
  status: null,
  extractor: {
    initialized: false,
    kind: "raw", // "raw" | "okf"
    q: "",
    subfolder: "",
    category: "",
    conflictsOnly: false,
    limit: 50,
    offset: 0,
    hasMore: false,
    syncVersion: "",
    items: [],
    selectedItem: null,
    rawSubfolders: {},
    okfCategories: {},
    isRunning: false,
    activeJobMeta: null,
    showOkfSources: true,
  },
  query: {
    initialized: false,
    sessionId: null,
    focusTag: null,
    focusNodeType: null,
    railMode: "equipment", // "equipment" | "concepts"
    groupFilter: "",       // unit (in equipment mode) or category (in concepts mode)
    conflictsOnly: false,
    searchQ: "",
    summary: null,
    inspectorTab: "graph",
    catalogLoaded: false,
    lastCatalogFocus: "__init__",
    defaultPrompts: [],
    graphData: null,
    graphOverlay: "topology", // "topology" | "flow" | "blast"
    edgeFilters: {
      CONNECTS_TO: true,
      MONITORS_OR_TRIPS: true,
      DERIVED_FROM: true,
      LINKS_TO_CONCEPT: true,
    },
    selectedGraphNode: null,
  },
  twin: {
    initialized: false,
    trains: [],
    trainId: "",
    topology: null,
    selectedAssetTag: null,
    lastTick: null,
  },
  jobs: {
    drawerOpen: false,
    items: [],
    pollTimer: null,
  },
};

export function setTheme(theme) {
  state.theme = normalizeTheme(theme);
  safeSetStorage(STORAGE_KEYS.theme, state.theme);
  return state.theme;
}

export function setActiveTab(tab) {
  state.activeTab = normalizeTab(tab);
  safeSetStorage(STORAGE_KEYS.activeTab, state.activeTab);
}

export function getActiveModel() {
  return state.selectedModels[state.activeTab] || state.defaults[state.activeTab];
}

export function setActiveModel(modelId) {
  const validIds = new Set(state.allowedModels.map((m) => m.id));
  if (!validIds.has(modelId)) return;
  state.selectedModels[state.activeTab] = modelId;
  const key =
    state.activeTab === "query"
      ? STORAGE_KEYS.queryModel
      : state.activeTab === "twin"
      ? STORAGE_KEYS.twinModel
      : STORAGE_KEYS.extractorModel;
  safeSetStorage(key, modelId);
}

export function showToast(message, variant = "info") {
  const container = document.getElementById("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `wb-toast ${variant}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}
