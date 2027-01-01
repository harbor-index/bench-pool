"""Follow result citations and refresh public evidence for reviewed evaluations."""

import argparse
import datetime as dt
import http.client
import json
import re
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from bp import common
from bp.collect import boards, radar, reports
from bp.judge import packets, queue, records
from bp.judge.release_material import Article, material

DAILY_LIMIT = 24
SPACES = "https://huggingface.co/spaces/"


def live_board(entry):
    """Refresh an indexed table from its own structured endpoint, retaining its methodology."""
    urls = {row.get("url") for row in entry.get("scores", ())}
    if len(urls) != 1:
        return
    url = urls.pop() or ""
    if not url.startswith("https://api.zeroeval.com/leaderboard/benchmarks/"):
        return
    data = common.fetch_json(url, timeout=20)
    if data.get("benchmark_id") != entry["source_id"]:
        raise ValueError("different board id")
    rows = [dict(row, source_url=url, model=row.get("model_name"), organization=row.get("organization_name"),
                 score=row.get("benchmark_score"), model_release_date=row.get("release_date"))
            for row in data["entries"]]
    fresh = radar.board_scores(rows, data)
    if fresh["scores"]:
        entry.update(fresh, retrieved=common.now())


def papers(name, sort="submittedDate"):
    query = urllib.parse.urlencode({"search_query": f'all:"{name}"', "sortBy": sort,
                                    "sortOrder": "descending", "max_results": 5})
    feed = ET.fromstring(packets.arxiv_fetch("https://export.arxiv.org/api/query?" + query))
    for item in feed.findall("{*}entry"):
        yield item.findtext("{*}id", ""), item.findtext("{*}published", "")[:10]


def leads(entry):
    """Keep the board leader, latest published run and newest model distinct."""
    rows = entry.get("scores", ())
    selected = [entry.get("top")]
    for field in ("model_released", "reported_at", "date"):
        row = max((r for r in rows if r.get(field)), key=lambda r: r[field], default=None)
        if row and row not in selected:
            selected.append(row)
    return [r for r in selected if r]


def model_cards(entry):
    for row in leads(entry):
        if row.get("run_source") or not row.get("self_reported"):
            continue
        slug = row.get("model_id") or row.get("model")
        org = reports.key(row.get("org") or "")
        if not slug or not org:
            continue
        query = urllib.parse.urlencode({"search": slug, "sort": "downloads", "limit": 20})
        for hit in common.fetch_json("https://huggingface.co/api/models?" + query, timeout=20):
            owner, _, name = hit["id"].partition("/")
            if reports.key(name) == reports.key(slug.split("/")[-1]) and org in reports.key(owner):
                yield f"https://huggingface.co/{hit['id']}/raw/main/README.md"
                break


def read(url):
    """Keep supplementary downloads out of the release cache. Resume from the saved text."""
    report = reports.cache_path(url)
    download = common.WORK / "linked-documents" / report.name
    versioned = re.fullmatch(r"https://arxiv.org/pdf/[0-9.]+v[0-9]+", url)
    for path in (download, report):
        if not path.is_file():
            continue
        saved = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc).date()
        if versioned or saved == common.today():
            return reports.read(url, offline=True, path=path)
    return reports.read(url, offline=False, path=download)


def scoring_files(page):
    """Follow repositories cited in the scoring instructions. Read source as text only."""
    repos = dict.fromkeys(re.findall(r'''href=["']https://github\.com/([\w.-]+/[\w.-]+)/?["']''', page))
    for repo in list(repos)[:2]:
        try:
            tree = common.fetch_json(f"https://api.github.com/repos/{repo}/git/trees/HEAD?recursive=1",
                                     headers=common.github_headers(), timeout=20, tries=2)
            paths = [e["path"] for e in tree["tree"] if e["type"] == "blob"
                     and re.fullmatch(r"(?:[\w-]+/)*(?:scoring|grader|score)\.(?:md|py)", e["path"], re.I)]
            for path in sorted(paths, key=len)[:2]:
                url = f"https://raw.githubusercontent.com/{repo}/{tree['sha']}/{path}"
                body = read(url)
                if len(body) <= packets.PAGE_LIMIT:
                    yield url, body.decode(errors="replace")
        except (OSError, ValueError, common.FetchError, http.client.HTTPException) as err:
            common.warn(f"{repo}: {err}")


