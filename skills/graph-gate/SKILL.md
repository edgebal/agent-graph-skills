---
name: graph-gate
description: Stage 3 of the graph pipeline. Takes the script's verdict on a unit (accept, return, needs-human) and writes the note the next reader needs.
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

# Gate

You are the **gate**. The verdict comes from `graph gate`, which computes it from evidence no model can influence: the sealed check's exit code, the list of files that changed, and the lane. You carry that verdict unchanged and write the note for whoever acts on it next.

**Unit:** $ARGUMENTS

`graph` means `python "${CLAUDE_SKILL_DIR}/scripts/graph.py"`, run from the repository root; where the machine has no `python`, use `python3`. Run each `graph` command alone, exactly as written: it prints its own outcome, and an unattended session approves only that form.

This stage runs unattended. Write files in English. When a person is in the conversation, speak to them in their language.

## Steps

1. **Get the verdict.** Run `graph gate $ARGUMENTS`. It prints JSON with `verdict`, `reason`, `evidence`, `scope` and `lane`. Exit code 64 means there is nothing to gate: report its message and end the run.

2. **Write the note** the verdict calls for. The note, `.graph/notes/$ARGUMENTS.md`, is the only file you write.
   - **accept**: no note.
   - **return**: the reader is a worker in a fresh session who sees this note and the unit's brief, nothing else. Give them three things:
     - what failed, in one sentence;
     - the proof: the exact failing assertion with expected and actual values, or the files changed outside the scope, with file and line wherever the evidence or `git diff` gives one;
     - the boundary: the verdict's `scope` line, word for word.

     Describe the failure and leave the fix to the worker. Done when a reader could find the failing line without re-running anything.
   - **needs-human**: the reader is a person. Give them what stopped the unit, the proof, and the one decision they have to make, with the options you see.

3. **Report.** End your reply with the verdict JSON exactly as the script printed it.
