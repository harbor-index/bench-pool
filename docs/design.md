# bench-pool, second version: design

This is the contract every stage is built against. If code and this file disagree, fix one of them in the same change.

## What bench-pool is for

It serves the Harbor Index team first. It finds benchmarks, makes a loose first cut, records a short set of facts about each one, and hands a prioritised candidate list to the adapter step. It mirrors the team's Adapter List so the whole hand-off is visible in one place.

The first pass asks whether anyone beyond the authors would use the benchmark.
Keep promising work across domains. Record missing information as unknown.

The research review looks at the measurement described in the sources. Inspecting
individual tasks, running solutions and checking for grading failures belong to task QC.
The Adapter List is read-only.

## Stages

Run as `python3 -m bp <stage>`; `python3 -m bp daily` runs them in this order.

| # | Stage | Module | Reads | Writes |
|---|---|---|---|---|
| 1 | collect | `bp/collect/radar.py` | Benchmark Radar | `data/raw/radar/`, `data/state/model_cards.json`, `data/state/leaderboards.json` |
| 1 | collect | `bp/collect/sources.py` | arXiv, Hugging Face, GitHub, lab blogs | `data/raw/sources/`, `data/sources/` |
| 1 | collect | `bp/collect/adapter.py` | Adapter List sheet, GitHub pull requests | `data/raw/adapter_list/`, `data/state/adapter.json`, `data/state/adapter_prs.jsonl` |
| 1 | collect | `bp/collect/harbor.py` | Harbor registry, Harbor Hub | `data/state/harbor.json` |
| 1 | collect boards | `bp/collect/boards.py` | Artificial Analysis, Harbor Hub | `data/state/boards.json` |
| 1 | collect reports | `bp/collect/reports.py`, `bp/collect/announcements.py` | model cards and publisher feeds | `data/state/release_reports.jsonl`, `data/state/announcements.json` |
| 1 | read reports | `bp/judge/release.py` | release report text and charts | `data/state/release_readings.jsonl` |
| 2 | resolve | `bp/resolve.py` | everything collected, `data/state/screen.jsonl`, `data/ids.json`, `data/aliases.json` | `data/work/candidates.jsonl`, `data/state/benchmarks.jsonl` |
| 3 | screen | `bp/judge/` task `screen` | new candidates | `data/state/screen.jsonl` |
| 3 | links | `bp/links.py` | benchmarks with no paper, repository or dataset; Radar catalogue, adapter, harbor, harbor_status, their project pages, arXiv search. Benchmarks with a paper but no repository or dataset: the Hugging Face paper page and the paper's own links | `data/state/found_links.jsonl` |
| 4 | signals | `bp/signals.py` | GitHub, Semantic Scholar, Hugging Face | `data/state/signals.jsonl` |
| 5 | profile | `bp/judge/` task `profile` | paper and README of each benchmark | `data/state/profiles.jsonl` |
| 6 | link | `bp/link.py` | benchmarks, adapter, harbor, profiles | `data/state/harbor_status.jsonl` |
| 7 | review scores | `bp/judge/scores.py` | profiles, original documents, model cards, leaderboards and release evidence | `data/state/score_reviews.jsonl` |
| 7 | research review | `bp/judge/verify.py` | task and grading evidence, best comparable result, related evaluations | `data/state/verification.jsonl` |
| 7 | priority | `bp/priority.py` | all state | `data/state/priority.jsonl` |
| 8 | export | `bp/export.py` | all state | `web/data/v2/` |
| 9 | check | `bp/check.py` | `tests/checkset.json` and current state | check results |
| 9 | health | `bp/health.py` | this run's record, previous export | `data/state/runs.jsonl`, exit code |

The resolver runs before screening, after screening and again after link discovery.
It uses paper and dataset links to distinguish benchmarks that share a name.
Merged records keep the oldest ID and redirect the others.

## Rules for every stage

- Python 3.10+, standard library only. Import shared helpers from `bp/common.py`; do not copy them.
- Each stage has `main(argv) -> int` and can run alone: it reads the files in its row and nothing else.
- Each stage only does what is new or due. A stage prints one summary line per thing it did and ends with a line `RESULT <json>` holding its counters (attempted, ok, failed, plus whatever is specific). The runner stores that in the run record.
- A failed or empty re-check never replaces an earlier good answer (`common.keep_good`).
- Committed files are JSON Lines sorted by id, written with `common.write_jsonl`, so a daily commit is a small diff.
- Network calls go through `common.fetch`. One failing source is reported and skipped; it does not stop the stage. The stage exits non-zero only when it could do nothing at all.
- No secrets, personal names of assignees or e-mail addresses in committed files.

## Records

### `data/work/candidates.jsonl` (not committed)

One line per merged candidate, before the screen. `rid` is the stable record id the first version used (`r-` plus ten hex characters, see `scripts/candidates.py`), so old screen results still match.

```json
{"rid": "r-1979d2a522", "title": "...", "summary": "... up to 1500 characters", "links": [{"url": "...", "kind": "paper|code|data|web|leaderboard"}],
 "published": "2026-11-17", "first_seen": "2026-11-18", "sources": ["arXiv", "GitHub"], "authors": [], "orgs": [],
 "metrics": {"stars": 0, "citations": 0, "upvotes": 0, "likes": 0, "downloads": 0}, "origin": "radar|own|leaderboard|adapter_list|harbor"}
```

### `data/state/screen.jsonl`

One line per candidate that has been screened. Seeded from the first version's `data/labels.jsonl`.

```json
{"id": "r-1979d2a522", "bench": true, "why": "one sentence", "name": "CooperBench", "mode": "agentic|modified|non",
 "area": 1, "sub": "Other", "mm": false,
 "judged_by": {"backend": "api|local|legacy", "model": "...", "prompt": "screen-1"}, "judged_at": "2026-12-05"}
```

