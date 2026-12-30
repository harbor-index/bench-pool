"""Read public leaderboard evidence directly, independently of the Radar snapshots."""

import argparse
import json
import math
from pathlib import Path
import re
import urllib.parse

from bp import common
from bp.collect.harbor import HUB_PAGE
from bp.judge.packets import html_to_text

AA = "https://artificialanalysis.ai/evaluations"
HUB_READ = "https://api.harborframework.com/functions/v1/leaderboard-read"


def evaluations(html):
    return list(dict.fromkeys(AA + "/" + slug for slug in re.findall(r'href="/evaluations/([\w-]+)/?"', html)))


def project_links(html, *names):
    """A release page may point at a shared repository and a versioned announcement."""
    keys = {common.norm(name) for name in names}
    slugs = {common.norm(name.replace(".", "-")) for name in names}
    keys.update(common.norm(re.sub(r"[\s_-]+v?\d+(?:\.\d+)*$", "", name, flags=re.I)) for name in names)
    links = []
    for pattern in (r'https://(?:www\.)?([\w-]+)\.[a-z]+', r'https://github\.com/[\w.-]+/([\w.-]+)'):
        found = {url for url, name in re.findall(r'href="(' + pattern + r')/?"', html)
                 if common.norm(name) in keys}
        if len(found) == 1:
            links.extend(found)
    articles = {url for url, slug in re.findall(r'href="(https://[\w.-]+/[\w./-]+/([\w.-]+))/?\"', html)
                if common.norm(slug) in slugs and not url.startswith(("https://github.com/", AA + "/"))}
    if len(articles) == 1:
        links.extend(articles)
    return links


def artificial_analysis(url, html):
    """Use the labeled headline and the methodology for that evaluation, never cost or token rankings."""
    text = html_to_text(html)
    result = re.search(r"(?m)^ *(.{1,140}?) scores the highest on (.+?) with a score of (\d+(?:,\d{3})*(?:\.\d+)?)(%?)(?=[,.\s]|$)", text)
    scores = []
    if result:
        model, title, number, suffix = result.groups()
        row = {"model": model, "score": float(number.replace(",", "")), "quote": result[0].strip()}
        if suffix:
            row.update(unit="percent", scale=100)
        scores.append(row)
    else:
        # Some evaluations describe several measures without naming an overall leader.
        heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", html, re.I | re.S)
        if not heading or "Methodology" not in text:
            raise ValueError("no evaluation heading or labeled leading result")
        title = html_to_text(heading[1]).split(":", 1)[0].strip()
    context = text.partition("Background")[2].partition("Methodology")[0].strip()
    if not context and not scores:
        context = text.partition("Methodology")[2].strip()
    slug = url.rsplit("/", 1)[1]
    return {"source": "Artificial Analysis", "name": title, "url": url, "aliases": [slug],
            "links": project_links(html, title, slug), "context": context[:3000], "scores": scores}


def hub_names(slug, html):
    org, name = slug.split("/")
    path = f"/orgs/{org}/datasets/{name}/latest/leaderboards/"
    return sorted(set(re.findall(r'href="' + re.escape(path) + r'([\w.-]+)(?:/|")', html)))


def hub_url(slug, name):
    org, dataset = slug.split("/")
    return f"https://hub.harborframework.com/orgs/{org}/datasets/{dataset}/latest/leaderboards/{name}"


def hub_reference(url):
    """Read explicit board identifiers, including older releases absent from the latest page."""
    link = urllib.parse.urlsplit(url)
    if link.scheme != "https" or link.netloc != "hub.harborframework.com":
        return None
    path = re.fullmatch(r"/orgs/([\w.-]+)/datasets/([\w.-]+)/[\w.-]+/leaderboards/([\w.-]+)/?", link.path)
    if path:
        return f"{path[1]}/{path[2]}", path[3]
    path = re.fullmatch(r"/datasets/([\w.-]+/[\w.-]+)(?:/[\w.-]+)?/?", link.path)
    board = urllib.parse.parse_qs(link.query).get("leaderboard", [])
    if path and len(board) == 1 and re.fullmatch(r"[\w.-]+", board[0]):
        return path[1], board[0]


