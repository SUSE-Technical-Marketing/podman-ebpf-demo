// Rolling eBPF feed. Dynamic text is always set with textContent.

const MAX_ITEMS = 120;
const MAX_PENDING = 100;

export class Feed {
  constructor(list, button) {
    this.list = list;
    this.button = button;
    this.empty = list.querySelector(".feed-empty");
    this.paused = false;
    this.pending = [];
    this.count = 0;
    button.addEventListener("click", () => this.toggle());
  }

  toggle() {
    this.paused = !this.paused;
    this.button.classList.toggle("is-paused", this.paused);
    if (!this.paused) {
      const pending = this.pending.splice(0);
      for (const entry of pending) this.render(entry);
    }
  }

  add(entry) {
    if (!entry || entry.type !== "ebpf") return;
    if (this.paused) {
      this.pending.push(entry);
      if (this.pending.length > MAX_PENDING) this.pending.shift();
      return;
    }
    this.render(entry);
  }

  render(entry) {
    const item = document.createElement("li");
    item.className = "feed-item";
    item.dataset.category = entry.category;

    const probe = document.createElement("span");
    probe.className = "probe";
    const label = entry.probe_label || { primary: entry.probe };
    probe.append(document.createTextNode(label.primary));
    if (label.secondary) {
      const secondary = document.createElement("span");
      secondary.className = "i18n-secondary";
      secondary.lang = label.lang;
      secondary.textContent = label.secondary;
      probe.append(secondary);
    }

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
    this.pending.length = 0;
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
