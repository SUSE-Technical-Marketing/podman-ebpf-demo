// Rolling eBPF feed. Dynamic text is always set with textContent.

const MAX_ITEMS = 120;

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
    this.empty = list.querySelector(".feed-empty");
    this.count = 0;
  }

  add(entry) {
    if (!entry || entry.type !== "ebpf") return;
    this.render(entry);
  }

  render(entry) {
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
    this.list.prepend(item);
    this.count += 1;
    while (this.count > MAX_ITEMS) {
      this.list.lastElementChild?.remove();
      this.count -= 1;
    }
    this.list.querySelector(".feed-empty")?.remove();
  }

  replace(entries) {
    this.list.replaceChildren();
    this.count = 0;
    for (const entry of entries) this.render(entry);
    if (!this.count && this.empty) this.list.append(this.empty);
  }
}

function describe(entry) {
  if (entry.src && entry.dst) {
    return entry.src + " -> " + entry.dst + (entry.port ? ":" + entry.port : "");
  }
  return entry.meta || "";
}
