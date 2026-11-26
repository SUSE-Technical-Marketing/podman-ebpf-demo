// Rolling eBPF feed and client-side event filtering. Dynamic text always uses textContent.

const MAX_ITEMS = 120;
const MAX_BUFFER = 250;

export function emptyFilter() {
  return { categories: new Set(), containerId: "", containerName: "", query: "" };
}

export function isFilterActive(filter) {
  return Boolean(
    filter && (filter.categories.size > 0 || filter.containerId || filter.query),
  );
}

export function activeFilterCount(filter) {
  if (!filter) return 0;
  return filter.categories.size +
    (filter.containerId ? 1 : 0) +
    (filter.query ? 1 : 0);
}

export function matchesEvent(entry, filter) {
  if (!entry || entry.type !== "ebpf") return false;
  if (!isFilterActive(filter)) return true;
  if (filter.categories.size > 0 && !filter.categories.has(entry.category)) {
    return false;
  }
  if (filter.containerId) {
    const byId = entry.container_id === filter.containerId;
    const byEnd = Boolean(filter.containerName) &&
      (entry.src === filter.containerName || entry.dst === filter.containerName);
    if (!byId && !byEnd) return false;
  }
  if (filter.query) {
    const haystack = [
      entry.container_name,
      entry.meta,
      entry.src,
      entry.dst,
      entry.port != null ? String(entry.port) : "",
      entry.probe_label?.primary,
      entry.probe_label?.secondary,
    ].filter(Boolean).join(" ").toLowerCase();
    if (!haystack.includes(filter.query)) return false;
  }
  return true;
}

export function renderDual(el, label) {
  el.replaceChildren();
  el.append(document.createTextNode(label.primary || ""));
  if (label.secondary) {
    el.append(document.createTextNode(" "));
    const secondary = document.createElement("span");
    secondary.className = "i18n-secondary";
    secondary.lang = label.lang;
    secondary.textContent = label.secondary;
    el.append(secondary);
  }
}

export class Feed {
  constructor(list) {
    this.list = list;
    this.emptyEl = list.querySelector("#feed-empty") || list.querySelector(".feed-empty");
    this.emptyFilteredEl = list.querySelector("#feed-empty-filtered");
    this.entries = []; // newest-first ring buffer so rare events survive filtering
    this.items = []; // newest-first rendered .feed-item nodes
    this.filter = emptyFilter();
    this.updateEmpty();
  }

  add(entry) {
    if (!entry || entry.type !== "ebpf") return false;
    this.entries.unshift(entry);
    if (this.entries.length > MAX_BUFFER) this.entries.length = MAX_BUFFER;
    const matched = matchesEvent(entry, this.filter);
    if (matched) {
      const node = this.buildItem(entry);
      this.list.prepend(node);
      this.items.unshift(node);
      while (this.items.length > MAX_ITEMS) {
        this.items.pop()?.remove();
      }
    }
    this.updateEmpty();
    return matched;
  }

  replace(entries) {
    this.entries = (entries || [])
      .filter((entry) => entry && entry.type === "ebpf")
      .reverse()
      .slice(0, MAX_BUFFER);
    this.rerender();
  }

  setFilter(filter) {
    this.filter = filter || emptyFilter();
    this.rerender();
  }

  matchedContainerRefs() {
    const ids = new Set();
    const names = new Set();
    for (const entry of this.entries) {
      if (!matchesEvent(entry, this.filter)) continue;
      if (entry.container_id) ids.add(entry.container_id);
      if (entry.src) names.add(entry.src);
      if (entry.dst) names.add(entry.dst);
    }
    return { ids, names };
  }

  rerender() {
    for (const node of this.items) node.remove();
    this.items = [];
    const fragment = document.createDocumentFragment();
    for (const entry of this.entries) {
      if (!matchesEvent(entry, this.filter)) continue;
      const node = this.buildItem(entry);
      this.items.push(node);
      fragment.append(node);
      if (this.items.length >= MAX_ITEMS) break;
    }
    this.list.prepend(fragment);
    this.updateEmpty();
  }

  buildItem(entry) {
    const item = document.createElement("li");
    item.className = "feed-item";
    item.dataset.category = entry.category;

    const probe = document.createElement("span");
    probe.className = "probe";
    renderDual(probe, entry.probe_label);

    const target = document.createElement("span");
    target.className = "target";
    target.textContent = entry.container_name || "";

    const meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = describe(entry);

    const ts = document.createElement("span");
    ts.className = "ts";
    ts.textContent = new Date((entry.ts || 0) * 1000).toLocaleTimeString();

    item.append(probe, target, meta, ts);
    return item;
  }

  updateEmpty() {
    const hasVisible = this.items.length > 0;
    const filtered = isFilterActive(this.filter);
    if (this.emptyEl) {
      this.emptyEl.hidden = hasVisible || (filtered && this.entries.length > 0);
    }
    if (this.emptyFilteredEl) {
      this.emptyFilteredEl.hidden = hasVisible || !filtered || this.entries.length === 0;
    }
  }
}

function describe(entry) {
  if (entry.src && entry.dst) {
    return entry.src + " -> " + entry.dst + (entry.port ? ":" + entry.port : "");
  }
  return entry.meta || "";
}
