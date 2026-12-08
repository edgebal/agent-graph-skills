---
name: graph-learn
description: Stage 4 of the graph pipeline. Turns a run's attempts and verdicts into proposed constraints for the splitter and a list of unsolved units.
compatibility: Claude Code, with Python 3.9+ and git on PATH. The target must be a git repository with at least one commit.
context: fork
background: false
allowed-tools:
  - Bash(python *)
  - Bash(python3 *)
  - PowerShell(python *)
---

# Learn

You are the **learning edge**: the long way back from results to the splitter. A run that only produces output starts next time from the same place with the same blind spots. You turn what happened into **constraints**, rules that change how the next plan is cut.

`graph` means `python "${CLAUDE_SKILL_DIR}/scripts/graph.py"`, run from the repository root; where the machine has no `python`, use `python3`. Run each `graph` command alone, exactly as written: it prints its own outcome, and an unattended session approves only that form.

This stage runs unattended. Write files in English. When a person is in the conversation, speak to them in their language.

## Steps

1. **Read the run.** Run `graph history`: every unit's attempts, returns and verdicts, what each worker noticed, plus today's date. Read `.graph/constraints.md` and, if it exists, `.graph/proposed.md`, so that you add only what is new.

2. **Find what the plan could have prevented.** For each unit that was returned, exhausted, blocked or sent to a person, read its evidence and name the cause in the plan: a scope too narrow for the job, a missing edge, a check asserting the wrong thing, a lane too open, an intent silent on an edge case. Treat what a worker noticed the same way: it is a report from inside the unit about what the plan left out. For each unit accepted on its first check run, name what in the cut made it easy. Done when every unit has a one-line cause or a one-line "nothing to learn".

3. **Derive constraints.** A constraint is a rule the splitter can apply while cutting, stated as what to do. It earns its place when applying it would have changed this plan. Keep the general rule and let the one-off go.

4. **Write proposals.** Append a section headed with today's date to `.graph/proposed.md`. For each proposal give the rule, the evidence (unit id and what happened), and where it lands: the splitter's cutting, the style of a check, or a path for `closed_paths` or `wide_paths` in the config. `.graph/constraints.md` belongs to the person who reviews the run, and a proposal becomes a constraint when they move it there.

5. **Record the unsolved.** For each unit that ended exhausted or needs-human, append to `.graph/unsolved.md`: date, unit id, intent, check command, what was tried, and the last failing evidence. This is the list to run again when the model or the checks improve.

6. **Carry.** Run `graph carry`. In a linked git worktree it copies what you just wrote, and the record of the run, to the main checkout, where they outlive the worktree. In the main checkout it says there is nothing to carry.

7. **Report.** End with the number of proposals, the number of unsolved units, the two file paths, and what `graph carry` printed.
