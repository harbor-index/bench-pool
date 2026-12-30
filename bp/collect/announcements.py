"""Discover first-party release tables even when they have not appeared in Radar yet."""

import datetime as dt
import http.client
import xml.etree.ElementTree as ET
import re
from urllib.parse import urljoin, urlsplit

from bp import common
from bp.collect import reports, sources
from bp.judge.packets import html_to_text

FEEDS = {"OpenAI": sources.FEEDS["OpenAI"], "Anthropic": "https://www.anthropic.com/news",
         "Google DeepMind": "https://deepmind.google/blog/rss.xml"}
RELEASE = re.compile(r"^(?:introducing|announcing|releasing|meet|claude|gemini|gpt|o\d)\b", re.I)


def news(url, raw):
    host = urlsplit(url).netloc
    if raw.lstrip().startswith((b"<?xml", b"<rss")):
        for item in sources.parse_feed(raw):
            if item["link"] and urlsplit(item["link"]).netloc == host and RELEASE.search(item["title"]):
                yield item["link"], item["title"], item["day"]
        return
    for link, content in re.findall(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw.decode(), re.S):
        title = html_to_text(content).partition("\n")[0].strip()
        if RELEASE.search(title) and link.startswith("/") and not link.startswith("//"):
            yield urljoin(url, link), title, None


def candidates(raw, vendor, url, title, published, names):
    """Only first-party model columns make a release eligible for the report reader."""
    html = raw.decode("utf8", "replace")
    date = re.search(r'<time [^>]*datetime="(\d{4}-\d{2}-\d{2})', html, re.I)
    day = published or (date[1] if date else None)
    parser = reports.Tables()
    parser.feed(html)
    parser.close()
    models, ids = {}, set()
    for _, table in parser.tables:
        header = table[0]
        own = [h for h in header[1:] if len(reports.key(h)) >= 4 and reports.key(h) in reports.key(title)]
        if not own:
            continue
        models.update(dict.fromkeys(own))
        for row in table[1:]:
            if not row or len(row) != len(header):
                continue
            label = reports.key(row[0])
            # A category may precede the evaluation name. Prefer its most specific name.
            match = max((k for k in names if k in label), key=len, default=None)
            if match and names[match]:
                ids.add(names[match])
    if day and ids:
        card = dict(model=" / ".join(models), vendor=vendor, url=url, published=day, kind="release_post")
        return {"card": card, "targets": sorted(ids)}


def discover(registry, state, today):
    file = state / "announcements.json"
    saved = common.read_json(file, {"feeds": {}, "articles": {}})
    articles = saved["articles"]
    known, names = reports.inventory(registry)
    for b in common.read_jsonl(state / "benchmarks.jsonl"):
        name = reports.key(b["name"])
        if len(name) >= 6:
            names.setdefault(name, b["id"])
    known_urls = {u.rstrip("/") for u, _ in known}
    cutoff = (today - dt.timedelta(days=30)).isoformat()
    for vendor, url in FEEDS.items():
        failures = []
        try:
            links = list(news(url, common.fetch(url, timeout=20, tries=2)))
        except (common.FetchError, ValueError, ET.ParseError) as err:
            failures.append(str(err))
            links = []
        for link, title, day in links[:12]:
            if link.rstrip("/") in known_urls or (day and day < cutoff):
                continue
            last = articles.get(link, {})
            # Once admitted, only the report queue refreshes the document.
            if last.get("card") or last.get("checked", "") > (today - dt.timedelta(days=7)).isoformat():
                continue
            try:
                raw = reports.read(link, False)
                item = candidates(raw, vendor, link, title, day, names)
                articles[link] = {**(item or {}), "checked": today.isoformat()}
            except (OSError, ValueError, http.client.HTTPException) as err:
                failures.append(f"{link}: {err}")
        saved["feeds"][vendor] = {"url": url, "checked": today.isoformat(), "links": len(links), "errors": failures}
        for error in failures:
            common.warn(f"{vendor}: {error}")
    common.write_json(file, saved)
    return saved


def unregistered(state, registry):
    articles = common.read_json(state / "announcements.json", {}).get("articles", {})
    registered = {c["url"].rstrip("/") for b in registry for c in b.get("cards", [])}
    return {url: item for url, item in articles.items() if item.get("card") and url.rstrip("/") not in registered}


def entries(state, registry, articles=None):
    """Attach discoveries only to the report queue. Mentions on cards count separately."""
    leads = []
    if articles is None:
        articles = unregistered(state, registry)
        current = reports.inventory(registry)[0]
        current.update({(url, item["card"]["model"]): item["card"] for url, item in articles.items()})
        leads = [r for r in common.read_jsonl(state / "release_reports.jsonl")
                 if r.get("targets") and current.get((r["card"]["url"], r["card"]["model"])) == r["card"]]
    if not articles and not leads:
        return registry
    pool = common.by_id(common.read_jsonl(state / "benchmarks.jsonl"))
    index = {b["radar_id"]: {**b, "cards": list(b.get("cards", []))} for b in registry}
    for item in [*articles.values(), *leads]:
        for rid in item["targets"]:
            if rid in pool:
                index.setdefault(rid, {"radar_id": rid, "name": pool[rid]["name"], "cards": []})
            if rid in index and item["card"] not in index[rid]["cards"]:
                index[rid]["cards"].append(item["card"])
    return list(index.values())
