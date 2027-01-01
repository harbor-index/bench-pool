"""External source rows, recorded decisions and score selection on a synthetic benchmark."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import common, priority, scoring
from bp.judge import queue, release, scores
from bp.judge.reader import Reader
from tests.test_scoring import result

TODAY = dt.date(2026, 12, 1)


def fixture():
    bench = dict(id="demo", name="Demo", area=1, mode="agentic")
    child = dict(id="mini", name="Demo Lite", parent="demo", area=1)
    card = dict(model="Delta 5", published="2026-10-02", url="https://example.org/report", vendor="Lab")
    report = dict(id="report", card=card, checked="2026-11-30", sha256="xyz", cells=[
        dict(radar_id="d", label="Demo full, Agent A, default tools", header="Delta 5",
             value="83%", table=1, row=2, column=2)])
    reading = dict(report, prompt=release.VERSION, model="reader", results=[
        dict(radar_id="d", label="Demo full", model="Delta 5", value="84%", block="page-2",
             quote="Delta 5 with Agent A solved 84% on Demo full with standard tools.")])
    entry = dict(name="Demo", radar_id="d", cards=[card], metric="success rate", scores=[
        dict(model="Delta 5", source_id="r", url=card["url"], from_card=True,
             score=81, instrument="demo", protocol="Agent A, default tools, full set"),
        dict(model="Delta 5", url=card["url"], from_card=True, score=99, instrument="demo_lite")])
    board = dict(name="Demo", source="LLM Stats", url="https://example.org/board", description="Full-set percentage",
                 top=dict(model="tuned", score=98), scores=[
                     dict(model="tuned", score=98, protocol="trained on Demo"),
                     dict(model="general", score=80, url="https://example.org/run", protocol="Agent A on Demo full")])
    profile = dict(include="yes", read={"paper": True}, judged_by={"prompt": queue.PROFILE_VERSION},
                   tasks_count=100, best_reported=result(12))
    return dict(benchmarks=[bench, child], by_id={"demo": bench, "mini": child}, profiles={"demo": profile},
                model_cards={"benchmarks": [entry]}, leaderboards={"benchmarks": [board]},
                release_reports=[report], release_readings=[reading], score_reviews={}, signals={}, harbor_status={})


def judgment(row):
    return dict(ids=[row["id"]], metric="Joint pass", measure="task_success", unit="percent",
                primary=True, scope="overall", direction="higher_is_better", agent="Agent A",
                protocol="default tools", reason="Reviewed the target and protocol.",
                setting="nonstandard" if row["model"] == "tuned" else "standard_agent")


class ExternalScores(unittest.TestCase):
    def test_source_limits_survive_new_and_cached_readings(self):
        st = fixture()
        base = dict(model="Model", score=98, source="leaderboard", url="board", metric="Source metric")
        readings = [{"lower_is_better": True}, {"direction": "lower_is_better"},
                    {"scope": "subset"}, {"scope": "variant"}, {"scope": "unresolved_protocol"},
                    {"unit": "percent", "scale": 100, "score": 1}, {"scale": 1, "score": 0.8},
                    {"unit": "native"}, {"primary": False}, {"setting": "nonstandard"}]
        for source in readings:
            with self.subTest(source=source):
                row = {**base, **source}
                answer = judgment(dict(row, id="A"))
                if row.get("unit") == "percent":
                    answer["unit"] = "fraction"
                fresh = {**row, **scores.decision(row, answer)}
                mentions = {"demo": {"scores": [row]}}
                target, group = next(scores.groups(st, mentions))
                key, = group
                saved = scores.decision({}, answer)
                st["score_reviews"][key] = {"fields": saved.copy()}
                scores.apply_reviews(st, mentions, TODAY)
                self.assertEqual(saved, st["score_reviews"][key]["fields"])
                for item in (row, fresh):
                    best, evidence = scoring.select([result(40), item], 100)
                    self.assertEqual(best["pct"], 40)
                    self.assertIsNone(evidence[1]["pct"])
                    self.assertEqual(item["score"], source.get("score", 98))
                    if item.get("conflict"):
                        self.assertEqual(item["metric"], base["metric"])
                if source.get("lower_is_better"):
                    self.assertTrue(row["lower_is_better"])
                    self.assertEqual(row["direction"], "lower_is_better")

    def test_parent_only_shares_a_result_for_its_own_edition(self):
        target = dict(name="Demo", editions={"Demo 2.1": "child"}, edition={"name": "Demo 1.0"})
        row = dict(label="Demo 2.1", model="Model", score=92, url="board", source="leaderboard")
        answer = dict(judgment(dict(row, id="A")), version="2.1", edition_id="child")
        fields = scores.decision(row, answer, target)
        self.assertEqual((fields["scope"], fields["edition_id"]), ("variant", "child"))
        target["edition"] = {"name": "Demo v2.1"}
        self.assertEqual(scores.decision(row, answer, target)["scope"], "overall")

    def test_conflicting_edition_references_cannot_redirect_or_rank_a_result(self):
        target = dict(name="Demo", editions={"Demo 1": "first", "Demo 2": "second"})
        row = dict(model="A", version="v1", quote="A on v1 and v2")
        answer = dict(judgment(dict(row, id="A")), version="v1", edition_id="second")
        for fields in (scores.decision(row, answer, target),
                       scores.respect_source(row, dict(answer, version="v2"), target)):
            self.assertNotIn("edition_id", fields)
            self.assertEqual(scoring.assess(fields, None), (None, "conflicting edition"))
        other = scores.respect_source({}, result(version="v2"), dict(target, id="first"))
        self.assertEqual(other["scope"], "variant")

    def test_unlinked_runs_can_see_the_mix_of_sources_without_inheriting_a_link(self):
        st = fixture()
        board = dict(name="Demo", source="Epoch AI", url="board", scores=[
            dict(model="A", score=12, run_source="test-v2"), dict(model="B", score=70)])
        st["leaderboards"] = {"benchmarks": [board]}
        rows = [r for r in priority.mentions(st, TODAY)["demo"]["scores"] if r.get("board") == "Epoch AI"]
        self.assertNotIn("other_run_sources", rows[0])
        self.assertEqual(rows[1]["other_run_sources"], {"test-v2": 1})
        self.assertNotIn("run_source", rows[1])
        self.assertEqual(scores.cited_version(rows[1], "v2"), "unknown")

    def test_one_board_column_keeps_run_details_and_is_independent_of_batch_size(self):
        st = fixture()
        rows = [dict(source="leaderboard", url="board", label="Demo", context="Full, default tools",
                     model=f"M{i}", score=i) for i in range(35)]
        rows[-1].update(agent="Custom", effort="extended")
        mentions = {"demo": {"scores": [*rows, dict(rows[0], context="Different split")]}}
        first, other = scores.pending_batches(st, mentions, TODAY)
        self.assertEqual([len(first[1]), len(other[1])], [35, 1])
        mentions["demo"]["scores"].reverse()
        with patch.object(scores, "BATCH", 2):
            self.assertIn(first, scores.pending_batches(st, mentions, TODAY))

        def respond(system, request, **kwargs):
            data = json.loads(request)
            runs = [dict(zip(data["columns"], cells)) for cells in data["rows"]]
            self.assertEqual(data["table"]["context"], "Full, default tools")
            self.assertEqual(len(runs), 35)
            custom, = (r for r in runs if r["agent"] == "Custom")
            self.assertEqual((custom["score"], custom["effort"]), (34, "extended"))
            return json.dumps({"results": [judgment({"id": "all", "model": "ordinary"}),
                               dict(ids=[custom["id"]], setting="nonstandard", reason="Custom tools")]})

        with patch.object(scores.api, "complete", respond):
            saved = scores.review(first, Reader("scores", scores.SYSTEM, waits=[]))
        self.assertEqual(len(saved), 35)
        st["score_reviews"] = {k: {"fields": v} for k, v in saved.items()}
        self.assertEqual(scores.pending_batches(st, mentions, TODAY), [other])
        scores.apply_reviews(st, mentions)
        self.assertEqual(rows[-1]["agent"], "Custom")
        best, _ = scoring.select(rows, None)
        self.assertEqual((best["model"], best["pct"]), ("M33", 33))

    def test_run_dates_share_a_method_but_not_distinct_protocols(self):
        row = dict(model="M", source="leaderboard", score=45, run_source="https://example.org/v/3.2",
                   date="2026-03-02", shots=1)
        other = dict(row, date="2026-04-12", model="N")
        _, payload = scores.row_request({"a": row, "b": other})
        self.assertIn("date", payload["columns"])
        self.assertEqual(scores.cited_version(row, "3.2"), "3.2")
        self.assertIsNone(scores.shared_column({"a": row, "b": dict(other, shots=2)}))

    def test_single_decision_matches_one_row_without_guessing_order(self):
        row = dict(model="General", score=82, source="model card", url="paper")
        target = {"id": "demo"}
        answer = judgment(dict(row, id="A"))
        del answer["ids"]
        reader = Reader("scores", scores.SYSTEM, waits=[])

        def review(rows, *results):
            with patch.object(scores.api, "complete", return_value=json.dumps({"results": results})):
                return scores.review((target, rows), reader)

        self.assertIn("x", review({"x": row}, answer))
        self.assertIn("x", review({"x": row}, dict(answer, id="A")))
        self.assertFalse(review({"x": row}, dict(answer, id="B")))
        self.assertFalse(review({"x": row, "y": dict(row, score=20)}, answer, answer))

    def test_version_must_be_in_the_source_and_cannot_be_borrowed_from_the_target(self):
        target = {"edition": {"name": "Demo 2.1"}, "editions": {"Demo 2.1": "second"}}
        row = dict(model="System 2.1", score=91, source="leaderboard", url="board", label="Demo")
        answer = dict(judgment(dict(row, id="A")), version="Demo 2.1", edition_id="second")
        for context in ("All tasks", "Demo 2.10", "Demo 2.1.1"):
            fields = scores.decision(dict(row, context=context), answer, target)
            self.assertEqual(fields["version"], "unknown")
            self.assertNotIn("edition_id", fields)
            best, evidence = scoring.select([{**row, **fields, "review_id": "x"}], None)
            self.assertIsNone(best)
            self.assertEqual(scoring.follow_up(evidence, best)["pct"], 91)
        linked = scores.decision(dict(row, context="Full set, Demo 2.1."), answer, target)
        self.assertEqual(linked["version"], "Demo 2.1")
        for label in ("demo_2.1", "Demo-2.1¹", "Demo  2.1"):
            self.assertEqual(scores.cited_version({"label": label}, "Demo 2.1"), "Demo 2.1")
        self.assertEqual(scores.cited_version({"label": "Demo 21"}, "Demo 2.1"), "unknown")

    def test_direct_boards_take_turns_after_filtering_without_changing_keys(self):
        st = fixture()
        a, b = "https://example.org/a", "https://example.org/b"
        st["direct"] = {"pages": {u: {"data": [{"url": u}]} for u in (a, b)}}

        def row(url, i, date=None):
            return dict(url=f"{url}/{i}", context_url=url, board="same publisher", model=str(i),
                        score=i, date=date)

        rows = [row(a, i, "2026-11-30") for i in range(16)]
        rows += [row(b, 16), row(b, 17, "2026-11-01"), row(b, 18, "2027-01-01"),
                 row("https://other.org", 19, "2026-12-01")]
        mentions = {"demo": {"scores": rows}}
        _, keys = next(scores.groups(st, mentions))
        (_, first), (_, rest) = scores.pending_batches(st, mentions, TODAY)
        self.assertEqual([r["model"] for r in first.values()][:4], ["0", "17", "1", "16"])
        self.assertEqual([r["model"] for r in rest.values()], ["14", "15", "19"])
        self.assertEqual(first | rest, {k: r for k, r in keys.items() if r["model"] != "18"})
        st["score_reviews"] = {k: {"fields": {}} for k in first}
        (_, remainder), = scores.pending_batches(st, mentions, TODAY)
        self.assertEqual(remainder, rest)

    def test_review_depends_on_the_exact_row_and_criteria(self):
        st = fixture()
        mentions = priority.mentions(st, TODAY)
        _, rows = next(scores.groups(st, mentions))
        st["score_reviews"] = {k: {"fields": {}} for k in rows}
        self.assertFalse(scores.pending_batches(st, mentions, TODAY))
        with patch.object(scores, "CRITERIA_ID", "next"):
            (_, pending), = scores.pending_batches(st, mentions, TODAY)
            self.assertEqual(len(pending), len(rows))
            self.assertTrue(pending.keys().isdisjoint(rows))
        st["leaderboards"]["benchmarks"][0]["scores"][0]["score"] = 71
        (_, pending), = scores.pending_batches(st, priority.mentions(st, TODAY), TODAY)
        self.assertEqual([r["score"] for r in pending.values()], [71])

    def test_one_decision_can_reference_multiple_rows_without_copying_values(self):
        rows = {"k1": {"model": "A", "score": 51}, "k2": {"model": "B", "score": 62}}
        grouped = dict(judgment({"model": "A", "id": "A"}), ids=["A", "B"])
        with patch.object(scores.api, "complete", return_value=json.dumps([grouped])):
            saved = scores.review(({"id": "demo"}, rows), Reader("scores", scores.SYSTEM))
        self.assertEqual(saved["k1"], saved["k2"])
        self.assertNotIn("model", saved["k1"])
        self.assertNotIn("score", saved["k2"])

    def test_an_edition_reads_a_shared_document_once_under_its_own_rules(self):
        st = fixture()
        st["profiles"]["demo"].update(input="primary", refs={})
        st["score_sources"] = {"demo": [{"input": "table"}]}
        info = {"editions": {"Demo Lite": "mini"}, "scores": []}
        groups = list(scores.groups(st, {"demo": info}))
        key, = groups[-1][1]
        row = dict(scope="variant", model="A", score=77, edition_id="mini")
        st["score_reviews"][key] = {"fields": {"results": [row]}}
        kind, title, raw = next(priority.edition_items(st, "demo", info))
        self.assertEqual((kind, title, raw), ("scores", "Demo Lite", {"model": "A", "score": 77}))
        st["score_sources"]["mini"] = [{"input": "table"}]
        self.assertEqual(list(priority.edition_items(st, "demo", info)), [])

    def test_edition_roster_changes_invalidate_the_previous_scope(self):
        st = fixture()
        mentions = priority.mentions(st, TODAY)
        _, rows = next(scores.groups(st, mentions))
        st["score_reviews"] = {k: {"fields": {}} for k in rows}
        self.assertFalse(scores.pending_batches(st, mentions, TODAY))
        mentions["demo"]["editions"] = {"Demo 2": "child"}
        self.assertTrue(scores.pending_batches(st, mentions, TODAY))

    def test_short_ids_bind_reordered_answers_without_copying_scores(self):
        raw = 0.601851851851852
        rows = {key: dict(model=name, score=raw, protocol="Agent A, full set")
                for key, name in (("first", "A"), ("second", "B"))}

        def respond(system, request, **kwargs):
            self.assertNotIn("Copy id and numeric score", system)
            a, b = json.loads(request)["rows"]
            self.assertEqual([a["id"], b["id"]], ["A", "B"])
            self.assertEqual(a["score"], raw)
            return json.dumps({"results": [dict(judgment(b), scope="subset"),
                                           dict(judgment(a), score="0.60185")]})

        with patch.object(scores.api, "complete", respond):
            saved = scores.review(({"id": "demo"}, rows), Reader("scores", scores.SYSTEM))
        self.assertEqual(saved["second"]["scope"], "subset")
        self.assertEqual(saved["first"]["scope"], "overall")
        self.assertEqual({**rows["first"], **saved["first"]}["score"], raw)

    def test_row_reader_has_no_selection_limit_and_defers_only_missing_ids(self):
        rows = {str(i): dict(model=str(i), score=51) for i in range(10)}
        reader = Reader("scores", scores.SYSTEM, backfill=True)

        def respond(system, request, **kwargs):
            self.assertNotIn("value_id", system)
            payload = json.loads(request)
            self.assertEqual(payload["expected_ids"], [r["id"] for r in payload["rows"]])
            return json.dumps({"results": [judgment(r) for r in payload["rows"][:3]]})

        with patch.object(scores.api, "complete", respond), patch.object(common, "warn"):
            saved = scores.review(({"id": "demo"}, rows), reader)
            self.assertEqual(list(saved), ["0", "1", "2"])
            self.assertEqual([len(part) for _, part in reader.deferred], [3, 3, 1])
            for batch in reader.deferred:
                saved.update(scores.review(batch, reader))
        self.assertEqual(list(saved), list(rows))
        self.assertNotIn("expected_ids", scores.DOCUMENT_SYSTEM)

    def test_duplicate_and_invalid_answers_are_diagnosed_per_row(self):
        rows = {k: dict(model=k, score=50) for k in "abcdef"}
        answers = [judgment(dict(id=ref, model="Example")) for ref in "ABCDE"]
        answers[1]["reason"] = " "
        answers[2]["primary"] = "true"
        answers[3]["scope"] = "unclear"
        answers.extend([dict(answers[0], scope="variant"), {"ids": ["unmatched"]}])
        reader = Reader("scores", scores.SYSTEM, backfill=True)
        with patch.object(scores.api, "complete", return_value=json.dumps(answers)), patch.object(common, "warn") as warn:
            saved = scores.review(({"id": "demo"}, rows), reader)
        self.assertEqual(list(saved), ["e"])
        self.assertEqual(list(reader.deferred[0][1]), list("abcdf"))
        for reason in ("duplicate ID", "missing reason", "boolean primary", "invalid scope", "missing answer", "unknown ID"):
            self.assertIn(reason, str(warn.call_args_list))

    def test_misnumbered_batch_cannot_shift_judgments_to_other_rows(self):
        rows = {k: dict(model=k, score=50) for k in "abc"}
        answers = [judgment(dict(id=i, model="Example")) for i in range(len(rows))]
        reader = Reader("scores", scores.SYSTEM, backfill=True)
        with patch.object(scores.api, "complete", return_value=json.dumps(answers)), patch.object(common, "warn"):
            self.assertEqual(scores.review(({"id": "demo"}, rows), reader), {})
        self.assertEqual(reader.deferred[0][1], rows)

    def test_report_footnote_reaches_review_and_limits_the_score(self):
        st = fixture()
        item, = st["release_readings"][0]["results"]
        item.update(evidence=["page-2:1", "page-3:2"], quote="Delta 5 solved 84%.\nOnly 50 tasks were tested.")

        def respond(system, request, **kwargs):
            rows = json.loads(request)["rows"]
            source = next(row for row in rows if row["score"] == 84)
            self.assertEqual(source["quote"], item["quote"])
            self.assertEqual(source["evidence"], item["evidence"])
            return json.dumps({"results": [
                dict(judgment(row), scope="subset", reason="Only 50 of 100 tasks were tested.")
                if row == source else judgment(row) for row in rows
            ]})

        with patch.object(scores.api, "complete", respond):
            for batch in scores.batches(st, priority.mentions(st, TODAY), TODAY):
                for key, fields in scores.review(batch, Reader("scores", scores.SYSTEM)).items():
                    st["score_reviews"][key] = dict(fields=fields)
        after, = priority.compute(st, TODAY)
        self.assertEqual(after["score_pct"], 83)
        partial = next(row for row in after["score_evidence"] if row["score"] == 84)
        self.assertEqual(partial["excluded"], "subset")
        self.assertIn("50 of 100", partial["reason"])

    def test_report_with_setup_in_label_stays_with_its_edition(self):
        st = fixture()
        st["by_id"]["mini"].update(name="Demo 2.1", relation="version")
        st["release_readings"][0]["results"][0]["label"] = "Demo v2.1 standard agent v3"
        _, rows = priority.report_rows(st, TODAY)
        self.assertEqual(rows["demo"][0]["via"], "Demo 2.1")

    def test_profile_cannot_admit_an_unreviewed_report_score(self):
        st = fixture()
        url = st["release_reports"][0]["card"]["url"]
        st["profiles"]["demo"]["other_results"] = [dict(result(84), source="page", url=url)]
        item, = priority.compute(st, TODAY)
        self.assertEqual(item["score_pct"], 12)
        self.assertEqual(sum(r.get("score") == 84 for r in item["score_evidence"]), 1)

    def test_report_uses_card_alias_but_not_another_editions_score(self):
        st = fixture()
        st["model_cards"]["benchmarks"][0].update(name="Official Demo Suite", aliases=["Demo"])
        pro = dict(id="pro", name="Demo Pro")
        st["benchmarks"].append(pro)
        st["by_id"]["pro"] = pro
        st["release_reports"][0]["cells"][0]["label"] = "Demo Pro"
        tables, readings = priority.report_rows(st, TODAY)
        self.assertEqual(tables["demo"][0]["scope"], "variant")
        self.assertEqual(readings["demo"][0]["value"], "84%")

    def test_daily_inputs_review_once_then_compete_with_paper(self):
        st = fixture()
        before, = priority.compute(st, TODAY)
        self.assertEqual(before["score_pct"], 12)
        calls = []

        def respond(system, request, **kwargs):
            self.assertIn((queue.PROMPTS / "results.md").read_text().strip(), system)
            rows = json.loads(request)["rows"]
            calls.append(rows)
            return json.dumps({"results": [judgment(row) for row in rows]})

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(scores.api, "complete", respond), \
                patch.object(scores.api, "model_name", return_value="mock"), \
                patch("sys.argv", ["scores", "--apply", "--state-dir", tmp]):
            self.assertEqual(scores.main(), 0)
            st["score_reviews"] = common.by_id(common.read_jsonl(Path(tmp) / "score_reviews.jsonl"))
            self.assertEqual(scores.main(), 0)
        self.assertEqual(len(calls), 1)
        self.assertCountEqual([r["score"] for r in calls[0]], [98, 80, 81, 83, 84])
        self.assertEqual(next(r["context"] for r in calls[0] if r["score"] == 80), "Full-set percentage")
        after, = priority.compute(st, TODAY)
        self.assertEqual(after["level"], before["level"])
        self.assertEqual(after["score_pct"], 84)
        self.assertEqual(after["best"]["source"], "release report")
        self.assertEqual(after["best"]["date"], "2026-10-02")
        by_score = {r["score"]: r for r in after["score_evidence"]}
        self.assertEqual(by_score[98]["excluded"], "nonstandard protocol")
        self.assertEqual(by_score[99]["excluded"], "variant")
        self.assertEqual(by_score[80]["url"], "https://example.org/run")
        self.assertEqual(by_score[80]["model"], "general")
        self.assertEqual(by_score[80]["pct"], 80)
        self.assertEqual(by_score[81]["pct"], 81)
        self.assertEqual(by_score[83]["pct"], 83)
        st["release_reports"][0]["last_error"] = "timeout"
        self.assertEqual(priority.compute(st, TODAY)[0]["score_pct"], 81)
        st["model_cards"]["benchmarks"][0]["scores"][0]["score"] = 85
        self.assertEqual(priority.compute(st, TODAY)[0]["score_pct"], 80)
        _, pending = next(scores.batches(st, priority.mentions(st, TODAY), TODAY))
        self.assertEqual([r["score"] for r in pending.values()], [85])

    def test_unsubstantiated_values_stay_out(self):
        raw = dict(id="A", score=82, model="M", source="leaderboard", url="https://example.org")
        for changes in (dict(primary=False), dict(unit="count"), dict(unit="native"),
                        dict(scope="subset"), dict(setting="unknown")):
            merged = {**raw, **scores.decision(raw, dict(judgment(raw), **changes)), "review_id": "1"}
            self.assertIsNone(scoring.assess(merged, 100)[0])

    def test_count_uses_verified_coverage(self):
        row = dict(id="A", model="M", score=42, unit="count", quote="M solved 42 tasks",
                   protocol="Agent A ran on all 60 tasks", url="board", source="leaderboard")
        answer = dict(judgment(row), unit="count", scale=6000, denominator=60)
        fields = scores.decision(row, answer)
        self.assertEqual(fields["scale"], 60)
        self.assertEqual(scoring.assess({**row, **fields}, 60)[0], 70)
        self.assertIsNone(scoring.assess({**row, **fields}, 61)[0])

    def test_facts_and_scores_use_separate_criteria(self):
        _, profile = queue.prompt("profile")
        self.assertNotIn("task_success", profile)
        self.assertIn((queue.PROMPTS / "results.md").read_text(), scores.SYSTEM)

    def test_generic_unit_keeps_source_and_uses_documented_fraction(self):
        row = dict(score=0.678, unit="score", source="leaderboard", model="M",
                   protocol="Agent A on the full set. Fraction of tasks solved, 0 to 1", url="https://example.org/board")
        answer = dict(judgment(dict(row, id="a")), unit="fraction", scale=1)
        fields = scores.decision(row, answer)
        self.assertEqual(fields["raw_unit"], "score")
        self.assertEqual(fields["unit"], "fraction")
        self.assertAlmostEqual(scoring.assess({**row, **fields, "review_id": "a"}, 100)[0], 67.8)
        self.assertEqual(scores.decision(row, dict(answer, unit="native"))["unit"], "native")

    def test_daily_deadline_saves_running_batches_and_leaves_the_rest_pending(self):
        st = fixture()
        cards = st["model_cards"]["benchmarks"][0]["scores"]
        cards.extend(dict(cards[0], model=str(i)) for i in range(scores.BATCH))
        first, second = scores.pending_batches(st, priority.mentions(st, TODAY), TODAY)
        with (tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st),
              patch.object(common, "today", return_value=TODAY),
              patch.object(common, "daily_deadline_reached", side_effect=[False, True]),
              patch.object(scores, "review", return_value={key: {} for key in first[1]}),
              patch.object(scores.api, "model_name", return_value="mock")):
            self.assertEqual(scores.main(["--apply", "--state-dir", tmp]), 0)
            st["score_reviews"] = common.by_id(common.read_jsonl(Path(tmp) / "score_reviews.jsonl"))
        self.assertEqual(scores.pending_batches(st, priority.mentions(st, TODAY), TODAY), [second])

    def test_parallel_groups_save_successes_and_retry_only_failed_rows(self):
        st = fixture()
        cards = st["model_cards"]["benchmarks"][0]["scores"]
        cards.extend(dict(cards[0], model=f"Model {i}") for i in range(18))
        skip = "Model 3"

        def respond(system, request, **kwargs):
            return json.dumps([judgment(row) for row in json.loads(request)["rows"] if row["model"] != skip])

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(scores.api, "complete", respond), \
                patch.object(scores.api, "model_name", return_value="mock"):
            args = ["--apply", "--state-dir", tmp, "--workers", "2", "--all"]
            self.assertEqual(scores.main(args), 1)
            self.assertEqual(len(st["score_reviews"]), 22)
            skip = None
            self.assertEqual(scores.main(args), 0)
            self.assertEqual(len(common.read_jsonl(Path(tmp) / "score_reviews.jsonl")), 23)

    def test_backfill_retries_only_incomplete_answers_and_reuses_successes(self):
        st = fixture()
        calls = []

        def respond(system, request, **kwargs):
            rows = json.loads(request)["rows"]
            calls.append([r["score"] for r in rows])
            kwargs["details"].update(input=200, output=50)
            if len(calls) == 1:
                return json.dumps([dict(judgment(r), setting="unknown") if r["score"] != 80
                                   else dict(id=r["id"], reason="incomplete")
                                   for r in rows if r["score"] != 83])
            self.assertEqual(len(common.read_jsonl(path)), 3)
            return json.dumps([judgment(r) for r in rows])

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(common, "say") as log, \
                patch.object(scores.api, "complete", respond), patch.object(scores.api, "model_name", return_value="mock"):
            path = Path(tmp) / "score_reviews.jsonl"
            args = ["--state-dir", tmp, "--apply", "--all", "--backfill"]
            self.assertEqual(scores.main(args), 0)
            self.assertEqual(len(common.read_jsonl(path)), 5)
            self.assertIn("5/5 completed, 0 remaining", str(log.call_args_list))
            self.assertIn("tokens in=400 out=100", str(log.call_args_list))
            stats = json.loads(log.call_args.args[0].removeprefix("RESULT "))
            self.assertEqual(stats, dict(attempted=1, ok=1, failed=0, reviewed=5, queued=5, selected=5,
                                         remaining=0, waiting=0, incomplete=0, unresolved=0))
            self.assertEqual(scores.main(args), 0)
        self.assertEqual(len(calls), 2)
        self.assertCountEqual(calls[1], [80, 83])

    def test_score_backfill_bounds_network_retries_and_stops_on_refusal(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=fixture()), \
                patch.object(common, "today", return_value=TODAY), patch("time.sleep"), \
                patch.object(scores.api, "complete") as call, patch.object(scores.api, "model_name", return_value="mock"):
            args = ["--state-dir", tmp, "--apply", "--all", "--backfill"]
            call.side_effect = scores.api.CallError("timeout")
            self.assertEqual(scores.main(args), 1)
            self.assertEqual([c.kwargs["timeout"] for c in call.call_args_list], [240] * 3)
            self.assertEqual([c.kwargs["waits"] for c in call.call_args_list], [[], [], []])
            self.assertFalse((Path(tmp) / "score_reviews.jsonl").exists())
            call.reset_mock()
            call.side_effect = scores.api.CallError("HTTP 400", retryable=False)
            self.assertEqual(scores.main(args), 1)
            call.assert_called_once()
            call.reset_mock()
            call.side_effect = scores.api.Refused("quota")
            self.assertEqual(scores.main(args), 3)
            call.assert_called_once()

    def test_report_refresh_leaves_card_board_and_table_scores_alone(self):
        st = fixture()
        asked = []

        def respond(system, request, **kwargs):
            rows = json.loads(request)["rows"]
            asked.append([r["score"] for r in rows])
            return json.dumps([judgment(r) for r in rows])

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(scores.api, "complete", respond), \
                patch.object(scores.api, "model_name", return_value="mock"):
            args = ["--state-dir", tmp, "--apply", "--reports-only", "--all", "--backfill"]
            self.assertEqual(scores.main(args), 0)
            self.assertEqual(scores.main(args), 0)
            st["release_readings"][0]["results"][0]["quote"] += " Evaluated on all tasks."
            self.assertEqual(scores.main(args), 0)
        self.assertEqual(asked, [[84], [84]])
        self.assertEqual(len(st["score_reviews"]), 2)

    def test_missing_protocol_is_distinct_from_pending_review(self):
        row = dict(score=73, model="M", source="leaderboard", url="https://example.org")
        self.assertEqual(scoring.assess(row, 100), (None, "unreviewed"))
        fields = scores.decision(row, dict(judgment(dict(row, id="a")), setting="unknown"))
        self.assertEqual(scoring.assess({**row, **fields, "review_id": "a"}, 100),
                         (None, "incomplete evidence"))
