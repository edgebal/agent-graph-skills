"""Tests for graph.py. Each test builds a throwaway git repo and drives the CLI.

Run:  python -m unittest discover -s tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GRAPH = str(ROOT / "src" / "graph.py")
OK, NO, HUMAN, STATE_ERR = 0, 1, 2, 64

# A check passes when the named file exists and contains the word "done".
CHECK_SRC = """import sys, pathlib
p = pathlib.Path(sys.argv[1])
sys.exit(0 if p.is_file() and "done" in p.read_text() else 1)
"""


# A check that passes when a.txt exists and, like a real test runner, leaves a file behind.
LEAVES_A_FILE = """import pathlib, sys
out = pathlib.Path("{out}")
out.parent.mkdir(parents=True, exist_ok=True)
done = pathlib.Path("a.txt").exists()
out.write_text(str(done))
sys.exit(0 if done else 1)
"""


def unit(uid, target, **over):
    u = {
        "id": uid,
        "title": f"make {target}",
        "intent": f"Create {target} containing the word done.",
        "scope": [target],
        "check": {"cmd": f"python checks/has_done.py {target}", "files": ["checks/has_done.py"],
                  "starts": "red"},
        "needs": [],
        "lane": "contained",
    }
    u.update(over)
    return u


class GraphCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="graph-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.sh("git", "init", "-q")
        self.write("checks/has_done.py", CHECK_SRC)
        self.write("README.md", "fixture\n")
        self.commit("baseline")
        self.g("init")

    # -- helpers
    def sh(self, *args):
        return subprocess.run(args, cwd=self.dir, capture_output=True, text=True)

    def commit(self, msg):
        self.sh("git", "add", "-A")
        r = self.sh("git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "-q", "-m", msg)
        self.assertEqual(r.returncode, 0, r.stderr)

    def write(self, rel, text):
        p = Path(self.dir, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def g(self, *args):
        r = subprocess.run([sys.executable, GRAPH, *args], cwd=self.dir, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def plan(self, *units, **extra):
        self.write(".graph/plan.json", json.dumps({"goal": "test", "status": "ready",
                                                   "units": list(units), **extra}))

    def config(self, **over):
        p = Path(self.dir, ".graph/config.json")
        cfg = json.loads(p.read_text())
        cfg.update(over)
        p.write_text(json.dumps(cfg))

    def sealed(self, *units):
        self.plan(*units)
        code, out = self.g("seal")
        self.assertEqual(code, OK, out)

    def gate(self, uid):
        code, out = self.g("gate", uid)
        return code, json.loads(out)

    # -- seal
    def test_seal_rejects_check_that_starts_green(self):
        self.write("a.txt", "done")
        self.plan(unit("a", "a.txt"))
        code, out = self.g("seal")
        self.assertEqual(code, NO)
        self.assertIn("starts green, expected red", out)

    def test_seal_rejects_check_inside_own_scope(self):
        self.plan(unit("a", "a.txt", scope=["a.txt", "checks/**"]))
        code, out = self.g("seal")
        self.assertEqual(code, NO)
        self.assertIn("could edit its own check", out)

    def test_seal_rejects_independent_units_sharing_a_file(self):
        self.plan(unit("a", "a.txt"), unit("b", "b.txt", scope=["b.txt", "a.txt"]))
        code, out = self.g("seal")
        self.assertEqual(code, NO)
        self.assertIn("independent but both own", out)

    def test_seal_rejects_edge_without_artifact(self):
        self.plan(unit("a", "a.txt"), unit("b", "b.txt", needs=[{"unit": "a", "artifact": ""}]))
        code, out = self.g("seal")
        self.assertEqual(code, NO)
        self.assertIn("names no artifact", out)

    def test_seal_stops_on_a_plan_that_needs_a_person(self):
        self.plan(status="needs-human", questions=["Which module owns this?"])
        code, out = self.g("seal")
        self.assertEqual(code, HUMAN)
        self.assertIn("Which module owns this?", out)

    def test_seal_rejects_missing_check_command(self):
        self.plan(unit("a", "a.txt", check={"cmd": "no-such-command-xyz a.txt", "files": []}))
        code, out = self.g("seal")
        self.assertEqual(code, NO)
        self.assertIn("was not found", out)

    # -- the path of one unit
    def test_green_in_scope_is_accepted_and_unblocks_the_next_unit(self):
        self.sealed(unit("a", "a.txt"),
                    unit("b", "b.txt", needs=[{"unit": "a", "artifact": "a.txt on disk"}]))
        self.assertEqual(json.loads(self.g("ready")[1]), ["a"])
        self.assertEqual(self.g("start", "b")[0], STATE_ERR)
        self.assertEqual(self.g("start", "a")[0], OK)
        self.assertEqual(self.g("check", "a")[0], NO)
        self.write("a.txt", "done")
        self.assertEqual(self.g("check", "a")[0], OK)
        code, v = self.gate("a")
        self.assertEqual((code, v["verdict"]), (OK, "accept"))
        self.assertEqual(json.loads(self.g("ready")[1]), ["b"])

    # -- a session cut off in the middle of a unit
    def status(self):
        return json.loads(self.g("status", "--json")[1])

    def test_a_unit_cut_off_while_working_is_ready_again_in_the_same_round(self):
        self.sealed(unit("a", "a.txt"),
                    unit("b", "b.txt", needs=[{"unit": "a", "artifact": "a.txt on disk"}]))
        self.g("start", "a")
        self.assertEqual(self.g("check", "a")[0], NO)
        self.assertEqual(json.loads(self.g("ready")[1]), ["a"])
        code, out = self.g("start", "a")
        self.assertEqual(code, OK, out)
        self.assertTrue(out.startswith("RESUMED"), out)
        self.assertIn("round 1 of 3, 2 check run(s) left", out)
        self.write("a.txt", "done")
        self.assertEqual(self.g("check", "a")[0], OK)
        self.assertEqual(self.gate("a")[1]["verdict"], "accept")
        self.assertEqual(json.loads(self.g("ready")[1]), ["b"])

    def test_a_first_start_is_not_called_resumed(self):
        self.sealed(unit("a", "a.txt"))
        self.assertNotIn("RESUMED", self.g("start", "a")[1])

    def test_a_unit_cut_off_after_green_is_listed_for_the_gate(self):
        self.sealed(unit("a", "a.txt"), unit("b", "b.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        st = self.status()
        self.assertEqual(st["awaiting_gate"], ["a"])
        self.assertEqual(st["ready"], [], "nothing is ready until the gate has judged a")
        self.assertEqual(self.gate("a")[1]["verdict"], "accept")
        st = self.status()
        self.assertEqual((st["awaiting_gate"], st["ready"]), ([], ["b"]))

    def test_ready_offers_only_what_start_would_accept(self):
        self.sealed(unit("a", "a.txt"), unit("b", "b.txt"))
        self.assertEqual(json.loads(self.g("ready")[1]), ["a", "b"])
        self.g("start", "a")
        self.assertEqual(json.loads(self.g("ready")[1]), ["a"])
        for uid in json.loads(self.g("ready")[1]):
            self.assertEqual(self.g("start", uid)[0], OK)

    def test_a_second_unit_cannot_open_while_one_is_still_open(self):
        self.sealed(unit("a", "a.txt"), unit("b", "b.txt"))
        self.g("start", "a")
        code, out = self.g("start", "b")
        self.assertEqual(code, STATE_ERR)
        self.assertIn("one unit at a time: a (working)", out)
        self.write("a.txt", "done")
        self.g("check", "a")
        code, out = self.g("start", "b")
        self.assertEqual(code, STATE_ERR)
        self.assertIn("a (green)", out)
        self.assertEqual(self.gate("a")[1]["verdict"], "accept")
        self.assertEqual(self.g("start", "b")[0], OK)

    def test_a_unit_cut_off_after_exhausting_is_listed_for_the_gate(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        for _ in range(3):
            self.g("check", "a")
        st = self.status()
        self.assertEqual((st["awaiting_gate"], st["ready"]), (["a"], []))
        self.assertEqual(self.gate("a")[1]["verdict"], "needs-human")
        self.assertEqual(self.status()["awaiting_gate"], [])

    def test_edit_outside_scope_is_returned_even_when_green(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.write("README.md", "while I was here\n")
        self.assertEqual(self.g("check", "a")[0], OK)
        code, v = self.gate("a")
        self.assertEqual((code, v["verdict"]), (NO, "return"))
        self.assertIn("README.md", v["evidence"])
        self.assertIn("undo the changes to: README.md", v["scope"])

    def test_edited_check_needs_a_person(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.write("checks/has_done.py", "import sys; sys.exit(0)\n")
        self.assertEqual(self.g("check", "a")[0], OK)
        code, v = self.gate("a")
        self.assertEqual((code, v["verdict"]), (HUMAN, "needs-human"))
        self.assertIn("check file changed", v["evidence"])

    def test_red_at_the_gate_is_returned_with_the_note_shown_next_round(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        code, v = self.gate("a")
        self.assertEqual((code, v["verdict"]), (NO, "return"))
        self.write(".graph/notes/a.md", "fix the missing file")
        code, out = self.g("start", "a")
        self.assertEqual(code, OK)
        self.assertIn("fix the missing file", out)
        self.assertIn("round 2", out)

    def test_three_red_runs_exhaust_the_unit(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.assertEqual([self.g("check", "a")[0] for _ in range(3)], [NO, NO, HUMAN])
        self.write("a.txt", "done")  # too late: the budget is spent
        self.assertEqual(self.g("check", "a")[0], HUMAN)
        code, v = self.gate("a")
        self.assertEqual((code, v["verdict"]), (HUMAN, "needs-human"))
        self.assertIn("plan for this unit is suspect", v["reason"])

    def test_returns_are_capped(self):
        self.config(max_rounds=2)
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "return")
        self.g("start", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "needs-human")

    def test_worker_can_block_a_unit(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.assertEqual(self.g("block", "a", "--reason", "the check asks for the impossible")[0], OK)
        self.assertEqual(self.g("start", "a")[0], HUMAN)
        self.assertIn("the check asks for the impossible", self.g("history")[1])

    def test_what_a_worker_noticed_reaches_history(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.assertEqual(self.g("notice", "a", "--text", "the check never asserts the empty case")[0], OK)
        self.assertIn("worker noticed: the check never asserts the empty case", self.g("history")[1])

    def test_gate_asked_twice_gives_the_same_verdict_once(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        first = self.gate("a")
        second = self.gate("a")
        self.assertEqual(first, second)
        self.assertEqual(first[1]["verdict"], "return")
        self.assertEqual(self.g("history")[1].count("gate: return"), 1)

    def test_a_person_can_accept_a_unit_the_gate_would_not(self):
        self.sealed(unit("a", "db/migrations/001.txt"),
                    unit("b", "b.txt", needs=[{"unit": "a", "artifact": "the migration file"}]))
        self.g("start", "a")
        self.write("db/migrations/001.txt", "done")
        self.g("check", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "needs-human")
        self.assertEqual(json.loads(self.g("ready")[1]), [])
        self.assertEqual(self.g("decide", "a", "accept", "--reason", "reviewed the migration")[0], OK)
        self.assertEqual(json.loads(self.g("ready")[1]), ["b"])
        self.assertIn("person: accept - reviewed the migration", self.g("history")[1])

    def test_a_person_can_reopen_an_exhausted_unit(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        for _ in range(3):
            self.g("check", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "needs-human")
        self.assertEqual(self.g("start", "a")[0], HUMAN)
        self.assertEqual(self.g("decide", "a", "reopen", "--reason", "the intent was fixed")[0], OK)
        self.assertEqual(self.g("start", "a")[0], OK)
        self.write("a.txt", "done")
        self.assertEqual(self.g("check", "a")[0], OK)
        self.assertEqual(self.gate("a")[1]["verdict"], "accept")

    def test_a_fresh_run_archives_the_previous_one(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        self.gate("a")
        Path(self.dir, ".graph/constraints.md").write_text("keep me", encoding="utf-8")
        code, out = self.g("init", "--fresh")
        self.assertEqual(code, OK)
        self.assertIn("previous run archived", out)
        archived = list(Path(self.dir, ".graph/runs").iterdir())
        self.assertEqual(len(archived), 1)
        self.assertTrue((archived[0] / "plan.json").is_file())
        self.assertTrue((archived[0] / "results" / "a.json").is_file())
        self.assertEqual(Path(self.dir, ".graph/constraints.md").read_text(encoding="utf-8"), "keep me")
        self.assertEqual(self.g("status")[0], STATE_ERR)  # no plan until the splitter writes one
        self.sealed(unit("a", "c.txt"))
        self.assertEqual(json.loads(self.g("ready")[1]), ["a"])  # same id, clean slate

    def test_a_fresh_run_refuses_to_bury_an_unfinished_one(self):
        self.sealed(unit("a", "a.txt"), unit("b", "b.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        self.gate("a")  # a accepted, b never started: the run is in flight
        code, out = self.g("init", "--fresh")
        self.assertEqual(code, HUMAN)
        self.assertIn("b (todo)", out)
        self.assertTrue(Path(self.dir, ".graph/plan.json").is_file())
        self.assertEqual(json.loads(self.g("ready")[1]), ["b"])

    def test_a_plan_nobody_started_can_be_replaced(self):
        self.sealed(unit("a", "a.txt"))
        code, out = self.g("init", "--fresh")
        self.assertEqual(code, OK)
        self.assertIn("previous run archived", out)

    def test_a_person_can_abandon_an_unfinished_run(self):
        self.sealed(unit("a", "a.txt"), unit("b", "b.txt"))
        self.g("start", "a")
        code, out = self.g("abandon")
        self.assertEqual(code, OK)
        self.assertIn("a (working)", out)
        self.assertFalse(Path(self.dir, ".graph/plan.json").exists())
        self.assertEqual(self.g("init", "--fresh")[0], OK)
        self.sealed(unit("a", "c.txt"))
        self.assertEqual(json.loads(self.g("ready")[1]), ["a"])

    # -- lanes
    def test_closed_path_never_opens(self):
        self.sealed(unit("a", "db/migrations/001.txt"))
        self.g("start", "a")
        self.write("db/migrations/001.txt", "done")
        self.assertEqual(self.g("check", "a")[0], OK)
        code, v = self.gate("a")
        self.assertEqual((code, v["verdict"], v["lane"]), (HUMAN, "needs-human", "closed"))

    def test_wide_lane_needs_a_suite(self):
        self.sealed(unit("a", "a.txt", lane="wide"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "needs-human")

    def test_wide_lane_with_green_suite_is_accepted(self):
        self.config(suite="python checks/has_done.py a.txt")
        self.sealed(unit("a", "a.txt", lane="wide"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "accept")

    def test_wide_lane_with_red_suite_is_returned(self):
        self.config(suite="python checks/has_done.py never.txt")
        self.sealed(unit("a", "a.txt", lane="wide"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        v = self.gate("a")[1]
        self.assertEqual(v["verdict"], "return")
        self.assertIn("suite is red", v["reason"])

    def test_config_wide_paths_raise_the_planned_lane(self):
        self.config(wide_paths=["shared/**"])
        self.sealed(unit("a", "shared/util.txt"))
        self.g("start", "a")
        self.write("shared/util.txt", "done")
        self.g("check", "a")
        v = self.gate("a")[1]
        self.assertEqual((v["verdict"], v["lane"]), ("needs-human", "wide"))

    # -- what counts as "changed by this unit"
    def test_uncommitted_work_of_an_earlier_unit_is_not_blamed_on_the_next(self):
        self.sealed(unit("a", "a.txt"), unit("b", "b.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "accept")
        self.g("start", "b")
        self.write("b.txt", "done")
        self.g("check", "b")
        v = self.gate("b")[1]
        self.assertEqual(v["verdict"], "accept")
        self.assertEqual(v["evidence"], "b.txt")

    def test_touching_an_earlier_units_file_again_is_out_of_scope(self):
        self.sealed(unit("a", "a.txt"), unit("b", "b.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        self.gate("a")
        self.g("start", "b")
        self.write("b.txt", "done")
        self.write("a.txt", "done, and rewritten")
        self.g("check", "b")
        v = self.gate("b")[1]
        self.assertEqual(v["verdict"], "return")
        self.assertIn("a.txt", v["evidence"])

    def test_undoing_a_stray_edit_in_the_next_round_is_accepted(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.write("README.md", "fixture\nstray line\n")
        self.g("check", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "return")
        self.g("start", "a")
        self.write("README.md", "fixture\n")
        self.g("check", "a")
        v = self.gate("a")[1]
        self.assertEqual(v["verdict"], "accept")
        self.assertEqual(v["evidence"], "a.txt")

    def test_leaving_the_stray_edit_in_place_is_returned_again(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.write("README.md", "fixture\nstray line\n")
        self.g("check", "a")
        self.gate("a")
        self.g("start", "a")
        self.g("check", "a")
        v = self.gate("a")[1]
        self.assertEqual(v["verdict"], "return")
        self.assertIn("README.md", v["evidence"])

    def test_another_units_work_between_rounds_is_not_blamed(self):
        self.sealed(unit("a", "a.txt"), unit("b", "b.txt"))
        self.g("start", "a")
        self.assertEqual(self.gate("a")[1]["verdict"], "return")  # red: nothing written yet
        self.g("start", "b")
        self.write("b.txt", "done")
        self.g("check", "b")
        self.assertEqual(self.gate("b")[1]["verdict"], "accept")
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        v = self.gate("a")[1]
        self.assertEqual(v["verdict"], "accept")
        self.assertEqual(v["evidence"], "a.txt")

    def test_files_a_check_leaves_behind_are_not_edits(self):
        self.write("checks/leaves_cache.py", LEAVES_A_FILE.format(out="__pycache__/x.pyc"))
        self.commit("add a check that writes a cache")
        self.sealed(unit("a", "a.txt", check={"cmd": "python checks/leaves_cache.py",
                                              "files": ["checks/leaves_cache.py"], "starts": "red"}))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.assertEqual(self.g("check", "a")[0], OK)
        v = self.gate("a")[1]
        self.assertEqual(v["verdict"], "accept")
        self.assertEqual(v["evidence"], "a.txt")

    def test_other_output_of_a_check_counts_until_it_is_ignored(self):
        self.write("checks/leaves_report.py", LEAVES_A_FILE.format(out="out/report.log"))
        self.commit("add a check that writes a report")
        u = unit("a", "a.txt", check={"cmd": "python checks/leaves_report.py",
                                      "files": ["checks/leaves_report.py"], "starts": "red"})
        self.sealed(u)
        self.g("start", "a")
        self.write("a.txt", "done")
        self.g("check", "a")
        v = self.gate("a")[1]
        self.assertEqual(v["verdict"], "return")
        self.assertIn("out/report.log", v["evidence"])
        self.config(ignored_paths=["out/**"])
        self.assertEqual(self.g("seal")[0], OK)
        self.g("start", "a")
        self.g("check", "a")
        v = self.gate("a")[1]
        self.assertEqual(v["verdict"], "accept")
        self.assertEqual(v["evidence"], "a.txt")

    def test_committed_work_is_still_seen(self):
        self.sealed(unit("a", "a.txt"))
        self.g("start", "a")
        self.write("a.txt", "done")
        self.write("stray.txt", "oops")
        self.commit("worker committed")
        self.g("check", "a")
        v = self.gate("a")[1]
        self.assertEqual(v["verdict"], "return")
        self.assertIn("stray.txt", v["evidence"])

    def test_plan_entry_edited_after_seal_blocks_start(self):
        u = unit("a", "a.txt")
        self.sealed(u)
        u["check"]["cmd"] = "python -c pass"
        self.plan(u)
        code, out = self.g("start", "a")
        self.assertEqual(code, STATE_ERR)
        self.assertIn("plan entry changed after the seal", out)


# Appends one mark per run, so a test can count how often setup ran.
SETUP_SRC = """import pathlib
with pathlib.Path("setup-ran.txt").open("a") as f:
    f.write("x")