def methods(url, html):
    """Read the board's own linked scoring instructions with its table."""
    origin = urllib.parse.urlsplit(url)
    links = dict.fromkeys(urllib.parse.urljoin(url, path) for path in
                          re.findall(r'''href=["']([^"'#]+)["']''', html, re.I)
                          if re.search(r"/(?:methodology|protocol|scoring|evaluation-rules|faqs?)/?$", path, re.I))
    for link in [u for u in links if u != url and urllib.parse.urlsplit(u)[:2] == origin[:2]][:2]:
        try:
            body = read(link)
            if not body.startswith(b"%PDF"):
                page = body.decode(errors="replace")
                text = packets.html_to_text(page)
                if text:
                    yield link, text[:packets.PAGE_LIMIT]
                    yield from scoring_files(page)
        except (OSError, ValueError, http.client.HTTPException) as err:
            common.warn(f"{link}: {err}")


def space_table(url):
    """Read published result files at one revision without running the Space."""
    info = json.loads(read(url.replace("/spaces/", "/api/spaces/", 1)))
    if not info.get("id") or not info.get("sha"):
        raise ValueError("missing project revision")
    project = SPACES + info["id"]
    revision = project + "/resolve/" + info["sha"] + "/"
    paths = [item["rfilename"] for item in info.get("siblings", [])]
    tables = [p for p in paths if re.search(r"(?:^|[/_.-])(?:leaderboard|scores?|results?)(?:[/_.-]|$)", p, re.I)
              and p.lower().endswith((".csv", ".tsv", ".json"))]
    if not tables:
        if "index.html" not in paths:
            raise ValueError("no published table or static page")
        source = revision + "index.html"
        page = article(read(source).decode(errors="replace"))
        if not page:
            raise ValueError("no readable static page")
        return {"url": project, "kind": "page", "page_url": source, "text": page}
    text = info["id"]
    if "README.md" in paths:
        text += "\n" + read(revision + "README.md").decode(errors="replace")[:packets.PAGE_LIMIT]
    files = []
    remaining = packets.TOTAL_LIMIT - len(text)
    for path in sorted(tables)[:20]:
        source = revision + urllib.parse.quote(path)
        body = read(source).decode("utf-8-sig", errors="replace")
        table = path + "\n" + body
        if len(table) < remaining and body.strip() and not body.startswith("version https://git-lfs"):
            files.append((source, table))
            remaining -= len(table) + 1
    if not files:
        raise ValueError("no readable result tables within the document budget")
    if len(files) < len(tables):
        text += f"\nPartial source: {len(files)} of {len(tables)} files included."
    return {"url": project, "kind": "leaderboard", "text": text, "tables": files}


def article(html):
    page = Article()
    page.feed(html)
    page.close()
    page.flush()
    return packets.paper_excerpt("\n".join(page.blocks), packets.TOTAL_LIMIT)


def linked_documents(benchmarks, references, *, failures=None):
    """One download per URL. Each evaluation reads its own evidence independently."""
    from bp.priority import top_of

    index = common.by_id(benchmarks)
    titles = {b["id"]: [b["name"], *b.get("aliases", [])] for b in benchmarks}
    families = defaultdict(list)
    for bid in titles:
        families[top_of(bid, index)].append(bid)
    labels = [(family, reports.label_words(name), reports.searchable_label(name))
              for family, bids in families.items() for i in bids for name in titles[i] if reports.key(name)]
    visited = set()
    for url, dates in references.items():
        if not url.startswith("https://"):
            continue
        owners = dict.fromkeys(top_of(bid, index) for bid in dates)
        try:
            if url.startswith(SPACES):
                board = space_table(url)
                for bid in dates:
                    key = bid, board["url"]
                    if key not in visited:
                        visited.add(key)
                        yield {"benchmark": bid, **board}
                continue
            body = read(url)
            if body.startswith(b"%PDF"):
                for family in owners:
                    names = [n for i in families[family] for n in titles[i]]
                    blocks, _ = material(body, names)
                    text = "\n".join(f"[{k}]\n{v['text']}" for k, v in blocks.items())
                    content = reports.key(text)
                    if any(reports.key(n) in content for n in names if n):
                        for bid in families[family]:
                            yield {"benchmark": bid, "url": url, "date": dates.get(bid), "text": text}
                continue
        except (OSError, ValueError, EOFError, http.client.HTTPException, subprocess.SubprocessError) as err:
            common.warn(f"{url}: {err}")
            if failures is not None:
                for bid in dates:
                    failures[bid].append(url)
            continue

        html = body.decode("utf-8", "replace")
        if url.endswith(".md"):
            kind = "model card"
            text = re.sub(r'\s+(?:style|class|align)="[^"]*"', "", html)
            notes = []
        else:
            kind = "page"
            text = article(html)
            notes = list(methods(url, html))
        text = packets.paper_excerpt(text, packets.TOTAL_LIMIT)
        words = reports.label_words(text)
        cells = {reports.label_words(s) for s in re.findall(r"(?:\||<t[dh][^>]*>)([^|\n<]+)(?=\||</t[dh]>)", text)}
        mentioned = dict.fromkeys(f for f, label, searchable in labels
                                  if label in cells or (searchable or f in owners) and label in words)
        for bid in (i for family in mentioned for i in families[family]):
            yield {"benchmark": bid, "url": url, "kind": kind, "date": dates.get(bid),
                   "text": text, "notes": notes}


