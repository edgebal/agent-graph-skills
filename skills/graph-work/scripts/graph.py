#!/usr/bin/env python3
"""Deterministic nodes of the graph pipeline: seal, ready, start, check, gate.

Every step that has exactly one right answer lives here, so no model has to
be trusted with it. Run from the repository root. Standard library only.

Exit codes
    0   ok / green / accept
    1   red / return / invalid plan
    2   needs-human (a person has to decide)
    64  the command does not apply to the current state
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

STATE = Path(".graph")
PLAN = STATE / "plan.json"
CONFIG = STATE / "config.json"
SEAL = STATE / "seal.json"
RESULTS = STATE / "results"
NOTES = STATE / "notes"
CONSTRAINTS = STATE / "constraints.md"
PROPOSED = STATE / "proposed.md"
UNSOLVED = STATE / "unsolved.md"
SETUP_DONE = STATE / "setup.json"
CARRIED = STATE / "carried.json"
SETUP_TIMEOUT_S = 1800

OK, NO, HUMAN, STATE_ERR = 0, 1, 2, 64
LANES = ("contained", "wide", "closed")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
NOT_FOUND_CODES = (127, 9009)
SHELL_BUILTINS = {"cd", "set", "echo", "if", "for", "call", "export", "test", "[", "exit", "type"}

DEFAULT_CONFIG = {
    "max_attempts": 3,
    "max_rounds": 3,
    "check_timeout_s": 600,
    "suite": None,
    "setup": None,
    "wide_paths": [],
    "closed_paths": ["**/migrations/**", "**/*.sql", ".github/**", "**/.env*"],
    "ignored_paths": ["**/__pycache__/**", "**/*.pyc", ".pytest_cache/**", "**/node_modules/**"],
}

CONSTRAINTS_HEADER = """# Constraints