def hub_label(meta, key):
    display = meta.get(key + "_display")
    if isinstance(display, dict):
        display = display.get("label")
    for value in (display, meta.get(key)):
        if isinstance(value, str) and value.strip():
            return value.strip()


def hub_board(slug, name):
    """Hub datasets can host several leaderboards, each with its own ranking column."""
    page = 1
    rows = []
    while True:
        query = {"package": slug, "name": name, "page": page, "page_size": 100}
        reply = common.fetch_json(HUB_READ, headers={"Content-Type": "application/json"},
                                  data=json.dumps(query).encode(), timeout=20, tries=2)
        board = reply["leaderboard"]
        if not isinstance(board, dict) or board.get("package") != slug or board.get("name") != name:
            raise ValueError("unexpected leaderboard")
        rows.extend(reply["rows"])
        if page >= reply["pagination"]["total_pages"]:
            break
        page += 1
    return hub_entry(board, rows)


def hub_entry(board, rows):
    ranking = board["rank_by"][0]
    field = ranking["accessor"]
    column = next((c for c in board["columns"] if c.get("accessor") == field), None)
    if not column or not field.startswith("metrics."):
        raise ValueError("no numeric ranking column")
    metric = column["header"]
    url = hub_url(board["package"], board["name"])
    scores = []
    for item in rows:
        if not isinstance(item, dict) or item.get("status") != "display" or not item.get("id"):
            continue
        meta, metrics = item.get("metadata"), item.get("metrics")
        if not isinstance(meta, dict) or not isinstance(metrics, dict):
            continue
        model, agent = hub_label(meta, "model"), hub_label(meta, "agent")
        score = metrics.get(field.split(".")[1])
        if not model or type(score) not in (float, int) or not math.isfinite(score):
            continue
        display = metrics.get((column.get("display_accessor") or "").removeprefix("metrics.")) or ""
        created = item.get("created_at")
        row = {"model": model, "agent": agent, "score": score, "trials": item.get("n_trials"),
               "effort": meta.get("reasoning_effort"), "date": created[:10] if isinstance(created, str) and created else None,
               "url": f"{url}/entries/{item['id']}", "quote": f"{model} | {agent or ''} | {metric}: {score} {display}".strip()}
        if ranking.get("direction") == "asc":
            row["lower_is_better"] = True
        percent = re.search(r"(\d+(?:\.\d+)?)%", str(display))
        if percent and abs(float(percent[1]) - score) < 0.051:
            row.update(unit="percent", scale=100)
        scores.append(row)
    if not scores:
        raise ValueError("no public model results")
    return {"name": board["package"].split("/")[1], "source": "Harbor Hub", "url": url, "metric": metric, "scores": scores,
            "context": f"{board['title']}. {board.get('description') or ''} Trials count runs, including repeats."}


def read_page(pages, url, stamp, read, field="data"):
    old = pages.get(url, {})
    if old.get("success") == stamp and field in old and not old.get("error"):
        return old
    try:
        data = read()
        if not data and (url == AA or old.get(field) or old.get("data")):
            raise ValueError("previously visible entries missing")
        pages[url] = {"checked": stamp, "success": stamp, field: data}
    except Exception as err:  # Keep the last successful response when a source fails.
        pages[url] = {**old, "checked": stamp, "error": str(err)[:160]}
        common.warn(f"{url}: {err}")
    return pages[url]


