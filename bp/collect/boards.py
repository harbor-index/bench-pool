"""Read public leaderboard evidence directly, independently of the Radar snapshots."""

import argparse
import json
from pathlib import Path
import re

from bp import common
from bp.collect.harbor import HUB_PAGE
from bp.judge.packets import html_to_text

AA = "https://artificialanalysis.ai/evaluations"
HUB_READ = "https://api.harborframework.com/functions/v1/leaderboard-read"


def evaluations(html):
    return list(dict.fromkeys(AA + "/" + slug for slug in re.findall(r'href="/evaluations/([\w-]+)/?"', html)))


def project_links(html, *names):
    """Accept a single matching project site and repository. Ignore harnesses and example tasks."""
    keys = {common.norm(name) for name in names}
    links = []
    for pattern in (r'https://(?:www\.)?([\w-]+)\.[a-z]+', r'https://github\.com/[\w.-]+/([\w.-]+)'):
        found = {url for url, name in re.findall(r'href="(' + pattern + r')/?"', html)
                 if common.norm(name) in keys}
        if len(found) == 1:
            links.extend(found)
    return links


def artificial_analysis(url, html):
    """Use the labeled headline and the methodology for that evaluation, never cost or token rankings."""
    text = html_to_text(html)
    result = re.search(r"(?m)^ *(.{1,140}?) scores the highest on (.+?) with a score of (\d+(?:,\d{3})*(?:\.\d+)?)(%?)(?=[,.\s]|$)", text)
    if not result:
        raise ValueError("no labeled leading result")
    model, title, number, suffix = result.groups()
    context = text.partition("Background")[2].partition("Methodology")[0].strip()
    row = {"model": model, "score": float(number.replace(",", "")), "quote": result[0].strip()}
    if suffix:
        row.update(unit="percent", scale=100)
    slug = url.rsplit("/", 1)[1]
    return {"source": "Artificial Analysis", "name": title, "url": url, "aliases": [slug],
            "links": project_links(html, title, slug), "context": context[:3000], "scores": [row]}


def hub_names(slug, html):
    org, name = slug.split("/")
    path = f"/orgs/{org}/datasets/{name}/latest/leaderboards/"
    return sorted(set(re.findall(r'href="' + re.escape(path) + r'([\w.-]+)(?:/|")', html)))


def hub_board(slug, name):
    """Hub datasets can host several leaderboards, each with its own ranking column."""
    page = 1
    rows = []
    while True:
        query = {"package": slug, "name": name, "page": page, "page_size": 100}
        reply = common.fetch_json(HUB_READ, headers={"Content-Type": "application/json"},
                                  data=json.dumps(query).encode(), timeout=20, tries=2)
        board = reply["leaderboard"]
        if board["package"] != slug or board["name"] != name:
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
    org, dataset = board["package"].split("/")
    url = f"https://hub.harborframework.com/orgs/{org}/datasets/{dataset}/latest/leaderboards/{board['name']}"
    scores = []
    for item in rows:
        if item["status"] != "display":
            continue
        meta, metrics = item["metadata"], item["metrics"]
        model = (meta.get("model_display") or {}).get("label") or meta.get("model")
        agent = (meta.get("agent_display") or {}).get("label") or meta.get("agent")
        score = metrics.get(field.split(".")[1])
        if not isinstance(model, str) or type(score) not in (float, int):
            continue
        display = metrics.get((column.get("display_accessor") or "").removeprefix("metrics.")) or ""
        row = {"model": model, "agent": agent, "score": score, "trials": item.get("n_trials"),
               "effort": meta.get("reasoning_effort"), "date": (item.get("created_at") or "")[:10] or None,
               "url": f"{url}/entries/{item['id']}", "quote": f"{model} | {agent or ''} | {metric}: {score} {display}".strip()}
        if ranking.get("direction") == "asc":
            row["lower_is_better"] = True
        percent = re.search(r"(\d+(?:\.\d+)?)%", str(display))
        if percent and abs(float(percent[1]) - score) < 0.051:
            row.update(unit="percent", scale=100)
        scores.append(row)
    if not scores:
        raise ValueError("no public model results")
    return {"name": dataset, "source": "Harbor Hub", "url": url, "metric": metric, "scores": scores,
            "context": f"{board['title']}. {board.get('description') or ''} Trials count runs, including repeats."}


def refresh(previous, hub, today, *, limit=20, known=()):
    """Rotate through the catalogue. Preserve each last successful reading on a failed fetch."""
    pages = dict(previous.get("pages", {}))
    stamp = today.isoformat()
    attempted = failed = 0

    def check(url, read):
        nonlocal attempted, failed
        attempted += 1
        old = pages.get(url, {})
        try:
            data = read(common.fetch_text(url, timeout=20, tries=2))
            if not data and (url == AA or old.get("data")):
                raise ValueError("previously visible entries missing")
            pages[url] = {"checked": stamp, "success": stamp, "data": data}
        except (common.FetchError, ValueError, KeyError, IndexError) as err:
            failed += 1
            pages[url] = {**old, "checked": stamp, "error": str(err)[:160]}
            common.warn(f"{url}: {err}")

    check(AA, evaluations)

    def rotate(urls):
        return sorted(urls, key=lambda u: pages.get(u, {}).get("checked", ""))[:limit]

    for url in rotate(pages[AA].get("data", [])):
        check(url, lambda html: [artificial_analysis(url, html)])
    candidates = {f"{HUB_PAGE}/{h['slug']}": h["slug"] for h in hub}
    # Revisit active boards ahead of packages with no leaderboard.
    active = [u for u in candidates if pages.get(u, {}).get("data") or (u in known and u not in pages)]
    for url in rotate(active) + rotate([u for u in candidates if u not in active]):
        slug = candidates[url]
        check(url, lambda html: [hub_board(slug, name) for name in hub_names(slug, html)])
    return {"pages": pages}, {"attempted": attempted, "ok": attempted - failed, "failed": failed}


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
    args = parser.parse_args(argv)
    path = args.state_dir / "boards.json"
    hub = common.read_json(args.state_dir / "harbor.json", {}).get("hub", [])
    known = {r["url"].rstrip("/") for p in common.read_jsonl(args.state_dir / "profiles.jsonl")
             for r in (p.get("best_reported"), *p.get("other_results", [])) if r and r.get("url")}
    state, stats = refresh(common.read_json(path, {}), hub, common.today(), limit=args.limit, known=known)
    common.write_json(path, state)
    common.say("RESULT " + json.dumps(dict(stats, boards=sum(1 for _ in entries(state)))))
    return int(not stats["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