Rules earned by earlier runs. The splitter reads this file before it cuts.
A person promotes rules here from `proposed.md`; no stage writes to this file.
"""


# ---------------------------------------------------------------- utilities

def die(msg: str, code: int = STATE_ERR) -> None:
    print(f"graph: {msg}", file=sys.stderr)
    sys.exit(code)


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_hash(path: str) -> str:
    p = Path(path)
    if not p.is_file():
        return "absent"
    return sha(p.read_bytes())


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        die(f"{path.as_posix()} is not valid JSON: {e}", NO)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def tail(text: str, lines: int = 30, chars: int = 3000) -> str:
    text = "\n".join(text.strip().splitlines()[-lines:])
    return text[-chars:]


def run_cmd(cmd: str, timeout: int) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"
    out = (p.stdout + p.stderr).decode("utf-8", "replace")
    return p.returncode, tail(out)


def command_exists(cmd: str) -> bool:
    """False when the command's first word is neither on PATH nor a shell builtin.

    A red check is expected before the work exists; a check that is red because
    its program is missing would stay red forever, so the seal tells them apart.
    """
    first = (shlex.split(cmd, posix=os.name != "nt") or [""])[0].strip('"')
    return first.lower() in SHELL_BUILTINS or shutil.which(first) is not None


def git(*args: str) -> tuple[int, str]:
    p = subprocess.run(["git", *args], capture_output=True)
    return p.returncode, p.stdout.decode("utf-8", "surrogateescape")


def split0(out: str) -> set[str]:
    return {x for x in out.split("\0") if x}


def is_state(path: str) -> bool:
    return path == ".graph" or path.startswith(".graph/")


def is_tracked_work(path: str) -> bool:
    """False for pipeline state and for files a check leaves behind (caches, installs)."""
    return not is_state(path) and not matches(path, load_config()["ignored_paths"])


def glob_to_re(pattern: str) -> re.Pattern:
    pattern = pattern.replace("\\", "/")
    if pattern.startswith("./"):
        pattern = pattern[2:]
    if pattern.endswith("/"):
        pattern += "**"
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(f"^{out}$")


def matches(path: str, patterns: list[str]) -> bool:
    path = path.replace("\\", "/")
    return any(glob_to_re(p).match(path) for p in patterns)


# -------------------------------------------------------------------- state

def require_repo_root() -> str:
    rc, top = git("rev-parse", "--show-toplevel")
    if rc != 0:
        die("not a git repository; the gate needs git to see what a unit changed")
    if not os.path.samefile(top.strip(), os.getcwd()):
        die(f"run from the repository root ({top.strip()})")
    rc, head = git("rev-parse", "--verify", "-q", "HEAD")
    if rc != 0:
        die("the repository has no commit yet; commit a baseline first")
    return head.strip()


def load_config() -> dict:
    return {**DEFAULT_CONFIG, **(read_json(CONFIG, {}) or {})}


def load_plan() -> dict:
    plan = read_json(PLAN)
    if plan is None:
        die("no .graph/plan.json; the split stage writes it")
    return plan


def find_unit(plan: dict, uid: str) -> dict:
    for u in plan.get("units", []):
        if u.get("id") == uid:
            return u
    die(f"no unit '{uid}' in the plan")


def result_path(uid: str) -> Path:
    return RESULTS / f"{uid}.json"


def load_result(uid: str) -> dict:
    return read_json(result_path(uid)) or {
        "unit": uid, "status": "todo", "round": 0, "base": None, "attempts": [], "gate": [],
    }


def save_result(res: dict) -> None:
    write_json(result_path(res["unit"]), res)


def round_cap(res: dict, cfg: dict) -> int:
    return cfg["max_rounds"] + res.get("extra_rounds", 0)


def status_of(uid: str) -> str:
    return load_result(uid)["status"]


def repo_files() -> set[str]:
    _, out = git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return {p for p in split0(out) if not is_state(p)}


def tree_state() -> dict:
    """What differs from HEAD right now, with a content hash per path."""
    _, head = git("rev-parse", "--verify", "-q", "HEAD")
    _, tracked = git("diff", "--name-only", "--no-renames", "-z", "HEAD")
    _, untracked = git("ls-files", "-z", "--others", "--exclude-standard")
    paths = {p for p in split0(tracked) | split0(untracked) if is_tracked_work(p)}
    return {"head": head.strip(), "files": {p: file_hash(p) for p in sorted(paths)}}


def changed_since(base: dict) -> list[str]:
    """Paths whose content changed after `base` was recorded.

    Work left uncommitted by earlier units is in `base` with its hash, so it
    only counts if this unit touched it again.
    """
    cur = tree_state()
    changed = {p for p, h in base["files"].items() if file_hash(p) != h}
    newly_dirty = set(cur["files"])
    if base["head"] != cur["head"]:
        _, out = git("diff", "--name-only", "--no-renames", "-z", base["head"], cur["head"])
        newly_dirty |= {p for p in split0(out) if is_tracked_work(p)}
    changed |= newly_dirty - set(base["files"])
    return sorted(p for p in changed if is_tracked_work(p))


def next_base(res: dict) -> dict:
    """The tree as it would be without this unit's own work.

    A fresh snapshot covers what other units did since the last round. Paths
    this unit already changed keep their first-round entry; otherwise undoing a
    stray edit in a later round would itself look like a new edit.
    """
    fresh = tree_state()
    old = res.get("base")
    if old:
        own = {p for g in res["gate"] for p in g.get("changed", [])}
        for p in own:
            if p in old["files"]:
                fresh["files"][p] = old["files"][p]
            else:
                fresh["files"].pop(p, None)
    return fresh


# --------------------------------------------------------------- validation

def unit_hash(unit: dict) -> str:
    return sha(json.dumps(unit, sort_keys=True).encode("utf-8"))


def reachable(units: dict, start: str) -> set[str]:
    seen, stack = set(), [start]
    while stack:
        for n in units[stack.pop()].get("needs", []):
            dep = n.get("unit")
            if dep in units and dep not in seen:
                seen.add(dep)
                stack.append(dep)
    return seen


def validate(plan: dict) -> list[str]:
    errors: list[str] = []
    units_list = plan.get("units")
    if not isinstance(units_list, list) or not units_list:
        return ["plan.units must be a non-empty list"]
    units: dict[str, dict] = {}
    for u in units_list:
        uid = u.get("id", "")
        if not ID_RE.match(str(uid)):
            errors.append(f"unit id '{uid}' must be lowercase letters, digits and hyphens")
            continue
        if uid in units:
            errors.append(f"unit id '{uid}' is used twice")
        units[uid] = u
    files = repo_files()
    for uid, u in units.items():
        scope = u.get("scope")
        if not isinstance(scope, list) or not scope or not all(isinstance(s, str) and s for s in scope):
            errors.append(f"{uid}: scope must be a non-empty list of paths or globs")
            scope = []
        if any(is_state(s.replace("\\", "/")) for s in scope):
            errors.append(f"{uid}: scope may not include .graph/")
        if not str(u.get("intent", "")).strip():
            errors.append(f"{uid}: intent is empty; the worker sees nothing else")
        if u.get("lane") not in LANES:
            errors.append(f"{uid}: lane must be one of {', '.join(LANES)}")
        check = u.get("check") or {}
        if not str(check.get("cmd", "")).strip():
            errors.append(f"{uid}: check.cmd is empty; a unit without a check cannot be gated")
        if check.get("starts", "red") not in ("red", "green"):
            errors.append(f"{uid}: check.starts must be 'red' or 'green'")
        cfiles = check.get("files", [])
        if not isinstance(cfiles, list):
            errors.append(f"{uid}: check.files must be a list")
            cfiles = []
        for f in cfiles:
            if not Path(f).is_file():
                errors.append(f"{uid}: check file '{f}' does not exist; write the check before sealing")
            if scope and matches(f, scope):
                errors.append(f"{uid}: check file '{f}' is inside the unit's own scope; "
                              "the worker could edit its own check")
        for n in u.get("needs", []):
            dep = n.get("unit")
            if dep not in units:
                errors.append(f"{uid}: needs unknown unit '{dep}'")
            elif dep == uid:
                errors.append(f"{uid}: needs itself")
            if not str(n.get("artifact", "")).strip():
                errors.append(f"{uid}: the edge to '{dep}' names no artifact; "
                              "if nothing crosses, there is no edge")
    if errors:
        return errors
    for uid in units:
        if uid in reachable(units, uid):
            errors.append(f"{uid}: is part of a dependency cycle")
    if errors:
        return errors
    owned = {uid: {f for f in files if matches(f, u["scope"])}
             | {s.replace("\\", "/") for s in u["scope"] if not any(c in s for c in "*?")}
             for uid, u in units.items()}
    ids = sorted(units)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if a in reachable(units, b) or b in reachable(units, a):
                continue
            both = sorted(owned[a] & owned[b])
            if both:
                errors.append(f"{a} and {b} are independent but both own {', '.join(both[:5])}; "
                              "give the file to one unit or add the edge that orders them")
    return errors


def seal_breaks(unit: dict) -> list[str]:
    seal = read_json(SEAL)
    if seal is None:
        return ["the plan is not sealed"]
    entry = seal["units"].get(unit["id"])
    if entry is None:
        return [f"unit '{unit['id']}' was added after the seal"]
    breaks = []
    if entry["def"] != unit_hash(unit):
        breaks.append("the unit's plan entry changed after the seal")
    for f, h in entry["check_files"].items():
        if file_hash(f) != h:
            breaks.append(f"check file changed after the seal: {f}")
    if seal["config"] != file_hash(str(CONFIG)):
        breaks.append(".graph/config.json changed after the seal")
    return breaks


# ----------------------------------------------------------------- commands

def unfinished_units() -> list[str]:
    """Units of a run that was started and not completed, as 'id (status)'.

    A plan nobody started can be replaced freely, and so can a run whose units
    are all accepted. Anything in between holds work a person may still want.
    """
    plan = read_json(PLAN) or {}
    states = [(u.get("id"), status_of(u.get("id"))) for u in plan.get("units", []) if u.get("id")]
    if all(s == "todo" for _, s in states) or all(s == "accepted" for _, s in states):
        return []
    return [f"{uid} ({s})" for uid, s in states if s != "accepted"]


def archive_run() -> None:
    old = [p for p in (PLAN, SEAL, RESULTS, NOTES) if p.is_file() or (p.is_dir() and any(p.iterdir()))]
    if not old:
        return
    dest = STATE / "runs" / datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest.mkdir(parents=True)
    for p in old:
        shutil.move(str(p), str(dest / p.name))
    print(f"previous run archived to {dest.as_posix()}/")


def cmd_abandon(_args) -> int:
    """For the person who owns the run; no stage calls this."""
    left = unfinished_units()
    archive_run()
    RESULTS.mkdir(parents=True, exist_ok=True)
    NOTES.mkdir(parents=True, exist_ok=True)
    print("run abandoned" + (": " + ", ".join(left) if left else "") + ". The code stays in the working tree.")
    return OK


def home_state() -> Path | None:
    """The main checkout's .graph/ when this checkout is a linked worktree, else None.

    Each worktree holds its own run. What has to outlive a worktree (rules,
    proposals, the record of the run) is kept in the main checkout: the home.
    """
    rc, out = git("worktree", "list", "--porcelain")
    first = out.split("\n\n")[0].splitlines() if rc == 0 else []
    if not first or not first[0].startswith("worktree ") or "bare" in first:
        return None
    main = Path(first[0][len("worktree "):])
    try:
        if os.path.samefile(main, os.getcwd()):
            return None
    except OSError:
        return None
    return main / STATE.name


def text_hash(path: Path) -> str:
    """Content hash that ignores line endings, which git may rewrite per checkout."""
    return sha(path.read_bytes().replace(b"\r\n", b"\n")) if path.is_file() else "absent"


def sent_mark(data: bytes) -> dict:
    """How much of a file the home already has, and a hash to recognise that part later."""
    return {"size": len(data), "sha": sha(data)}


def sync_from_home(home: Path, fresh: bool) -> None:
    """Bring the home's rules into this worktree without overriding anyone.

    Config and constraints: copied when missing here. A copy made earlier and
    untouched since is copied again at the start of a new run, so rules promoted
    at home keep arriving. Any other copy (one git tracks, one edited here)
    stays, and a difference from the home's is said out loud: a worktree that
    silently runs on older rules, or without the setup command, fails for
    reasons nobody can see.

    Proposals and unsolved units: copied once. Their sizes mark what the home
    already knows, so `carry` sends back only what this worktree adds.
    """
    first = not CARRIED.exists()
    carried = read_json(CARRIED, {}) or {}
    seeded = carried.setdefault("seeded", {})
    for f in (CONFIG, CONSTRAINTS):
        src = home / f.name
        if not src.is_file():
            continue
        mine, theirs = text_hash(f), text_hash(src)
        untouched = seeded.get(f.name) == mine
        if not f.exists() or (fresh and untouched and mine != theirs):
            shutil.copyfile(src, f)
            seeded[f.name] = theirs
            print(f"{f.as_posix()} copied from the main checkout")
        elif mine != theirs:
            print(f"note for the person: {f.as_posix()} differs from the main checkout's copy, and this "
                  "worktree keeps its own. If the main checkout holds the newer one, commit it there and "
                  "merge, or copy it here.")
    if first:
        for f in (PROPOSED, UNSOLVED):
            src = home / f.name
            if not f.exists() and src.is_file():
                shutil.copyfile(src, f)
                print(f"{f.as_posix()} copied from the main checkout")
            carried[f.name] = sent_mark(f.read_bytes() if f.is_file() else b"")
    write_json(CARRIED, carried)


def run_setup() -> bool:
    """Prepare a fresh worktree (install dependencies) with the configured command, once."""
    cmd = load_config().get("setup")
    if not cmd or (read_json(SETUP_DONE, {}) or {}).get("cmd") == cmd:
        return True
    rc, out = run_cmd(cmd, SETUP_TIMEOUT_S)
    if rc != 0:
        print(f"setup failed (exit {rc}): {cmd}\n    " + "\n    ".join(out.splitlines()[-8:]) + "\n"
              "This worktree is not ready, so every check would fail for the wrong reason. Stop here and "
              "tell the person: fix the `setup` command in .graph/config.json or prepare the worktree by hand.")
        return False
    write_json(SETUP_DONE, {"cmd": cmd, "at": now()})
    print(f"setup ran: {cmd}")
    return True


def cmd_init(args) -> int:
    STATE.mkdir(exist_ok=True)
    home = home_state()
    if args.fresh:
        left = unfinished_units()
        if left:
            print("the current run is unfinished: " + ", ".join(left) + ".\n"
                  "A new run would archive it, and that is the owner's decision. Stop here and tell the "
                  "person: finish these units, or archive the run themselves with the `abandon` command.")
            return HUMAN
        archive_run()
    if home is not None:
        # After the guard: a refused run keeps the config its seal was made with.
        sync_from_home(home, args.fresh)
    RESULTS.mkdir(exist_ok=True)
    NOTES.mkdir(exist_ok=True)
    if not CONFIG.exists():
        write_json(CONFIG, DEFAULT_CONFIG)
    if not CONSTRAINTS.exists():
        CONSTRAINTS.write_text(CONSTRAINTS_HEADER, encoding="utf-8")
    if home is not None and not run_setup():
        return HUMAN
    print(f"state directory ready: {STATE.as_posix()}/")
    return OK


class home_lock:
    """One carrier at a time: two slices that finish together append in turn."""

    def __init__(self, home: Path):
        self.path = home / "carry.lock"

    def __enter__(self):
        for _ in range(200):
            try:
                os.mkdir(self.path)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 60:
                        os.rmdir(self.path)
                        continue
                except OSError:
                    pass
                time.sleep(0.1)
        die(f"{self.path.as_posix()} is held by another carry; try again, or delete it if nothing is running", NO)

    def __exit__(self, *_exc):
        try:
            os.rmdir(self.path)
        except OSError:
            pass


def cmd_carry(_args) -> int:
    """Copy this worktree's learning and the record of its run to the home."""
    home = home_state()
    if home is None:
        print("nothing to carry: this is the main checkout, and its .graph/ already keeps what the runs learn.")
        return OK
    home.mkdir(exist_ok=True)
    sent, rewritten = [], []
    with home_lock(home):
        # Read under the lock: two carries from one worktree must not start from the same mark.
        carried = read_json(CARRIED, {}) or {}
        for f in (PROPOSED, UNSOLVED):
            data = f.read_bytes() if f.is_file() else b""
            mark = carried.get(f.name) or sent_mark(b"")
            if sha(data[:mark["size"]]) != mark["sha"]:
                # Not an append: the part the home already has was edited, so
                # the new part cannot be told from the old by position.
                rewritten.append(f.as_posix())
                continue
            new = data[mark["size"]:]
            block = new if new.endswith(b"\n") else new + b"\n"
            dest = home / f.name
            old = dest.read_bytes() if dest.is_file() else b""
            # A block the home already holds was delivered by a carry that stopped
            # before it could record the mark; delivering it again would duplicate it.
            if new.strip() and block not in old:
                with open(dest, "ab") as out:
                    if old and not old.endswith(b"\n"):
                        out.write(b"\n")
                    out.write(block)
                sent.append(f"{f.name} (+{len(new.splitlines())} lines)")
            carried[f.name] = sent_mark(data)
            write_json(CARRIED, carried)
        seal = read_json(SEAL)
        if seal and PLAN.is_file():
            stamp = re.sub(r"\D", "", seal.get("sealed_at", ""))[:14]
            dest = home / "runs" / f"{Path.cwd().name}-{stamp}"
            dest.mkdir(parents=True, exist_ok=True)
            for p in (PLAN, SEAL):
                shutil.copyfile(p, dest / p.name)
            for d in (RESULTS, NOTES):
                if d.is_dir():
                    shutil.copytree(d, dest / d.name, dirs_exist_ok=True)
            sent.append(f"the run record, to runs/{dest.name}/")
    where = home.as_posix()
    print(f"carried to {where}/: " + "; ".join(sent) if sent else f"nothing new to carry to {where}/")
    if rewritten:
        print("not carried: " + ", ".join(rewritten) + ". The part the main checkout already has was edited "
              "here, so what is new cannot be told apart. Tell the person: copy the new entries to "
              f"{where}/ by hand.")
        return NO
    return OK