"""


class WorktreeCase(unittest.TestCase):
    """Slices in parallel: one linked worktree per slice, with the main checkout as home."""

    setUp = GraphCase.setUp
    sh, commit, write, g = GraphCase.sh, GraphCase.commit, GraphCase.write, GraphCase.g

    def home(self, rel):
        return Path(self.dir, ".graph", rel)

    def worktree(self, name="slice"):
        path = f"{self.dir}-{name}"
        self.addCleanup(shutil.rmtree, path, True)
        r = self.sh("git", "worktree", "add", "-q", path, "-b", name)
        self.assertEqual(r.returncode, 0, r.stderr)
        return Path(path)

    def gw(self, wt, *args):
        r = subprocess.run([sys.executable, GRAPH, *args], cwd=wt, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def set_home_config(self, **over):
        cfg = json.loads(self.home("config.json").read_text())
        cfg.update(over)
        self.home("config.json").write_text(json.dumps(cfg))

    def test_a_worktree_starts_with_the_homes_rules(self):
        self.set_home_config(max_attempts=5)
        self.home("constraints.md").write_text("# Constraints\n\n- keep exports in one unit\n")
        self.home("proposed.md").write_text("## earlier\n- a rule\n")
        wt = self.worktree()
        code, out = self.gw(wt, "init", "--fresh")
        self.assertEqual(code, OK, out)
        self.assertEqual(json.loads((wt / ".graph/config.json").read_text())["max_attempts"], 5)
        self.assertIn("keep exports in one unit", (wt / ".graph/constraints.md").read_text())
        self.assertEqual((wt / ".graph/proposed.md").read_text(), "## earlier\n- a rule\n")

    def test_a_copy_the_branch_tracks_is_kept_and_the_difference_is_said(self):
        self.set_home_config(max_attempts=4)
        self.commit("track the graph config")
        self.set_home_config(max_attempts=9)
        wt = self.worktree()
        code, out = self.gw(wt, "init", "--fresh")
        self.assertEqual(code, OK, out)
        self.assertEqual(json.loads((wt / ".graph/config.json").read_text())["max_attempts"], 4)
        self.assertIn("note for the person: .graph/config.json differs", out)
        self.assertNotIn("constraints.md differs", out)

    def test_a_setup_command_not_yet_committed_at_home_is_not_silently_skipped(self):
        self.write("checks/setup_mark.py", SETUP_SRC)
        self.commit("track the graph config and a setup script")
        self.set_home_config(setup="python checks/setup_mark.py")
        wt = self.worktree()
        code, out = self.gw(wt, "init", "--fresh")
        self.assertEqual(code, OK, out)
        self.assertFalse((wt / "setup-ran.txt").exists())
        self.assertIn("note for the person: .graph/config.json differs", out)

    def test_a_tracked_copy_with_other_line_endings_is_the_same_copy(self):
        self.commit("track the graph config")
        wt = self.worktree()
        cfg = wt / ".graph/config.json"
        cfg.write_bytes(cfg.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        code, out = self.gw(wt, "init", "--fresh")
        self.assertEqual(code, OK, out)
        self.assertNotIn("differs", out)

    def test_rules_promoted_at_home_reach_a_worktree_at_its_next_run(self):
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        self.home("constraints.md").write_text("# Constraints\n\n- a rule promoted later\n")
        code, out = self.gw(wt, "init")
        self.assertIn("constraints.md differs", out)
        code, out = self.gw(wt, "init", "--fresh")
        self.assertEqual(code, OK, out)
        self.assertIn("a rule promoted later", (wt / ".graph/constraints.md").read_text())
        self.assertNotIn("differs", out)

    def test_rules_edited_in_the_worktree_are_not_replaced(self):
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        (wt / ".graph/constraints.md").write_text("# Constraints\n\n- a local rule\n")
        self.home("constraints.md").write_text("# Constraints\n\n- a home rule\n")
        code, out = self.gw(wt, "init", "--fresh")
        self.assertIn("a local rule", (wt / ".graph/constraints.md").read_text())
        self.assertIn("note for the person: .graph/constraints.md differs", out)

    def test_carry_sends_what_the_worktree_added_exactly_once(self):
        self.home("proposed.md").write_text("## earlier\n- a rule\n")
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        with (wt / ".graph/proposed.md").open("a") as f:
            f.write("## today\n- a new rule\n")
        (wt / ".graph/unsolved.md").write_text("- unit x never went green\n")
        code, out = self.gw(wt, "carry")
        self.assertEqual(code, OK, out)
        self.assertEqual(self.home("proposed.md").read_text(), "## earlier\n- a rule\n## today\n- a new rule\n")
        self.assertEqual(self.home("unsolved.md").read_text(), "- unit x never went green\n")
        code, out = self.gw(wt, "carry")
        self.assertEqual(code, OK, out)
        self.assertIn("nothing new to carry", out)
        self.assertEqual(self.home("proposed.md").read_text().count("a new rule"), 1)

    def test_a_carry_that_died_before_recording_does_not_deliver_twice(self):
        self.home("proposed.md").write_text("## earlier\n- a rule\n")
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        before = (wt / ".graph/carried.json").read_text()
        with (wt / ".graph/proposed.md").open("a") as f:
            f.write("## today\n- a new rule\n")
        self.assertEqual(self.gw(wt, "carry")[0], OK)
        (wt / ".graph/carried.json").write_text(before)  # as if it stopped right after the append
        code, out = self.gw(wt, "carry")
        self.assertEqual(code, OK, out)
        self.assertEqual(self.home("proposed.md").read_text(), "## earlier\n- a rule\n## today\n- a new rule\n")
        self.assertIn("nothing new to carry", self.gw(wt, "carry")[1])

    def test_two_carries_from_one_worktree_deliver_once(self):
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        (wt / ".graph/proposed.md").write_text("## today\n- a new rule\n" * 40)
        procs = [subprocess.Popen([sys.executable, GRAPH, "carry"], cwd=wt, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT) for _ in range(3)]
        for p in procs:
            p.communicate()
            self.assertEqual(p.returncode, OK)
        self.assertEqual(self.home("proposed.md").read_text(), "## today\n- a new rule\n" * 40)

    def test_carry_refuses_a_file_whose_old_part_was_rewritten(self):
        self.home("proposed.md").write_text("## earlier\n- a rule\n")
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        (wt / ".graph/proposed.md").write_text("## rewritten\n- a rule, reworded\n- a new rule\n")
        code, out = self.gw(wt, "carry")
        self.assertEqual(code, NO, out)
        self.assertIn("not carried: .graph/proposed.md", out)
        self.assertEqual(self.home("proposed.md").read_text(), "## earlier\n- a rule\n")

    def test_a_refused_fresh_run_keeps_the_config_its_seal_was_made_with(self):
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        (wt / ".graph/plan.json").write_text(json.dumps(
            {"goal": "test", "status": "ready", "units": [unit("a", "a.txt"), unit("b", "b.txt")]}))
        self.assertEqual(self.gw(wt, "seal")[0], OK)
        self.assertEqual(self.gw(wt, "start", "a")[0], OK)
        self.set_home_config(max_attempts=7)
        code, out = self.gw(wt, "init", "--fresh")
        self.assertEqual(code, HUMAN, out)
        self.assertNotEqual(json.loads((wt / ".graph/config.json").read_text())["max_attempts"], 7)
        (wt / "a.txt").write_text("done")
        self.assertEqual(self.gw(wt, "check", "a")[0], OK)
        code, out = self.gw(wt, "gate", "a")
        self.assertEqual(code, OK, out)  # a broken seal would send it to a person

    def test_carry_takes_the_record_of_the_run(self):
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        (wt / ".graph/plan.json").write_text(json.dumps(
            {"goal": "test", "status": "ready", "units": [unit("a", "a.txt")]}))
        self.assertEqual(self.gw(wt, "seal")[0], OK)
        self.gw(wt, "start", "a")
        (wt / "a.txt").write_text("done")
        self.assertEqual(self.gw(wt, "check", "a")[0], OK)
        self.assertEqual(self.gw(wt, "gate", "a")[0], OK)
        for _ in range(2):
            code, out = self.gw(wt, "carry")
            self.assertEqual(code, OK, out)
        runs = list(self.home("runs").iterdir())
        self.assertEqual(len(runs), 1, runs)
        self.assertTrue(runs[0].name.startswith(wt.name))
        self.assertEqual(json.loads((runs[0] / "results" / "a.json").read_text())["status"], "accepted")
        self.assertTrue((runs[0] / "plan.json").is_file())

    def test_carry_works_when_the_home_has_no_state_yet(self):
        shutil.rmtree(Path(self.dir, ".graph"))
        wt = self.worktree()
        self.gw(wt, "init", "--fresh")
        (wt / ".graph/proposed.md").write_text("## today\n- first rule\n")
        code, out = self.gw(wt, "carry")
        self.assertEqual(code, OK, out)
        self.assertEqual(self.home("proposed.md").read_text(), "## today\n- first rule\n")

    def test_two_slices_that_finish_together_both_arrive(self):
        trees = [self.worktree("slice-a"), self.worktree("slice-b")]
        for wt in trees:
            self.gw(wt, "init", "--fresh")
            (wt / ".graph/proposed.md").write_text(f"## today\n- rule from {wt.name}\n" * 40)
        procs = [subprocess.Popen([sys.executable, GRAPH, "carry"], cwd=wt, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT) for wt in trees]
        for p in procs:
            p.communicate()
            self.assertEqual(p.returncode, OK)
        text = self.home("proposed.md").read_text()
        for wt in trees:
            block = f"## today\n- rule from {wt.name}\n" * 40
            self.assertEqual(text.count(block), 1, "a slice's proposals were lost or interleaved")
        self.assertFalse(self.home("carry.lock").exists())

    def test_the_main_checkout_has_nothing_to_carry_or_set_up(self):
        self.write("checks/setup_mark.py", SETUP_SRC)
        self.set_home_config(setup="python checks/setup_mark.py")
        code, out = self.g("init", "--fresh")
        self.assertEqual(code, OK, out)
        self.assertFalse(Path(self.dir, "setup-ran.txt").exists())
        code, out = self.g("carry")
        self.assertEqual(code, OK, out)
        self.assertIn("nothing to carry", out)
        self.assertFalse(self.home("carried.json").exists())

    def test_setup_prepares_a_worktree_once(self):
        self.write("checks/setup_mark.py", SETUP_SRC)
        self.set_home_config(setup="python checks/setup_mark.py")
        self.commit("add a setup script and the config that names it")
        wt = self.worktree()
        code, out = self.gw(wt, "init", "--fresh")
        self.assertEqual(code, OK, out)
        self.assertIn("setup ran", out)
        self.assertEqual(self.gw(wt, "init", "--fresh")[0], OK)
        self.assertEqual((wt / "setup-ran.txt").read_text(), "x")

    def test_a_failing_setup_stops_before_any_check_runs(self):
        self.set_home_config(setup="python checks/no_such_script.py")
        wt = self.worktree()
        code, out = self.gw(wt, "init", "--fresh")
        self.assertEqual(code, HUMAN, out)
        self.assertIn("setup failed", out)
        self.assertFalse((wt / ".graph/setup.json").exists())


class PackagingCase(unittest.TestCase):
    """Each skill is installed alone, so each carries its own copy of the script."""

    def test_every_skill_carries_the_current_script(self):
        source = (ROOT / "src" / "graph.py").read_bytes()
        skills = sorted(p for p in (ROOT / "skills").iterdir() if (p / "SKILL.md").is_file())
        self.assertEqual([p.name for p in skills],
                         ["graph-gate", "graph-learn", "graph-run", "graph-split", "graph-work"])
        for skill in skills:
            copy = skill / "scripts" / "graph.py"
            self.assertTrue(copy.is_file(), f"{copy} is missing; run tools/sync.py")
            self.assertEqual(copy.read_bytes(), source, f"{copy} is stale; run tools/sync.py")

    def test_skill_name_matches_its_folder(self):
        for skill in (ROOT / "skills").iterdir():
            text = (skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn(f"name: {skill.name}", text.splitlines())


if __name__ == "__main__":
    unittest.main()
