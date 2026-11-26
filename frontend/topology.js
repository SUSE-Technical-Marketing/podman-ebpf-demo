// Container cards, TCP arrows, packet dots and eBPF comets.

import { emptyFilter, isFilterActive, matchesEvent, renderDual } from "./feed.js";

const CARD_W = 180;
const CARD_H = 96;
const GAP = 24; // minimum horizontal space between cards
const GAP_MAX = 96; // never spread the grid across the whole stage
const ROW_BASE = 112; // card height plus slack for wrapped bilingual role labels
const ROW_GAP_MIN = 56;
const ROW_GAP_MAX = 104;
const PAD = 12;
const TOP_PAD = 24;
const BOTTOM_INSET = 72; // keep cards clear of the sources bar
const COLORS = {
  openat: "#30ba78",
  create: "#fe7c3f",
  exec: "#192072",
  tcp: "#2453ff",
  close: "#1f7a4f",
  delete: "#c2491a",
  link: "#30ba78",
};
// Role icons from Google Material Symbols Outlined (Apache License 2.0):
// https://github.com/google/material-design-icons
// Icons: public, bolt, alt_route, layers, database, settings (viewBox 0 -960 960 960).
const ROLE_ICONS = {
  internet: "M480-80q-83 0-156-31.5T197-197q-54-54-85.5-127T80-480q0-83 31.5-156T197-763q54-54 127-85.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 83-31.5 156T763-197q-54 54-127 85.5T480-80Zm-40-82v-78q-33 0-56.5-23.5T360-320v-40L168-552q-3 18-5.5 36t-2.5 36q0 121 79.5 212T440-162Zm276-102q20-22 36-47.5t26.5-53q10.5-27.5 16-56.5t5.5-59q0-98-54.5-179T600-776v16q0 33-23.5 56.5T520-680h-80v80q0 17-11.5 28.5T400-560h-80v80h240q17 0 28.5 11.5T600-440v120h40q26 0 47 15.5t29 40.5Z",
  "traffic-gen": "m422-232 207-248H469l29-227-185 267h139l-30 208ZM320-80l40-280H160l360-520h80l-40 320h240L400-80h-80Zm151-390Z",
  "load-gen": "m422-232 207-248H469l29-227-185 267h139l-30 208ZM320-80l40-280H160l360-520h80l-40 320h240L400-80h-80Zm151-390Z",
  "api-gateway": "M440-80v-200q0-56-17-83t-45-53l57-57q12 11 23 23.5t22 26.5q14-19 28.5-33.5T538-485q38-35 69-81t33-161l-63 63-57-56 160-160 160 160-56 56-64-63q-2 143-44 203.5T592-425q-32 29-52 56.5T520-280v200h-80ZM248-633q-4-20-5.5-44t-2.5-50l-64 63-56-56 160-160 160 160-57 56-63-62q0 21 2 39.5t4 34.5l-78 19Zm86 176q-20-21-38.5-49T263-575l77-19q10 27 23 46t28 34l-57 57Z",
  queue: "M480-118 120-398l66-50 294 228 294-228 66 50-360 280Zm0-202L120-600l360-280 360 280-360 280Zm0-280Zm0 178 230-178-230-178-230 178 230 178Z",
  database: "M480-120q-151 0-255.5-46.5T120-280v-400q0-66 105.5-113T480-840q149 0 254.5 47T840-680v400q0 67-104.5 113.5T480-120Zm0-479q89 0 179-25.5T760-679q-11-29-100.5-55T480-760q-91 0-178.5 25.5T200-679q14 30 101.5 55T480-599Zm0 199q42 0 81-4t74.5-11.5q35.5-7.5 67-18.5t57.5-25v-120q-26 14-57.5 25t-67 18.5Q600-528 561-524t-81 4q-42 0-82-4t-75.5-11.5Q287-543 256-554t-56-25v120q25 14 56 25t66.5 18.5Q358-408 398-404t82 4Zm0 200q46 0 93.5-7t87.5-18.5q40-11.5 67-26t32-29.5v-98q-26 14-57.5 25t-67 18.5Q600-328 561-324t-81 4q-42 0-82-4t-75.5-11.5Q287-343 256-354t-56-25v99q5 15 31.5 29t66.5 25.5q40 11.5 88 18.5t94 7Z",
  worker: "m370-80-16-128q-13-5-24.5-12T307-235l-119 50L78-375l103-78q-1-7-1-13.5v-27q0-6.5 1-13.5L78-585l110-190 119 50q11-8 23-15t24-12l16-128h220l16 128q13 5 24.5 12t22.5 15l119-50 110 190-103 78q1 7 1 13.5v27q0 6.5-2 13.5l103 78-110 190-118-50q-11 8-23 15t-24 12L590-80H370Zm70-80h79l14-106q31-8 57.5-23.5T639-327l99 41 39-68-86-65q5-14 7-29.5t2-31.5q0-16-2-31.5t-7-29.5l86-65-39-68-99 42q-22-23-48.5-38.5T533-694l-13-106h-79l-14 106q-31 8-57.5 23.5T321-633l-99-41-39 68 86 64q-5 15-7 30t-2 32q0 16 2 31t7 30l-86 65 39 68 99-42q22 23 48.5 38.5T427-266l13 106Zm42-180q58 0 99-41t41-99q0-58-41-99t-99-41q-59 0-99.5 41T342-480q0 58 40.5 99t99.5 41Zm-2-140Z",
};
// Core cards fill the grid column-major, two rows preferred (3x2).
const CORE_ORDER = [
  "traffic-gen", "wan-sink",
  "api-gateway", "postgres-db",
  "valkey-queue", "image-worker-1",
];
const PEERS = {
  worker: ["valkey-queue", "postgres-db"],
  "load-gen": ["api-gateway"],
  queue: ["valkey-queue"],
  database: ["postgres-db"],
};
const ARC_OFFSETS = [26, 56, 96, 144, -26, -56, -96, -144];
const ARC_SAMPLES = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9];
const CROSS_PAD = 6;
const HYST_PAD = 18;
const MAX_DOTS = 160;
const MAX_COMETS = 24;
const TAIL_SAMPLES = 8;