def cmd_seal(_args) -> int:
    require_repo_root()
    plan = load_plan()
    if plan.get("status") == "needs-human":
        print("the plan is waiting on a person:")
        for q in plan.get("questions", []):
            print(f"  - {q}")
        return HUMAN
    errors = validate(plan)
    cfg = load_config()
    if not errors:
        for u in plan["units"]:
            if status_of(u["id"]) != "todo":
                continue
            rc, out = run_cmd(u["check"]["cmd"], cfg["check_timeout_s"])
            wants = u["check"].get("starts", "red")
            colour = "green" if rc == 0 else "red"
            if rc != 0 and (rc in NOT_FOUND_CODES or not command_exists(u["check"]["cmd"])):
                errors.append(f"{u['id']}: the check command was not found: {u['check']['cmd']}")
            elif colour != wants:
                why = ("it must fail before the work exists" if wants == "red"
                       else "a unit that preserves behaviour must start from a passing check")
                errors.append(f"{u['id']}: check starts {colour}, expected {wants}; {why}")
            else:
                print(f"{u['id']}: check starts {colour} as planned")
                if colour == "red":
                    print("    " + "\n    ".join(out.splitlines()[-4:]))
    if errors:
        print("the plan cannot be sealed:")
        for e in errors:
            print(f"  - {e}")
        return NO
    write_json(SEAL, {
        "sealed_at": now(),
        "config": file_hash(str(CONFIG)),
        "units": {u["id"]: {
            "def": unit_hash(u),
            "check_files": {f: file_hash(f) for f in u["check"].get("files", [])},
        } for u in plan["units"]},
    })
    print(f"sealed {len(plan['units'])} unit(s). For each red check above, confirm it fails "
          "for the reason the unit will fix.")
    return OK