Screen and profile share the catalogue in `bp/taxonomy.py`. The full read classifies the
capability rewarded by the grading rule alongside score extraction. A valid profile area takes
precedence, including an explicitly empty subdomain. If the area is unclear, the screen stands.
Only records from before screen-2 without a profile classification use legacy description cues.
The original screen stays intact. Exports distinguish `screen`, `profile` and `inferred` in
`domain_source` and retain `sub_inferred` for older clients. Each area's `sub_counts` partitions
top-level benchmarks and candidates, including a null bucket. Index filters and CSV cover all
review states and keep priority stars separate from GitHub stars.

### `data/state/benchmarks.jsonl`

One line per benchmark: every candidate the screen called a benchmark, plus Adapter List rows, leaderboard entries and Harbor datasets that match nothing else.

```json
{"id": "bp-000420", "key": "deepswe", "name": "DeepSWE", "aliases": ["deepswe", "Deep SWE"],
 "parent": null, "relation": null,
 "mode": "agentic", "area": 1, "sub": "Repo issue/test", "mm": false,
 "links": [{"url": "...", "kind": "paper"}], "arxiv": "2611.22085", "repo": "owner/name", "hf_dataset": "owner/name",
 "published": "2026-05-26", "first_seen": "2026-08-01", "sources": ["Epoch AI", "LLM Stats"], "rids": ["r-..."],
 "summary": "abstract or description, up to 600 characters"}
```

- `id` is permanent. `data/ids.json` (first version) already maps keys and record ids to ids; keep using it, never reuse or renumber an id. When two existing ids turn out to be one benchmark, the older id stays and the other is recorded under `"merged"` in `ids.json` as `{"bp-002425": "bp-000561"}`.
- `parent` and `relation` put versions, splits and ports under one benchmark instead of listing them as separate ones. `relation` is one of `version` (DeepSWE 1.1 under DeepSWE), `subset` (SWE-bench Verified under SWE-bench, FrontierSWE (Impl.) under FrontierSWE, SWE-Atlas Test Writing under SWE-Atlas), `port` (MCP-Atlas (Harbor), a third party's Harbor packaging, under MCP Atlas). A child keeps its own id and line. Only records with `parent: null` are counted and listed as benchmarks; children show inside their parent.
- Same benchmark, different spelling, is one record, not parent and child: "SWE-Atlas Test Writing" and "SWE Atlas - Test Writing" share a key.

### `data/state/found_links.jsonl`

One line per top-level benchmark that was looked up: either it had no arXiv paper, repository or Hugging Face dataset of its own (sources 1-5), or it has a paper but no repository or no dataset (sources 6-7, below). `links` may be empty: we looked and found nothing, and do not look again for 14 days. A source is in `tried` only when it was actually read; the arXiv title search is capped per run (`--search-limit`), so a benchmark not reached keeps it out of `tried` and is searched on a later run. An empty re-check keeps earlier links (`common.keep_good`).

```json
{"id": "bp-003121", "checked": "2026-12-05",
 "links": [{"url": "https://arxiv.org/abs/2310.06770", "kind": "paper|code|data", "from": "radar catalog|adapter list|harbor hub|project page|arxiv title search|hf papers|arxiv paper links",
            "match": "exact name (Radar library)", "title": "SWE-bench: Can Language Models Resolve Real-World GitHub Issues?"}],
 "tried": ["radar catalog", "adapter list", "harbor hub", "project page", "arxiv title search"]}
```

At most one paper, one repository and one dataset per benchmark, from the most reliable source that had one. Resolve appends them to the benchmark's `links` after its own, as `{"url", "kind", "found": "<from>"}`, before deriving `arxiv`, `repo` and `hf_dataset`. Name matching is variant-aware ("+" is "plus"; "SWE-bench Verified" never gets SWE-bench Pro's paper), and a paper found by name must carry the name in its title or abstract and must not be a named version of it ("RewardBench 2" for RewardBench).

