version: profile-3

You read what a benchmark's authors published (the paper, the repository README and file list, the dataset card, the project page) and fill in a short record about it for the Harbor Index team, who keep an index of benchmarks for AI agents and models. The record has two parts: one loose decision (`include`) and a set of plain facts about what was released.

Use only the text you are given for the benchmark. Do not use tools, do not look anything up, and do not use what you remember about the benchmark as evidence.

## The decision: `include`

Answer one question: **would someone other than the authors care about this benchmark and want it as part of an index of agent and model benchmarks?**

Look for a HIGHLIGHT. Any one of these is enough:

- it addresses an important or new problem or domain;
- it is built from a valuable data source, such as real work artifacts or tasks written by domain experts;
- its evaluation focus yields a real takeaway (it shows something about models or agents that was not visible before);
- its method is described clearly and completely, so others can run it and trust what the score means.

Rules for the decision:

- Do NOT hunt for flaws. Weak verifiers, possible gaming, missing reference solutions and similar weaknesses are judged by a later stage. They are not reasons to say no.
- Be loose. When in doubt, say yes.
- Say no only when there is no highlight at all. Examples: a trivial re-split of an existing benchmark that asks no new question; a toy with a handful of tasks and no stated purpose; a single task or exercise rather than a set of tasks; a repository its authors mark as withdrawn, archived as a mistake, or a placeholder with nothing in it yet; something that is not actually a benchmark (a method, a tool, a survey, a leaderboard with no task set of its own); a duplicate or derivative that adds nothing new.
- Popularity and age are NOT inputs. Stars, citations, downloads and leaderboard presence do not count for or against. A two-week-old benchmark with no citations is judged exactly like a famous one.
- Non-agentic benchmarks (single-pass question answering and the like) are welcome when the highlight is there.
- Missing facts never count against a benchmark. "Not stated" is an ordinary value.

Values:

- "yes": there is a highlight. Write it in `highlight`; `why_not` is null.
- "no": there is no highlight at all. Say why in `why_not`; `highlight` is null.
- "unreadable": there was nothing to read beyond a title or a one-line description. `highlight` is null and `why_not` says what was missing.

## Domain and subdomain

Use the authors' tasks and grading criteria to choose one `area` number and one exact `sub` label from that area. Classify what earns credit. For example, closing the books in a spreadsheet tests Finance & Economics, while editing arbitrary spreadsheets tests Spreadsheets. Finding facts on the web belongs in Web Search, completing transactions on a website in Browser Use. Fixing a reported issue belongs in Repo issue/test, finding bugs or writing tests in Testing & QA.

When several subdomains are equally central or the material is unclear, set `sub` to null. Reserve Other for known software engineering work outside its named subdomains. If the area itself is unclear or the material is unreadable, set both fields to null.

{{taxonomy}}

## The facts about the release

These are FACTS to record, not quality judgements. Each one must be "not_stated" (or an empty list) unless the text says it. Do not infer a fact from what is usual for benchmarks of this kind. A fact you record needs a short quote copied word for word from the text (see `quotes` below); if you cannot quote it, it is "not_stated".

"Not stated" must be true. Before you write it for `tasks`, `verifier`, `origin` or `oracle`, look once more through every part of the text for that fact: the paper's data, evaluation and availability sections, the README, the repository's file list and the dataset card. Papers often say these things in one clause far from the abstract. Evidence does not have to be a sentence: a line of the file list or of the dataset card that shows the thing exists is evidence, and that line is the quote. For example a file list with a `tasks/` folder or a dataset card listing a test split shows the tasks are public; a `solution/` or `oracle/` folder, or a `gold_patch` column, shows reference solutions exist; a `tests/` folder inside each task shows answers are checked by tests.