def ready_units(plan: dict) -> list[str]:
    """Units a worker can take now: exactly the ones `start` would accept.

    One unit is open at a time. While one is `working` (its session was cut
    off) it is the only answer, and `start` hands the same round back. While
    one waits for the gate, nothing is ready until the gate has judged it.
    """
    working = [u["id"] for u in plan.get("units", []) if status_of(u["id"]) == "working"]
    if working or awaiting_gate(plan):
        return working
    out = []
    for u in plan.get("units", []):
        if status_of(u["id"]) not in ("todo", "returned"):
            continue
        if all(status_of(n["unit"]) == "accepted" for n in u.get("needs", [])):
            out.append(u["id"])
    return out


def awaiting_gate(plan: dict) -> list[str]:
    """Units whose worker finished, green or out of check runs, and that no gate has judged."""
    return [u["id"] for u in plan.get("units", []) if status_of(u["id"]) in ("green", "exhausted")]


def cmd_ready(_args) -> int:
    print(json.dumps(ready_units(load_plan())))
    return OK


def brief(unit: dict, res: dict, cfg: dict) -> str:
    used = len([a for a in res["attempts"] if a["round"] == res["round"]])
    lines = [
        f"UNIT      {unit['id']}: {unit.get('title', '')}",
        f"STATUS    {res['status']} (round {res['round']} of {round_cap(res, cfg)}, "
        f"{cfg['max_attempts'] - used} check run(s) left this round)",
        f"LANE      {unit['lane']}",
        "INTENT",
        "    " + str(unit["intent"]).strip().replace("\n", "\n    "),
        "SCOPE     you may edit only:",
        *[f"    {s}" for s in unit["scope"]],
        f"CHECK     {unit['check']['cmd']}",
        "CHECK FILES (read-only):",
        *([f"    {f}" for f in unit["check"].get("files", [])] or ["    (none)"]),
    ]
    if unit.get("needs"):
        lines.append("NEEDS")
        lines += [f"    from {n['unit']}: {n['artifact']}" for n in unit["needs"]]
    note = NOTES / f"{unit['id']}.md"
    if res["status"] in ("returned", "working") and res["round"] > 1 and note.is_file():
        lines += ["", "RETURN NOTE (this is the whole job for this round)",
                  note.read_text(encoding="utf-8").strip()]
    return "\n".join(lines)