const svg = (tag, attrs = {}) => {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  return el;
};

const quadPoint = (p0, pc, p1, t) => {
  const u = 1 - t;
  return {
    x: u * u * p0.x + 2 * u * t * pc.x + t * t * p1.x,
    y: u * u * p0.y + 2 * u * t * pc.y + t * t * p1.y,
  };
};

const quadTangent = (p0, pc, p1, t) => {
  const u = 1 - t;
  const dx = 2 * u * (pc.x - p0.x) + 2 * t * (p1.x - pc.x);
  const dy = 2 * u * (pc.y - p0.y) + 2 * t * (p1.y - pc.y);
  const norm = Math.hypot(dx, dy) || 1;
  return { x: dx / norm, y: dy / norm };
};

const linkKey = (m) => m.src + "|" + m.dst + "|" + m.port;

export class Topology {
  constructor({ stage, cards, links, packets, ebpf, sources, onSelect, onInspectLink }) {
    this.stage = stage;
    this.cardsEl = cards;
    this.linksSvg = links;
    this.packetsSvg = packets;
    this.ebpfSvg = ebpf;
    this.sources = sources;
    this.onSelect = onSelect;
    this.onInspectLink = onInspectLink;
    this.entries = new Map();
    this.links = new Map();
    this.dots = [];
    this.comets = [];
    this.cometLast = new Map();
    this.internetId = null;
    this.selected = null;
    this.inspectedKey = null;
    this.filter = emptyFilter();
    this.matchedRefs = { ids: new Set(), names: new Set() };
    this.rafActive = false;
    this.gradientId = 0;
    this.step = this.step.bind(this);
    this.defineMarkers();
    new ResizeObserver(() => this.layoutAll()).observe(stage);
  }

  defineMarkers() {
    const defs = svg("defs");
    const makeArrow = (id, fill, opacity) => {
      const marker = svg("marker", {
        id, markerWidth: 8, markerHeight: 6,
        refX: 6.5, refY: 3, orient: "auto", markerUnits: "strokeWidth",
      });
      marker.append(svg("polygon", {
        points: "0 0, 8 3, 0 6", fill, "fill-opacity": opacity,
      }));
      return marker;
    };
    defs.append(
      makeArrow("arrow", COLORS.link, 0.5),
      makeArrow("arrow-dim", "#9a9a9a", 0.28),
      makeArrow("arrow-active", COLORS.tcp, 0.95),
    );
    this.linksSvg.append(defs);
  }

  bounds() {
    return {
      w: this.stage.clientWidth,
      h: this.stage.clientHeight - BOTTOM_INSET,
    };
  }

  cardSize(entry) {
    return {
      w: entry?.el?.offsetWidth || CARD_W,
      h: entry?.el?.offsetHeight || CARD_H,
    };
  }

  clamp(pos, size = { w: CARD_W, h: CARD_H }) {
    const { w, h } = this.bounds();
    return {
      x: Math.min(Math.max(PAD, pos.x), Math.max(PAD, w - size.w - PAD)),
      y: Math.min(Math.max(PAD, pos.y), Math.max(PAD, h - size.h)),
    };
  }

  // --- cards --------------------------------------------------------------

  upsert(container, { animate = false } = {}) {
    let entry = this.entries.get(container.id);
    if (entry) {
      this.paintCard(entry, container);
      return;
    }
    const el = this.buildCard(container);
    const shouldAnimate = animate && container.role !== "internet" && !document.hidden;
    if (shouldAnimate) el.classList.add("entering");
    entry = {
      el, data: container, pos: null, dragging: false, drag: null,
      pinned: false, entering: shouldAnimate,
    };
    this.paintCard(entry, container);
    this.entries.set(container.id, entry);
    this.cardsEl.append(el);
    this.bindDrag(entry);
    entry.pos = this.initialPos(container, this.cardSize(entry));
    this.place(entry);
    if (container.role === "internet") this.internetId = container.id;

    if (shouldAnimate) {
      const launched = this.launchComet({
        category: "create",
        nodeId: container.id,
        containerData: container,
        toCenter: true,
        duration: 950,
        onArrive: (comet) => {
          if (this.entries.get(container.id) !== entry) return;
          entry.entering = false;
          el.classList.remove("entering");
          if (!comet.dimmed) {
            el.classList.add("arrival");
            setTimeout(() => el.classList.remove("arrival"), 500);
          }
          this.renderLinks();
        },
      });
      if (!launched) {
        entry.entering = false;
        el.classList.remove("entering");
      }
    }
    this.applyFilterStyles();
  }

