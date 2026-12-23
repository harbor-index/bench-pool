# bench-pool, second version: design

This is the contract every stage is built against. If code and this file disagree, fix one of them in the same change.

## What bench-pool is for

It serves the Harbor Index team first. It finds benchmarks, makes a loose first cut, records a short set of facts about each one, and hands a prioritised candidate list to the adapter step. It mirrors the team's Adapter List so the whole hand-off is visible in one place.

It does not review tasks. Whether a verifier is good, whether tasks can be gamed, whether an oracle passes: those belong to the task-review and analysis stages. bench-pool records that a verifier exists and what kind it is, and stops there.

Rules agreed with the team:

- The first cut looks for a highlight, not for flaws. The one question is: would someone other than the authors care about this benchmark and want it in the index?
- Be loose and keep the areas diverse.
- Attention (stars, citations, leaderboards) is shown and used for priority. It is never a reason to leave a benchmark out.
- "Not stated" and "no score yet" are ordinary values. They never count against a benchmark.
- The Adapter List sheet is read, never edited.

## Stages

Run as `python3 -m bp <stage>`; `python3 -m bp daily` runs them in this order.

| # | Stage | Module | Reads | Writes |
|---|---|---|---|---|
| 1 | collect | `bp/collect/radar.py` | Benchmark Radar | `data/raw/radar/`, `data/state/model_cards.json`, `data/state/leaderboards.json` |
| 1 | collect | `bp/collect/sources.py` | arXiv, Hugging Face, GitHub, lab blogs | `data/raw/sources/`, `data/sources/` |
| 1 | collect | `bp/collect/adapter.py` | Adapter List sheet, GitHub pull requests | `data/raw/adapter_list/`, `data/state/adapter.json`, `data/state/adapter_prs.jsonl` |
| 1 | collect | `bp/collect/harbor.py` | Harbor registry, Harbor Hub | `data/state/harbor.json` |
| 1 | collect boards | `bp/collect/boards.py` | Artificial Analysis, Harbor Hub | `data/state/boards.json` |
| 2 | resolve | `bp/resolve.py` | everything collected, `data/state/screen.jsonl`, `data/ids.json`, `data/aliases.json` | `data/work/candidates.jsonl`, `data/state/benchmarks.jsonl` |
| 3 | screen | `bp/judge/` task `screen` | new candidates | `data/state/screen.jsonl` |
| 3 | links | `bp/links.py` | benchmarks with no paper, repository or dataset; Radar catalogue, adapter, harbor, harbor_status, their project pages, arXiv search. Benchmarks with a paper but no repository or dataset: the Hugging Face paper page and the paper's own links | `data/state/found_links.jsonl` |
| 4 | signals | `bp/signals.py` | GitHub, Semantic Scholar, Hugging Face | `data/state/signals.jsonl` |
| 4 | collect reports | `bp/collect/reports.py`, `bp/collect/announcements.py` | model cards and publisher feeds | `data/state/release_reports.jsonl`, `data/state/announcements.json` |
| 5 | profile | `bp/judge/` task `profile` | paper and README of each benchmark | `data/state/profiles.jsonl` |
| 6 | link | `bp/link.py` | benchmarks, adapter, harbor, profiles | `data/state/harbor_status.jsonl` |
| 7 | read reports | `bp/judge/release.py` | release report text and charts | `data/state/release_readings.jsonl` |
| 7 | review external scores | `bp/judge/scores.py` | profiles, model cards, leaderboards and release evidence | `data/state/score_reviews.jsonl` |
| 7 | priority | `bp/priority.py` | all state | `data/state/priority.jsonl` |
| 7 | optional verification and rerank | `bp/judge/verify.py`, `bp/priority.py` | selected profiles and source packets | `data/state/verification.jsonl`, `data/state/priority.jsonl` |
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

One line per benchmark that has been read. This is the only place a model's judgement is stored.