def cmd_show(args) -> int:
    unit = find_unit(load_plan(), args.unit)
    print(brief(unit, load_result(args.unit), load_config()))
    return OK


def cmd_start(args) -> int:
    require_repo_root()
    plan, cfg = load_plan(), load_config()
    unit = find_unit(plan, args.unit)
    breaks = seal_breaks(unit)
    if breaks:
        die("cannot start: " + "; ".join(breaks) + ". Re-run the split stage's seal.")
    res = load_result(args.unit)
    st = res["status"]
    if st == "accepted":
        die("this unit is already accepted")
    if st in ("green", "exhausted"):
        die(f"this unit is {st} and waiting for the gate")
    if st == "needs-human":
        die("this unit is waiting on a person", HUMAN)
    if st != "working":
        waiting = [n["unit"] for n in unit.get("needs", []) if status_of(n["unit"]) != "accepted"]
        if waiting:
            die("this unit waits on: " + ", ".join(waiting))
        # The gate blames a unit for everything that changed while it was open,
        # so a second open unit would have its files charged to the first.
        still_open = [f"{u['id']} ({status_of(u['id'])})" for u in plan.get("units", [])
                      if u["id"] != args.unit and status_of(u["id"]) in ("working", "green", "exhausted")]
        if still_open:
            die("one unit at a time: " + ", ".join(still_open) + " is still open. "
                "A working unit goes back to its worker and a green or exhausted one to the gate; "
                "then start this one.")
        if res["round"] >= round_cap(res, cfg):
            res["status"] = "needs-human"
            save_result(res)
            die(f"returned {res['round']} times; a person has to look at the plan", HUMAN)
        res["round"] += 1
        res["base"] = next_base(res)
        res["status"] = "working"
        save_result(res)
    else:
        print("RESUMED   an earlier session opened this round and was cut off. The files in scope may hold "
              "its unfinished edits, and the check runs it used are spent.")
    print(brief(unit, res, cfg))
    return OK


