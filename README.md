# bench-pool

A pool of benchmarks for AI agents and models, kept for the
[Harbor Index](https://github.com/harbor-index/harbor-index-1.0) team: what exists, what is
worth adapting into Harbor next, and what is already there.

**Site: <https://harbor-index.github.io/bench-pool/>**

It is updated automatically once a day.

## What it does

Every day it

1. collects new records from [Benchmark Radar](https://benchmark-radar.org/) and from its own
   searches of arXiv, Hugging Face, GitHub, lab blogs and Harbor Hub;
2. keeps the ones that are benchmarks, and groups versions, subsets and ports under their parent;
3. finds each benchmark's own repository and dataset;
4. reads the paper and the repository and records short facts: what it tests, whether the tasks
   are public, how answers are verified, whether reference solutions and run logs are released,
   how the tasks were made, the best reported score. Every fact carries a quote from the text;
   what the text does not say is recorded as "not stated";
5. compares scores from the benchmark, model cards, leaderboards and release reports under the same rules,
   and links the benchmark to the team's Adapter List, adapter pull requests and Harbor releases;
6. shows a priority of one to four stars and the reasons behind it.

The first cut is loose: a benchmark is included when someone other than its authors would care
about it. Weaknesses are judged later, when an adapter is considered.

## What is on the site

| Page | Shows |
|---|---|
| Overview | Top-priority candidates and research areas |
| Index | Every benchmark in an area, with filters, and its facts and reasons beside the list |
| Adapters | Three separate things: the team's Adapter List as it is, what the pool suggests adapting next, and what is already in Harbor format |
| New | What arrived in the past 7 or 30 days |
| About | Source dates, pending reviews and how the daily run works |

Ids such as `bp-000123` are permanent.

Select a priority on each rated benchmark, then open **Review changes**.
Click **Submit changes** and **Create issue** in the new GitHub tab.
GitHub Actions applies changes from reviewers with write access and closes
the issue. Refresh to see the [shared history](docs/design.md#shared-priority-reviews).

## Running it

Python 3.10 or later, standard library only.

    python3 -m bp plan               # pending work and reused score reviews, offline
    python3 -m bp daily              # the whole run
    python3 -m bp daily --dry-run    # list the steps
    python3 -m bp check              # cases with known answers
    python3 -m unittest discover -s tests -t .

Keys go in `.env` (see `.env.example`). The model steps need an OpenAI-compatible endpoint; the
rest runs without one and leaves new benchmarks as "not read yet".

### Refresh existing candidates

Use `python3 -m bp plan --json` to list pending profiles, release reports and
external results. This reads local files without contacting sources or models.
A missing local page does not invalidate a saved review.

**Actions → daily** picks up new and changed evidence. The default schedule
reserves up to three edition reviews and three evidence checks per run. A positive
profile budget replaces those limits with a single cap on pending profiles.
Reports and score batches have independent budgets. A score batch covers up
to 16 rows for one benchmark. Leave **Upgrade older report reviews** unchecked
for new or changed documents. The upgrade option revisits unchanged documents
with the latest reader and can process many reports in one run.

Use [Benchmark Backfill](docs/design.md#benchmark-backfill) for the profile
migration. Daily updates reuse the existing state.

## More

- [docs/design.md](docs/design.md): the stages, the record shapes and the rules
- [NOTICE.md](NOTICE.md): credits and licences. Data comes from Benchmark Radar (CC BY-NC-SA 4.0)
