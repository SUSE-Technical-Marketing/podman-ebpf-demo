"""Server-side bilingual labels.

English is the primary language and lives here; locales/<lang>.json only
carries translations. Every dynamic label travels to the browser as
{primary, secondary, lang} so the frontend never does i18n itself.
"""
import html
import json
from pathlib import Path
from string import Template

LOCALES = Path(__file__).resolve().parent / "locales"

EN = {
    "title": "Podman & eBPF Demo",
    "subtitle": "Live container topology, TCP flows and kernel events",
    "containers": "Containers",
    "events": "eBPF Events",
    "template": "Template",
    "create": "Create Container",
    "destroy": "Destroy Container",
    "reset": "Reset Demo",
    "sources": "eBPF Sources",
    "empty_feed": "Waiting for events...",
    "empty_filtered": "No matching events.",
    "filter": "Filter",
    "filter_category": "Event category",
    "filter_container": "Container",
    "filter_all": "All",
    "filter_search": "Search",
    "filter_search_placeholder": "Path, command, port...",
    "filter_apply": "Apply Filters",
    "filter_disable": "Disable Filters",
    "probe_active": "eBPF Probes Active",
    "probe_down": "Reconnecting...",
    "inspector_title": "Packet Inspector",
    "inspector_back": "Back",
    "inspector_plumbing": "Show TCP control",
    "inspector_waiting": "Capturing packets...",
    "inspector_ended": "Capture ended",
    "templates": {
        "random": "Random",
        "worker": "Worker",
        "load-gen": "Load generator",
        "queue": "Valkey queue",
        "database": "Postgres database",
    },
    "roles": {
        "traffic-gen": "Traffic generator",
        "load-gen": "Load generator",
        "api-gateway": "API gateway",
        "queue": "Queue",
        "database": "Database",
        "worker": "Worker",
        "internet": "Internet",
    },
    "probes": {
        "openat": "open()",
        "exec": "exec()",
        "create": "create",
        "tcp": "tcp",
        "close": "close()",
        "delete": "delete",
    },
}

# Badge order in the sources bar, with the category each one launches dots for.
SOURCE_BADGES = ("openat", "exec", "create", "tcp", "close", "delete")


class I18n:
    def __init__(self, lang: str):
        self.lang = None if lang in ("", "none") else lang
        self.data = EN
        if self.lang:
            path = LOCALES / f"{self.lang}.json"
            try:
                loaded = json.loads(path.read_text())
            except (OSError, ValueError):
                raise SystemExit(f"cannot load locale {path}")
            self.data = _overlay(EN, loaded)

    def label(self, *keys):
        """Primary (English) label."""
        return _lookup(EN, keys)

    def dual(self, *keys):
        if not self.lang:
            return {"primary": self.label(*keys), "secondary": None,
                    "lang": None}
        return {"primary": self.label(*keys),
                "secondary": _lookup(self.data, keys), "lang": self.lang}

    def dual_role(self, role: str) -> dict:
        return self._dual_or("roles", role)

    def dual_probe(self, category: str) -> dict:
        return self._dual_or("probes", category)

    def _dual_or(self, group: str, key: str) -> dict:
        try:
            return self.dual(group, key)
        except KeyError:
            return {"primary": key, "secondary": None, "lang": None}

    def text(self, *keys) -> str:
        """Plain dual-language text, for <option> and tooltips."""
        dual = self.dual(*keys)
        if dual["secondary"] and dual["secondary"] != dual["primary"]:
            return f"{dual['primary']} / {dual['secondary']}"
        return dual["primary"]

    def html(self, *keys) -> str:
        """Escaped dual-language markup for the SSR template."""
        dual = self.dual(*keys)
        markup = html.escape(dual["primary"], quote=True)
        if dual["secondary"]:
            markup += (
                f' <span class="i18n-secondary" lang="{html.escape(dual["lang"])}">'
                f'{html.escape(dual["secondary"], quote=True)}</span>'
            )
        return markup

    def render(self, template_text: str, templates) -> str:
        options = "".join(
            f'<option value="{name}"{" selected" if name == "random" else ""}>'
            f'{html.escape(self.text("templates", name))}</option>'
            for name in templates
        )
        sources = "".join(
            f'<span class="source-badge" data-category="{category}">'
            f'{self.html("probes", category)}</span>'
            for category in SOURCE_BADGES
        )
        filter_categories = "".join(
            f'<button type="button" class="filter-chip" '
            f'data-category="{category}" aria-pressed="false">'
            f'{self.html("probes", category)}</button>'
            for category in SOURCE_BADGES
        )
        values = {k: self.html(k) for k, v in EN.items() if isinstance(v, str)}
        values["template_options"] = options
        values["source_badges"] = sources
        values["filter_categories"] = filter_categories
        values["filter_all_text"] = html.escape(
            self.text("filter_all"), quote=True)
        values["filter_search_placeholder_text"] = html.escape(
            self.text("filter_search_placeholder"), quote=True)
        return Template(template_text).substitute(values)


def _lookup(node: dict, keys):
    for key in keys:
        node = node[key]
    return node


def _overlay(base: dict, extra: dict) -> dict:
    result = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _overlay(result[key], value)
        else:
            result[key] = value
    return result