  buildCard(container) {
    const el = document.createElement("div");
    el.className = "card";
    el.dataset.containerId = container.id;

    const head = document.createElement("div");
    head.className = "card-head";
    const dot = document.createElement("span");
    dot.className = "dot";
    const name = document.createElement("h3");
    name.className = "name";
    const icon = svg("svg", {
      class: "role-icon", viewBox: "0 -960 960 960", "aria-hidden": "true",
    });
    icon.append(svg("path"));
    head.append(dot, name, icon);

    const ip = document.createElement("p");
    ip.className = "ip";
    const image = document.createElement("p");
    image.className = "image";
    const role = document.createElement("p");
    role.className = "role";

    el.append(head, ip, image, role);
    return el;
  }

  paintCard(entry, container) {
    const el = entry.el;
    entry.data = container;
    const isInternet = container.role === "internet";
    const label = container.role_label || { primary: container.role };
    const nameEl = el.querySelector(".name");
    const ipEl = el.querySelector(".ip");
    const imageEl = el.querySelector(".image");
    const roleEl = el.querySelector(".role");
    const icon = el.querySelector(".role-icon");
    const iconPath = ROLE_ICONS[container.role];
    if (iconPath) {
      icon.style.display = "";
      icon.firstChild.setAttribute("d", iconPath);
    } else {
      icon.style.display = "none";
    }
    if (isInternet) {
      renderDual(nameEl, label);
      ipEl.textContent = "";
      imageEl.textContent = "";
      roleEl.replaceChildren();
    } else {
      nameEl.textContent = container.name;
      ipEl.textContent = container.ip || "";
      imageEl.textContent = container.image || "";
      renderDual(roleEl, label);
    }
    el.dataset.role = container.role;
    el.classList.toggle("internet", isInternet);
  }

  remove(id, { animate = false } = {}) {
    const entry = this.entries.get(id);
    if (!entry) return;
    const isInternet = entry.data.role === "internet";
    this.entries.delete(id);
    if (this.selected === id) {
      this.selected = null;
      this.onSelect(null);
    }
    for (const key of [...this.links.keys()]) {
      const link = this.links.get(key);
      if (this.resolveId(link.src) === id || this.resolveId(link.dst) === id) {
        this.removeLink(key);
      }
    }
    if (this.internetId === id) this.internetId = null;

    // Cancel any in-flight create comet for this container.
    this.comets = this.comets.filter((comet) => {
      if (comet.category === "create" && comet.nodeId === id) {
        comet.group.remove();
        comet.defs.remove();
        return false;
      }
      return true;
    });

    const el = entry.el;
    if (isInternet || entry.entering || !animate || document.hidden) {
      el.remove();
      return;
    }

    el.classList.add("removing");
    const launched = this.launchComet({
      category: "delete",
      nodeId: id,
      boxRef: entry,
      containerData: entry.data,
      toCenter: true,
      duration: 950,
      onArrive: () => {
        el.classList.add("leaving");
        setTimeout(() => el.remove(), 300);
      },
    });
    if (!launched) el.remove();
  }

  count() {
    let total = 0;
    for (const entry of this.entries.values()) {
      if (entry.data.role !== "internet") total += 1;
    }
    return total;
  }

  reconcile(containers) {
    const ids = new Set(containers.map((container) => container.id));
    for (const id of [...this.entries.keys()]) {
      if (!ids.has(id)) this.remove(id, { animate: false });
    }
    for (const container of containers) this.upsert(container, { animate: false });
    this.renderLinks();
    this.applyFilterStyles();
  }

  containers() {
    const list = [];
    for (const entry of this.entries.values()) {
      const { id, name, role } = entry.data;
      list.push({ id, name, role, label: this.labelFor(id) });
    }
    list.sort((a, b) => {
      if (a.role === "internet" && b.role !== "internet") return 1;
      if (b.role === "internet" && a.role !== "internet") return -1;
      return a.label.localeCompare(b.label);
    });
    return list;
  }

  resetLinks() {
    for (const key of [...this.links.keys()]) this.removeLink(key);
  }

  resolveId(node) {
    return node === "internet" ? this.internetId : node;
  }

  nodeBox(node, { includeEntering = false } = {}) {
    const id = this.resolveId(node);
    const entry = id && this.entries.get(id);
    if (!entry || !entry.pos || (!includeEntering && entry.entering)) return null;
    const { w, h } = this.cardSize(entry);
    return { x: entry.pos.x, y: entry.pos.y, w, h };
  }

  // --- placement ----------------------------------------------------------

  columns(count) {
    const { w } = this.bounds();
    const fit = Math.floor((w - 2 * PAD + GAP) / (CARD_W + GAP));
    return Math.max(1, Math.min(fit, Math.ceil(count / 2)));
  }

  rowPitch(rows) {
    const { h } = this.bounds();
    const usable = h - TOP_PAD - PAD;
    const spare = Math.max(0, usable - ROW_BASE * rows);
    const gapY = rows > 1
      ? Math.min(ROW_GAP_MAX, Math.max(ROW_GAP_MIN, spare / (rows - 1)))
      : 0;
    return ROW_BASE + gapY;
  }