def cmd_check(args) -> int:
    require_repo_root()
    plan, cfg = load_plan(), load_config()
    unit = find_unit(plan, args.unit)
    res = load_result(args.unit)
    if res["status"] == "green":
        print("already green; end the run so the gate can look at it")
        return OK
    if res["status"] == "exhausted":
        print("exhausted: no check runs left. Stop editing and end the run.")
        return HUMAN
    if res["status"] != "working":
        die(f"unit is '{res['status']}'; run start first")
    used = len([a for a in res["attempts"] if a["round"] == res["round"]])
    rc, out = run_cmd(unit["check"]["cmd"], cfg["check_timeout_s"])
    green = rc == 0
    res["attempts"].append({
        "round": res["round"], "n": used + 1, "exit_code": rc,
        "verdict": "green" if green else "red", "evidence": out, "at": now(),
    })
    left = cfg["max_attempts"] - used - 1
    if green:
        res["status"] = "green"
        save_result(res)
        print(f"GREEN (exit 0) on check run {used + 1}. Leave the code as it is and end the run.")
        return OK
    if left <= 0:
        res["status"] = "exhausted"
        save_result(res)
        print(f"RED (exit {rc}) and no check runs left: EXHAUSTED.\n{out}\n\n"
              "Stop editing. Three failed corrections point at the plan, not at the code. "
              "End the run and say what you think is wrong with the unit.")
        return HUMAN
    save_result(res)
    print(f"RED (exit {rc}). {left} check run(s) left this round.\n{out}")
    return NO


