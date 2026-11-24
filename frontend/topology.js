// Container cards, TCP arrows, packet dots and eBPF comets.

const CARD_W = 180;
const CARD_H = 96;
const GAP = 24; // minimum space between two cards
const GAP_MAX = 96; // never spread the grid across the whole stage
const ROW_PITCH = 130; // card height plus slack for wrapped role labels
const PAD = 12;
const BOTTOM_INSET = 72; // keep cards clear of the sources bar
const COLORS = {
  openat: "#30ba78",
  create: "#1f7a4f",
  exec: "#192072",
  tcp: "#2453ff",
  close: "#fe7c3f",
  delete: "#c2491a",
  internal: "#30ba78",
  external: "#2453ff",
};
// Core cards fill the grid column-major, two rows preferred.
const CORE_ORDER = [
  "wan-sink", "egress-client",
  "traffic-gen", "api-gateway",
  "valkey-queue", "postgres-db",
  "image-worker-1",
];
const PEERS = {
  worker: ["valkey-queue", "postgres-db"],
  "load-gen": ["api-gateway"],
  "egress-client": ["wan-sink"],
  queue: ["valkey-queue"],
  database: ["postgres-db"],
};
const ARC_OFFSETS = [26, -26, 56, -56, 96, -96, 144, -144];
const MAX_DOTS = 160;
const MAX_COMETS = 24;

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
    this.comets = 0;
    this.cometLast = new Map();
    this.internetId = null;
    this.selected = null;
    this.rafActive = false;
    this.gradientId = 0;
    this.step = this.step.bind(this);
    this.defineMarkers();
    new ResizeObserver(() => this.layoutAll()).observe(stage);
  }

  defineMarkers() {
    const defs = svg("defs");
    for (const [name, color] of [["internal", COLORS.internal],
                                 ["external", COLORS.external]]) {
      const marker = svg("marker", {
        id: "arrow-" + name, markerWidth: 9, markerHeight: 7,
        refX: 7, refY: 3.5, orient: "auto", markerUnits: "strokeWidth",
      });
      marker.append(svg("polygon", {
        points: "0 0, 9 3.5, 0 7", fill: color,
      }));
      defs.append(marker);
    }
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

  upsert(container) {
    let entry = this.entries.get(container.id);
    if (entry) {
      this.paintCard(entry, container);
      return;
    }
    const el = this.buildCard(container);
    entry = { el, data: container, pos: null, dragging: false, drag: null,
              pinned: false };
    this.entries.set(container.id, entry);
    this.cardsEl.append(el);
    this.bindDrag(entry);
    entry.pos = this.initialPos(container, this.cardSize(entry));
    this.place(entry);
    el.classList.add("arrival");
    setTimeout(() => el.classList.remove("arrival"), 1200);
    if (container.role === "internet") this.internetId = container.id;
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

  remove(id) {
    const entry = this.entries.get(id);
    if (!entry) return;
    entry.el.classList.add("leaving");
    const el = entry.el;
    setTimeout(() => el.remove(), 220);
    this.entries.delete(id);
    if (this.selected === id) {
      this.selected = null;
      this.onSelect(null);
    }
    for (const key of [...this.links.keys()]) {
      const link = this.links.get(key);
      if (link.src === id || link.dst === id) this.removeLink(key, true);
    }
    if (this.internetId === id) this.internetId = null;
  }

  count() {
    return this.entries.size;
  }

  reconcile(containers) {
    const ids = new Set(containers.map((container) => container.id));
    for (const id of [...this.entries.keys()]) {
      if (!ids.has(id)) this.remove(id);
    }
    for (const container of containers) this.upsert(container);
    this.renderLinks();
  }

  resetLinks() {
    for (const key of [...this.links.keys()]) this.removeLink(key, true);
  }

  reset() {
    this.resetLinks();
    for (const id of [...this.entries.keys()]) this.remove(id);
    for (const dot of this.dots) dot.el.remove();
    this.dots = [];
    this.ebpfSvg.replaceChildren();
    this.internetId = null;
  }

  nodeBox(node) {
    const id = node === "internet" ? this.internetId : node;
    const entry = id && this.entries.get(id);
    if (!entry || !entry.pos) return null;
    const { w, h } = this.cardSize(entry);
    return { x: entry.pos.x, y: entry.pos.y, w, h };
  }

  // --- placement ----------------------------------------------------------

  columns(count) {
    const { w } = this.bounds();
    const fit = Math.floor((w - 2 * PAD + GAP) / (CARD_W + GAP));
    return Math.max(1, Math.min(fit, Math.ceil(count / 2)));
  }

  gridPos(col, row, cols) {
    const { w } = this.bounds();
    const usable = w - 2 * PAD;
    const spare = Math.max(0, usable - CARD_W * cols);
    const gapX = cols > 1
      ? Math.min(GAP_MAX, Math.max(GAP, spare / (cols - 1)))
      : 0;
    const width = CARD_W * cols + gapX * (cols - 1);
    const left = PAD + Math.max(0, (usable - width) / 2);
    // Rows stay anchored to the top: a wrapping notice resizes the stage and
    // would otherwise move every card.
    return { x: left + col * (CARD_W + gapX), y: PAD + row * ROW_PITCH };
  }

  initialPos(container, size = { w: CARD_W, h: CARD_H }) {
    const index = CORE_ORDER.indexOf(container.name);
    if (index >= 0) {
      const cols = this.columns(CORE_ORDER.length);
      const rows = Math.ceil(CORE_ORDER.length / cols);
      return this.clamp(
        this.gridPos(Math.floor(index / rows), index % rows, cols), size);
    }
    const anchor = this.peerAnchor(container);
    const { w: width, h: height } = this.bounds();
    const step = { x: size.w + GAP, y: ROW_PITCH };
    const rings = [
      [1, 0], [-1, 0], [0, 1], [0, -1],
      [1, 1], [-1, 1], [1, -1], [-1, -1],
    ];
    for (let radius = 1; radius <= 4; radius += 1) {
      for (const [dx, dy] of rings) {
        const candidate = {
          x: anchor.x + dx * step.x * radius,
          y: anchor.y + dy * step.y * radius,
        };
        const clamped = this.clamp(candidate, size);
        if (Math.abs(clamped.x - candidate.x) > 1 ||
            Math.abs(clamped.y - candidate.y) > 1) continue;
        if (!this.collides(clamped, size.w, size.h)) return clamped;
      }
    }
    return this.clamp({
      x: PAD + ((this.entries.size * (size.w + GAP)) % Math.max(size.w, width - size.w)),
      y: PAD + ((this.entries.size * 22) % Math.max(size.h, height - size.h)),
    }, size);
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

  collides(pos, width, height) {
    for (const entry of this.entries.values()) {
      if (!entry.pos) continue;
      const other = entry.pos;
      const otherSize = this.cardSize(entry);
      const overlap =
        pos.x < other.x + otherSize.w + GAP &&
        pos.x + width + GAP > other.x &&
        pos.y < other.y + otherSize.h + GAP &&
        pos.y + height + GAP > other.y;
      if (overlap) return true;
    }
    return false;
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
          this.gridPos(Math.floor(index / rows), index % rows, cols), size);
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
      const el = svg("path", { class: "link", opacity: 0 });
      this.linksSvg.append(el);
      this.links.set(key, { ...message, el });
      requestAnimationFrame(() => el.setAttribute("opacity", 1));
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

  computePath(link) {
    const a = this.nodeBox(link.src);
    const b = this.nodeBox(link.dst);
    if (!a || !b) return null;
    const centerA = { x: a.x + a.w / 2, y: a.y + a.h / 2 };
    const centerB = { x: b.x + b.w / 2, y: b.y + b.h / 2 };
    const pa = this.borderPoint(a, centerB);
    const pb = this.borderPoint(b, centerA);
    const dx = pb.x - pa.x;
    const dy = pb.y - pa.y;
    const length = Math.hypot(dx, dy) || 1;
    const normal = { x: -dy / length, y: dx / length };
    const side = link.src < link.dst ? 1 : -1;
    const mid = { x: (pa.x + pb.x) / 2, y: (pa.y + pb.y) / 2 };

    let best = null;
    for (const offset of ARC_OFFSETS) {
      const control = {
        x: mid.x + normal.x * offset * side,
        y: mid.y + normal.y * offset * side,
      };
      const crossings = this.countCrossings(pa, control, pb, link);
      if (crossings === 0) return { pa, pc: control, pb };
      if (!best || crossings < best.crossings) {
        best = { pa, pc: control, pb, crossings };
      }
    }
    return best;
  }

  countCrossings(pa, pc, pb, link) {
    const skip = new Set();
    if (link.src === "internet" || link.dst === "internet") {
      if (this.internetId) skip.add(this.internetId);
    }
    if (link.src !== "internet") skip.add(link.src);
    if (link.dst !== "internet") skip.add(link.dst);
    let count = 0;
    for (const t of [0.2, 0.35, 0.5, 0.65, 0.8]) {
      const point = quadPoint(pa, pc, pb, t);
      for (const [id, entry] of this.entries) {
        if (skip.has(id) || !entry.pos) continue;
        const box = entry.pos;
        const { w, h } = this.cardSize(entry);
        if (point.x > box.x - 6 && point.x < box.x + w + 6 &&
            point.y > box.y - 6 && point.y < box.y + h + 6) {
          count += 1;
          break;
        }
      }
    }
    return count;
  }

  renderLinks() {
    for (const link of this.links.values()) {
      const path = this.computePath(link);
      if (!path) {
        link.el.setAttribute("opacity", 0);
        continue;
      }
      link.el.setAttribute("opacity", 1);
      link.el.setAttribute(
        "d", "M " + path.pa.x + " " + path.pa.y +
        " Q " + path.pc.x + " " + path.pc.y +
        " " + path.pb.x + " " + path.pb.y);
      const external = link.src === "internet" || link.dst === "internet";
      link.el.setAttribute("stroke", external ? COLORS.external : COLORS.internal);
      link.el.setAttribute("stroke-width", 2);
      link.el.setAttribute("fill", "none");
      link.el.setAttribute("marker-end",
        "url(#arrow-" + (external ? "external" : "internal") + ")");
    }
  }

  // --- packets ------------------------------------------------------------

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
    const count = Math.min(4, Math.max(1, Math.ceil(Math.log10(bytes + 10))));
    const radius = Math.min(7, 2.5 + Math.log10(bytes + 1) * 0.9);
    const external = message.src === "internet" || message.dst === "internet";
    const color = external ? COLORS.external : COLORS.internal;
    const start = performance.now();
    for (let index = 0; index < count; index += 1) {
      const dot = svg("circle", {
        r: radius, fill: color, stroke: "#0c322c", "stroke-width": 1,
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
    const alive = [];
    for (const dot of this.dots) {
      const t = (now - dot.start - dot.delay) / dot.duration;
      if (t < 0) {
        alive.push(dot);
        continue;
      }
      if (t >= 1) {
        dot.el.remove();
        continue;
      }
      const path = this.computePath(dot.link);
      if (!path) {
        alive.push(dot);
        continue;
      }
      const point = quadPoint(path.pa, path.pc, path.pb, t);
      dot.el.setAttribute("cx", point.x);
      dot.el.setAttribute("cy", point.y);
      alive.push(dot);
    }
    this.dots = alive;
    if (alive.length) {
      requestAnimationFrame(this.step);
    } else {
      this.rafActive = false;
    }
  }

  // --- eBPF comets --------------------------------------------------------

  pulse(category, nodeId, containerName) {
    const badge = this.sources.querySelector(
      '[data-category="' + category + '"]');
    if (badge) {
      badge.classList.remove("pulse");
      void badge.offsetWidth;
      badge.classList.add("pulse");
      setTimeout(() => badge.classList.remove("pulse"), 520);
    }
    if (!badge || document.hidden) return;
    const key = category + "|" + nodeId;
    const now = performance.now();
    if (now - (this.cometLast.get(key) || 0) < 800) return;
    this.cometLast.set(key, now);
    if (this.comets >= MAX_COMETS) return;

    const box = this.nodeBox(nodeId);
    if (!box) return;
    const stageRect = this.stage.getBoundingClientRect();
    const badgeRect = badge.getBoundingClientRect();
    const from = {
      x: badgeRect.left + badgeRect.width / 2 - stageRect.left,
      y: badgeRect.top - stageRect.top,
    };
    const to = this.borderPoint(box, from);
    this.spawnComet(category, from, to, nodeId, containerName);
  }

  spawnComet(category, from, to, nodeId, containerName) {
    const color = COLORS[category] || COLORS.internal;
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const length = Math.hypot(dx, dy) || 1;
    const normal = { x: -dy / length, y: dx / length };
    const control = {
      x: (from.x + to.x) / 2 + normal.x * 12,
      y: (from.y + to.y) / 2 + normal.y * 12,
    };

    const gradientId = "comet-" + (this.gradientId += 1);
    const gradient = svg("linearGradient", {
      id: gradientId, gradientUnits: "userSpaceOnUse",
    });
    gradient.append(svg("stop", { offset: "0", "stop-color": color,
                                  "stop-opacity": 0.95 }));
    gradient.append(svg("stop", { offset: "1", "stop-color": color,
                                  "stop-opacity": 0 }));
    const defs = svg("defs");
    defs.append(gradient);
    const tail = svg("polygon", { fill: "url(#" + gradientId + ")" });
    const head = svg("circle", {
      r: 6, fill: color, stroke: "#ffffff", "stroke-width": 1.5,
    });
    const group = svg("g", { class: "ebpf-layer-dot" });
    group.append(tail, head);
    this.ebpfSvg.append(defs, group);

    // The tail is sized from the path, so a short hop keeps a readable wake
    // instead of a stub, and a long one does not paint half the stage.
    const duration = 1600;
    const tailLength = Math.min(150, Math.max(48, length * 0.55));
    this.comets += 1;
    const started = performance.now();
    const animate = (now) => {
      const t = Math.min(1, (now - started) / duration);
      const point = quadPoint(from, control, to, t);
      const back = quadPoint(from, control, to, Math.max(0, t - 0.12));
      head.setAttribute("cx", point.x);
      head.setAttribute("cy", point.y);
      let dirX = point.x - back.x;
      let dirY = point.y - back.y;
      const norm = Math.hypot(dirX, dirY) || 1;
      dirX /= norm;
      dirY /= norm;
      const span = Math.min(tailLength, length * t);
      const neck = span * 0.62;
      const tip = { x: point.x - dirX * span, y: point.y - dirY * span };
      const side = { x: -dirY * 7, y: dirX * 7 };
      tail.setAttribute("points",
        point.x + "," + point.y + " " +
        (point.x - dirX * neck + side.x) + "," + (point.y - dirY * neck + side.y) +
        " " + tip.x + "," + tip.y + " " +
        (point.x - dirX * neck - side.x) + "," + (point.y - dirY * neck - side.y));
      gradient.setAttribute("x1", point.x);
      gradient.setAttribute("y1", point.y);
      gradient.setAttribute("x2", tip.x);
      gradient.setAttribute("y2", tip.y);
      if (t < 1) {
        requestAnimationFrame(animate);
      } else {
        group.remove();
        defs.remove();
        this.comets -= 1;
        const entry = this.entries.get(nodeId);
        if (entry) {
          entry.el.classList.add("arrival");
          setTimeout(() => entry.el.classList.remove("arrival"), 500);
        }
      }
    };
    requestAnimationFrame(animate);
  }
}
