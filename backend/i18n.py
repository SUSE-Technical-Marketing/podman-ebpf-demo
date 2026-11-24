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
    "pause": "Pause",
    "resume": "Resume",
    "sources": "eBPF Sources",
    "ip": "IP",
    "image": "Image",
    "empty_feed": "Waiting for events...",
    "probe_active": "eBPF Probes Active",
    "probe_down": "Reconnecting...",
    "templates": {
        "worker": "Worker",
        "load-gen": "Load generator",
        "egress-client": "Egress client",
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
        "egress-client": "Egress client",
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
                f'<span class="i18n-secondary" lang="{html.escape(dual["lang"])}">'
                f'{html.escape(dual["secondary"], quote=True)}</span>'
            )
        return markup

    def render(self, template_text: str, templates) -> str:
        options = "".join(
            f'<option value="{name}">{html.escape(self.text("templates", name))}'
            "</option>"
            for name in templates
        )
        sources = "".join(
            f'<span class="source-badge" data-category="{category}">'
            f'{self.html("probes", category)}</span>'
            for category in SOURCE_BADGES
        )
        values = {
            "title": self.html("title"),
            "subtitle": self.html("subtitle"),
            "lbl_containers": self.html("containers"),
            "lbl_events": self.html("events"),
            "lbl_template": self.html("template"),
            "btn_create": self.html("create"),
            "btn_destroy": self.html("destroy"),
            "btn_reset": self.html("reset"),
            "btn_pause": self.html("pause"),
            "btn_resume": self.html("resume"),
            "lbl_sources": self.html("sources"),
            "lbl_empty_feed": self.html("empty_feed"),
            "lbl_probe_active": self.html("probe_active"),
            "lbl_probe_down": self.html("probe_down"),
            "template_options": options,
            "sources": sources,
        }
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