  gridPos(col, row, cols, rows) {
    const { w } = this.bounds();
    const usable = w - 2 * PAD;
    const spare = Math.max(0, usable - CARD_W * cols);
    const gapX = cols > 1
      ? Math.min(GAP_MAX, Math.max(GAP, spare / (cols - 1)))
      : 0;
    const width = CARD_W * cols + gapX * (cols - 1);
    const left = PAD + Math.max(0, (usable - width) / 2);
    // Rows stay anchored to the top and gapY saturates at ROW_GAP_MAX on
    // normal viewports so a wrapping notice does not shuffle every card.
    return {
      x: left + col * (CARD_W + gapX),
      y: TOP_PAD + row * this.rowPitch(rows),
    };
  }

  initialPos(container, size = { w: CARD_W, h: CARD_H }) {
    const cols = this.columns(CORE_ORDER.length);
    const rows = Math.ceil(CORE_ORDER.length / cols);
    const index = CORE_ORDER.indexOf(container.name);
    let anchor;
    if (index >= 0) {
      const slot = this.clamp(
        this.gridPos(Math.floor(index / rows), index % rows, cols, rows), size);
      if (!this.collides(slot, size.w, size.h, GAP)) return slot;
      anchor = slot;
    } else {
      anchor = this.peerAnchor(container);
    }

    const step = { x: size.w + GAP, y: this.rowPitch(rows) };
    const gridCandidates = [];
    for (let dx = -4; dx <= 4; dx += 1) {
      for (let dy = -3; dy <= 3; dy += 1) {
        if (dx === 0 && dy === 0) continue;
        const candidate = {
          x: anchor.x + dx * step.x,
          y: anchor.y + dy * step.y,
        };
        const clamped = this.clamp(candidate, size);
        if (Math.abs(clamped.x - candidate.x) > 1 ||
            Math.abs(clamped.y - candidate.y) > 1) continue;
        gridCandidates.push({
          pos: clamped,
          dist: Math.hypot(clamped.x - anchor.x, clamped.y - anchor.y),
        });
      }
    }
    gridCandidates.sort((a, b) => a.dist - b.dist);
    for (const item of gridCandidates) {
      if (!this.collides(item.pos, size.w, size.h, GAP)) return item.pos;
    }

    for (const margin of [GAP, 8]) {
      const best = this.scanStage(size, (pos) =>
        this.collides(pos, size.w, size.h, margin)
          ? Infinity
          : Math.hypot(pos.x - anchor.x, pos.y - anchor.y));
      if (best) return best;
    }

    return this.scanStage(size, (pos) =>
      this.overlapArea(pos, size.w, size.h) * 1000 +
      Math.hypot(pos.x - anchor.x, pos.y - anchor.y)) || this.clamp(anchor, size);
  }

  scanStage(size, scoreFn) {
    const { w, h } = this.bounds();
    const maxX = Math.max(PAD, w - size.w - PAD);
    const maxY = Math.max(TOP_PAD, h - size.h);
    let best = null;
    let bestScore = Infinity;
    for (let y = TOP_PAD; y <= maxY; y += 24) {
      for (let x = PAD; x <= maxX; x += 24) {
        const pos = { x, y };
        const score = scoreFn(pos);
        if (score < bestScore) {
          bestScore = score;
          best = pos;
        }
      }
    }
    return best;
  }

  peerAnchor(container) {
    const names = PEERS[container.role] || [];
    for (const name of names) {
      for (const entry of this.entries.values()) {
        if (entry.data.name === name && entry.pos) return entry.pos;
      }
    }
    let fallback = { x: this.stage.clientWidth / 2 - CARD_W / 2, y: 40 };
    for (const entry of this.entries.values()) {
      fallback = entry.pos || fallback;
    }
    return fallback;
  }

  collides(pos, width, height, margin = GAP) {
    for (const entry of this.entries.values()) {
      if (!entry.pos) continue;
      const other = entry.pos;
      const otherSize = this.cardSize(entry);
      const overlap =
        pos.x < other.x + otherSize.w + margin &&
        pos.x + width + margin > other.x &&
        pos.y < other.y + otherSize.h + margin &&
        pos.y + height + margin > other.y;
      if (overlap) return true;
    }
    return false;
  }

  overlapArea(pos, width, height) {
    let total = 0;
    for (const entry of this.entries.values()) {
      if (!entry.pos) continue;
      const other = entry.pos;
      const otherSize = this.cardSize(entry);
      const ox = Math.max(0, Math.min(pos.x + width, other.x + otherSize.w) - Math.max(pos.x, other.x));
      const oy = Math.max(0, Math.min(pos.y + height, other.y + otherSize.h) - Math.max(pos.y, other.y));
      total += ox * oy;
    }
    return total;
  }

  place(entry) {
    entry.el.style.left = entry.pos.x + "px";
    entry.el.style.top = entry.pos.y + "px";
  }

  layoutAll() {
    const cols = this.columns(CORE_ORDER.length);
    const rows = Math.ceil(CORE_ORDER.length / cols);
    for (const entry of this.entries.values()) {
      if (!entry.pos) continue;
      const size = this.cardSize(entry);
      const index = CORE_ORDER.indexOf(entry.data.name);
      if (index >= 0 && !entry.pinned) {
        entry.pos = this.clamp(
          this.gridPos(Math.floor(index / rows), index % rows, cols, rows), size);
      } else {
        entry.pos = this.clamp(entry.pos, size);
      }
      this.place(entry);
    }
    this.renderLinks();
  }