```json
{"id": "bp-002461", "judged_at": "2026-12-05", "judged_by": {"backend": "api|local", "model": "...", "prompt": "profile-4"},
 "input": "16-hex digest of what was read", "read": {"paper": true, "paper_chars": 79667, "readme": false, "pages": ["https://example.org/paper"]},
 "include": "yes|no|unreadable",
 "area": 7, "sub": "Finance & Economics",
 "highlight": "what would make someone other than the authors care, up to 160 characters; null when include is not yes",
 "why_not": "null, or why not, up to 160 characters",
 "problem": "the domain problem it addresses, up to 160 characters",
 "design": "what it measures and how a score is produced, up to 300 characters",
 "tasks_count": 100,
 "release": {
   "tasks": "public|partial|not_released|not_stated", "tasks_url": "...",
   "subsets": [{"name": "Verified", "purpose": "domain|difficulty|verified|train|dev_test|lite|language|other", "size": 500, "note": "..."}],
   "trajectories": "yes|no|not_stated",
   "oracle": "yes|partial|no|not_stated",
   "verifier": ["tests|state_check|exact_match|llm_judge|expert_rubric|human|other"], "verifier_note": "...",
   "origin": ["real_artifacts|expert_written|generated|reformed|crowd|other"], "origin_note": "...", "reformed_from": ["SWE-bench"]},
 "harbor_format": {"value": "authors|third_party|no|not_stated", "quote": "Tasks are distributed in Harbor format.", "url": "..."},
 "best_reported": {"score": 11, "scale": 100, "unit": "percent", "denominator": 100,
   "metric": "task pass rate", "measure": "task_success", "direction": "higher_is_better", "primary": true,
   "scope": "overall", "version": "Full", "setting": "standard_agent", "agent": "Example Agent", "model": "Example Model",
   "protocol": "one attempt with default tools", "source": "paper", "url": "https://example.org/paper",
   "reason": "The paper reports the default agent on all tasks.", "quote": "Example Agent with Example Model passed 11% of all 100 tasks."},
 "other_results": [],
 "quotes": {"tasks_count": "all 100 tasks", "highlight": "...", "tasks": "...", "verifier": "...", "origin": "..."}}
```

- `include: "unreadable"` means the available sources did not provide enough material to decide. These benchmarks await another review and count toward neither candidates nor rejections.
- `quotes` are verbatim from what was read, at most 200 characters each. A fact with no quote must be `not_stated`. The validator checks that each quote occurs in the text that was read.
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
{"id": "bp-002461", "level": "critical|high|medium|low", "reasons": ["On 2 frontier model cards", "Tasks already in Harbor format", "No adapter yet in Professional Domains"],
 "saturation": "No (<20)|Somewhat (20-50)|Almost (50-80)|Yes (>80)|Hard to Define|Unknown", "score_pct": 11, "score_evidence": [], "best": {"score": 11, "scale": 100, "source": "paper|model card|leaderboard|release report", "date": "..."},
 "new": true}
