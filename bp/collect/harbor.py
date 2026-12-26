"""What Harbor already has: its dataset registry and the public datasets on Harbor Hub.

    python3 -m bp.collect.harbor

  registry  https://raw.githubusercontent.com/harbor-framework/harbor/main/registry.json
            (dataset name, version, task count, description)
  hub       the public package catalog behind https://hub.harborframework.com/datasets, read from
            the same API the `harbor` CLI uses (GET .../v1/packages/versions?type=dataset, paged by
            cursor, no sign-in). The listing web page is now drawn in the browser and holds no
            dataset links, so the first version's HTML scraping finds nothing; it is still tried as a
            fallback.

Writes data/state/harbor.json:
  {"as_of", "registry": [{"name", "version", "tasks", "description"}],
   "hub": [{"slug": "org/name", "title", "version", "tasks", "description", "published", "links"}]}

When one source fails or returns nothing, its previous list is kept.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

from bp import common
from bp.common import FetchError, say, warn

REGISTRY = "https://raw.githubusercontent.com/harbor-framework/harbor/main/registry.json"
HUB_API = "https://api.harborframework.com/functions/v1/api/v1/packages/versions"
# The API refuses requests without a version header. This is the version of the OpenAPI schema shipped
# with harbor-framework-client 0.7.0 (PyPI); update it when the API stops accepting it.
HUB_API_VERSION = "2026-12-03.relay"
HUB_PAGE = "https://hub.harborframework.com/datasets"
LINK_RE = re.compile(r"https?://(?:arxiv\.org/(?:abs|pdf)/[0-9.]+|github\.com/[\w.-]+/[\w.-]+|huggingface\.co/datasets/[\w.-]+/[\w.-]+|[\w.-]+\.[a-z]{2,}(?:/[^\s)\"'<>,;]*)?)")


def read_registry() -> list[dict]:
    reg = json.loads(common.fetch(REGISTRY, timeout=120))
    seen: dict[tuple, dict] = {}
    for d in reg:
        name = d.get("name")
        if name:
            seen[(name, d.get("version"))] = {"name": name, "version": d.get("version"),
                                              "tasks": len(d.get("tasks") or []),
                                              "description": (d.get("description") or "")[:300]}
    return sorted(seen.values(), key=lambda r: (r["name"], str(r["version"])))


def read_hub_api(max_pages: int = 200) -> list[dict]:
    head = {"Harbor-API-Version": HUB_API_VERSION, "Accept": "application/json"}
    latest: dict[str, dict] = {}
    cursor, pages = None, 0
    while pages < max_pages:
        q = {"type": "dataset", "page_size": "100"} | ({"cursor": cursor} if cursor else {})
        page = common.fetch_json(f"{HUB_API}?{urllib.parse.urlencode(q)}", headers=head, timeout=60)
        pages += 1
        for it in page.get("items") or []:
            if it.get("visibility") not in (None, "public") or it.get("yanked_at"):
                continue
            slug = f"{it.get('organization_name')}/{it.get('name')}"
            prev = latest.get(slug)
            newer = (it.get("published_at") or "") > (prev or {}).get("published", "")
            if prev is None or "latest" in (it.get("tags") or []) or (newer and "latest" not in prev["_tags"]):
                desc = (it.get("description") or "").strip()
                latest[slug] = {"slug": slug, "title": it.get("name"), "version": it.get("version"),
                                "tasks": it.get("task_count"), "description": desc[:300],
                                "published": (it.get("published_at") or "")[:10],
                                "links": sorted(set(u.rstrip(".") for u in LINK_RE.findall(desc)))[:5],
                                "_tags": it.get("tags") or []}
        cursor = page.get("next_cursor")
        if not cursor:
            break
        time.sleep(0.3)
    say(f"harbor: hub API: {pages} pages")
    for v in latest.values():
        v.pop("_tags")
    return sorted(latest.values(), key=lambda r: r["slug"])


def read_hub_html(max_pages: int = 60) -> list[dict]:
    """The first version's method: dataset links in the server-rendered listing pages."""
    slugs, page, last = set(), 1, 1
    while page <= last and page <= max_pages:
        listing = common.fetch_text(f"{HUB_PAGE}?page={page}")
        slugs |= set(re.findall(r'/datasets/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)', listing))
        last = max([last] + [int(p) for p in re.findall(r"[?&]page=(\d+)", listing)])
        page += 1
        time.sleep(1)
    return [{"slug": s, "title": s.split("/", 1)[1], "version": None, "tasks": None, "description": "",
             "published": "", "links": []} for s in sorted(slugs)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m bp.collect.harbor", description=__doc__.split("\n")[0])
    ap.add_argument("--state-dir", type=Path, default=common.STATE)
    path = ap.parse_args(argv).state_dir / "harbor.json"
    old = common.read_json(path, {}) or {}
    out = {"as_of": common.today().isoformat(), "registry": old.get("registry", []), "hub": old.get("hub", [])}
    ok = failed = 0
    try:
        reg = read_registry()
        if reg:
            out["registry"] = reg
            ok += 1
        else:
            failed += 1
            warn("harbor: registry is empty, kept the previous list")
    except (FetchError, ValueError) as exc:
        failed += 1
        warn(f"harbor: registry failed ({str(exc)[:120]}), kept the previous list")
    say(f"harbor: registry {len(out['registry'])} dataset versions, "
        f"{len({r['name'] for r in out['registry']})} names")

    hub, how = [], ""
    for how, reader in (("api", read_hub_api), ("html", read_hub_html)):
        try:
            hub = reader()
        except (FetchError, ValueError, KeyError) as exc:
            warn(f"harbor: hub {how} failed ({str(exc)[:120]})")
            hub = []
        if hub:
            break
    if hub and (len(hub) >= 0.5 * len(out["hub"]) or not out["hub"]):
        out["hub"] = hub
        ok += 1
    else:
        failed += 1
        warn(f"harbor: hub gave {len(hub)} datasets against {len(out['hub'])} before, kept the previous list")
    say(f"harbor: hub {len(out['hub'])} public datasets (via {how if hub else 'previous file'})")

    if not out["registry"] and not out["hub"]:
        print(f"RESULT {json.dumps({'attempted': 2, 'ok': 0, 'failed': 2})}")
        return 1
    common.write_json(path, out)
    print(f"RESULT {json.dumps({'attempted': 2, 'ok': ok, 'failed': failed, 'registry': len(out['registry']), 'hub': len(out['hub'])})}")
    return 0 if ok else 1     # both sources failed: the previous lists were kept, but nothing new was read


if __name__ == "__main__":
    sys.exit(main())