def lane_for(unit: dict, changed: list[str], cfg: dict) -> tuple[str, str]:
    closed = [p for p in changed if matches(p, cfg["closed_paths"])]
    wide = [p for p in changed if matches(p, cfg["wide_paths"])]
    lane, why = unit["lane"], "planned by the splitter"
    if closed:
        return "closed", "touches closed paths: " + ", ".join(closed)
    if wide and LANES.index(lane) < LANES.index("wide"):
        return "wide", "touches wide paths: " + ", ".join(wide)
    return lane, why


def cmd_gate(args) -> int:
    require_repo_root()
    plan, cfg = load_plan(), load_config()
    unit = find_unit(plan, args.unit)
    res = load_result(args.unit)
    codes = {"accept": OK, "return": NO, "needs-human": HUMAN}
    if res["status"] in ("accepted", "returned", "needs-human") and res["gate"] \
            and res["gate"][-1]["round"] == res["round"]:
        last = {k: val for k, val in res["gate"][-1].items() if k not in ("changed", "at")}
        print(json.dumps(last, indent=2, ensure_ascii=False))
        return codes[last["verdict"]]
    if res["status"] not in ("working", "green", "exhausted"):
        die(f"unit is '{res['status']}'; there is nothing to gate")
    scope_line = "edit only: " + ", ".join(unit["scope"])
    v = {"unit": unit["id"], "round": res["round"], "lane": unit["lane"],
         "verdict": None, "reason": "", "evidence": "", "scope": scope_line}

    def decide(verdict, reason, evidence=""):
        v.update(verdict=verdict, reason=reason, evidence=evidence)

    breaks = seal_breaks(unit)
    changed = changed_since(res["base"])
    stray = [p for p in changed if not matches(p, unit["scope"])]
    if breaks:
        decide("needs-human", "the sealed check can no longer be trusted", "\n".join(breaks))
    elif res["status"] == "exhausted":
        last = res["attempts"][-1]["evidence"] if res["attempts"] else ""
        decide("needs-human",
               f"{cfg['max_attempts']} corrections failed; the plan for this unit is suspect", last)
    else:
        rc, out = run_cmd(unit["check"]["cmd"], cfg["check_timeout_s"])
        if rc != 0:
            decide("return", f"the check is red (exit {rc})", out)
        elif stray:
            decide("return", "edits outside the unit's scope", "\n".join(stray))
            v["scope"] = "undo the changes to: " + ", ".join(stray) + "; then " + scope_line
        else:
            lane, why = lane_for(unit, changed, cfg)
            v["lane"] = lane
            if lane == "closed":
                decide("needs-human", "closed lane: this change is not accepted without a person", why)
            elif lane == "wide" and res["round"] > 1:
                decide("needs-human", "wide lane needs a clean trajectory and this unit was returned before",
                       why)
            elif lane == "wide" and not cfg["suite"]:
                decide("needs-human", "wide lane needs the full suite and config.suite is not set", why)
            elif lane == "wide":
                rc, out = run_cmd(cfg["suite"], cfg["check_timeout_s"])
                if rc != 0:
                    decide("return", f"the unit's check is green but the suite is red (exit {rc})", out)
                else:
                    decide("accept", "check green, edits in scope, suite green", "\n".join(changed))
            else:
                decide("accept", "check green, edits in scope", "\n".join(changed))

    if v["verdict"] == "return" and res["round"] >= round_cap(res, cfg):
        v["reason"] += f"; returned {res['round']} times, so a person has to look at the plan"
        v["verdict"] = "needs-human"
    res["status"] = {"accept": "accepted", "return": "returned", "needs-human": "needs-human"}[v["verdict"]]
    res["gate"].append({**v, "changed": changed, "at": now()})
    save_result(res)
    print(json.dumps(v, indent=2, ensure_ascii=False))
    return codes[v["verdict"]]


def cmd_block(args) -> int:
    find_unit(load_plan(), args.unit)
    res = load_result(args.unit)
    res["status"] = "needs-human"
    res["gate"].append({"unit": args.unit, "round": res["round"], "verdict": "needs-human",
                        "by": "worker", "reason": args.reason, "at": now()})
    save_result(res)
    print(f"{args.unit}: marked needs-human. End the run.")
    return OK


def cmd_decide(args) -> int:
    """For the person reviewing a run; no stage calls this."""
    find_unit(load_plan(), args.unit)
    res, cfg = load_result(args.unit), load_config()
    if args.decision == "accept":
        res["status"] = "accepted"
    else:
        res["status"] = "returned"
        res["extra_rounds"] = res.get("extra_rounds", 0) + cfg["max_rounds"]
    res["gate"].append({"unit": args.unit, "round": res["round"], "by": "person",
                        "verdict": "accept" if args.decision == "accept" else "return",
                        "reason": args.reason, "at": now()})
    save_result(res)
    print(f"{args.unit}: {res['status']} by a person.")
    return OK


