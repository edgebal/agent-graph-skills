# agent-graph-skills

Claude Code skills for a graph of loops: four stages and a director that runs them for one slice of work. Each carries a script that holds every decision with a single right answer.

| Stage | Skill | What it does | Who decides |
|---|---|---|---|
| all | `/graph-run [goal]` | Directs one slice: plans it and stops for review, then works and gates every unit, then learns. | You, at the plan and at every escalation |
| 1 | `/graph-split <goal>` | Cuts a goal into units. Writes each unit's check first, confirms it is red, seals the plan. | Model cuts; script validates and seals |
| 2 | `/graph-work <unit>` | Runs one unit: edit, check, correct, up to three check runs. | Model edits; script counts and records |
| 3 | `/graph-gate <unit>` | Accepts, returns or escalates the unit. Writes the note for whoever acts next. | Script decides; model writes the note |
| 4 | `/graph-learn` | Turns the run's history into proposed constraints and a list of unsolved units. | Model proposes; a person approves |

Each stage runs in its own subagent, whether you type it or the director starts it, so it sees its own brief and nothing else. The stages talk through files in `.graph/` at the root of the target repository. No stage commits, pushes, merges or deploys: accepted work stays in the working tree.

## Install

With the [skills CLI](https://github.com/vercel-labs/skills):

```
npx skills add edgebal/agent-graph-skills -g -a claude-code
```

`-g` installs for every project, under `~/.claude/skills/`. Leave it out to install into the current project's `.claude/skills/` and record the install in `skills-lock.json`.

## Update

```
npx skills update -g
```

Use `-p` instead of `-g` for a project install. The CLI compares each installed skill with the default branch of this repository and reinstalls the ones that changed. Add `--discover` to also install skills that were added here after you installed.

## Requirements

Claude Code, Python 3.9 or later on `PATH`, and a git repository with at least one commit. The gate uses git to see which files a unit changed.

## How to use

A run takes one slice of work, about the size of a ticket, through the four stages. You review at three points: the plan, anything the gate sends to a person, and the final diff. For an epic, cut it into tickets first and give each its own run; tickets that touch different files can run [at the same time](#several-slices-at-once).

### The short way

```
/graph-run Add truncate_words(text, limit) to textkit and export it. It keeps at most limit words and appends … when words were dropped. A negative limit raises ValueError.
```

The director plans the slice and stops. Read `.graph/plan.json` and the check files it names, then continue:

```
/graph-run
```

It works and gates every unit in turn, and finishes with the learn stage. It stops early when the gate sends a unit to a person: decide (see step 2 below), then run `/graph-run` again.

The rest of this section is the same run done by hand, one stage at a time, which is also what the director does for you.

### Before you start

Open Claude Code at the root of the target repository, with your own work committed, so the final diff shows only what the run did.

The steps below call the script as `graph`. Define that once per terminal.

PowerShell:

```powershell
function graph { python "$HOME\.claude\skills\graph-gate\scripts\graph.py" @args }
```

bash or zsh:

```bash
graph() { python3 ~/.claude/skills/graph-gate/scripts/graph.py "$@"; }
```

For a project install, the path starts at `.claude/skills/` inside the repository.

### 1. Split the goal

```
/graph-split Add truncate_words(text, limit) to textkit and export it. It keeps at most limit words and appends … when words were dropped. A negative limit raises ValueError.
```

Say what should happen at the edges. The splitter turns each sentence of the goal into an assertion, and what the goal leaves out, no check will cover.

The reply lists the units: id, lane, what each one needs, and its check command. Before going on, read `.graph/plan.json` and the check files it wrote. This is the review that matters most, because the gate accepts whatever makes those checks pass. If you change a check or a plan entry, seal again:

```
graph seal
```

When the reply says the plan is waiting on a person, the questions are in `.graph/plan.json`. Run `/graph-split` again with the answers written into the goal.

### 2. Work a unit, then gate it

Ask which units can run now:

```
graph ready
```

```
/graph-work truncate-words
```

```
/graph-gate truncate-words
```

| The gate says | What it means | What you do |
|---|---|---|
| `accept` | The check is green and every edit is inside the unit's scope. | Take the next unit from `graph ready`. |
| `return` | The check is red, or the unit touched a file outside its scope. | Run `/graph-work <unit>` again. The worker reads the gate's note in `.graph/notes/<unit>.md` and fixes only that. |
| `needs-human` | A closed lane, three failed corrections, three returns, or a check that changed after sealing. | Read `.graph/notes/<unit>.md`, then decide (below). |

For a unit that is waiting on you, either accept it as it stands:

```
graph decide truncate-words accept --reason "reviewed the migration by hand"
```

or fix what was wrong (the intent, the check, the scope), seal again, and send it back with a fresh set of rounds:

```
graph decide truncate-words reopen --reason "the check asserted the wrong value"
```

Repeat until `graph ready` prints `[]`. At any point, `graph status` shows where every unit stands:

```
truncate-words           accepted     contained  round 1  runs 1
summary-slug             returned     contained  round 1  runs 1  needs truncate-words
export-helpers           todo         wide       round 0  runs 0  needs truncate-words, summary-slug
```

A session that is cut off in the middle of a unit loses nothing. A unit shown as `working` continues with `/graph-work <unit>`, in the same round and with the check runs it has left. One shown as `green` or `exhausted` goes to `/graph-gate <unit>`. `/graph-run` does both before it takes new units.

### 3. Review and commit

No stage commits. `git status` and `git diff` show the whole run. Run your full suite, read the diff, and commit what you accept.

### 4. Learn

```
/graph-learn
```

It writes two files. `.graph/proposed.md` holds rules it derived from this run, each with the evidence behind it; move the ones you agree with into `.graph/constraints.md`, which the splitter reads before every cut. `.graph/unsolved.md` lists the units that never got through, to try again when the model or the checks improve.

### 5. The next goal

`/graph-run <new goal>` or `/graph-split <new goal>` starts a new run. The previous run's plan, results and notes move to `.graph/runs/`; your constraints and config stay, so unit ids can repeat without clashing. Commit the finished slice first, so the next diff holds only the next slice.

A run that was started and not finished is not archived for you: the splitter stops and says which units are open. Finish them, or archive the run yourself:

```
graph abandon
```

### Several slices at once

One checkout holds one run. To run slices in parallel, give each its own git worktree and its own agent:

```
git worktree add ../myrepo-ticket-a -b ticket-a
git worktree add ../myrepo-ticket-b -b ticket-b
```

Open Claude Code in each worktree, or start a `claude -p` process in each, and use `/graph-run` there as usual. Each worktree has its own `.graph/`, so the runs do not see each other. Install the skills with `-g`, or commit `.claude/skills/`, so every worktree has them.

The main checkout is the **home**: what has to outlive a worktree is kept in its `.graph/`.

- **Rules go out.** When a run starts in a worktree, the script copies `config.json` and `constraints.md` from the home, and copies them again at each later run for as long as nobody edited them in the worktree. A copy that git tracks, or that you edited there, stays as it is. When such a copy differs from the home's, the plan report carries a `note for the person` saying so. The usual cause: you changed the config at home, for example to add `setup`, and have not committed it, so the worktree's branch still has the old one. `proposed.md` and `unsolved.md` are copied once, so the learn stage sees what was already proposed.
- **The worktree is prepared.** With `setup` set in the config, the script runs that command once in each new worktree, before any check runs, so no check is red for want of dependencies. If it fails, the run stops there and says so.
- **Learning comes back.** The learn stage ends with `graph carry`: it appends the worktree's new proposals and unsolved units to the home's files and copies the record of the run to the home's `.graph/runs/`. A run that stopped on a unit waiting for you never reached the learn stage, so run `graph carry` yourself before you remove that worktree. `carry` sends what was appended; if the older part of a file was edited in the worktree, it leaves that file and says so.

Nothing is committed for you in a worktree either. Commit the slice inside its worktree before you merge its branch or remove the worktree: uncommitted work goes with the worktree. Merging is yours, and so is any conflict between slices that touched the same file, so cut the slices to keep their files apart. Keep `.graph/*` in `.gitignore` (see Tuning): the run's state then stays out of the slice's commit, and the worktree is clean to remove.

Two slices at once finish sooner by the clock and cost the same in usage, spent twice as fast.

### Tuning

`.graph/config.json` appears with the first split. The settings worth knowing:

| Setting | Effect |
|---|---|
| `closed_paths` | Changes here are never accepted without you. Add whatever is expensive to undo in your project. |
| `wide_paths` | Changes here need the full suite green, not only the unit's check. |
| `suite` | The command that runs every test. The splitter fills it in when it finds one. |
| `setup` | The command that prepares a new worktree, such as `npm ci`. Runs once per linked worktree, never in the main checkout. |
| `ignored_paths` | Files your checks write (coverage, build output), so they are not counted as edits. |
| `max_attempts`, `max_rounds` | Check runs per round and rounds per unit before a person is called. Both default to 3. |

After editing the config, run `graph seal`.

To keep the rules in version control and the run state out of it, add this to `.gitignore`:

```
.graph/*
!.graph/constraints.md
!.graph/config.json
```

## Running unattended

The director in two calls:

```
claude -p "/graph-run <goal>" --permission-mode acceptEdits --permission-prompts none --output-format json
claude -p "/graph-run" --permission-mode acceptEdits --permission-prompts none --output-format json
```

Or the stages, one process each, for a script to chain:

```
claude -p "/graph-split <goal>" --permission-mode acceptEdits --permission-prompts none --output-format json
claude -p "/graph-work <unit-id>" --permission-mode acceptEdits --permission-prompts none --output-format json
claude -p "/graph-gate <unit-id>" --permission-mode acceptEdits --permission-prompts none --output-format json
claude -p "/graph-learn" --permission-mode acceptEdits --permission-prompts none --output-format json
```

`acceptEdits` lets a stage write files. `--permission-prompts none` denies anything else that would ask. Each skill pre-approves `python ...` so it can call its script; a repository whose checks need another program (`npm`, `cargo`) works because the script runs the check, not the model.

The JSON on stdout carries `result`, `num_turns`, `permission_denials` and `total_cost_usd`. The last is an estimate at API prices, whatever way you are billed.

On Windows, run these from PowerShell. Git Bash rewrites an argument that starts with `/` into a path under its install folder, so `/graph-gate` never reaches Claude Code as a skill; if you must use Git Bash, set `MSYS_NO_PATHCONV=1` first.

## What a driver needs from the script

Every skill folder holds the same `scripts/graph.py`. From the root of the target repository:

```
python ~/.claude/skills/graph-gate/scripts/graph.py <command>
```

| Command | Use | Exit code |
|---|---|---|
| `ready` | JSON list of unit ids a worker can take now. One unit is open at a time: while a unit is working, it is the only one listed, and while one waits for the gate the list is empty. | 0 |
| `status --json` | Every unit with its status, lane and round, plus `ready` and `awaiting_gate`: units whose worker finished and that no gate has judged. Gate those first. | 0 |
| `gate <unit>` | The verdict as JSON. Asked again in the same round it repeats the verdict, so a driver can call it directly and run `/graph-gate` only when it wants the note written. | 0 accept, 1 return, 2 needs-human |
| `seal` | Validate and seal a plan edited by hand | 0 sealed, 1 invalid, 2 plan waits on a person |
| `decide <unit> accept --reason "..."` | Your call on a unit that is waiting on a person: accept it as it stands. | 0 |
| `abandon` | Your call: archive the current run although it is unfinished. The code stays in the working tree. | 0 |
| `decide <unit> reopen --reason "..."` | Your call: send it back to a worker with a fresh set of rounds. Put instructions in `.graph/notes/<unit>.md`, and seal again if you changed its check or plan entry. | 0 |
| `carry` | In a linked worktree: copy new proposals, unsolved units and the record of the run to the main checkout. Safe to repeat. | 0 |

Exit code 64 from any command means it does not apply to the current state.

`init`, `start`, `check`, `block`, `notice`, `show` and `history` are called by the skills, and the learn skill calls `carry`. `decide` and `abandon` are yours alone: no stage runs them.

## State

| File | Written by | Holds |
|---|---|---|
| `.graph/config.json` | `init`; you | Attempt and round caps, the full-suite command, the worktree setup command, `wide_paths`, `closed_paths`, `ignored_paths` |
| `.graph/plan.json` | split | Goal and units: scope, check, needs, lane |
| `.graph/seal.json` | `seal` | Hashes of each unit's plan entry, its check files and the config |
| `.graph/results/<unit>.json` | script | Every check run and every verdict for the unit |
| `.graph/notes/<unit>.md` | gate | The note for the next worker or for a person |
| `.graph/proposed.md` | learn | Proposed constraints, dated |
| `.graph/unsolved.md` | learn | Units that ended exhausted or with a person |
| `.graph/constraints.md` | you | Rules the splitter obeys. Move a proposal here to adopt it. |
| `.graph/runs/<name>/` | `init --fresh`; `carry` | The plan, seal, results and notes of earlier runs, and of runs carried from worktrees |
| `.graph/setup.json`, `.graph/carried.json` | script, in a linked worktree | That setup ran, and how much of the learning has been carried |

## How the gate decides

In this order, stopping at the first that applies:

1. A sealed check file, the unit's plan entry or the config changed: **needs-human**.
2. The worker spent its three check runs without going green: **needs-human**. The plan is suspect.
3. The check, run again by the gate, is red: **return**.
4. A file outside the unit's scope changed: **return**, even when the check is green.
5. The change touches a `closed_paths` pattern, or the unit's lane is `closed`: **needs-human**. This lane does not open.
6. The lane is `wide`: the full suite must be green and the unit must never have been returned; otherwise **return** or **needs-human**.
7. Otherwise: **accept**.

A unit returned `max_rounds` times goes to a person.

## Limits

- The gate trusts `.graph/results/`. A worker that rewrote those files, or the seal, could mislead it, and nothing here prevents that: the skills pre-approve `python`, which can write anywhere. The skills tell workers that `.graph/` is read-only; that is an instruction, not a lock.
- Independent units are checked for overlapping scope against files that exist when the plan is sealed. Two units that each create the same new file are caught only if both name it literally.
- One run per checkout. Slices in parallel take a git worktree each; see [Several slices at once](#several-slices-at-once).
- The units of one slice run one at a time, in that slice's working tree, and the script refuses to open a unit while another is working or waiting for the gate: the gate charges a unit with everything that changed while it was open. Running them in parallel would need a worktree per unit and a step that lands each one on the others; neither exists.
- A worktree takes the home's rules when a run starts, never in the middle of one. Where git tracks `constraints.md` or `config.json`, a change at home reaches a worktree only through a commit and a merge; until then the run uses the branch's copy and reports the difference.
- An edit you make by hand while a unit is open is charged to that unit too, and its return note will ask the worker to undo it. Edit between units.
- A file that a check writes counts as an edit outside the unit's scope unless git ignores it or it matches `ignored_paths` in the config. The defaults cover Python caches, `.pytest_cache` and `node_modules`; add your build and coverage output there, then seal again.
- A project install puts the skills inside the target repository, under `.claude/skills/`. Updating them while a unit is between `start` and `gate` shows up as edits outside its scope, so update between runs.
- Check output is captured as stdout followed by stderr, last 30 lines.

## Developing

`src/graph.py` is the source of the script. The skills CLI installs one skill folder at a time and nothing beside it, so each skill carries its own copy:

```
python tools/sync.py
python -m unittest discover -s tests
```

The tests fail when a copy is stale.

## License

MIT