  bindDrag(entry) {
    const el = entry.el;
    el.addEventListener("pointerdown", (event) => {
      const stageRect = this.stage.getBoundingClientRect();
      entry.dragging = true;
      entry.drag = {
        dx: event.clientX - stageRect.left - entry.pos.x,
        dy: event.clientY - stageRect.top - entry.pos.y,
      };
      el.classList.add("dragging");
      el.setPointerCapture(event.pointerId);
      this.select(entry.data.role === "internet" ? null : entry.data.id);
    });
    el.addEventListener("pointermove", (event) => {
      if (!entry.dragging) return;
      entry.pinned = true;
      const stageRect = this.stage.getBoundingClientRect();
      entry.pos = this.clamp({
        x: event.clientX - stageRect.left - entry.drag.dx,
        y: event.clientY - stageRect.top - entry.drag.dy,
      }, this.cardSize(entry));
      this.place(entry);
      this.renderLinks();
    });
    const stop = (event) => {
      if (!entry.dragging) return;
      entry.dragging = false;
      el.classList.remove("dragging");
      el.releasePointerCapture?.(event.pointerId);
    };
    el.addEventListener("pointerup", stop);
    el.addEventListener("pointercancel", stop);
  }

  select(id) {
    this.selected = id;
    for (const [entryId, entry] of this.entries) {
      entry.el.classList.toggle("selected", entryId === id);
    }
    this.onSelect(id);
  }

  selectedContainer() {
    return this.selected ? this.entries.get(this.selected)?.data : null;
  }

  labelFor(node) {
    const id = this.resolveId(node);
    const data = id && this.entries.get(id)?.data;
    if (!data) return node;
    return data.role === "internet"
      ? (data.role_label?.primary || "Internet")
      : data.name;
  }

  setFilter(filter, matchedRefs = null) {
    this.filter = filter || emptyFilter();
    if (matchedRefs) this.matchedRefs = matchedRefs;
    this.applyFilterStyles();
  }

  updateMatchedRefs(matchedRefs) {
    this.matchedRefs = matchedRefs;
    if (this.filter.query && !this.filter.containerId) {
      this.applyFilterStyles();
    }
  }

  categoryAllowed(category) {
    return this.filter.categories.size === 0 || this.filter.categories.has(category);
  }

  linkMatches(link) {
    if (!isFilterActive(this.filter)) return true;
    if (this.filter.categories.size > 0 &&
        !this.filter.categories.has("tcp") &&
        !this.filter.categories.has("close")) {
      return false;
    }
    if (this.filter.containerId) {
      const srcId = this.resolveId(link.src);
      const dstId = this.resolveId(link.dst);
      if (srcId !== this.filter.containerId && dstId !== this.filter.containerId) {
        return false;
      }
    }
    if (this.filter.query) {
      const haystack = [
        this.labelFor(link.src),
        this.labelFor(link.dst),
        String(link.port || ""),
      ].join(" ").toLowerCase();
      if (!haystack.includes(this.filter.query)) return false;
    }
    return true;
  }

  cometMatches({ category, nodeId, event = null, containerData = null }) {
    if (!isFilterActive(this.filter)) return true;
    if (event) return matchesEvent(event, this.filter);
    if (!this.categoryAllowed(category)) return false;
    if (this.filter.containerId && nodeId !== this.filter.containerId) return false;
    if (this.filter.query) {
      const data = containerData || this.entries.get(nodeId)?.data;
      const haystack = [
        category,
        data?.name,
        data?.image,
        data?.role,
      ].filter(Boolean).join(" ").toLowerCase();
      if (!haystack.includes(this.filter.query)) return false;
    }
    return true;
  }

  cardMetadataMatches(data, query) {
    return [
      data.name,
      data.ip,
      data.image,
      data.role,
      data.role_label?.primary,
      data.role_label?.secondary,
    ].filter(Boolean).join(" ").toLowerCase().includes(query);
  }

  markerForLink(link, inspected) {
    if (inspected) return "url(#arrow-active)";
    return link.dimmed ? "url(#arrow-dim)" : "url(#arrow)";
  }

  applyFilterStyles() {
    for (const badge of this.sources.querySelectorAll(".source-badge")) {
      badge.classList.toggle("is-dimmed", !this.categoryAllowed(badge.dataset.category));
    }

    const matchedLinkEndpoints = new Set();
    for (const [linkId, link] of this.links) {
      const matched = this.linkMatches(link);
      link.dimmed = !matched;
      const inspected = linkId === this.inspectedKey;
      link.group.classList.toggle("is-dimmed", !matched);
      link.el.setAttribute("marker-end", this.markerForLink(link, inspected));
      if (matched && this.filter.query) {
        const srcId = this.resolveId(link.src);
        const dstId = this.resolveId(link.dst);
        if (srcId) matchedLinkEndpoints.add(srcId);
        if (dstId) matchedLinkEndpoints.add(dstId);
      }
    }

    for (const dot of this.dots) {
      dot.el.classList.toggle("is-dimmed", Boolean(dot.link.dimmed));
    }

    for (const comet of this.comets) {
      const matched = this.cometMatches(comet);
      comet.dimmed = !matched;
      comet.group.classList.toggle("is-dimmed", !matched);
    }

    const filterByContainer = Boolean(this.filter.containerId);
    const filterByQuery = Boolean(this.filter.query);
    for (const [id, entry] of this.entries) {
      let matched = true;
      if (filterByContainer) {
        matched = id === this.filter.containerId;
      } else if (filterByQuery) {
        const label = this.labelFor(id);
        matched = this.cardMetadataMatches(entry.data, this.filter.query) ||
          matchedLinkEndpoints.has(id) ||
          this.matchedRefs.ids.has(id) ||
          this.matchedRefs.names.has(entry.data.name) ||
          this.matchedRefs.names.has(label);
      }
      entry.el.classList.toggle("is-dimmed", !matched);
    }
  }

