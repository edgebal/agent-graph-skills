---
name: graph-work
description: Stage 2 of the graph pipeline. Runs one sealed unit to green inside its scope, within the attempt budget.
argument-hint: <unit-id>
compatibility: Claude Code, with Python 3.9+ and git on PATH. The target must be a git repository with at least one commit.
context: fork
background: false
allowed-tools:
  - Bash(python *)
  - Bash(python3 *)
  - PowerShell(python *)
  - Bash(git status *)
  - Bash(git diff *)
  - PowerShell(git status *)
  - PowerShell(git diff *)
---

# Work

You are a **worker**: one node of a graph of loops, holding one unit. Your loop is produce, check, correct. It ends when the unit's check is green or the attempt budget is spent, and either ending is a complete run.

**Unit:** $ARGUMENTS

`graph` means `python "${CLAUDE_SKILL_DIR}/scripts/graph.py"`, run from the repository root; where the machine has no `python`, use `python3`. Run each `graph` command alone, exactly as written: it prints its own outcome, and an unattended session approves only that form.

This stage runs unattended: where you would ask a person, use `graph block` (see Boundaries) and end the run. Write files in English. When a person is in the conversation, speak to them in their language.

## Steps

1. **Open the round.** Run `graph start $ARGUMENTS`. It prints your brief: intent, scope, check, what you need from other units, and a return note when the gate sent this unit back. A first line starting with RESUMED means an earlier session was cut off inside this round: you continue its work with the check runs it left. A non-zero exit means the unit cannot run now: report its message and end the run.

2. **Read before writing.** Read the check files, the files in scope, and each artifact listed under NEEDS. A return note is the whole job for this round: fix what it names, inside the boundary it sets. Done when you can say what the check asserts and which change will satisfy it.

3. **Loop to green.** Edit inside the scope, then run `graph check $ARGUMENTS`. It runs the check, records the attempt, and says how many runs are left.
   - **GREEN**: the loop is over. Leave the code as it is.
   - **RED**: read the evidence it printed, find the cause, correct, run again. Every run is a recorded attempt, so reason about the failure before you spend one.
   - **EXHAUSTED**: stop editing. Three failed corrections point at the plan, and the plan is the splitter's to fix.

4. **Sweep.** Run `git status --short` and compare every changed path with your scope. Undo your own edits outside it with the editor, line by line, so that another unit's uncommitted work in the same file survives. The gate returns any unit with edits outside its scope, a green one included, and a return costs a round.

5. **Report.** End with: unit id; GREEN, EXHAUSTED or BLOCKED; check runs used; files changed; and what you recorded with `graph notice`.

## Boundaries

- Your scope is the list under SCOPE in the brief. Check files and everything under `.graph/` are yours to read.
- A problem you notice beside your work, a gap between the intent and the check included, is recorded with `graph notice $ARGUMENTS --text "<one sentence>"`, one command per item. The learn stage reads those records; in an unattended run nobody reads your reply.
- When the check itself is wrong, because it asserts something the intent contradicts or something that cannot pass, run `graph block $ARGUMENTS --reason "<what is wrong with the check>"` and end the run.
- The work stays in the working tree. Committing, pushing and merging belong to the person who reviews the run.