def cmd_notice(args) -> int:
    find_unit(load_plan(), args.unit)
    res = load_result(args.unit)
    res.setdefault("noticed", []).append({"round": res["round"], "text": args.text, "at": now()})
    save_result(res)
    print(f"{args.unit}: noted for the learn stage.")
    return OK


def cmd_status(args) -> int:
    plan = load_plan()
    rows = []
    for u in plan.get("units", []):
        r = load_result(u["id"])
        rows.append({"unit": u["id"], "status": r["status"], "lane": u.get("lane"),
                     "round": r["round"], "check_runs": len(r["attempts"]),
                     "needs": [n["unit"] for n in u.get("needs", [])]})
    if args.json:
        print(json.dumps({"goal": plan.get("goal"), "awaiting_gate": awaiting_gate(plan),
                          "ready": ready_units(plan), "units": rows}, indent=2))
        return OK
    for r in rows:
        needs = f"  needs {', '.join(r['needs'])}" if r["needs"] else ""
        print(f"{r['unit']:<24} {r['status']:<12} {r['lane']:<10} round {r['round']}  "
              f"runs {r['check_runs']}{needs}")
    return OK


def cmd_history(_args) -> int:
    plan = load_plan()
    print(f"today: {datetime.date.today().isoformat()}")
    print(f"goal: {plan.get('goal', '')}\n")
    for u in plan.get("units", []):
        r = load_result(u["id"])
        print(f"## {u['id']} [{r['status']}] lane={u.get('lane')} rounds={r['round']} "
              f"check_runs={len(r['attempts'])}")
        print(f"intent: {str(u.get('intent', '')).strip()}")
        print(f"scope: {', '.join(u.get('scope', []))}")
        print(f"check: {u.get('check', {}).get('cmd', '')}")
        for a in r["attempts"]:
            print(f"- round {a['round']} run {a['n']}: {a['verdict']} (exit {a['exit_code']})")
            if a["verdict"] == "red":
                print("    " + "\n    ".join(a["evidence"].splitlines()[-6:]))
        for g in r["gate"]:
            who = g.get("by", "gate")
            print(f"- round {g['round']} {who}: {g['verdict']} - {g['reason']}")
            if g.get("evidence") and g["verdict"] != "accept":
                print("    " + "\n    ".join(str(g["evidence"]).splitlines()[-6:]))
        for n in r.get("noticed", []):
            print(f"- round {n['round']} worker noticed: {n['text']}")
        print()
    return OK


# --------------------------------------------------------------------- main

class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        die(message)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    p = Parser(prog="graph", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=Parser)
    sp = sub.add_parser("init", help="create .graph/ with default config")
    sp.add_argument("--fresh", action="store_true",
                    help="start a new run: move the previous plan, seal, results and notes to .graph/runs/")
    sp.set_defaults(fn=cmd_init)
    sub.add_parser("abandon", help="a person's call: archive the current run even though it is unfinished"
                   ).set_defaults(fn=cmd_abandon)
    sub.add_parser("seal", help="validate the plan, confirm each check's start colour, hash the checks"
                   ).set_defaults(fn=cmd_seal)
    sub.add_parser("ready", help="print the unit ids that can run now, as JSON").set_defaults(fn=cmd_ready)
    for name, fn, text in (
        ("show", cmd_show, "print a unit's brief"),
        ("start", cmd_start, "open a round for a unit and print its brief"),
        ("check", cmd_check, "run the unit's check and record the attempt"),
        ("gate", cmd_gate, "decide accept / return / needs-human from evidence"),
    ):
        sp = sub.add_parser(name, help=text)
        sp.add_argument("unit")
        sp.set_defaults(fn=fn)
    sp = sub.add_parser("block", help="mark a unit needs-human with a reason")
    sp.add_argument("unit")
    sp.add_argument("--reason", required=True)
    sp.set_defaults(fn=cmd_block)
    sp = sub.add_parser("decide", help="a person's call on a unit: accept it, or reopen it with fresh rounds")
    sp.add_argument("unit")
    sp.add_argument("decision", choices=("accept", "reopen"))
    sp.add_argument("--reason", required=True)
    sp.set_defaults(fn=cmd_decide)
    sp = sub.add_parser("notice", help="record something the worker saw beside its unit")
    sp.add_argument("unit")
    sp.add_argument("--text", required=True)
    sp.set_defaults(fn=cmd_notice)
    sp = sub.add_parser("status", help="one line per unit")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_status)
    sub.add_parser("history", help="every attempt and verdict, for the learn stage").set_defaults(fn=cmd_history)
    sub.add_parser("carry", help="in a linked worktree: copy proposals, unsolved units and the run record "
                   "to the main checkout").set_defaults(fn=cmd_carry)
    args = p.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