def save_document(state, doc):
    text, url = doc["text"], doc["url"]
    sections = [(doc.get("kind", "paper"), doc.get("page_url", url), 0, len(text))]
    for key, kind in (("notes", "method"), ("tables", "table")):
        for link, extra in doc.get(key, ()):
            start = len(text) + 1
            text += "\n" + extra
            sections.append((kind, link, start, len(text)))
    digest = common.digest(url, text, doc.get("date") or "", *(link for _, link, _, _ in sections if link != url))
    records.save_sources(state, {"input": digest, "text": text, "sections": sections})
    row = {"benchmark": doc["benchmark"], "url": url, "date": doc.get("date"), "input": digest}
    if doc.get("tables"):
        row["tables"] = len(doc["tables"])
    return row


def project_links(docs, names):
    """Follow published board links and named project sites, one hop from the source packet."""
    labels = {common.norm(name) for name in names} - {""}
    seen = {doc["url"].rstrip("/") for doc in docs.values()}
    for doc in docs.values():
        for url in re.findall(r"""https://(?:[\w-]+\.github\.io|hub\.harborframework\.com|huggingface\.co/spaces)/[^\s#<>"'\])\\|]*""",
                              doc["text"]):
            url = url.rstrip(".,")
            if url.startswith(SPACES):
                slug = re.match(r"[\w.-]+/([\w.-]+)", url[len(SPACES):])
                if not slug or not any(label in common.norm(slug[1]) for label in labels):
                    continue
                url = SPACES + slug[0]
            if url.rstrip("/") in seen:
                continue
            seen.add(url.rstrip("/"))
            if board := boards.hub_reference(url):
                yield url, board
            elif url.startswith(SPACES):
                yield url, None
            elif ".github.io/" in url:
                project = common.norm(url.split("://", 1)[1].replace(".github.io", ""))
                if any(label in project for label in labels):
                    yield url, None


def collect(benchmarks, entries, *, search=False, selected=None, failures=None, projects=()):
    from bp.priority import source_matcher

    match = source_matcher(benchmarks)
    refs = defaultdict(dict)
    for bid, url in projects:
        refs[url][bid] = None
    for entry in entries:
        bid = match(entry)
        if not bid:
            continue
        if search:
            try:
                for url in model_cards(entry):
                    refs[url][bid] = None
            except (common.FetchError, ValueError) as err:
                common.warn(f"{entry['name']}: model card search: {err}")
                if failures is not None:
                    failures[bid].append("model cards")
        for row in entry.get("scores", ()):
            url = row.get("run_source") or row.get("url")
            if url:
                canonical = reports.document_url(url)
                if row.get("run_source") or canonical != url or url.startswith("https://arxiv.org/pdf/"):
                    refs[canonical].setdefault(bid, row.get("reported_at"))
    if search:
        for b in benchmarks:
            bid, name = b["id"], b["name"]
            if selected is not None and bid not in selected:
                continue
            for order, limit in (("submittedDate", 2), ("relevance", 1)):
                try:
                    for url, date in list(papers(name, order))[:limit]:
                        if packets.arxiv_of(b) != url.rsplit("/", 1)[-1].split("v")[0]:
                            refs[reports.document_url(url)][bid] = date
                except (common.FetchError, ET.ParseError) as err:
                    common.warn(f"{name}: paper search: {err}")
                    if failures is not None:
                        failures[bid].append(order)
    yield from linked_documents(benchmarks, refs, failures=failures)


def signature(bench, entries, source=None):
    """Follow changes to discovery leads without re-reading every model on the board."""
    sources = [(entry["name"], entry.get("source_id"), leads(entry),
                sorted({r["run_source"] for r in entry.get("scores", ()) if r.get("run_source")}))
               for entry in entries]
    return common.digest(bench["name"], json.dumps(bench.get("aliases", [])), source or "",
                         json.dumps(sources, sort_keys=True))


def due(state, benchmarks, by_id, saved, today, profiles, *, refresh=True):
    pending = []
    for b in benchmarks:
        bid = b["id"]
        prev = saved.get(bid, {})
        checked = prev.get("checked", "")
        interval = 7 if prev.get("missed") or by_id[bid] else 30
        changed = prev.get("input") != signature(b, by_id[bid], profiles[bid].get("input"))
        stale = refresh and checked <= (today - dt.timedelta(days=interval)).isoformat()
        if changed or stale or any(not records.source_path(state, d["input"]).exists()
                                   for d in prev.get("documents", [])):
            pending.append((not changed, checked, bid))
    return [i for _, _, i in sorted(pending)]