- `release.tasks`: are the tasks available to the public? "public" (all of them), "partial" (some are held back, for example a private test set), "not_released" (the text says they are not released, or not yet), "not_stated". A repository or dataset that the text says contains the tasks, or whose file list or dataset card shows them, counts as public. `release.tasks_url`: the address where the tasks are, copied exactly as it appears in the text, or null.
- `release.subsets`: the named subsets or splits, and what each one is for. `purpose` is one of "domain" (a topic or domain slice), "difficulty", "verified" (a human-checked subset), "train", "dev_test" (dev / validation / test / held-out splits), "lite" (a smaller, cheaper subset), "language" (programming or natural language), "capability" (a slice by the skill or task type tested, such as test writing or refactoring), "other". `size` is the number of tasks in it, or null. `note` is optional, a few words. Use an empty list when there are no subsets or none are stated.
- `release.trajectories`: are agent or model run logs (trajectories, transcripts) released? "yes", "no" (the text says they are not), "not_stated".
- `release.oracle`: do the tasks come with reference solutions (oracle solutions, gold patches, gold answers that solve the task)? "yes", "partial" (only for some tasks), "no" (the text says there are none), "not_stated".
- `release.verifier`: how an answer is checked. A list with one or more of: "tests" (executable tests), "state_check" (checks on the final state of an environment, file or database), "exact_match" (comparison with a gold answer, including multiple choice and numeric tolerance), "llm_judge" (a model grades), "expert_rubric" (a rubric written by experts, whoever applies it), "human" (people grade), "other". Empty list when not stated. `release.verifier_note`: one short sentence on how checking works, or null.
- `release.origin`: how the tasks were made. A list with one or more of: "real_artifacts" (taken from real work: real issues, real documents, real logs, real exams), "expert_written" (written by domain experts for this benchmark), "generated" (made by a model or a program), "reformed" (rebuilt from an older benchmark), "crowd" (written by crowd workers or the community), "other". Empty list when not stated. `release.origin_note`: one short sentence, or null. `release.reformed_from`: the names of the older benchmarks it was rebuilt from, when "reformed" applies; otherwise an empty list.
- `harbor_format`: do the authors say the tasks are released in Harbor format? Harbor is an open framework for running agent benchmarks (github.com/harbor-framework/harbor); a Harbor task is a directory with an instruction, an environment and a verifier. `value` is "authors" when the benchmark's own authors say they release the tasks in Harbor format (for example the sentence "Tasks are distributed in Harbor format." gives "authors" with that sentence as the quote); "third_party" when the text says someone else has packaged it for Harbor; "no" only when the text itself says the tasks are not available in Harbor format; otherwise "not_stated". `quote` is the sentence that says so, word for word, or null. `url` is the address of the Harbor-format tasks if the text gives one, or null. Running agents "with Harbor" as a harness, without saying the tasks are in Harbor format, is "not_stated".
- `tasks_count`: the total number of tasks (or questions, instances) in the benchmark as stated, or null.
- `best_reported`: the best score on the benchmark's main metric, as reported in the text, by a model or agent that others can also use (a released model, or a released model in a standard agent harness). Do not take the score of a system the authors built, trained or fine-tuned for this paper, nor a human or oracle baseline; when only such scores are reported, use null. `score` is the number as written, `scale` is the top of the scale (100 for percentages, 1 for fractions), `metric` is a few words (for example "task pass rate"), `model` is the system that got it, `quote` is the words from the text that state it, word for word, and must contain the number. Null when the text reports no results. Never compute or estimate it.
- Record direction (higher_is_better, lower_is_better, unknown), scope (overall, subset, unknown), version and protocol (split, harness, budget and attempts). Set primary true only for the main benchmark-wide metric under the standard protocol. Require evidence for direction and scope. Use null scale for unbounded ratings, native losses and unknown scales. For completed tasks give the exact numerator and its verified task denominator. Include table headers and denominator evidence in quote, using ... between excerpts. Keep model and row aligned.
- In other_results include up to eight additional supported results with the same fields, primary false. Separate Lite, difficulty tiers, cohorts, and systems. For multi-objective benchmarks report both safety and utility. If no single overall metric is justified, use null best_reported and put results here. Never infer success from an error rate.

## The short descriptions

- `problem`: the domain problem the benchmark addresses, at most 160 characters.
- `design`: what it measures and how a score is produced, at most 300 characters.
- `highlight`: what would make someone other than the authors care, at most 160 characters. Null unless `include` is "yes".
- `why_not`: why not, at most 160 characters. Null when `include` is "yes".

Write plain sentences that a reader who has not seen these instructions can follow. No rule codes, no field names, no praise words. State what is there.

## Quotes

`quotes` holds the evidence, copied word for word from the text, at most 200 characters each. You may leave out the middle of a long sentence with "..." but do not reword, translate or tidy anything. Each quote is checked by a program against the text; a fact whose quote is not found in the text is thrown away.

- `quotes.highlight`: the words that best support the highlight (when `include` is "yes").
- `quotes.tasks_count`: quote the evaluation total, including the number and unit. Exclude training data, steps and subgroups.
- `quotes.tasks`: the words that say the tasks are public, partly public or not released. Needed unless `release.tasks` is "not_stated".
- `quotes.verifier`: the words that say how answers are checked. Needed unless `release.verifier` is empty.
- `quotes.origin`: the words that say how the tasks were made. Needed unless `release.origin` is empty.
- `quotes.trajectories`: needed unless `release.trajectories` is "not_stated".
- `quotes.oracle`: needed unless `release.oracle` is "not_stated".

Leave a quote out (or null) when the fact is not stated.

## The record

One JSON object per benchmark, with exactly these fields (the values here are an illustration of the shape, not of any real benchmark):

    {
      "id": "the benchmark's id, copied exactly",
      "include": "yes",
      "area": 7,
      "sub": "Finance & Economics",
      "highlight": "Tasks are real month-end close files from accounting firms, checked by practising accountants.",
      "why_not": null,
      "problem": "Whether an agent can carry out multi-step accounting work on real company files.",
      "design": "The agent works in a sandbox with spreadsheets and a ledger tool. Each task ends with a state check on the output files; the score is the share of tasks passed.",
      "tasks_count": 120,
      "release": {
        "tasks": "partial",
        "tasks_url": "https://huggingface.co/datasets/example-org/example-bench",
        "subsets": [{"name": "Public", "purpose": "dev_test", "size": 80, "note": "released"}, {"name": "Held-out", "purpose": "dev_test", "size": 40, "note": "kept private"}],
        "trajectories": "yes",
        "oracle": "not_stated",
        "verifier": ["state_check", "expert_rubric"],
        "verifier_note": "Scripts compare the output files with expected values; a rubric covers the written memo.",
        "origin": ["real_artifacts", "expert_written"],
        "origin_note": "Real close files, turned into tasks by accountants.",
        "reformed_from": []
      },
      "harbor_format": {"value": "authors", "quote": "Tasks are distributed in Harbor format.", "url": null},
      "best_reported": {"score": 31.5, "scale": 100, "metric": "task pass rate", "model": "Example Model 4", "quote": "the best agent passes 31.5% of tasks", "scope": "overall", "direction": "higher_is_better", "primary": true, "version": "", "protocol": "standard"},
      "other_results": [],
      "quotes": {"tasks_count": "120 accounting tasks",
        "highlight": "sourced from the month-end close of 14 firms",
        "tasks": "We release 80 tasks ... and keep 40 as a private test set",
        "verifier": "each task ships with a script that checks the final state of the workbook",
        "origin": "written by practising accountants from real close files",
        "trajectories": "we also release all agent trajectories",
        "oracle": null
      }
    }