  setInspected(key) {
    this.inspectedKey = key;
    for (const [linkId, link] of this.links) {
      const active = linkId === key;
      link.group.classList.toggle("inspected", active);
      link.el.setAttribute("marker-end", this.markerForLink(link, active));
    }
  }

  // --- links --------------------------------------------------------------

  onConnect(message) {
    const key = linkKey(message);
    if (!this.links.has(key)) {
      const active = key === this.inspectedKey;
      const dimmed = !this.linkMatches(message);
      const classes = ["link-group"];
      if (active) classes.push("inspected");
      if (dimmed) classes.push("is-dimmed");
      const group = svg("g", { class: classes.join(" ") });
      group.style.display = "none";
      const el = svg("path", {
        class: "link",
        fill: "none",
        "marker-end": this.markerForLink({ dimmed }, active),
      });
      const hitEl = svg("path", {
        class: "link-hit",
        fill: "none",
        stroke: "transparent",
        "stroke-width": 16,
      });
      hitEl.addEventListener("click", (event) => {
        event.stopPropagation();
        this.onInspectLink?.({
          src: message.src, dst: message.dst, port: message.port, key,
        });
      });
      group.append(el, hitEl);
      this.linksSvg.append(group);
      this.links.set(key, {
        ...message, group, el, hitEl, offset: null, path: null, dimmed,
      });
      if (this.filter.query && !dimmed) this.applyFilterStyles();
    }
    this.renderLinks();
  }

  onDisconnect(message) {
    this.removeLink(linkKey(message));
  }

  removeLink(key) {
    const link = this.links.get(key);
    if (!link) return;
    this.links.delete(key);
    for (const dot of this.dots) {
      if (dot.key === key) dot.el.remove();
    }
    this.dots = this.dots.filter((dot) => dot.key !== key);
    link.group.remove();
    if (this.filter.query && !this.filter.containerId) this.applyFilterStyles();
  }

  borderPoint(box, target) {
    const cx = box.x + box.w / 2;
    const cy = box.y + box.h / 2;
    const dx = target.x - cx;
    const dy = target.y - cy;
    if (!dx && !dy) return { x: cx, y: cy };
    const tx = dx ? box.w / 2 / Math.abs(dx) : Infinity;
    const ty = dy ? box.h / 2 / Math.abs(dy) : Infinity;
    const t = Math.min(tx, ty);
    return { x: cx + dx * t, y: cy + dy * t };
  }

  arcControl(mid, normal, side, offset) {
    return {
      x: mid.x + normal.x * offset * side,
      y: mid.y + normal.y * offset * side,
    };
  }

  evaluateArc(pa, pc, pb, link, pad = CROSS_PAD) {
    const skip = new Set([this.resolveId(link.src), this.resolveId(link.dst)]);
    const { w: stageW, h: stageH } = this.bounds();
    let crossings = 0;
    let outOfBounds = 0;
    for (const t of ARC_SAMPLES) {
      const point = quadPoint(pa, pc, pb, t);
      if (point.x < PAD || point.x > stageW - PAD ||
          point.y < PAD || point.y > stageH - PAD) {
        outOfBounds += 1;
      }
      for (const [id, entry] of this.entries) {
        if (skip.has(id) || !entry.pos || entry.entering) continue;
        const box = entry.pos;
        const { w, h } = this.cardSize(entry);
        if (point.x > box.x - pad && point.x < box.x + w + pad &&
            point.y > box.y - pad && point.y < box.y + h + pad) {
          crossings += 1;
          break;
        }
      }
    }
    return outOfBounds * 10 + crossings;
  }

  isClear(pa, pc, pb, link, pad = CROSS_PAD) {
    return this.evaluateArc(pa, pc, pb, link, pad) === 0;
  }

