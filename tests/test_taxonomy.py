import unittest

from bp import resolve, taxonomy
from bp.judge import queue, schema


class Taxonomy(unittest.TestCase):
    def test_screen_and_profile_share_the_catalogue(self):
        _, prompt = queue.prompt("screen")
        self.assertIn(taxonomy.prompt(), queue.prompt("profile")[1])
        for area, (name, subs) in taxonomy.AREAS.items():
            self.assertIn(name, prompt)
            for sub in subs:
                row = dict(schema.EXAMPLES["screen"][0], area=area, sub=sub)
                clean, errors = schema.validate_screen(row)
                self.assertFalse(errors)
                self.assertEqual(clean["sub"], sub)
                self.assertIn(f'"{sub}"', prompt)
                self.assertIn(sub, taxonomy.LABELS_ZH)

    def test_full_read_overrides_screen_and_respects_unknowns(self):
        screen = {"id": "b", "area": 6, "sub": "Spreadsheets"}
        row = dict(include="yes", highlight="Real company filings", problem="Close the books in a spreadsheet.",
                   release={}, area=7, sub="Finance & Economics")
        for sub, expected in [("Finance & Economics", "Finance & Economics"), (None, None), ("Spreadsheets", None)]:
            with self.subTest(sub=sub):
                clean, issues = schema.validate_profile(dict(row, sub=sub), "")
                self.assertEqual(bool(issues), sub == "Spreadsheets")
                b = screen.copy()
                taxonomy.apply([b], {"b": clean})
                self.assertEqual((b["area"], b["sub"], b["domain_source"]), (7, expected, "profile"))
                self.assertNotIn("sub_inferred", b)
        clean, issues = schema.validate_profile(dict(row, area=98), "")
        self.assertTrue(issues)
        b = screen.copy()
        taxonomy.apply([b], {"b": clean})
        self.assertEqual(b, screen)

    def test_expanded_screen_preserves_deliberately_empty_subdomain(self):
        b = resolve.Resolver.public({"id": "b", "area": 5, "sub": None, "screen_prompt": "screen-2",
                                     "summary": "Complete tasks in a browser and a desktop environment"})
        taxonomy.apply([b], {})
        self.assertIsNone(b["sub"])
        self.assertNotIn("sub_inferred", b)

    def test_existing_descriptions(self):
        cases = [
            (1, "Other", "Speed up software without changing its behavior.", 1, "Performance Engineering"),
            (1, "Repo issue/test", "Report genuine bugs in Linux desktop software.", 1, "Testing & QA"),
            (1, "Other", "Professional work in a codebase: test writing and refactoring.", 1, "Repo issue/test"),
            (5, "Computer Use & GUI", "Complete realistic tasks on live websites.", 5, "Browser Use"),
            (3, None, "Follow complex instructions.", 11, "Instruction Following"),
            (2, None, "Solve math problems in several languages.", 2, "Mathematics"),
            (7, None, "Answer clinical questions through multi-turn dialogue.", 7, "Medicine"),
            (5, None, "An evaluation with limited details.", 5, None),
        ]
        for area, sub, problem, new_area, new_sub in cases:
            with self.subTest(problem=problem):
                b = {"id": "b", "area": area, "sub": sub}
                taxonomy.apply([b], {"b": {"problem": problem}})
                self.assertEqual((b["area"], b["sub"]), (new_area, new_sub))
                self.assertEqual(bool(b.get("sub_inferred")), sub != new_sub)
