# bench-pool

A pool of benchmarks for AI agents and models, kept for the
[Harbor Index](https://github.com/harbor-index/harbor-index-1.0) team: what exists, what is
worth adapting into Harbor next, and what is already there.

**Site: <https://harbor-index.github.io/bench-pool/>** (中文: add `?lang=zh`)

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
5. links it to the team's Adapter List and to Harbor (registry, Hub, authors' own Harbor release);
6. gives it a level, Critical, High, Medium or Low, with the reasons in plain words.

The first cut is loose: a benchmark is included when someone other than its authors would care
about it. Weaknesses are judged later, when an adapter is considered.

## What is on the site

| Page | Shows |
|---|---|
| Overview | The top-priority candidates and the ten areas, ordered by what they hold |
| Index | Every benchmark in an area, with filters, and its facts and reasons beside the list |
| Adapters | Three separate things: the team's Adapter List as it is, what the pool suggests adapting next, and what is already in Harbor format |
| New | What arrived this week |
| About | How the daily run works and where each field comes from |

Ids such as `bp-000123` are permanent.

On a rated benchmark, sign in with a GitHub account with repository write
access to change its priority or restore the automatic level. Each save
records the reviewer, time, old and new levels, and optional reason.
The benchmark's review history is visible to everyone.
See [Shared priority reviews](docs/design.md#shared-priority-reviews) for setup.

## Running it

Python 3.10 or later, standard library only.

    python3 -m bp daily              # the whole run
    python3 -m bp daily --dry-run    # list the steps
    python3 -m bp check              # cases with known answers
    python3 -m unittest discover -s tests -t .

Keys go in `.env` (see `.env.example`). The model steps need an OpenAI-compatible endpoint; the
rest runs without one and leaves new benchmarks as "not read yet".

## More

- [docs/design.md](docs/design.md): the stages, the record shapes and the rules
- [NOTICE.md](NOTICE.md): credits and licences. Data comes from Benchmark Radar (CC BY-NC-SA 4.0)