```

### `data/state/runs.jsonl`

One line per run: start, end, each stage's `RESULT` counters and seconds, model calls made and refused, and the health findings.

## The judge

One harness, two tasks (`screen`, `profile`), two backends that share the prompt file, the output schema and the validator:

- `api`: an OpenAI-compatible endpoint from `.env` (`OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`). Used by the daily run on GitHub.
- `local`: `python3 -m bp judge export --task profile --limit N --batch 10` writes self-contained batch files to `data/work/judge/<task>/batch-NNN.json`, each holding the prompt and the packets. An agent reads a batch and writes `batch-NNN.out.json`. `python3 -m bp judge ingest --task profile` validates every answer and adds the valid ones to the state file; invalid ones are reported and stay in the queue.

Each stored row carries the backend, model and prompt version. Daily profiling picks up
new benchmarks, changed input, recovered sources and retries after seven days. A prompt
change normally requests a new profile. The move from profile-3 to profile-4 is explicit
so a regular daily run cannot start the whole migration just because the version changed.

When the endpoint refuses calls for lack of credit, the stage stops asking, records how many were refused and exits with code 3. The runner treats 3 as "model unavailable": later stages still run on what is already known, and the health check reports it.

## Priority rules

One research priority applies to both Index v2 and Harbor adapters. Scores and headroom are
reference fields only. Missing information is neutral. Manual overrides remain separate.

- Critical requires quoted public or partial tasks and a documented grading method.
  Established projects need real artifacts or expert-written tasks and at least two direct
  sources, including a named vendor. A monitored board can provide the second signal.
  This is evidence of attention, not proof that the underlying measurements are independent.
  An emerging project can qualify through a second read supporting tasks, grading, strong
  value and a concrete difference from a named peer.
- High uses the same task and verifier prerequisites, plus direct use, grounded tasks with
  strong attention or released traces, or reviewed strong value.
- Low is for explicitly unreleased tasks without direct use. Medium retains the rest for review.
- Child mentions, pre-publication mentions, missing vendor links, and invalid or future dates
  do not qualify as direct vendor evidence. Conflicting task or grader evidence blocks automatic
  promotion. Status determines the action. Existing packages and assignments are not suggested again.

### Independent sources

`collect-boards` visits up to 20 Artificial Analysis evaluation pages, 20 active
Harbor Hub datasets and 20 other Hub datasets per run, oldest check first.
It reads the labeled leading result and methodology from Artificial Analysis.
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
unsupported layouts and PDFs are inconclusive. Only reviewed results can contribute
to saturation. Curated report links remain separate.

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

The model identifies the benchmark, model, value and attribution, citing numbered
lines across the document. Python checks the supplied IDs and the printed number,
then builds the quote from those lines. A value visible only in an image stays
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

For mixed registries, map report URLs to named protocols. Unmapped mentions are context.
A vendor using the same public tasks with another grader contributes to research priority
only alongside direct adoption. Count each vendor once. Variant-only reports support High
at most on their own. Instrument IDs route results to the relevant protocol record.
Unresolved instruments cannot establish a full-benchmark percentage. Recheck the reviewed
scopes when a release changes. Unreviewed entries still use the standard metadata rules.

Run `python3 -m bp.judge.verify --limit 10` to preview a second read on cached, matching packets.
`--apply` uses the configured model endpoint and stores evidence in verification.jsonl.
Use `python3 -m bp daily --verify-limit 10` to include this before a final rerank. The default
is zero additional calls. Peer candidates use same-area lexical overlap, not a proof of novelty.
Regenerating profiles changes their fingerprints and invalidates obsolete reviews.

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

Refresh the site after the issue closes. The site reads the shared history
from `main` and updates rankings and suggestions. The daily export includes
the same decisions. The source Adapter List keeps its own priority.

## Score evidence and classification

The profile reader and the reader for model cards, leaderboards and release reports
share `bp/judge/prompts/results.md`. They identify the primary outcome, units, direction,
evaluation population, protocol, agent and model for each row. A model-only benchmark
can use a standalone model. A domain agent or an author's system qualifies under the
same rules as any other agent. Benchmark-specific optimization, extra privileges,
different versions and subsets cannot establish the full benchmark score.

`review-scores` checks up to 10 batches per daily run, each with at most 16 results
for one benchmark. Set `--score-limit 0` to disable it. The reader sees the original
rows and the target evaluation. It returns a judgment for each short row ID in the
batch. The source supplies the score at its original precision. A saved decision in
`score_reviews.jsonl` depends on the source row, target and review criteria, independent
of batch order or response format. A profile update can reuse a previous decision
when the reader confirms equivalent evaluation conditions and the task count,
split names, purposes and sizes, grading methods and edition still match. Changes to the source row
always require a new decision. Missing evidence stays unresolved.

A version or subset with its own material can have a separate reading. The
reader quotes the release change and distinguishes corrections, revisions,
tracks and subsets. An edition gets its own results and priority only when
the change is documented. The family still counts once in the Index. A result
that identifies a child, or that leaves the version unspecified in a family
with multiple versions, cannot set the family score. Explicit release labels and
unique version numbers route the source evidence to that edition for its own
assessment. If the edition lacks its own link, a matching result can lead the
reader to a shared paper, repository or attributed leaderboard description.
The score itself cannot establish the edition. Older profiles without an edition
decision get one review. An inconclusive reading waits for the material to change.

Each run considers one batch per benchmark before a second batch for any
benchmark. Direct leaderboards take precedence within a round.
Leaderboard rows are reviewed individually, including those below the raw leader.
Rows share the board's evaluation notes. For sparse listings the collector checks the
board's evaluation page and caches the relevant text for 30 days. Generic units such as
`score` remain in `raw_unit` when the reader identifies a more precise unit. The value
alone cannot establish whether a result is a fraction or a percentage.

The profile validator checks quotes against the supplied text. External reviews keep
the source row's value, model, URL and date. Only an explicit higher-is-better primary task
success measure with evidence and a known standard setting qualifies. A count needs a
quoted denominator equal to both the scale and the full task total. A percent or fraction
needs the corresponding scale and no conflicting task count. One qualifying result
suffices. The highest eligible percentage across all sources wins. Priority is
independent of the score and the Adapter List's priority.

The site displays the original results, including ratings, losses, error rates,
subsets and records awaiting review. `score_pct` stays null when no row qualifies.
`Unknown` means no score was extracted. `Hard to Define` means results exist but none
qualify. The client also identifies historical scores awaiting interpretation.

## Benchmark backfill

The manual **Benchmark Backfill** workflow and **daily** share a concurrency group.
The daily publisher waits for `data/bootstrap/profile-4.json`. The backfill saves
review progress in the Actions cache and continues on another runner after 270
minutes. By default, a run requires a matching cache. Select **Start from
scratch** to begin a new review of all eligible candidates.

Before publication the workflow refreshes adapter links, reads the latest manual
priority changes and checks for pending profiles, report readings and score reviews.
The completion record, validated site data and updated catalogue go to `main` in
one commit. Only then does the workflow deploy Pages. Subsequent updates use **daily**.

### Upgrade older report reviews

Normal **daily** runs handle new and changed reports under the report budget.
Select **Upgrade older report reviews** only to reprocess unchanged documents
with the latest reader. This mode ignores the daily report limit and includes
older readings marked `no_material`. It skips documents whose content changed.
The backfill cache supplies original documents when available. A replacement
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
| `prepare` | Copy state once. Reconcile matching names and papers, keep conflicting versions separate and redirect merged IDs. |
| `sources` | Refresh the external feeds and report tables without repeating discovery or screening. |
| `profile` | Read included profile-3 candidates for both classification and results. Higher priorities go first. |
| `reports` | Read matching release documents. Reuse unchanged readings. |
| `scores` | Review pending external results against the new profiles. |
| `export` | Recalculate links and priority from local state, then write and validate the site data under `site/`. |
| `usage` | Summarize model responses and token counts by stage. This step only reads local logs. |

For each model stage choose `--ids-file PATH` for a selection of benchmark IDs or
`--all` for all eligible IDs. A release report can cover several benchmarks.
Score review stays inside the selection. Profile and score review default to 10
and 4 workers respectively. Override either with `--workers N`.

Profile, report and score review use a 240-second request timeout and at most
three attempts. Backfill reserves the last attempt for a single pass over
unfinished work. A partial score batch saves valid rows and requests only the
missing, duplicated or invalid answers. Logs identify each affected row and the
reason. An explicit `unknown` is a completed judgment. A resumed backfill keeps
completed reports with chart warnings. Daily runs can revisit them after seven days.
Only a reported length limit can raise the output budget, once. A rejected
key or exhausted quota stops the stage.

Progress logs show completed and remaining items, elapsed time and token counts.
Each response adds usage and attempt details to the stage's `.usage.jsonl`.
Repeating a stage reuses completed profiles, unchanged readings and matching score
reviews. Pending release reports or external scores block the full export.

After a complete `profile --all` pass, an explicit `unreadable` answer keeps
the reason and awaits new sources or the regular retry. Unusable replies leave
the benchmark awaiting review in the index and due for daily processing. Neither
group contributes to priorities, saturation or adapter suggestions. Interrupted
requests, endpoint failures and missing sources leave the migration pending.

Long papers retain the opening and prioritize evaluation methods, result tables
and appendices within the text budget. Losing a previously available paper,
README or expected project page keeps the old profile for another attempt.
Before using new data, compare changed admissions, task access, sources, domains,
scores and adapter links with the original state.

## Daily reading and recovery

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

Ten workers read new, changed or recovered profiles and retries. The schedule
adds up to three edition reviews and three higher results to check in the original
material. Each completed follow-up is tied to that document's content. If a
recheck cannot read the source, the existing profile stays in use and the
next check waits seven days unless new material arrives. A positive
`--profile-limit` replaces the two daily caps with a single budget for all pending
profiles. Explicit IDs take precedence, then recent frontier model cards, tracking
boards, GitHub stars and recency. Release reports use a separate budget.

At 260 minutes from pipeline start the reader stops taking work to leave
time for validation, persistence and publication. After a successful save
and run, up to three continuation runs can resume at the profile stage.
A hard runner interruption can lose work since the last push. Model failures
remain due. Missing sources are searched again after three days, including
benchmarks whose existing links failed. Newly recovered sources bypass the
normal unreadable cooldown. Reviewed corrections in data/verified-sources.json
are applied only when both the stable ID and benchmark name match.
