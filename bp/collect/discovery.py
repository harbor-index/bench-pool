"""Public catalogues and publication indexes. Metadata only, never execute a task."""

from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET

from bp import common

CATALOGS = {
    "inspect": ("Inspect Evals", "UKGovernmentBEIS/inspect_evals", "src/inspect_evals/", "README.md"),
    "lm_eval": ("LM Evaluation Harness", "EleutherAI/lm-evaluation-harness", "lm_eval/tasks/", ".yaml"),
    "opencompass": ("OpenCompass", "open-compass/opencompass", "opencompass/configs/datasets/", ".py"),
}
NAMES = (*CATALOGS, "openml", "acl", "datacite", "crossref")
AI = re.compile(
    r"\b(?:llms?|vlms?|agents?|agentic|multimodal|language models?|large reasoning models?|generative AI|vision.language|chatbots?)\b",
    re.I,
)
EVAL = re.compile(r"bench|evaluation suite|testbed|shared task|challenge dataset|\bevals?\b", re.I)


def tree(repo, branch):
    obj = common.fetch_json(
        f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1",
        headers=common.github_headers(),
        timeout=40,
        tries=2,
    )
    if obj.get("truncated") or not obj.get("tree"):
        raise ValueError(f"{repo}: incomplete directory listing")
    return obj["tree"]


def catalogue(name, record):
    label, repo, prefix, suffix = CATALOGS[name]
    paths = [
        item["path"][len(prefix) :]
        for item in tree(repo, "main")
        if item["path"].startswith(prefix) and item["type"] == "blob"
    ]
    families = {}
    for path in paths:
        folder, sep, file = path.partition("/")
        if not sep or folder.startswith(("_", ".")) or file.startswith("_"):
            continue
        if file.endswith(suffix):
            families.setdefault(folder, []).append(file)
    if not families:
        raise ValueError(f"{label}: no task directories")
    # Keep the task path, never attach the framework root as the authors' repo.
    files = set(paths)
    rows = []
    for folder, configs in sorted(families.items()):
        first = "README.md" if folder + "/README.md" in files else min(configs, key=lambda x: (len(x), x))
        url = f"https://raw.githubusercontent.com/{repo}/main/{prefix}" + urllib.parse.quote(
            folder + "/" + first
        )
        rows.append(
            record(
                label,
                folder.replace("_", " "),
                url,
                f"Evaluation directory in {label}. Check the underlying benchmark and version. "
                + ", ".join(sorted(configs)[:4]),
            )
        )
    return rows, {"directories": len(rows)}


def openml(record):
    base = "https://www.openml.org/api/v1/json/study/list/main_entity_type/task/status/active/limit/100"
    studies = common.fetch_json(base, tries=2)["study_list"]["study"]
    return [
        record(
            "OpenML",
            s["name"],
            f"https://www.openml.org/search?type=study&id={int(s['id'])}",
            "OpenML task suite " + s["alias"],
            s["creation_date"][:10],
        )
        for s in studies
        if s["main_entity_type"] == "task" and s["status"] == "active"
    ], {"truncated": len(studies) >= 100}


def anthology(data, stem, record):
    for vol in ET.fromstring(data).findall("volume"):
        for paper in vol.findall("paper"):
            title = "".join(paper.find("title").itertext()) if paper.find("title") is not None else ""
            abstract = paper.findtext("abstract") or ""
            if EVAL.search(title) or (AI.search(title) and EVAL.search(abstract)):
                key = paper.findtext("url") or f"{stem}-{vol.get('id')}.{paper.get('id')}"
                if not re.fullmatch(r"[a-zA-Z0-9._-]+", key):
                    continue
                yield record("ACL Anthology", title, f"https://aclanthology.org/{key}/", abstract)


def acl(record, today):
    repo = "acl-org/acl-anthology"
    years = (str(today.year) + ".", str(today.year - 1) + ".")
    files = [
        x
        for x in tree(repo, "master")
        if x["path"].startswith("data/xml/")
        and x["path"][9:].startswith(years)
        and x["path"].endswith(".xml")
    ]
    if not files:
        raise ValueError("No current ACL volumes")
    # Rotate through changed collections; cache parsed metadata, not just a success marker.
    cache = common.RAW / "acl-volumes"
    pending = sorted(
        (x for x in files if not (cache / (x["sha"] + ".json")).exists()),
        key=lambda x: x["path"],
        reverse=True,
    )
    rows, errors = [], []
    for item in pending[:4]:
        try:
            path = item["path"]
            data = common.fetch(f"https://raw.githubusercontent.com/{repo}/master/{path}", tries=2)
            records = list(anthology(data, path[9:-4], record))
            common.write_json(cache / (item["sha"] + ".json"), records)
        except (common.FetchError, ET.ParseError, ValueError) as err:
            errors.append(str(err)[:160])
    for item in files:
        rows.extend(common.read_json(cache / (item["sha"] + ".json"), []))
    return rows, {
        "pending": max(0, len(pending) - 4) + len(errors),
        "errors": errors,
        "failed": int(bool(errors) and len(errors) == min(len(pending), 4)),
    }


def dois(name, since, record):
    day = since.isoformat()
    if name == "datacite":
        base = "https://api.datacite.org/dois?"
        params = {
            "query": f'updated:[{day}T00:00:00Z TO *] AND titles.title:(benchmark OR testbed OR "evaluation suite")',
            "resource-type-id": "dataset",
            "page[size]": 100,
            "sort": "-updated",
        }
    else:
        base = "https://api.crossref.org/works?"
        params = {
            "query.title": "benchmark language models agents",
            "filter": f"from-index-date:{day}",
            "rows": 100,
            "select": "title,DOI,issued",
        }
    rows = []
    for page in range(3):
        params["page[number]" if name == "datacite" else "offset"] = (
            page + 1 if name == "datacite" else page * 100
        )
        obj = common.fetch_json(base + urllib.parse.urlencode(params), timeout=40, tries=2)
        items = obj["data"] if name == "datacite" else obj["message"]["items"]
        for item in items:
            if name == "datacite":
                a = item["attributes"]
                title = (a.get("titles") or [{}])[0].get("title") or ""
                summary = " ".join(d.get("description") or "" for d in a.get("descriptions") or [])
                doi, label = item["id"], "DataCite"
                if any(rel.get("relationType") == "HasVersion" for rel in a.get("relatedIdentifiers") or []):
                    continue
            else:
                title = (item.get("title") or [""])[0]
                summary, doi, label = "", item["DOI"], "Crossref"
            if EVAL.search(title) and AI.search(title + " " + summary):
                rows.append(record(label, title, "https://doi.org/" + doi.lower(), summary))
        if len(items) < 100:
            break
    return rows, {"pages": page + 1, "truncated": len(items) == 100}


def collect(name, since, today, make_record):
    def record(*args):
        r = make_record(*args)
        r["categories"] = ["benchmark", "catalog_candidate"]
        return r

    if name in CATALOGS:
        return catalogue(name, record)
    if name == "openml":
        return openml(record)
    if name == "acl":
        return acl(record, today)
    return dois(name, since, record)