Sources 6-7 read the benchmark's own paper, for a benchmark with an arXiv id and no repository or no dataset (`--paper-limit`, default 150 a run, most important first; `--order FILE` gives the order, else the search order; `--paper-only` skips sources 1-5). `hf papers` is `huggingface.co/api/papers/<id>` (`githubRepo` and who added it: `user`, `admin` or `auto`; authors' HF accounts; organisation) and `huggingface.co/api/datasets?filter=arxiv:<id>` (every dataset whose card cites the paper). `arxiv paper links` is the abstract and comments (arXiv API) and the hrefs of `arxiv.org/html/<id>` (else the URLs in the judge's cached paper text, else in the PDF's text), each marked as on the first page (title, authors, abstract), in the body, or in the reference list (never used). A link is taken only with evidence, strongest first: it is named like the benchmark (exact or with a generic word added, never a variant: "SWE-bench_Lite" is not SWE-bench's); the HF page's repository; the one link in the abstract or comments; the one on the first page; the one in a sentence saying the authors release it; a dataset citing the paper whose name is the benchmark's and whose owner is the paper's (a repository owner, the HF organisation, an author's account or name). All but the first need a paper that carries the benchmark's name and that no other benchmark has, and must themselves name the benchmark or cite the paper (GitHub description or homepage, or the first 600 characters of the README, so a framework such as `lm-sys/FastChat` that mentions the benchmark further down does not pass; HF tags or card). A dataset whose owner is named like the benchmark must also carry the name or a generic word ("data") in its own name. A repository HF guessed (`auto`) counts only when the paper links it or it is named like the benchmark. Never taken: forks (a fork's parent is, when named like the benchmark), shared or aggregator repositories (also under the name a renamed repository now has), a link another benchmark already has, a variant of the name ("Global-MMLU-Lite", "mmlu-redux-2.0"; "-v1" is allowed), a training set or traces ("…-train", "…-traces") unless named exactly like the benchmark. The row also gets `"paper_checked"` and `"paper_arxiv"`; a benchmark is read again after 30 days or when its paper changes. A read where something failed (HF, arXiv, GitHub) keeps what it found but is not stamped, so the next run reads it again. A later read replaces an earlier find from the paper when it finds one and keeps it when it finds none; `--paper-redo` reads everything again after a rule change and withdraws finds the rules no longer make. Responses are cached under `data/raw/paper_links/` (the arXiv HTML gzipped, kept for good; the rest 14 days).

### `data/state/signals.jsonl`

```json
{"id": "bp-000420", "checked": "2026-12-05",
 "github": {"repo": "owner/name", "stars": 1200, "forks": 80, "created": "2026-05-01", "pushed": "2026-12-01", "archived": false},
 "citations": {"count": 60, "influential": 4, "source": "semantic scholar"},
 "hf": {"dataset": "owner/name", "likes": 30, "downloads": 5000},
 "history": [{"date": "2026-11-05", "stars": 800, "citations": 31}]}
```

`history` keeps at most one point a week so growth ("400 stars in a month") can be stated.

### `data/state/model_cards.json` and `data/state/leaderboards.json`

From Benchmark Radar's `model_cards.yml`, `benchmark_scores.yml` and the leaderboard crawls listed in its `leaderboard_snapshots.yml`.

```json
{"as_of": "2026-12-05", "benchmarks": [{"name": "Terminal-Bench 2", "radar_id": "terminal-bench-2", "released": "2025-11-01",
  "cards": [{"model": "GPT-6", "vendor": "OpenAI", "published": "2026-10-01", "url": "..."}],
  "scores": [{"model": "...", "score": 71.2, "scale": 100, "date": "2026-10-01", "protocol": "...", "url": "..."}]}]}
```

```json
{"as_of": "2026-12-05", "snapshots": [{"id": "llm_stats_2026-08-17", "source": "LLM Stats", "crawled": "2026-08-17"}],
 "benchmarks": [{"name": "DeepSWE", "source": "LLM Stats", "url": "...", "models": 1,
   "scores": [{"model": "...", "score": 72.7, "scale": 100, "date": "2026-08-17"}],
   "top": {"model": "...", "score": 72.7, "scale": 100, "date": "2026-08-17"}}]}
```

### `data/state/profiles.jsonl`

One line per benchmark or edition read by the profile stage.

```json
{"id": "bp-002461", "judged_at": "2026-12-05", "judged_by": {"backend": "api|local", "model": "...", "prompt": "profile-10"},
 "input": "16-hex digest of what was read", "read": {"paper": true, "paper_chars": 79667, "readme": false, "pages": ["https://example.org/paper"]},
 "include": "yes|no|unreadable",
 "relationship": "related|unrelated|uncertain|null",
 "identity_note": null,
 "edition": null,
 "area": 7, "sub": "Finance & Economics",
 "highlight": "what would make someone other than the authors care, up to 160 characters; null when include is not yes",
 "why_not": "null, or why not, up to 160 characters",
 "problem": "the domain problem it addresses, up to 160 characters",
 "design": "what it measures and how a score is produced, up to 300 characters",
 "evaluation": "The official test scores one completed workbook per case.",
 "tasks_count": 100, "collection_count": 500,
 "populations": {"main": {"name": "Official test", "use": "Model comparison", "protocol": "One workbook per case", "count": 100, "refs": ["s1.4"]}},
 "release": {
   "tasks": "public|partial|not_released|not_stated", "tasks_url": "...",
   "subsets": [{"name": "Test", "purpose": "domain|difficulty|verified|train|dev_test|lite|language|other", "size": 100, "note": "..."}],
   "trajectories": "yes|no|not_stated",
   "oracle": "yes|partial|no|not_stated",
   "verifier": ["tests|state_check|exact_match|llm_judge|expert_rubric|human|other"], "verifier_note": "...",
   "origin": ["real_artifacts|expert_written|generated|reformed|crowd|other"], "origin_note": "...", "reformed_from": ["SWE-bench"]},
 "harbor_format": {"value": "authors|third_party|no|not_stated", "quote": "Tasks are distributed in Harbor format.", "url": "..."},
 "refs": {"evaluation": ["s1.3"], "tasks_count": ["s1.4"], "collection_count": ["s1.5"]},
 "quotes": {"tasks_count": "all 100 tasks", "highlight": "...", "tasks": "...", "verifier": "...", "origin": "..."}}
```

- `include: "unreadable"` means the available sources did not provide enough material to decide. These benchmarks await another review and count toward neither candidates nor rejections.
- `refs` maps facts to saved passage IDs and `evidence` links each fact to the source URLs. The catalogue heading is a search hint.
- `evaluation` names the release, split and unit of work. `tasks_count` counts scored units. `collection_count` gives the separately reported size of the wider collection. Either can be null. An official test split can cover the entire evaluation even if the collection is larger.
- `populations` identifies the independent evaluations in the source. The reader selects a printed number and a citation for each known size. The `main` population supplies `tasks_count`. An unresolved size stays null.
- Documents about a separate implementation stay in the archive. Only sources for this evaluation can support its score and sampling decision.
- A proposed family link can be rejected when the reader explains the conflict and cites evidence for a distinct project. An unresolved relationship cannot carry scores into another edition.
- A confirmed `edition` identifies the release and cites its source. When the authors compare releases, `compared_to` identifies the reference and `tasks`, `environment` and `grading` each record `same`, `changed` or `unknown`.

- Free-text fields are plain sentences without rule codes or internal field names.

### `data/state/adapter_prs.jsonl`

With a GitHub token, the adapter collector follows new adapter directories in
`harbor-framework/harbor`, `harbor-framework/adapters` and `harbor-index/adapters`.
It refreshes PRs by last activity, including closed and reopened work. Use
`python3 -m bp.collect.adapter --refresh-prs` for a full inventory refresh.

Priority and export overlay this history on the sheet snapshot. Checked URL corrections
in `data/adapter-links.json` take precedence over sheet links. For an exact Harbor Hub
dataset URL, the dataset record takes precedence over a paper linking it. Other matches use adapter
folders, pool identifiers, papers, upstream repositories and references to PRs for the
same adapter. Ambiguous matches stay unassigned. An otherwise unique folder match
is marked `unverified` for review. Its PR stays visible and has no effect on Harbor status.
Possible open or merged work is withheld from suggestions to avoid duplicate claims.
The list retains its own status and
priority. A merged PR takes precedence over active work. Migrated and closed PRs remain
visible in the history. A Working claim can outlive a closed PR, while a stale Under
Review claim alone falls back to listed. Sheet priority never sets pool stars.

### `data/state/adapter.json`

A mirror of the two sheets "Adapter list v2.0" and "Adapter List v1.0" of the team's Google Sheet, read as CSV without sign-in, plus the live state of each pull request.

```json
{"as_of": "2026-12-05", "rows": [{"sheet": "v2.0", "row": 7, "name": "SWE-Bench Pro", "link": "...", "domain": "...",
  "mode": "agentic", "priority": "Critical / ASAP|High|Medium|Low|", "saturated": "No (<20)|Somewhat (20-50)|Almost (50-80)|Yes (>80)|Hard to Define|",
  "include": "...", "status": "To be taken|Working|Under Review|Merged|Not adaptable right now|Add to hub|",
  "pr": "https://github.com/harbor-framework/harbor/pull/249",
  "pr_state": {"state": "open|merged|closed", "draft": false, "merged_at": "...", "updated_at": "...", "title": "..."},
  "mismatch": "null, or one sentence when the sheet's status and the pull request disagree"}]}
```

Columns that name people (assignees, reviewers, contacts) are not kept.

### `data/state/harbor.json`

`{"as_of": "...", "registry": [{"name": "...", "version": "..."}], "hub": [{"slug": "org/name", "title": "...", "links": []}]}` as in the first version's `scripts/harbor_status.py`.

### `data/state/harbor_status.jsonl`

One line per benchmark, the single answer to "where does this stand with Harbor?".

```json
{"id": "bp-002461", "status": "registry|hub|adapter_merged|adapter_review|adapter_working|listed|authors_harbor|third_party_harbor|none",
 "evidence": [{"kind": "registry|hub|adapter_list|pull_request|paper|repo", "ref": "...", "note": "..."}],
 "adapter_row": {"sheet": "v2.0", "row": 7}, "family": ["bp-..."], "packaged_by": "authors|team|third_party|null"}
```

`status` says where the benchmark stands; `packaged_by` says who put it into Harbor format. They are separate facts: ATLAS-Finance is on the Hub (`status: hub`) and was packaged by its own authors (`packaged_by: authors`). `team` means through an Adapter List row or pull request.

Precedence when several apply, strongest first: `registry`, `hub`, `adapter_merged`, `authors_harbor`, `third_party_harbor`, `adapter_review`, `adapter_working`, `listed`, `none`. `authors_harbor` is the ATLAS-Finance case: the authors themselves release the tasks in Harbor format. It comes from `profiles.harbor_format` or from Harbor task files found in the benchmark's repository.

### `data/state/priority.jsonl`

For benchmarks with `include: "yes"`. Written by code from the other files; no model call.

```json
{"id": "bp-002461", "level": "critical|high|medium|low|null", "reasons": ["A final state check distinguishes a balanced ledger from a file that merely opens."],
 "score_pct": 11, "score_evidence": [], "best": {"score": 11, "scale": 100, "source": "paper|model card|leaderboard|release report", "date": "..."},
 "new": true}
```

### `data/state/runs.jsonl`

One line per run: start, end, each stage's `RESULT` counters and seconds, model calls made and refused, and the health findings.

## The judge

Screening and factual profiles share their prompts, output schemas and validators across two backends.

- `api`: an OpenAI-compatible endpoint from `.env` (`OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`). Used by the daily run on GitHub.
- `local`: `python3 -m bp judge export --task profile --limit N --batch 10` writes self-contained batch files to `data/work/judge/<task>/batch-NNN.json`, each holding the prompt and the packets. An agent reads a batch and writes `batch-NNN.out.json`. `python3 -m bp judge ingest --task profile` validates every answer and adds the valid ones to the state file; invalid ones are reported and stay in the queue.

Both backends identify the evaluation once, in the profile. The requested edition,
split and scoring rules determine which results belong together. For general model
comparisons the reader prefers the official model evaluation when a competition
has its own final. Independent tracks can each have a leader even when the authors
report no common score. Equal set sizes alone cannot establish a match.
If a packet has no paper, it follows up to two arXiv references in the supplied
project materials. The reader checks which evaluation each paper describes.

Each profile records its inputs and review criteria. New evidence, a changed
source or revised criteria can queue another read. Unreadable profiles get
another attempt after seven days or sooner if new material arrives.

When the endpoint refuses calls for lack of credit, the stage stops asking, records how many were refused and exits with code 3. The runner treats 3 as "model unavailable": later stages still run on what is already known, and the health check reports it.

### Review records

API reviews keep compressed JSON lines in `data/raw/reviews/`. A separate state
directory keeps them in its own `reviews/` folder. Setting `BP_REVIEW_DIR` puts
them under `$BP_REVIEW_DIR/<state directory name>/`. Use a separate root for
each experiment. Keep the records alongside the run that produced them. They
contain source material and responses and are excluded from the website.

Match a request in `profile`, `reports`, `scores`, `verify` or `series` to its
`profile-checks`, `report-checks`, `score-checks`, `verify-checks` or `series-checks` record by
`request_id`. Each file ends in `.jsonl.gz`. The request records include
instructions, text inputs, returned answers, attempts and errors. Charts
contribute to the request ID. The chart images stay with the original report.
The checks show field changes, rejected results and the final judgment.

Compare `source_input` to check whether two readings started with the same
documents. The corresponding `sources/<source_input>.json.gz` stores the
passages by source ID. Compare `request_id` to check whether instructions,
excerpts and evaluation scope also matched. Identical requests share that ID. Use the stage,
attempt and timestamp to distinguish responses. A score correction links to the
original request in `parent`.

## Priority rules

The research reader receives cited passages about the work, the evaluation
definition, grading rules and strongest verified result on that evaluation.
It also sees the newest dated result and model release, if available. A missing date leaves their order relative to the leader unknown.
Model coverage counts distinct labels on the main set, including metrics in their original units.
An exact case-insensitive label match can supply a missing release date when the
tracked boards agree on the date and provider. The link travels with the date.
Neither the score nor the date of a run transfers between boards.
An unresolved lead carries its source, scope and reason without the score. The reader uses passages
to understand the work and takes comparable scores from the score review.

The reader considers a sample in the evaluation's usual proportions before
seeing which tasks a system passed. Three stars is the starting point when
ordinary tasks are worth reviewing. Moving up requires evidence of a consequential
difficulty for capable systems today. Moving down requires explaining why an
ordinary sample would offer little. The reader cites passages about the
work, results and limitations. Python resolves those citations, checks the
response format and maps the rating to the corresponding label.

| Priority | Evidence |
|---|---|
| Four | Sample first. Typical tasks involve meaningful work that still challenges strong systems. A relevant aggregate result can establish the challenge. |
| Three | Sample routinely. Studying ordinary tasks would teach us something specific, with less reason to prioritize them. |
| Two | Sample selectively. A specific question or subset still merits attention, but most tasks would add little. |
| One | Defer. Even a targeted sample offers little useful information. |
| Unrated | The review is pending, or an unresolved fact prevents choosing a sampling action. |

There is no quota or fixed score cutoff. A single strong result can show
that little remains to learn from typical tasks. The reader considers the date,
model, agent and metric. A mean success rate over repeated attempts cannot
identify which tasks remain unsolved.

Missing or dated scores alone cannot establish difficulty or rule out a useful sample.
When a gap could change the decision, the reader identifies the missing evidence. Task QC examines individual failures.
Popularity and access are separate considerations.

`verification.jsonl` stores the rating, rationale, cited evidence and any
open question. Changes to the rubric, material, grading summary or relevant results
reopen the affected review. Manual reviews take precedence on the site and
retain the automatic assessment.

### Choosing editions

The source review identifies the edition and the task sets evaluated. If it
identifies neither for a parent with confirmed editions, that entry is a series
page. Its editions carry their own scores and stars. The page stays searchable
and counts once in the catalogue, outside the sampling and missing-evidence totals.
A standalone evaluation needs no version number.

When at least two members of a family have their own reviews of the source
material, a separate reader compares the work, environment and grading. It
sees the evidence for each edition and its best result, without the ratings.
For each member it selects that edition, points to another member covering
the same work, or leaves the choice open. A corrected grader can make a
release preferable even when both editions have the same priority. Distinct
tasks or interaction modes can justify sampling several releases. The reader
also states whether the selected edition contains additional work. A packaged
subset leaves the rest of the evaluation eligible for adaptation.

`series.jsonl` records the choices and reasons. A change to the comparison
inputs reopens this decision. Each chosen ID must be a member that also
selects itself. An unresolved comparison pauses suggestions for the affected
editions. Their own scores and ratings stay visible.

### Independent sources

`collect-boards` visits up to 20 Artificial Analysis evaluation pages, 20 active
Harbor Hub datasets and 20 other Hub datasets per run, oldest check first.
Backfill scans the full directory before screening. Pages without a labeled
leading score can still supply the evaluation method.
A linked project homepage or repository can supply more material if its name
matches the evaluation and the link is unambiguous.
For each Hub board it reads the ranking metric and all displayed entries. Trials
can include repeated attempts. A failed fetch updates the attempt date and keeps
the last successful result. Observation dates are separate from result dates.

`python3 -m bp.collect.reports --discover` checks OpenAI, Anthropic and Google
DeepMind releases for tables with a matching first-party model column. Benchmark
labels identify candidates for review. A discovered report contributes evidence
without adding a model card mention. A registered report takes precedence when
both sources link to it.

### Frontier release tables

`python3 -m bp.collect.reports` checks up to 12 due reports per run.
Registered past releases remain eligible evidence even after the one-year window for
adoption. Tables keep captions and metric headers. The report queue checks discovered
articles weekly and registered reports every 30 days. It uses the copy downloaded at
discovery, retries failed fetches after three days and passes changed documents to
the reader. Raw pages stay under data/raw. Use `--offline` to reparse
cached documents. Export review rows without fetching with
`python3 -m bp.collect.reports --csv data/work/release-review.csv`.

The parser requires an explicit model column and a numeric cell. The benchmark key is
a candidate match. Check the original label, header, date, linked source and protocol.
An unlisted pair means this Radar benchmark lacks that URL in its card list. Other
reports or aliases may already cover the same evaluation. A reported score can come
from a third party. Tables do not establish who ran the evaluation. Missing cells,
unsupported layouts and PDFs are inconclusive. Only reviewed results can establish
a full-set success rate. Curated report links remain separate.

### AI reading of release evidence

`read-reports` precedes score review and ranking. Daily runs select at most two
reports by default, using the existing model endpoint on public evidence. Set
`--report-limit 0` or `--skip-model` to disable. Preview with
`python3 -m bp.judge.release --limit 3`. Add `--apply --charts` for actual reading.
`--offline` restricts source fetching to the cache. It does not disable model calls
when combined with `--apply`. A report ID prefix can be supplied with `--ids`.

The reader selects up to 18,000 characters from HTML or the first 200 PDF
pages. It keeps nearby text, table headers and captions with benchmark matches.
`--charts` adds OCR for up to three charts from approved hosts. `--vision`
also sends the images to a vision-capable model.

The reader identifies the benchmark, model, attribution and numeric cell, citing
numbered lines across the document. Python retrieves the printed value and
assembles the quote from those lines. A value visible only in an image stays
uncertain. The reader saves results and rejection reasons in
`release_readings.jsonl`. Score review determines whether a result is comparable.

Unchanged readings remain reusable. To reread selected reports, use `--ids`
with `--refresh`. A failed refresh preserves a usable reading. Daily runs retry
failed reads after a day and missing charts after a week. By default the daily
stage stops starting new reports after eight minutes.

### Publication checks

Run `python3 -m bp.site_check` on a freshly exported site. Before saving and again
after rebasing, the daily workflow verifies the hashes and sizes of all payloads,
IDs, level totals, adapter eligibility, current report evidence and the snapshot
identifier. A mismatch prevents publication. A failed state push also blocks Pages.
Report leads remain distinct from the user-reviewed priority history. The About
page counts unmatched evidence separately from visible review leads.

### Task access and adoption

`data/task-scopes.json` records reviewed release boundaries by stable ID and name.
Each entry cites its source and describes public tasks separately from the benchmark total.
Public counts do not guarantee automated grading. Samples alone cannot trigger an adapter
suggestion. An independently usable subset can keep the highest priority.

Instrument IDs route results to the relevant evaluation. A score with
uncertain scope cannot establish a full-benchmark percentage. The site
suggests adaptations for three- and four-star candidates with documented
access and a grading method after checking existing coverage and work in progress.
If the preferred edition drops below three stars, another eligible edition of the
same work can take its place. The site applies this rule to manual changes too.
An adapter for identical work covers a revised edition. A packaged subset leaves
the rest of a larger evaluation open. Overview counts main entries first, then
adds independently reviewed versions for sampling. After the edition comparison
it separates available packages, work in progress, possible adaptations, and
questions about access or grading.

Run `python3 -m bp.judge.verify --limit 10` to preview pending research reviews.
Add `--apply` to call the configured model. Individual ratings and family
comparisons share a daily budget of 32 requests by default.
Use `--verify-limit 0` to skip this stage.

## Daily public discovery

Inspect Evals, LM Evaluation Harness and OpenCompass contribute task directories. OpenML contributes
active task suites. ACL Anthology XML collections rotate through the current and previous year,
four changed volumes per run. Each catalogue and ACL admit up to 25 previously unseen URLs per day.
Crossref and DataCite scan a rolling week, up to three pages each. These are leads for screening.
No downloaded code runs. Use `python3 -m bp.collect.sources --help` for connector names.
GitHub uses lower star thresholds and targeted evaluation topics. HF searches bench, eval and testbed
with bounded pagination. About reports partial coverage, errors, pending volumes and deferred entries.
Export publishes per-file SHA-256 integrity values. The client reads the manifest first and requests
the matching data. Health stamps the same export with the run that produced it.

## Health

Publication requires a completed export and a check set with at least one pass and
no failures. A missing export file, a file below half its previous size or a drop of
more than 2% in benchmarks, profiles or signals also blocks publication. A model
stage with no answers or a source silent for three runs marks the run as failed.
The site can still use the last good data from those sources.

## Check set

`tests/checkset.json` holds cases with known answers, taken from what the team said. `python3 -m bp check` tests the current state against them and is part of the daily run. Add a case whenever someone on the team reports a miss.

## Shared priority reviews

Priority changes and requests to restore automatic levels stay in the
browser until submitted. **Review changes** opens a list of pending edits.
**Submit changes** opens a prefilled issue in a new GitHub tab. Click
**Create issue** to confirm. Large batches use several links.

The priority review workflow checks the issue author's repository write
access and validates each change against the latest automatic level,
current level and review count on `main`. It records the author, time,
previous and new levels, automatic level and issue number in
`data/priority-reviews.json`. It reports conflicts in the issue, applies
the other changes and closes the issue.

Each rated edition can be edited separately. A change leaves the other
editions and the series page untouched.

Refresh the site after the issue closes. The site reads the shared history
from `main` and updates rankings and suggestions. The daily export includes
the same decisions. The source Adapter List keeps its own priority.

## Score evidence and classification

Daily checks up to 24 benchmarks for new evidence. Changes to the primary material
or source links take precedence. Unchanged entries become eligible after seven
days for linked feeds or missed sources and 30 days otherwise.
`python3 -m bp.collect.evidence --ids-file ids.txt` restricts this search to a selection.
The collector follows project and edition links in the original material,
refreshes supported leaderboard feeds and follows their citations. It looks up
recent and relevant papers on arXiv. For uncited self-reported results it checks
Hugging Face for the leading model, the latest run and the most recently released
model. It matches publisher and repository names, then presents the original
table to each relevant evaluation. A model card can report several checkpoints
in adjacent columns. Only the named checkpoint gets credit for a result. The
score reader applies the same criteria to every source.
For linked Hugging Face Spaces, the collector reads published CSV, TSV or JSON
result files from a single revision, or a static page when no table is available.
It records the revision URL for each file and never runs project code.
`score_sources.jsonl` lists the benchmark, document URL, date and source digest.
The original excerpts stay in the private review archive.

The score reader applies `bp/judge/prompts/results.md` to original documents,
model cards, leaderboards and release reports. The document prompt selects results
from sources. The row prompt covers every supplied ID. Each has its own cache key.
Both identify the primary outcome, units, direction,
evaluation population, protocol, agent and model for each row. A model-only benchmark
can use a standalone model. A domain agent or an author's system qualifies under the
same rules as any other agent. Benchmark-specific optimization, extra privileges,
different versions and subsets cannot establish the full benchmark score.

For a document or a release report, each line keeps its original text followed by
a local index of numbers. The reader selects `value_id` and, for a count, the
denominator's `total_id`. The selected cells supply the value, its source and
the relevant passages. If the authors say a system solved every item, the
reader cites that statement and uses the size of that exact set for both counts.
Other citations can identify headers and protocols in any order. A malformed document result gets one correction using just the addressed
excerpts. A remaining problem stays in `unresolved` alongside the accepted results.
When one document suggests conflicting definitions of success or conflicting
assignments to an evaluation set, a separate reading compares the cited passages.
It can revise the interpretation while keeping the original cells and values.

The source fixes the direction, units and scale when it states them explicitly.
A conflicting review keeps the original value out of completion-rate comparisons.
About and the preview summary distinguish pending reviews, unconfirmed results
and unavailable supplementary sources.

`review-scores` checks up to 10 batches per daily run. Set `--score-limit 0` to disable it.
A batch covers one set of documents, up to 16 separate results or one shared
leaderboard column. One decision covers rows that share the column rules.
A documented exception can change the setup, population or any other affected field.
For runs without a source link, the reader can see which citations other rows
carry. Those links cannot identify the run. When the same document already
goes to an edition, a family reading does not send that table again. The
source supplies each score at its original precision. A saved decision in
`score_reviews.jsonl` depends on the source row, target and review criteria, independent
of batch order. A new run leaves unchanged rows intact. A change to the shared
protocol reopens the affected column. If the reading identifies an edition, the remaining budget can
send the original row to that edition for its own decision in the same run.
Changing the source, evaluation context or criteria queues a fresh decision.

A version, track or subset gets its own results and priority when the sources
identify it and describe the evaluation. A separate changelog is optional.
The reader cites the evidence for any changes to tasks, environment or grading.
About and `bp plan` list editions that the reader
could not confirm, including how many results were linked to each. These stay
separate from unfinished requests. The family still counts once in the Index. A result
that identifies a child, or that leaves the version unspecified in a family
with multiple versions, cannot set the family score. Explicit release labels and
unique version numbers route the source evidence to that edition for its own
assessment. A version with its own paper can still use a shared project page
for results that identify that version. If the edition lacks its own link,
a matching result can lead the reader to a shared paper, repository or
attributed leaderboard description.
The score itself cannot establish the edition. Older profiles without an edition
decision get one review. An inconclusive reading waits for the material to change.
A reported result can help identify an edition when direct material is scarce.
Only the external score review decides if that result is comparable. When the
edition cited as a baseline becomes available, its comparison is reconsidered.

Each run considers one batch per benchmark before a second batch for any
benchmark. Direct leaderboards take precedence within a round.
Leaderboard rows are reviewed individually, including those below the raw leader.
Rows share the board's evaluation notes. For sparse listings the collector checks the
board's evaluation page and caches the relevant text for 30 days. Generic units such as
`score` remain in `raw_unit` when the reader identifies a more precise unit. The value
alone cannot establish whether a result is a fraction or a percentage.
A leaderboard must identify what a result measures. Its numerical range alone
cannot establish a success rate. A mean across different systems can provide
context, but cannot stand in for an individual system's performance.

The profile validator checks quotes against the supplied text. External reviews keep
the source row's value, model, URL and date. Only an explicit higher-is-better primary task
success measure with evidence and a known standard setting qualifies. A count needs a
quoted denominator equal to the scale and consistent with any known task total. A percent or fraction
needs the corresponding scale and no conflicting task count. One qualifying result
suffices. Each population has its own eligible results. Only the strongest
comparable percentage on `main` sets the headline score. Other populations
have separate leaders and cannot replace a missing headline score. The reader sets the stars independently of the Adapter List.

The site displays the original results, including ratings, losses, error rates,
subsets and records awaiting review. `score_pct` stays null when no row qualifies.
Published metrics keep their own scale, evaluation set and protocol. The reviewer
explains which tasks strong systems can already handle and what a sample would teach.
The site shows this assessment alongside the strongest comparable completion rate,
the latest dated run and the latest dated model release when available.
When a family page describes several editions, the reader checks whether the
original tasks and scoring rules identify a main set. Results for other versions
stay separate even when the original edition has no verified score.

## Benchmark backfill

Configure **Benchmark Backfill** under **Settings → Secrets and variables → Actions**.
Keep the existing `OPENAI_*` settings for **daily**.

| Type | Name | Value |
|---|---|---|
| Secret | `BACKFILL_BASE_URL` | OpenAI-compatible API base URL, including the version path |
| Secret | `BACKFILL_API_KEY` | API key for this endpoint |
| Secret | `BACKFILL_CHECKPOINT_KEY` | Separate random password, e.g. the output of `openssl rand -hex 32`. Keep it until publication. |
| Variable | `BACKFILL_MODEL` | Model ID accepted by the endpoint |
| Variable | `BACKFILL_REASONING_EFFORT` | Optional. Defaults to `high`. |

Run the workflow on `main`. Each segment shares the **daily** queue. While you
inspect a preview, **daily** continues using the published reader and site.

1. Choose **start** with an empty checkpoint to review the entire catalogue.
   The job can reuse downloaded sources. It saves encrypted progress as an
   artifact and queues **resume** after 270 minutes. If the job stops, choose
   **resume** with the checkpoint ID from the last saved summary. Keep the reader,
   model and effort unchanged. A missing or expired checkpoint stops the run.
2. Read the distribution in the run summary. Download and unzip **bench-pool-preview**.
   In the folder containing `index.html`, run `python3 -m http.server 8000 --bind 127.0.0.1`
   and open [the preview](http://127.0.0.1:8000/). The same counts are in
   `distribution.md`. Automatic continuations keep their checkpoints for 3 days.
   Finished previews and checkpoints saved after a failure are kept for 14 days.
3. Choose **publish** with the checkpoint ID shown next to the approved preview.
   Publication checks the saved files without calling the model. If the catalogue
   or site has changed, choose **resume** with that ID to reconcile published IDs
   and regenerate the preview. Review the new summary and publish its new ID.

Publication writes the checked catalogue, site data and completion record to
`main` in one commit and saves a new source cache for **daily**. Only the
encrypted checkpoint contains private review records.

The separate **deploy** job retries Pages once after 30 seconds. If it still
fails, select **Re-run failed jobs** on that run. This retries deployment
without reading the checkpoint, calling the model or writing to the repository
or cache. If the site on `main` has changed, check the latest **daily** run.

A failed model call leaves the review pending. When a reported value still lacks
support after one targeted check, the review keeps its other results. About lists
these unconfirmed results separately. They cannot establish the best result.

### Upgrade older report reviews

Normal **daily** runs handle new and changed reports under the report budget.
Select **Upgrade older report reviews** only to reprocess unchanged documents
with the latest reader. This mode ignores the daily report limit and includes
older readings marked `no_material`. It skips documents whose content changed.
The source cache supplies original documents when available. A replacement
download must match the published source hash.

Only pending scores extracted by the report reader go to score review.
The workflow rebuilds priorities and site data after both stages succeed.
If either stage fails, run the same option again. A separate cache preserves
progress while the published report and score inputs match.

### Local commands

Use `python3 -m bp backfill STAGE` to preview one stage. Add `--apply` to execute it.
The review lives in `data/work/backfill/`. Downloads reuse the shared raw cache.
The batch commands leave the tracked data and site untouched.

| Stage | Work |
| --- | --- |
| `prepare` | Copy state once. Use `--all` to start with empty review outputs. Reconcile matching names and papers, keep conflicting versions separate and redirect merged IDs. |
| `sources` | Refresh model cards, Harbor, direct boards and release documents. |
| `reports` | Read matching release documents with the current criteria. |
| `catalogue` | Resolve, screen and recover source links using the same stages as Daily. |
| `review` | Run profiles, scores and research reviews for `--ids-file PATH` or `--all`. Read any editions identified by those scores before assigning priorities. |
| `profile` | Read candidates and editions needing current evidence. |
| `scores` | Review pending external results against those profiles. |
| `verify` | Review the work and its measurement from cited evidence. |
| `export` | Recalculate links and priority from local state, then write and validate the site data under `site/`. |
| `usage` | Summarize model responses and token counts by stage. This step only reads local logs. |

Use `--ids-file PATH` to restrict the report, profile, score and research stages.
A report may cover several benchmarks. Use `--all` to process the full queue.
Daily leaves a review pending when its original sources cannot be recovered and moves to the next entry. A full backfill requires all selected sources before export.
The catalogue stage requires `--all` and can screen new records. The default
worker counts are ten for profiles and four each for scores and research.

Profile, report and score review use a 240-second request timeout and at most
three attempts. Backfill reserves the last attempt for a single pass over
unfinished work. A partial score batch saves valid rows and requests only the
missing, duplicated or invalid answers. Logs identify each affected row and the
reason. An explicit `unknown` is a completed judgment. A resumed backfill keeps
completed reports with chart warnings. Daily runs can revisit them after seven days.
Only a reported length limit can raise the output budget, once. A rejected
key or exhausted quota stops the stage.

Backfill reuses a completed evidence search across runners while its inputs and
saved materials remain intact. Daily resumes the regular refresh schedule.
Progress logs show completed and remaining items, elapsed time and token counts.
Each response adds usage and attempt details to the stage's `.usage.jsonl`.
Repeating a stage reuses completed profiles, unchanged readings and matching score
reviews. Pending release reports or external scores block the full export.

A completed `unreadable` assessment waits for better sources. Invalid model
replies and interrupted calls stay pending. Daily preserves an existing
profile if an expected document temporarily disappears. The migration builds
its replacement from the material currently available in the isolated workspace.

## Daily reading and recovery

Screening records a digest of the title, sources, links and text shown to
the reader. Rejected leads return when those inputs change. Older rejections
without a digest are revisited for leaderboard pages with links and a description.
The initial profile migration revisits previous exclusions as well as accepted
benchmarks and editions with material to read.

The index partitions independent benchmarks into candidates, waiting, unreadable
and excluded. A summary alone cannot qualify a benchmark. Missing evidence is
recorded separately from a negative review. The site validates each count
against the exported index before deployment.

Run `python3 -m bp plan --json` to inspect the pending profiles, reports and
score reviews using the local cache. This command makes no network requests or changes.

Daily runs refresh source material for up to 40 benchmarks. Recent repository
pushes come first, with space reserved for unreleased tasks and older sources.
A repository check for an unreleased benchmark leaves citation and dataset dates
unchanged. A new fetch with unchanged text does not trigger a profile review.

Ten workers read new, changed and recovered profiles. Daily also schedules
up to three edition reads and 16 upgrades. A positive `--profile-limit`
sets one cap for all pending profiles. A possible first or higher full-set result
with missing evidence can prompt a new source search. Confirmed editions use
their own results for this decision. Unresolved research questions also go
back to source discovery.
Explicit IDs take precedence in the reading queue. Attention can affect
reading order without changing an evaluation's rating.

At 260 minutes from pipeline start the readers stop taking new work to leave
time for validation, persistence and publication. Only deferred profiles trigger
automatic continuations (up to three). Other pending reviews wait for the next daily run.
A hard runner interruption can lose work since the last push. Model failures
remain due. Missing sources are searched again after three days, including
benchmarks whose existing links failed. Newly recovered sources bypass the
normal unreadable cooldown. Reviewed corrections in data/verified-sources.json
are applied only when both the stable ID and benchmark name match.
