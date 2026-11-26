// Wiring: WebSockets, feed, filtering, topology and the lifecycle controls.

import { connectSocket, createContainer, destroyContainer, openCaptureSocket, resetDemo } from "./api.js";
import { activeFilterCount, emptyFilter, Feed, isFilterActive } from "./feed.js";
import { Inspector } from "./inspector.js";
import { Topology } from "./topology.js";

const statusEl = document.getElementById("probe");
const countEl = document.getElementById("container-count");
const noticeEl = document.getElementById("notice");
const destroyBtn = document.getElementById("btn-destroy");
const createBtn = document.getElementById("btn-create");
const resetBtn = document.getElementById("btn-reset");
const templateSelect = document.getElementById("template");

const filterToggleBtn = document.getElementById("filter-toggle");
const filterBadgeEl = document.getElementById("filter-badge");
const filterMenu = document.getElementById("filter-menu");
const filterCategoryChips = [...document.querySelectorAll("#filter-categories .filter-chip")];
const filterContainerSelect = document.getElementById("filter-container");
const filterSearchInput = document.getElementById("filter-search");
const filterActionBtn = document.getElementById("filter-action");

const socketState = { events: false, traffic: false };

function setSocketState(name, up) {
  socketState[name] = up;
  const healthy = socketState.events && socketState.traffic;
  statusEl.classList.toggle("is-down", !healthy);
}

function notice(text) {
  noticeEl.textContent = text || "";
  if (text) setTimeout(() => { if (noticeEl.textContent === text) noticeEl.textContent = ""; }, 4000);
}

let captureHandle = null;
let inspectedKey = null;
let activeFilter = emptyFilter();
let filterOpen = false;

function stopInspection() {
  if (captureHandle) {
    captureHandle.close();
    captureHandle = null;
  }
  inspectedKey = null;
  topology.setInspected(null);
  inspector.close();
}

function startInspection(link) {
  if (inspectedKey === link.key) {
    stopInspection();
    return;
  }
  closeFilterMenu();
  if (captureHandle) {
    captureHandle.close();
    captureHandle = null;
  }
  inspectedKey = link.key;
  topology.setInspected(link.key);
  const label = topology.labelFor(link.src) + " -> " +
    topology.labelFor(link.dst) + ":" + link.port;
  inspector.open(label);
  const currentKey = link.key;
  captureHandle = openCaptureSocket(link, {
    onMessage: (msg) => {
      if (inspectedKey !== currentKey) return;
      if (msg.type === "started") {
        inspector.setFlow(msg.src_name + " -> " + msg.dst_name + ":" + msg.port);
      } else if (msg.type === "packet") {
        inspector.add(msg);
      } else if (msg.type === "ended") {
        captureHandle = null;
        inspector.setState("ended");
      } else if (msg.type === "error") {
        captureHandle = null;
        inspector.setState("ended", msg.error || "capture failed");
      }
    },
    onClose: () => {
      if (inspectedKey !== currentKey) return;
      captureHandle = null;
      inspector.setState("ended");
    },
  });
}

const topology = new Topology({
  stage: document.getElementById("stage"),
  cards: document.getElementById("cards"),
  links: document.getElementById("links"),
  packets: document.getElementById("packets"),
  ebpf: document.getElementById("ebpf"),
  sources: document.getElementById("sources"),
  onSelect: (id) => {
    const container = id ? topology.selectedContainer() : null;
    destroyBtn.disabled = !container || container.role === "internet";
  },
  onInspectLink: startInspection,
});

const feed = new Feed(document.getElementById("feed"));

const inspector = new Inspector({
  sidebar: document.getElementById("sidebar"),
  view: document.getElementById("inspector"),
  flow: document.getElementById("inspector-flow"),
  status: document.getElementById("inspector-status"),
  errorEl: document.getElementById("inspector-error"),
  list: document.getElementById("packet-list"),
  emptyEl: document.getElementById("packet-empty"),
  plumbingToggle: document.getElementById("inspector-plumbing"),
  backBtn: document.getElementById("inspector-back"),
  onClose: stopInspection,
});

// --- feed & stage filter dropdown -------------------------------------------

function syncContainerFilterOptions() {
  const preserve = filterOpen ? filterContainerSelect.value : activeFilter.containerId;
  const allOption = filterContainerSelect.firstElementChild;
  const list = topology.containers();
  const options = [allOption];
  const present = new Set();
  for (const item of list) {
    present.add(item.id);
    const opt = document.createElement("option");
    opt.value = item.id;
    opt.textContent = item.label;
    options.push(opt);
  }
  // Keep a deleted container selectable while it remains the active filter.
  if (activeFilter.containerId && !present.has(activeFilter.containerId)) {
    const opt = document.createElement("option");
    opt.value = activeFilter.containerId;
    opt.textContent = activeFilter.containerName || activeFilter.containerId;
    options.push(opt);
  }
  filterContainerSelect.replaceChildren(...options);
  filterContainerSelect.value =
    (preserve && (present.has(preserve) || preserve === activeFilter.containerId))
      ? preserve
      : "";
}

function readDraftFilter() {
  const categories = new Set();
  for (const chip of filterCategoryChips) {
    if (chip.classList.contains("is-selected")) {
      categories.add(chip.dataset.category);
    }
  }
  const containerId = filterContainerSelect.value;
  const containerName = containerId
    ? (filterContainerSelect.selectedOptions[0]?.textContent || topology.labelFor(containerId))
    : "";
  const query = filterSearchInput.value.trim().toLowerCase();
  return { categories, containerId, containerName, query };
}

