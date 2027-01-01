"""Apply the batch submitted in a newly opened priority review issue."""
import base64
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bp import common
from bp.priority import LEVELS

HISTORY = "data/priority-reviews.json"
INDEX = "web/data/v2/index.json"
LEVEL = "|".join(LEVELS)
CHANGE = re.compile(rf"(bp-[0-9]+) ({LEVEL}) -> ({LEVEL}|auto) \(auto: ({LEVEL}), rev: ([0-9]+)\)")
COMMIT = """mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid } }
}"""


def api(path, data=None, *, method=None, raw=False):
    url = "https://api.github.com/" + path
    headers = {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Content-Type": "application/json",
               "User-Agent": common.UA}
    if raw:
        headers["Accept"] = "application/vnd.github.raw+json"
    body = json.dumps(data).encode() if data is not None else None
    with urlopen(Request(url, body, headers, method=method), timeout=30) as response:
        return json.load(response)


def apply(issue, index, history):
    automatic = {row["id"]: row.get("auto_level", row.get("level")) for row in index
                 if row["state"] in ("candidate", "child") and not row.get("series_only")}
    seen, results = set(), []
    saved = 0
    now = common.now()
    for n, line in enumerate((issue["body"] or "").strip().splitlines(), 1):
        match = CHANGE.fullmatch(line.strip())
        if not match:
            results.append(f"Line {n}: invalid change.")
            continue
        bid, before, target, auto, rev = match.groups()
        events = history.get(bid, [])
        last = events[-1] if events else None
        manual = last and last["mode"] == "manual"
        current = last["to"] if manual else automatic.get(bid)
        to = auto if target == "auto" else target
        if bid in seen:
            message = "skipped duplicate."
        elif any(e.get("issue") == issue["number"] for e in events):
            message = "already applied."
        elif automatic.get(bid) not in LEVELS:
            message = "not a rated candidate."
        elif auto != automatic[bid] or before != current or rev != str(len(events)):
            message = f"conflict (now {current}). Refresh the site before trying again."
        elif (target == "auto" and not manual) or target == current:
            message = "unchanged."
        else:
            history.setdefault(bid, []).append({
                "actor": issue["user"]["login"], "at": now, "issue": issue["number"],
                "from": before, "to": to, "automatic": auto,
                "mode": "automatic" if target == "auto" else "manual",
            })
            saved += 1
            message = f"{before} → {to}" + (" (automatic)" if target == "auto" else "")
        seen.add(bid)
        results.append(f"{bid}: {message}")
    return saved, "\n".join("- " + row for row in results) or "No changes submitted."


def save(repo, issue):
    # Pin both files to one commit. If a review or daily export wins the race,
    # recheck every row against the newer snapshot before trying again.
    head = f"repos/{repo}/git/ref/heads/main"
    sha = api(head)["object"]["sha"]
    for attempt in range(3):
        index = api(f"repos/{repo}/contents/{INDEX}?ref={sha}", raw=True)
        history = api(f"repos/{repo}/contents/{HISTORY}?ref={sha}", raw=True)
        saved, report = apply(issue, index, history)
        if not saved:
            return report
        content = (json.dumps(history, ensure_ascii=False, indent=2) + "\n").encode()
        commit = {
            "branch": {"repositoryNameWithOwner": repo, "refName": "main"},
            "expectedHeadOid": sha,
            "message": {"headline": f"Review benchmark priorities (#{issue['number']})"},
            "fileChanges": {"additions": [{"path": HISTORY, "contents": base64.b64encode(content).decode()}]},
        }
        result = api("graphql", {"query": COMMIT, "variables": {"input": commit}})
        if not result.get("errors"):
            return report
        latest = api(head)["object"]["sha"]
        if latest == sha or attempt == 2:
            raise RuntimeError(result["errors"])
        sha = latest


def review(repo, issue):
    if issue["title"] != "Review benchmark priorities":
        return
    path = f"repos/{repo}/issues/{issue['number']}"
    if api(path)["state"] != "open":
        return
    author = issue["user"]
    try:
        access = api(f"repos/{repo}/collaborators/{author['login']}/permission")
    except HTTPError as error:
        if error.code != 404:
            raise
        access = {}
    # GitHub maps maintain to write and triage to read in the permission field.
    if access.get("permission") in ("admin", "write") and access["user"]["id"] == author["id"]:
        report = save(repo, issue)
    else:
        report = "Repository write access is required to change priorities. No changes applied."
    api(path + "/comments", {"body": report})
    api(path, {"state": "closed"}, method="PATCH")


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    review(os.environ["GITHUB_REPOSITORY"], event["issue"])
