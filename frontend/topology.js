// Container cards, TCP arrows, packet dots and eBPF comets.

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
  create: "#1f7a4f",
  exec: "#192072",
  tcp: "#2453ff",
  close: "#fe7c3f",
  delete: "#c2491a",
  link: "#30ba78",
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
  constructor({ stage, cards, links, packets, ebpf, sources, onSelect }) {
    this.stage = stage;
    this.cardsEl = cards;
    this.linksSvg = links;
    this.packetsSvg = packets;
    this.ebpfSvg = ebpf;
    this.sources = sources;
    this.onSelect = onSelect;
    this.entries = new Map();
    this.links = new Map();
    this.dots = [];
    this.comets = [];
    this.cometLast = new Map();
    this.internetId = null;
    this.selected = null;
    this.paused = false;
    this.pausedAt = 0;
    this.rafActive = false;
    this.gradientId = 0;
    this.step = this.step.bind(this);
    this.defineMarkers();
    new ResizeObserver(() => this.layoutAll()).observe(stage);
  }

  defineMarkers() {
    const defs = svg("defs");
    const marker = svg("marker", {
      id: "arrow", markerWidth: 9, markerHeight: 7,
      refX: 7, refY: 3.5, orient: "auto", markerUnits: "strokeWidth",
    });
    marker.append(svg("polygon", {
      points: "0 0, 9 3.5, 0 7", fill: COLORS.link,
    }));
    defs.append(marker);
    this.linksSvg.append(defs);
  }

  setPaused(paused) {
    if (this.paused === paused) return;
    this.paused = paused;
    if (paused) {
      this.pausedAt = performance.now();
    } else {
      const delta = performance.now() - this.pausedAt;
      for (const dot of this.dots) dot.start += delta;
      for (const comet of this.comets) comet.started += delta;
      if (this.dots.length || this.comets.length) this.ensureLoop();
    }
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
    const shouldAnimate = animate && !document.hidden;
    if (shouldAnimate) el.classList.add("entering");
    entry = {
      el, data: container, pos: null, dragging: false, drag: null,
      pinned: false, entering: shouldAnimate,
    };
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
        toCenter: true,
        duration: 950,
        onArrive: () => {
          if (this.entries.get(container.id) !== entry) return;
          entry.entering = false;
          el.classList.remove("entering");
          el.classList.add("arrival");
          setTimeout(() => el.classList.remove("arrival"), 500);
          this.renderLinks();
        },
      });
      if (!launched) {
        entry.entering = false;
        el.classList.remove("entering");
      }
    }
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
    head.append(dot, name);

    const ip = document.createElement("p");
    ip.className = "ip";
    const image = document.createElement("p");
    image.className = "image";
    const role = document.createElement("p");
    role.className = "role";

    el.append(head, ip, image, role);
    this.paintCard({ el }, container);
    return el;
  }

  paintCard(entry, container) {
    const el = entry.el;
    entry.data = container;
    el.querySelector(".name").textContent = container.name;
    el.querySelector(".ip").textContent = container.ip || "";
    el.querySelector(".image").textContent = container.image || "";
    const role = el.querySelector(".role");
    role.replaceChildren();
    const label = container.role_label || { primary: container.role };
    role.append(document.createTextNode(label.primary));
    if (label.secondary) {
      const secondary = document.createElement("span");
      secondary.className = "i18n-secondary";
      secondary.lang = label.lang;
      secondary.textContent = " " + label.secondary;
      role.append(secondary);
    }
    el.classList.toggle("internet", container.role === "internet");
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
      if (link.src === id || link.dst === id ||
          (isInternet && (link.src === "internet" || link.dst === "internet"))) {
        this.removeLink(key, true);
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
    if (entry.entering || !animate || document.hidden) {
      el.remove();
      return;
    }

    el.classList.add("removing");
    const launched = this.launchComet({
      category: "delete",
      nodeId: id,
      boxRef: entry,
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
    return this.entries.size;
  }

  reconcile(containers) {
    const ids = new Set(containers.map((container) => container.id));
    for (const id of [...this.entries.keys()]) {
      if (!ids.has(id)) this.remove(id, { animate: false });
    }
    for (const container of containers) this.upsert(container, { animate: false });
    this.renderLinks();
  }

  resetLinks() {
    for (const key of [...this.links.keys()]) this.removeLink(key, true);
  }

  reset() {
    this.resetLinks();
    for (const id of [...this.entries.keys()]) this.remove(id, { animate: false });
    this.cardsEl.replaceChildren();
    for (const dot of this.dots) dot.el.remove();
    this.dots = [];
    this.comets = [];
    this.ebpfSvg.replaceChildren();
    this.internetId = null;
  }

  nodeBox(node, { includeEntering = false } = {}) {
    const id = node === "internet" ? this.internetId : node;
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

    const { w, h } = this.bounds();
    const maxX = Math.max(PAD, w - size.w - PAD);
    const maxY = Math.max(TOP_PAD, h - size.h);
    const stride = 24;
    for (const margin of [GAP, 8]) {
      let best = null;
      let bestDist = Infinity;
      for (let y = TOP_PAD; y <= maxY; y += stride) {
        for (let x = PAD; x <= maxX; x += stride) {
          const candidate = { x, y };
          if (this.collides(candidate, size.w, size.h, margin)) continue;
          const dist = Math.hypot(x - anchor.x, y - anchor.y);
          if (dist < bestDist) {
            bestDist = dist;
            best = candidate;
          }
        }
      }
      if (best) return best;
    }

    let best = this.clamp(anchor, size);
    let bestScore = Infinity;
    for (let y = TOP_PAD; y <= maxY; y += stride) {
      for (let x = PAD; x <= maxX; x += stride) {
        const area = this.overlapArea({ x, y }, size.w, size.h);
        const dist = Math.hypot(x - anchor.x, y - anchor.y);
        const score = area * 1000 + dist;
        if (score < bestScore) {
          bestScore = score;
          best = { x, y };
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
    if (this.paused) this.repositionFrozen();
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
      this.select(entry.data.id);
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
      if (this.paused) this.repositionFrozen();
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

  // --- links --------------------------------------------------------------

  onConnect(message) {
    const key = linkKey(message);
    if (!this.links.has(key)) {
      const el = svg("path", {
        class: "link",
        opacity: 0,
        stroke: COLORS.link,
        "stroke-width": 2,
        fill: "none",
        "marker-end": "url(#arrow)",
      });
      this.linksSvg.append(el);
      this.links.set(key, { ...message, el, offset: null, path: null });
      requestAnimationFrame(() => this.renderLinks());
    }
    this.renderLinks();
  }

  onDisconnect(message) {
    this.removeLink(linkKey(message), false);
  }

  removeLink(key, immediate) {
    const link = this.links.get(key);
    if (!link) return;
    this.links.delete(key);
    for (const dot of this.dots) {
      if (dot.key === key) dot.el.remove();
    }
    this.dots = this.dots.filter((dot) => dot.key !== key);
    link.el.setAttribute("opacity", 0);
    setTimeout(() => link.el.remove(), immediate ? 0 : 320);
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
    const skip = new Set();
    if (link.src === "internet" || link.dst === "internet") {
      if (this.internetId) skip.add(this.internetId);
    }
    if (link.src !== "internet") skip.add(link.src);
    if (link.dst !== "internet") skip.add(link.dst);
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
    return { crossings, outOfBounds };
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
      const curScore = this.evaluateArc(pa, curPc, pb, link, CROSS_PAD);
      if (curScore.crossings === 0 && curScore.outOfBounds === 0) {
        const curIdx = ARC_OFFSETS.indexOf(link.offset);
        for (let i = 0; i < curIdx; i += 1) {
          const offset = ARC_OFFSETS[i];
          const pc = this.arcControl(mid, normal, side, offset);
          const score = this.evaluateArc(pa, pc, pb, link, HYST_PAD);
          if (score.crossings === 0 && score.outOfBounds === 0) {
            link.offset = offset;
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
      const { crossings, outOfBounds } = this.evaluateArc(pa, pc, pb, link, CROSS_PAD);
      if (crossings === 0 && outOfBounds === 0) {
        link.offset = offset;
        return { pa, pc, pb };
      }
      const penalty = outOfBounds * 10 + crossings;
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
        link.el.setAttribute("opacity", 0);
        continue;
      }
      link.el.setAttribute("opacity", 1);
      link.el.setAttribute(
        "d", "M " + path.pa.x + " " + path.pa.y +
        " Q " + path.pc.x + " " + path.pc.y +
        " " + path.pb.x + " " + path.pb.y);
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
    if (this.paused || document.hidden || this.dots.length > MAX_DOTS) return;
    const bytes = Math.max(1, message.bytes || 1);
    const count = Math.min(4, Math.max(1, Math.ceil(Math.log10(bytes + 10))));
    const radius = Math.min(7, 2.5 + Math.log10(bytes + 1) * 0.9);
    const start = performance.now();
    for (let index = 0; index < count; index += 1) {
      const dot = svg("circle", {
        r: radius, fill: COLORS.link, stroke: "#0c322c", "stroke-width": 1,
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
    if (this.rafActive || this.paused) return;
    this.rafActive = true;
    requestAnimationFrame(this.step);
  }

  repositionFrozen() {
    const now = this.pausedAt;
    for (const dot of this.dots) {
      const t = (now - dot.start - dot.delay) / dot.duration;
      if (t < 0 || t >= 1) continue;
      const path = dot.link.path || this.computePath(dot.link);
      if (!path) continue;
      const point = quadPoint(path.pa, path.pc, path.pb, t);
      dot.el.setAttribute("cx", point.x);
      dot.el.setAttribute("cy", point.y);
    }
    for (const comet of this.comets) {
      const t = Math.min(1, Math.max(0, (now - comet.started) / comet.duration));
      this.paintComet(comet, t);
    }
  }

  step(now) {
    if (this.paused) {
      this.rafActive = false;
      return;
    }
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
    for (const comet of arrived) comet.onArrive?.();

    if (this.dots.length || this.comets.length) {
      requestAnimationFrame(this.step);
    } else {
      this.rafActive = false;
    }
  }

  // --- eBPF comets --------------------------------------------------------

  pulseBadge(category) {
    const badge = this.sources.querySelector(
      '[data-category="' + category + '"]');
    if (badge) {
      badge.classList.remove("pulse");
      void badge.offsetWidth;
      badge.classList.add("pulse");
      setTimeout(() => badge.classList.remove("pulse"), 520);
    }
    return badge;
  }

  pulse(category, nodeId) {
    const badge = this.pulseBadge(category);
    if (!badge || this.paused || document.hidden) return;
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
      toCenter: false,
      duration: 1600,
      onArrive: () => {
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

  resolveCometEndpoints(comet) {
    const from = comet.badge ? this.badgeOrigin(comet.badge) : comet.lastFrom;
    const box = comet.boxRef
      ? { x: comet.boxRef.pos.x, y: comet.boxRef.pos.y, ...this.cardSize(comet.boxRef) }
      : this.nodeBox(comet.nodeId, { includeEntering: true });
    const to = box
      ? (comet.toCenter
        ? { x: box.x + box.w / 2, y: box.y + box.h / 2 }
        : this.borderPoint(box, from))
      : comet.lastTo;
    comet.lastFrom = from;
    comet.lastTo = to;
    return { from, to };
  }

  launchComet({ category, nodeId, badge, boxRef = null, toCenter = false,
                duration = 1600, onArrive = null }) {
    const sourceBadge = badge || this.pulseBadge(category);
    if (!sourceBadge) return false;
    const from = this.badgeOrigin(sourceBadge);
    const box = boxRef
      ? { x: boxRef.pos.x, y: boxRef.pos.y, ...this.cardSize(boxRef) }
      : this.nodeBox(nodeId, { includeEntering: true });
    if (!box) return false;
    const to = toCenter
      ? { x: box.x + box.w / 2, y: box.y + box.h / 2 }
      : this.borderPoint(box, from);

    const color = COLORS[category] || COLORS.link;
    const gradientId = "comet-" + (this.gradientId += 1);
    const gradient = svg("linearGradient", {
      id: gradientId, gradientUnits: "userSpaceOnUse",
    });
    gradient.append(svg("stop", { offset: "0", "stop-color": color,
                                  "stop-opacity": 0.78 }));
    gradient.append(svg("stop", { offset: "0.45", "stop-color": color,
                                  "stop-opacity": 0.32 }));
    gradient.append(svg("stop", { offset: "1", "stop-color": color,
                                  "stop-opacity": 0 }));
    const defs = svg("defs");
    defs.append(gradient);
    const tail = svg("polygon", { fill: "url(#" + gradientId + ")" });
    const head = svg("circle", {
      r: 6, fill: color, stroke: "#ffffff", "stroke-width": 1.5,
      cx: from.x, cy: from.y,
    });
    const group = svg("g", { class: "ebpf-layer-dot" });
    group.append(tail, head);
    this.ebpfSvg.append(defs, group);

    const comet = {
      category, nodeId, badge: sourceBadge, boxRef, toCenter,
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
      const halfW = 5 * Math.pow(1 - s, 1.35);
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
