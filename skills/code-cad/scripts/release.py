#!/usr/bin/env python3
"""Release a part or assembly: python scripts/release.py path/to/part.py --by NAME [--note "what changed"]
[--house DIR] [--publish]"""
import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from codecad.release import NothingToDo, Refused, release  # noqa: E402

ap = argparse.ArgumentParser(prog="release", description=__doc__)
ap.add_argument("part", help="path to part.py (the revision letter is the one set in the script)")
ap.add_argument("--by", required=True, help="who releases it (goes on the drawing and in the record)")
ap.add_argument("--note", default="", help="change-log line; required for every letter after the first")
ap.add_argument("--house", help="house style folder (its publish hook runs after the release)")
ap.add_argument("--publish", action="store_true", help="let the house hook really upload (default: dry run)")
a = ap.parse_args()
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
try:
    dest, rec, msgs = release(a.part, a.by, a.note, a.house, a.publish)
except NothingToDo as e:
    print(e)
    sys.exit(0)
except Refused as e:
    print(f"REFUSED: {e}")
    sys.exit(2)
print("\n".join(msgs))