def refresh(previous, hub, today, *, limit=20, known=()):
    """Rotate through the catalogue. Preserve each last successful reading on a failed fetch."""
    pages = dict(previous.get("pages", {}))
    stamp = today.isoformat()
    attempted = failed = reused = 0

    def check(url, read, field="data"):
        nonlocal attempted, failed, reused
        old = pages.get(url)
        page = read_page(pages, url, stamp, read, field)
        if page is old:
            reused += 1
        else:
            attempted += 1
            failed += int("error" in page)
        if "error" not in page:
            return page[field]

    def fetch(url):
        return common.fetch_text(url, timeout=20, tries=2)

    catalog = check(AA, lambda: evaluations(fetch(AA)))
    if catalog:
        for url in set(previous.get("pages", {}).get(AA, {}).get("data", [])) - set(catalog):
            pages.pop(url, None)

    def rotate(urls):
        return sorted(urls, key=lambda u: pages.get(u, {}).get("checked", ""))[:limit]

    for url in rotate(pages[AA].get("data", [])):
        check(url, lambda: [artificial_analysis(url, fetch(url))])
    candidates = {}
    for package in hub:
        slug = package.get("slug") if isinstance(package, dict) else None
        if not isinstance(slug, str) or not re.fullmatch(r"[^/\s]+/[^/\s]+", slug):
            attempted += 1
            failed += 1
            common.warn("Hub catalogue: invalid package slug")
            continue
        candidates[f"{HUB_PAGE}/{slug}"] = slug
    # Revisit active boards ahead of packages with no leaderboard.
    active = [u for u in candidates if pages.get(u, {}).get("boards") or pages.get(u, {}).get("data")
              or (u in known and not pages.get(u, {}).get("success"))]
    for url in rotate(active) + rotate([u for u in candidates if u not in active]):
        slug = candidates[url]
        old = pages.get(url, {})
        names = check(url, lambda: hub_names(slug, fetch(url)), "boards")
        if not names:
            continue
        # Each board has its own last good response and observation date.
        current = {hub_url(slug, name): name for name in names}
        for entry in old.get("data", []):  # previously grouped by package
            if entry["url"] in current:
                pages[entry["url"]] = {**old, "data": [entry]}
        for board_url, name in current.items():
            check(board_url, lambda: [hub_board(slug, name)])
        for name in set(old.get("boards", [])) - set(names):
            pages.pop(hub_url(slug, name), None)
    return {"pages": pages}, {"attempted": attempted, "ok": attempted - failed, "failed": failed, "reused": reused}


def summary(state):
    """Report observation dates separately from publication dates."""
    counts = {}
    for url, page in state.get("pages", {}).items():
        name = "Artificial Analysis" if url.startswith(AA) else "Harbor Hub"
        stat = counts.setdefault(name, {"boards": 0, "failed": 0, "latest": "", "oldest": ""})
        stat["failed"] += int(bool(page.get("error")))
        if url == AA or not page.get("data"):
            continue
        stat["boards"] += len(page["data"])
        stamp = page["success"]
        stat["latest"] = max(stat["latest"], stamp)
        stat["oldest"] = min(stat["oldest"] or stamp, stamp)
    return counts


def entries(state):
    for url, page in state.get("pages", {}).items():
        if url != AA:
            yield from page.get("data", [])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--limit", type=int, default=20, help="pages per rotation")
    parser.add_argument("--all", action="store_true", help="read the complete board catalogue")
    args = parser.parse_args(argv)
    path = args.state_dir / "boards.json"
    hub = common.read_json(args.state_dir / "harbor.json", {}).get("hub", [])
    known = {r["url"].rstrip("/") for p in common.read_jsonl(args.state_dir / "profiles.jsonl")
             for r in (p.get("best_reported"), *p.get("other_results", [])) if r and r.get("url")}
    state, stats = refresh(common.read_json(path, {}), hub, common.today(),
                           limit=None if args.all else args.limit, known=known)
    common.write_json(path, state)
    common.say("RESULT " + json.dumps(dict(stats, boards=sum(1 for _ in entries(state)))))
    return int(bool(stats["attempted"]) and not stats["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
