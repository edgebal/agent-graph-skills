#!/usr/bin/env python3
"""Copy src/graph.py into every skill, so each skill folder stands alone.

`npx skills` installs one skill folder at a time and nothing beside it, so the
script cannot be shared from one place at install time. Edit src/graph.py, then
run this. With --check it changes nothing and exits 1 when a copy is stale.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "graph.py"


def copies() -> list[Path]:
    return sorted(p / "scripts" / "graph.py" for p in (ROOT / "skills").iterdir() if (p / "SKILL.md").is_file())


def main() -> int:
    check = "--check" in sys.argv[1:]
    stale = [c for c in copies() if not c.is_file() or c.read_bytes() != SOURCE.read_bytes()]
    if check:
        for c in stale:
            print(f"stale: {c.relative_to(ROOT).as_posix()}")
        return 1 if stale else 0
    for c in stale:
        c.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE, c)
        print(f"updated {c.relative_to(ROOT).as_posix()}")
    print(f"{len(copies())} copies in sync")
    return 0


if __name__ == "__main__":
    sys.exit(main())