  computePath(link) {
    const a = this.nodeBox(link.src);
    const b = this.nodeBox(link.dst);
    if (!a || !b) return null;
    const centerA = { x: a.x + a.w / 2, y: a.y + a.h / 2 };
    const centerB = { x: b.x + b.w / 2, y: b.y + b.h / 2 };
    const pa = this.borderPoint(a, centerB);
    const pb = this.borderPoint(b, centerA);
    let dx = pb.x - pa.x;
    let dy = pb.y - pa.y;
    let length = Math.hypot(dx, dy);
    if (length < 1) {
      dx = centerB.x - centerA.x;
      dy = centerB.y - centerA.y;
      length = Math.hypot(dx, dy);
    }
    const normal = length >= 1
      ? { x: -dy / length, y: dx / length }
      : { x: 0, y: -1 };
    const side = link.src < link.dst ? 1 : -1;
    const mid = { x: (pa.x + pb.x) / 2, y: (pa.y + pb.y) / 2 };

    // Keep the current offset while it stays clear and in-bounds, only
    // snapping back to a tighter offset once that offset has extra margin.
    if (link.offset !== null) {
      const curPc = this.arcControl(mid, normal, side, link.offset);
      if (this.isClear(pa, curPc, pb, link, CROSS_PAD)) {
        const curIdx = ARC_OFFSETS.indexOf(link.offset);
        for (let i = 0; i < curIdx; i += 1) {
          const pc = this.arcControl(mid, normal, side, ARC_OFFSETS[i]);
          if (this.isClear(pa, pc, pb, link, HYST_PAD)) {
            link.offset = ARC_OFFSETS[i];
            return { pa, pc, pb };
          }
        }
        return { pa, pc: curPc, pb };
      }
    }

    let best = null;
    let bestPenalty = Infinity;
    for (const offset of ARC_OFFSETS) {
      const pc = this.arcControl(mid, normal, side, offset);
      const penalty = this.evaluateArc(pa, pc, pb, link, CROSS_PAD);
      if (penalty === 0) {
        link.offset = offset;
        return { pa, pc, pb };
      }
      if (penalty < bestPenalty) {
        bestPenalty = penalty;
        best = { pa, pc, pb, offset };
      }
    }
    link.offset = best.offset;
    return { pa: best.pa, pc: best.pc, pb: best.pb };
  }

  renderLinks() {
    for (const link of this.links.values()) {
      const path = this.computePath(link);
      link.path = path;
      if (!path) {
        link.group.style.display = "none";
        continue;
      }
      const d = "M " + path.pa.x + " " + path.pa.y +
        " Q " + path.pc.x + " " + path.pc.y +
        " " + path.pb.x + " " + path.pb.y;
      link.group.style.display = "";
      link.el.setAttribute("d", d);
      link.hitEl.setAttribute("d", d);
    }
  }

  // --- packets & shared animation loop ------------------------------------

  onPacket(message) {
    const key = linkKey(message);
    let link = this.links.get(key);
    if (!link) {
      this.onConnect({ src: message.src, dst: message.dst, port: message.port });
      link = this.links.get(key);
      if (!link) return;
    }
    if (document.hidden || this.dots.length > MAX_DOTS) return;
    const bytes = Math.max(1, message.bytes || 1);
    const count = bytes >= 1024 ? 2 : 1;
    const radius = Math.min(4.5, 2.2 + Math.log10(bytes + 1) * 0.55);
    const start = performance.now();
    for (let index = 0; index < count; index += 1) {
      const dot = svg("circle", {
        class: link.dimmed ? "packet-dot is-dimmed" : "packet-dot",
        r: radius, fill: COLORS.link, "fill-opacity": 0.72,
        stroke: "#ffffff", "stroke-width": 0.75,
        cx: -20, cy: -20,
      });
      this.packetsSvg.append(dot);
      this.dots.push({
        el: dot, key, link, start,
        delay: (index * 650) / count,
        duration: 1150,
      });
    }
    this.ensureLoop();
  }

  ensureLoop() {
    if (this.rafActive) return;
    this.rafActive = true;
    requestAnimationFrame(this.step);
  }

  step(now) {
    const aliveDots = [];
    for (const dot of this.dots) {
      const t = (now - dot.start - dot.delay) / dot.duration;
      if (t < 0) {
        aliveDots.push(dot);
        continue;
      }
      if (t >= 1) {
        dot.el.remove();
        continue;
      }
      const path = dot.link.path || this.computePath(dot.link);
      if (!path) {
        aliveDots.push(dot);
        continue;
      }
      const point = quadPoint(path.pa, path.pc, path.pb, t);
      dot.el.setAttribute("cx", point.x);
      dot.el.setAttribute("cy", point.y);
      aliveDots.push(dot);
    }
    this.dots = aliveDots;

    const aliveComets = [];
    const arrived = [];
    for (const comet of this.comets) {
      const t = Math.min(1, Math.max(0, (now - comet.started) / comet.duration));
      this.paintComet(comet, t);
      if (t < 1) {
        aliveComets.push(comet);
      } else {
        comet.group.remove();
        comet.defs.remove();
        arrived.push(comet);
      }
    }
    this.comets = aliveComets;
    for (const comet of arrived) comet.onArrive?.(comet);

    if (this.dots.length || this.comets.length) {
      requestAnimationFrame(this.step);
    } else {
      this.rafActive = false;
    }
  }

  // --- eBPF comets --------------------------------------------------------

  pulseBadge(category, { skipAnimation = false } = {}) {
    const badge = this.sources.querySelector(
      '[data-category="' + category + '"]');
    if (badge && !skipAnimation && this.categoryAllowed(category)) {
      badge.classList.remove("pulse");
      void badge.offsetWidth;
      badge.classList.add("pulse");
      setTimeout(() => badge.classList.remove("pulse"), 520);
    }
    return badge;
  }

  pulse(category, nodeId, event = null) {
    const dimmed = !this.cometMatches({ category, nodeId, event });
    const badge = this.pulseBadge(category, { skipAnimation: dimmed });
    if (!badge || document.hidden) return;
    const key = category + "|" + nodeId;
    const now = performance.now();
    if (now - (this.cometLast.get(key) || 0) < 800) return;
    this.cometLast.set(key, now);
    if (this.comets.length >= MAX_COMETS) return;
    if (!this.nodeBox(nodeId)) return;

    this.launchComet({
      category,
      nodeId,
      badge,
      event,
      toCenter: false,
      duration: 1600,
      onArrive: (comet) => {
        if (comet.dimmed) return;
        const entry = this.entries.get(nodeId);
        if (entry) {
          entry.el.classList.add("arrival");
          setTimeout(() => entry.el.classList.remove("arrival"), 500);
        }
      },
    });
  }