function filtersEqual(a, b) {
  if (a.containerId !== b.containerId || a.query !== b.query) return false;
  if (a.categories.size !== b.categories.size) return false;
  for (const cat of a.categories) {
    if (!b.categories.has(cat)) return false;
  }
  return true;
}

function updateFilterActionButton() {
  const disableMode = isFilterActive(activeFilter) &&
    filtersEqual(readDraftFilter(), activeFilter);
  filterActionBtn.dataset.mode = disableMode ? "disable" : "apply";
  filterActionBtn.classList.toggle("primary", !disableMode);
}

function syncDraftFromActive() {
  for (const chip of filterCategoryChips) {
    const selected = activeFilter.categories.has(chip.dataset.category);
    chip.classList.toggle("is-selected", selected);
    chip.setAttribute("aria-pressed", String(selected));
  }
  filterContainerSelect.value = activeFilter.containerId;
  filterSearchInput.value = activeFilter.query;
  updateFilterActionButton();
}

function openFilterMenu() {
  syncContainerFilterOptions();
  syncDraftFromActive();
  filterOpen = true;
  filterMenu.hidden = false;
  filterToggleBtn.classList.add("is-open");
  filterToggleBtn.setAttribute("aria-expanded", "true");
}

function closeFilterMenu() {
  if (!filterOpen) return;
  filterOpen = false;
  filterMenu.hidden = true;
  filterToggleBtn.classList.remove("is-open");
  filterToggleBtn.setAttribute("aria-expanded", "false");
}

function applyFilter(nextFilter) {
  activeFilter = nextFilter;
  const active = isFilterActive(activeFilter);
  const count = activeFilterCount(activeFilter);
  filterToggleBtn.classList.toggle("is-active", active);
  filterBadgeEl.hidden = !active;
  filterBadgeEl.textContent = active ? String(count) : "";
  feed.setFilter(activeFilter);
  topology.setFilter(activeFilter, feed.matchedContainerRefs());
  syncContainerFilterOptions();
  syncDraftFromActive();
}

filterToggleBtn.addEventListener("click", (event) => {
  event.stopPropagation();
  if (filterOpen) closeFilterMenu();
  else openFilterMenu();
});

for (const chip of filterCategoryChips) {
  chip.addEventListener("click", () => {
    const next = !chip.classList.contains("is-selected");
    chip.classList.toggle("is-selected", next);
    chip.setAttribute("aria-pressed", String(next));
    updateFilterActionButton();
  });
}

filterContainerSelect.addEventListener("change", updateFilterActionButton);
filterSearchInput.addEventListener("input", updateFilterActionButton);

filterMenu.addEventListener("submit", (event) => {
  event.preventDefault();
  if (filterActionBtn.dataset.mode === "disable") {
    applyFilter(emptyFilter());
    return;
  }
  applyFilter(readDraftFilter());
});

document.addEventListener("click", (event) => {
  if (!filterOpen) return;
  if (filterMenu.contains(event.target) || filterToggleBtn.contains(event.target)) return;
  closeFilterMenu();
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (filterOpen) {
    closeFilterMenu();
    return;
  }
  if (inspectedKey) stopInspection();
});

// --- WebSocket wiring -------------------------------------------------------

function updateCount() {
  countEl.textContent = String(topology.count());
}

function handleEventMessage(message) {
  if (message.type === "snapshot") {
    topology.reconcile(message.containers || []);
    feed.replace(message.events || []);
    topology.setFilter(activeFilter, feed.matchedContainerRefs());
    syncContainerFilterOptions();
    updateCount();
    return;
  }
  if (message.type === "container_create") {
    topology.upsert(message.container, { animate: true });
    syncContainerFilterOptions();
    updateCount();
    return;
  }
  if (message.type === "container_delete") {
    topology.remove(message.container.id, { animate: true });
    syncContainerFilterOptions();
    updateCount();
    return;
  }
  if (message.type === "ebpf") {
    const matched = feed.add(message);
    if (matched && activeFilter.query && !activeFilter.containerId) {
      topology.updateMatchedRefs(feed.matchedContainerRefs());
    }
    // create/delete comets are driven by container_create / container_delete
    if (message.category !== "create" && message.category !== "delete") {
      topology.pulse(message.category, message.container_id, message);
    }
  }
}

function handleTrafficMessage(message) {
  if (message.type === "snapshot") {
    topology.resetLinks();
    for (const link of message.links || []) topology.onConnect(link);
    topology.applyFilterStyles();
    return;
  }
  if (message.type === "connect") topology.onConnect(message);
  else if (message.type === "packet") topology.onPacket(message);
  else if (message.type === "disconnect") topology.onDisconnect(message);
}

connectSocket("/events", {
  onStatus: (up) => setSocketState("events", up),
  onMessage: handleEventMessage,
});

connectSocket("/traffic", {
  onStatus: (up) => setSocketState("traffic", up),
  onMessage: handleTrafficMessage,
});

createBtn.addEventListener("click", async () => {
  createBtn.disabled = true;
  notice("");
  const result = await createContainer(templateSelect.value);
  createBtn.disabled = false;
  if (!result.ok) notice(result.payload?.error || "create failed");
});

destroyBtn.addEventListener("click", async () => {
  const container = topology.selectedContainer();
  if (!container) return;
  destroyBtn.disabled = true;
  const result = await destroyContainer(container.id);
  if (!result.ok && result.status !== 404) notice(result.payload?.error || "delete failed");
});

resetBtn.addEventListener("click", async () => {
  resetBtn.disabled = true;
  const result = await resetDemo();
  resetBtn.disabled = false;
  if (!result.ok) notice(result.payload?.error || "reset failed");
});