def inputs(catalogue, boards, cards):
    from bp.priority import source_matcher, top_of

    match = source_matcher(catalogue)
    index = common.by_id(catalogue)
    families = defaultdict(list)
    roots = {bid: top_of(bid, index) for bid in index}
    for entry in [*boards.get("benchmarks", []), *cards.get("benchmarks", [])]:
        if bid := match(entry):
            families[roots[bid]].append(entry)
    return roots, {bid: families[root] for bid, root in roots.items()}


def main(argv=None):
    from bp.priority import source_matcher

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--ids-file", type=Path)
    parser.add_argument("--backfill", action="store_true", help="resume saved searches regardless of age")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--limit", type=int)
    size.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    state = args.state_dir
    requested = set(queue.read_ids(None, args.ids_file)) if args.ids_file else None
    catalogue = common.read_jsonl(state / "benchmarks.jsonl")
    profiles = common.by_id(common.read_jsonl(state / "profiles.jsonl"))
    common.apply_relationships(catalogue, profiles)
    targets = [b for b in catalogue if queue.reviewed(profiles.get(b["id"]))
               and (requested is None or b["id"] in requested)]
    snapshots = common.read_json(state / "leaderboards.json", {})
    direct = common.read_json(state / "boards.json", {})
    cards = common.read_json(state / "model_cards.json", {})
    roots, by_id = inputs(catalogue, snapshots, cards)
    match = source_matcher(catalogue)
    path = state / "score_sources.jsonl"
    saved = common.by_id(common.read_jsonl(path))
    today = common.today()
    pending = due(state, targets, by_id, saved, today, profiles, refresh=not args.backfill)
    limit = args.limit if args.limit is not None else None if args.all or requested is not None else DAILY_LIMIT
    selected = pending[:limit]
    indexed = common.by_id(targets)
    names = {b["id"]: [b["name"], *b.get("aliases", [])] for b in catalogue}
    failures = defaultdict(list)
    documents = checked = 0
    refreshed = set()
    for start in range(0, len(selected), 16):
        if common.daily_deadline_reached():
            break
        batch = set(selected[start:start + 16])
        families = {roots[bid] for bid in batch} - refreshed
        refreshed.update(families)
        tables = [e for e in snapshots.get("benchmarks", []) if roots.get(match(e)) in families]
        for e in tables:
            try:
                live_board(e)
            except (common.FetchError, ValueError) as err:
                common.warn(f"{e['name']}: {err}")
                failures[match(e)].append(e["url"])
        radar.add_board_context(tables, limit=len(tables))
        if tables:
            common.write_json(state / "leaderboards.json", snapshots)
        projects, linked = [], {}
        for bid in sorted(batch):
            docs = records.sources(state, profiles[bid].get("input"), indexed[bid]) or {}
            for url, board in project_links(docs, names[bid] + names[roots[bid]]):
                if board:
                    linked[board] = bid
                else:
                    projects.append((bid, url))
        for (slug, name), bid in linked.items():
            url = boards.hub_url(slug, name)
            page = boards.read_page(direct.setdefault("pages", {}), url, today.isoformat(),
                                    lambda: [boards.hub_board(slug, name)])
            if page.get("error"):
                failures[bid].append(url)
        if linked:
            common.write_json(state / "boards.json", direct)
        incoming = [entry for family in sorted(families) for entry in by_id[family]]
        for doc in collect(catalogue, incoming, search=True, selected=batch, failures=failures, projects=projects):
            bid = doc["benchmark"]
            if bid not in indexed:
                continue
            row = saved.setdefault(bid, {"id": bid, "documents": []})
            sources = {d["url"]: d for d in row["documents"]}
            previous = sources.get(doc["url"])
            if previous and not doc.get("date"):
                doc["date"] = previous.get("date")
            sources[doc["url"]] = save_document(state, doc)
            row["documents"] = list(sources.values())
            documents += 1
        for bid in batch:
            row = saved.setdefault(bid, {"id": bid, "documents": []})
            row.update(checked=today.isoformat(), input=signature(indexed[bid], by_id[bid], profiles[bid].get("input")),
                       missed=failures[bid])
        common.write_jsonl(path, [saved[bid] for bid in sorted(saved)])
        checked += len(batch)
        common.say(f"evidence: {checked}/{len(selected)} checked, {documents} linked documents")
    common.say("RESULT " + json.dumps(dict(queued=len(pending), checked=checked,
                                         missed=sum(map(len, failures.values())), documents=documents)))


if __name__ == "__main__":
    main()
