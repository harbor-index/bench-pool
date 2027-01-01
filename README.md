# bench-pool

A pool of benchmarks for AI agents and models, kept for the
[Harbor Index](https://github.com/harbor-index/harbor-index-1.0) team: what exists, what is
worth adapting into Harbor next, and what is already there.

**Site: <https://harbor-index.github.io/bench-pool/>**

It is updated automatically once a day.

## What it does

1. Discover benchmarks in [Benchmark Radar](https://benchmark-radar.org/), papers, repositories,
   data cards, model releases, leaderboards and Harbor Hub.
2. Identify the project and group related editions. Look for reasons to include it across domains.
3. Read the authors' material for the tasks, access, grading, and changes between releases.
   Each claim links to the source that supports it.
4. Review scores against the exact edition and protocol. Show the highest supported success rate
   on the full evaluation alongside the original results.
5. Decide how soon to sample tasks from each edition. Stars indicate whether to sample
   first, routinely, selectively or later. Each decision links to its evidence.
6. Compare related editions to choose which tasks to sample. Check the team's Adapter List,
   pull requests and Harbor releases before suggesting adaptations.

## What is on the site

| Page | Shows |
|---|---|
| Overview | Which tasks merit sampling, how editions overlap and where to find or adapt them |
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

Configure an OpenAI-compatible endpoint in `.env` (see `.env.example`) for model stages.
`python3 -m bp daily --skip-model` runs the other stages.

### Reviewing updates

`python3 -m bp plan --json` lists pending profiles, reports, scores and research reviews offline.
Daily handles new and changed material. By default it adds up to three new edition reads and
16 profile upgrades. It budgets two release reports, ten score batches and 32 reviews shared
between ratings and edition comparisons.
Daily also checks up to 24 benchmarks for new sources, prioritizing changed links.
Each score batch covers one set of documents, one leaderboard column or up to 16 separate results.
A new run on a leaderboard queues just that row. Changing the shared evaluation rules reopens the affected rows.
The [review records](docs/design.md#review-records) preserve inputs, answers and validation decisions.

To try a selection after collection and resolution, use a separate checkout. Put one ID
per line in `ids.txt`, including any editions to review. The same command checks linked
leaderboards, follows their citations and looks for supporting papers and model cards.

    python3 -m bp daily --ids-file ids.txt --profile-limit 2 --score-limit 2 --verify-limit 2

This starts at profiling and skips repository scans. Only the listed IDs get individual
reviews. A comparison can also use existing evidence from other editions in the same family.
It checks the rebuilt site against local data. Sample runs cannot request a deployment
or launch a continuation. Repeat the command to resume pending work. Run
`python3 -m bp check` on the complete catalogue to test pool-wide expectations.

Use [Benchmark Backfill](docs/design.md#benchmark-backfill) to refresh the catalogue.
Review the distribution and site preview before publishing the selected checkpoint.

## More

- [docs/design.md](docs/design.md): the stages, the record shapes and the rules
- [NOTICE.md](NOTICE.md): credits and licences. Data comes from Benchmark Radar (CC BY-NC-SA 4.0)
