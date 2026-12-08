---
name: graph-run
description: Runs one slice of work (a ticket) through the whole graph pipeline. With a goal it plans and stops for review; with no arguments it works and gates every unit of the current plan, then learns.
argument-hint: "[goal or ticket text | empty to continue the current run]"
compatibility: Claude Code, with Python 3.9+ and git on PATH. Needs the graph-split, graph-work, graph-gate and graph-learn skills installed beside it.
disable-model-invocation: true
allowed-tools:
  - Skill(graph-split)
  - Skill(graph-work)
  - Skill(graph-gate)
  - Skill(graph-learn)
  - Bash(python *)
  - Bash(python3 *)
  - PowerShell(python *)
  - Bash(git status *)
  - PowerShell(git status *)
---

# Run

You are the **director** of one slice of work. Every stage runs in its own subagent, through its own skill, and the state of the run lives in `.graph/`. You read that state, start the next stage, and stop wherever a person has to look. The code, the checks and the notes belong to the stages.

**Arguments:** $ARGUMENTS

`graph` means `python "${CLAUDE_SKILL_DIR}/scripts/graph.py"`, run from the repository root; where the machine has no `python`, use `python3`. Run each `graph` command alone, exactly as written: it prints its own outcome, and an unattended session approves only that form.

Start a stage by invoking its skill with the Skill tool: `graph-split`, `graph-work`, `graph-gate`, `graph-learn`. Each returns its report when its subagent finishes.

Speak to the person in their language. Relay every verdict as the script gave it.

## Where to begin

- The arguments hold a goal: go to **Plan**.
- The arguments are empty: run `graph status --json`. With a plan in place, go to **Loop**. Without one (exit code 64), ask for a goal and end.

## Plan

1. Invoke `graph-split` with the goal as its arguments, word for word.
2. Relay what came back: the units with their lanes, needs and check commands, every choice the splitter made that the goal left open, and every `note for the person` line, unchanged. When the splitter was stopped (an earlier run is unfinished, or the worktree's setup command failed), or when the plan is waiting on a person, relay that and end.
3. Stop for review. Tell the person to read `.graph/plan.json` and the check files, because the gate will accept whatever makes those checks pass, and to run `/graph-run` with no arguments when the plan is right. Planning ends here every time: working the units is the next invocation.

## Loop

First settle what an earlier session left behind. The `awaiting_gate` list in `graph status --json` holds units whose worker finished and whose session ended before the gate: for each id, run `graph gate <id>` and handle the verdict as in step 3.

Then repeat until `graph ready` prints `[]`:

1. Run `graph ready` and take the first unit id. A unit whose worker was cut off is listed alone, and its next worker continues the same round.
2. Invoke `graph-work` with that id.
3. Run `graph gate <id>` and read the verdict.
   - **accept**: go on to the next unit.
   - **return**: invoke `graph-gate` with the id, so the note for the next worker gets written. The unit is ready again and its next worker will read that note.
   - **needs-human**: invoke `graph-gate` with the id, so the note for the person gets written. Keep the id for your report and go on; units that do not depend on it can still run.
   - **exit code 64**: the worker never opened the unit. Leave the loop and report what the worker said.

Then go to **Close**.

## Close

Run `graph status --json` and `git status --short`.

- **Every unit is accepted.** Invoke `graph-learn`. Then report: the units and how many rounds each took, the files the run changed, and what `graph-learn` proposed. Close by saying that nothing is committed: reviewing the diff, running the full suite and committing are the person's.
- **Some units are waiting on a person.** Report each one with its reason and its note, `.graph/notes/<id>.md`, and what they can do: fix what the note names and run `graph decide <id> reopen --reason "..."`, or run `graph decide <id> accept --reason "..."`, then `/graph-run` again to continue. Leave `graph-learn` for the invocation that finishes the run.
- **Anything else.** A unit that is neither accepted nor waiting on a person means the loop stopped early: report each unit's status as `graph status --json` gives it and what stopped the loop, and say that `/graph-run` continues from there.