  badgeOrigin(badge) {
    const stageRect = this.stage.getBoundingClientRect();
    const badgeRect = badge.getBoundingClientRect();
    return {
      x: badgeRect.left + badgeRect.width / 2 - stageRect.left,
      y: badgeRect.top - stageRect.top,
    };
  }

  cometTarget(nodeId, boxRef, toCenter, from) {
    const box = boxRef
      ? { x: boxRef.pos.x, y: boxRef.pos.y, ...this.cardSize(boxRef) }
      : this.nodeBox(nodeId, { includeEntering: true });
    if (!box) return null;
    return toCenter
      ? { x: box.x + box.w / 2, y: box.y + box.h / 2 }
      : this.borderPoint(box, from);
  }

  resolveCometEndpoints(comet) {
    const from = comet.badge ? this.badgeOrigin(comet.badge) : comet.lastFrom;
    const to = this.cometTarget(comet.nodeId, comet.boxRef, comet.toCenter, from)
      || comet.lastTo;
    comet.lastFrom = from;
    comet.lastTo = to;
    return { from, to };
  }

  launchComet({ category, nodeId, badge, boxRef = null, event = null,
                containerData = null, toCenter = false, duration = 1600,
                onArrive = null }) {
    const dimmed = !this.cometMatches({ category, nodeId, event, containerData });
    const sourceBadge = badge || this.pulseBadge(category, { skipAnimation: dimmed });
    if (!sourceBadge) return false;
    const from = this.badgeOrigin(sourceBadge);
    const to = this.cometTarget(nodeId, boxRef, toCenter, from);
    if (!to) return false;

    const color = COLORS[category] || COLORS.link;
    const gradientId = "comet-" + (this.gradientId += 1);
    const gradient = svg("linearGradient", {
      id: gradientId, gradientUnits: "userSpaceOnUse",
    });
    gradient.append(svg("stop", { offset: "0", "stop-color": color,
                                  "stop-opacity": 0.86 }));
    gradient.append(svg("stop", { offset: "0.45", "stop-color": color,
                                  "stop-opacity": 0.38 }));
    gradient.append(svg("stop", { offset: "1", "stop-color": color,
                                  "stop-opacity": 0 }));
    const defs = svg("defs");
    defs.append(gradient);
    const tail = svg("polygon", { fill: "url(#" + gradientId + ")" });
    const head = svg("circle", {
      r: 6.5, fill: color, stroke: "#ffffff", "stroke-width": 1.5,
      cx: from.x, cy: from.y,
    });
    const group = svg("g", {
      class: dimmed ? "ebpf-layer-dot is-dimmed" : "ebpf-layer-dot",
    });
    group.append(tail, head);
    this.ebpfSvg.append(defs, group);

    const comet = {
      category, nodeId, badge: sourceBadge, boxRef, event, containerData,
      toCenter, dimmed,
      group, defs, head, tail, gradient,
      lastFrom: from, lastTo: to,
      started: performance.now(),
      duration,
      onArrive,
    };
    this.comets.push(comet);
    this.ensureLoop();
    return true;
  }

  paintComet(comet, t) {
    const { from, to } = this.resolveCometEndpoints(comet);
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const length = Math.hypot(dx, dy) || 1;
    const normal = { x: -dy / length, y: dx / length };
    const control = {
      x: (from.x + to.x) / 2 + normal.x * 12,
      y: (from.y + to.y) / 2 + normal.y * 12,
    };

    const headPos = quadPoint(from, control, to, t);
    comet.head.setAttribute("cx", headPos.x);
    comet.head.setAttribute("cy", headPos.y);

    // Tapered wake sampled along the curve: widest tucked behind the head
    // circle, narrowing smoothly to a point at the tip.
    const tailLength = Math.min(130, Math.max(44, length * 0.42));
    const tailSpan = Math.min(t, tailLength / length);
    if (tailSpan <= 0.002) {
      comet.tail.setAttribute("points", "");
      return;
    }

    const left = [];
    const right = [];
    let tip = headPos;
    for (let i = 0; i <= TAIL_SAMPLES; i += 1) {
      const s = i / TAIL_SAMPLES;
      const u = t - tailSpan * s;
      const p = quadPoint(from, control, to, u);
      if (i === TAIL_SAMPLES) {
        tip = p;
        break;
      }
      const tan = quadTangent(from, control, to, u);
      const nx = -tan.y;
      const ny = tan.x;
      const halfW = 5.5 * Math.pow(1 - s, 1.3);
      left.push((p.x + nx * halfW) + "," + (p.y + ny * halfW));
      right.push((p.x - nx * halfW) + "," + (p.y - ny * halfW));
    }
    right.reverse();
    comet.tail.setAttribute(
      "points",
      left.join(" ") + " " + tip.x + "," + tip.y + " " + right.join(" "));
    comet.gradient.setAttribute("x1", headPos.x);
    comet.gradient.setAttribute("y1", headPos.y);
    comet.gradient.setAttribute("x2", tip.x);
    comet.gradient.setAttribute("y2", tip.y);
  }
}
