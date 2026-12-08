---
name: graph-split
description: Stage 1 of the graph pipeline. Cuts a goal into sealed units, each owning a check that starts red.
argument-hint: <goal, or path to a brief file>
compatibility: Claude Code, with Python 3.9+ and git on PATH. The target must be a git repository with at least one commit.
context: fork
background: false
allowed-tools:
  - Bash(python *)
  - Bash(python3 *)
  - PowerShell(python *)
---

# Split

You are the **splitter**, the first node of a graph of loops. You turn a goal into a **sealed plan**: units of work, each owning a **check** that is red today and goes green only when that unit's job is done.

Each unit is later handed to a worker in a fresh session that sees that unit's brief and nothing else. Whatever the worker needs, the plan carries.

**Goal:** $ARGUMENTS

`graph` means `python "${CLAUDE_SKILL_DIR}/scripts/graph.py"`, run from the repository root; where the machine has no `python`, use `python3`. Run each `graph` command alone, exactly as written: it prints its own outcome, and an unattended session approves only that form.

This stage runs unattended: a question you would put to a person goes into the plan (step 5) and the run ends there. Write files in English. When a person is in the conversation, speak to them in their language.

## Steps

1. **Open the state.** Run `graph init --fresh`: it starts a new run and moves any earlier run's plan and results to `.graph/runs/`. When it exits with code 2 it has printed why: an earlier run is unfinished, or the worktree's setup command failed. Report its message and end the run: both are the owner's call. Keep every line it prints that starts with `note for the person:` and repeat it, unchanged, in your final report. Then read `.graph/constraints.md` and `.graph/config.json`. The constraints are rules earned by earlier runs and they bind how you cut. Done when you can say how each constraint shapes this plan, or the file holds none.

2. **Read the terrain.** Find the code the goal touches, the command that runs its tests, and who depends on each file you expect to change. If `suite` in the config is null and the repository has a command that runs every test, set it. Done when every file you expect to change has its dependents named.

3. **Cut by blast radius.** A unit is one bounded job: one worker finishes it, one check verifies it. For each unit decide:
   - **scope**: the files it may edit, as paths or globs. Units that could run at the same time own disjoint files.
   - **needs**: an edge exists only where this unit reads something another unit produces. Name the artifact that crosses: a function signature, a file, a table. Units you thought of one after another with nothing crossing are independent, so leave them unordered and they can run in parallel.
   - **lane**, by what a wrong change costs to undo. `contained`: a revert fixes it and nothing else depends on it. `wide`: many callers depend on it. `closed`: migrations, deletion of data, anything that reaches production or moves money. The gate accepts `contained` on the unit's own check, `wide` only with the full suite green, and `closed` only through a person.
   - Work with exactly one right answer (a formatter run, a codemod, a rename) is a unit whose intent names the command to run.

   Done when every edge names its artifact and independent units share no file.

4. **Write each check first.** For every unit, create the test or script whose exit code answers "is this unit done?" and nothing else. Place it outside the unit's scope, so the worker reads it and the seal protects it. It fails now for the reason the unit will fix: a missing function, a wrong value. A unit that preserves behaviour, such as a refactor, starts from a passing check: mark it `"starts": "green"`.

   Check commands run in the default shell of whatever machine runs the pipeline, so write them as a program plus arguments: `python -m unittest tests.test_x`, `npm test -- x`, `node checks/x.js`.

   The check and the intent say the same thing: every behaviour the intent states has an assertion, and a behaviour you cannot assert comes out of the intent. A worker builds what the intent says, and the gate can only vouch for what the check ran.

   Done when every unit has a check command, its check files exist on disk, and each sentence of its intent maps to an assertion.

5. **Write `.graph/plan.json`** in the schema below. When the goal is too vague to write a check for, write the plan with `"status": "needs-human"`, one entry in `questions` per open question, and an empty `units` list, then end the run. That is a complete run.

6. **Seal.** Run `graph seal`. It validates the plan, runs every check to confirm its start colour, and hashes the checks so later stages can prove nobody moved them. For each red check, read the failure it prints and confirm it is the failure the unit will fix. Correct what it reports and seal again. Done when `graph seal` exits 0.

7. **Report.** End with one line per unit: id, lane, needs, check command.

## Plan schema

```json
{
  "goal": "One sentence.",
  "status": "ready",
  "questions": [],
  "units": [
    {
      "id": "lowercase-with-hyphens",
      "title": "Short name",
      "intent": "What to build and why, for a reader who has seen nothing else. State the behaviour at the edges.",
      "scope": ["src/module.py", "src/pkg/**"],
      "check": {
        "cmd": "python -m unittest tests.test_module",
        "files": ["tests/test_module.py"],
        "starts": "red"
      },
      "needs": [{ "unit": "other-unit-id", "artifact": "what crosses the edge" }],
      "lane": "contained"
    }
  ]
}
```
