#!/usr/bin/env python3
"""Check that this Python can run code-cad: python scripts/env_check.py   (exit 0 = ready)

If it fails, it prints the command to start scripts/install_env.py in the background (needs network once).
"""
import importlib
import pathlib
import sys

want = {}
for line in (pathlib.Path(__file__).parent / "requirements.txt").read_text().splitlines():
    if "==" in line and not line.startswith("#"):
        k, v = line.split("==")
        want[k.strip().lower()] = v.strip()
mods = {"build123d": "build123d", "ezdxf": "ezdxf", "shapely": "shapely", "matplotlib": "matplotlib",
        "numpy": "numpy", "lib3mf": "lib3mf"}
bad, other = [], []
if sys.version_info < (3, 11):
    bad.append(f"Python {sys.version.split()[0]} (need 3.11 or newer)")
for pkg, mod in mods.items():
    try:
        m = importlib.import_module(mod)
        have = getattr(m, "__version__", None)
        if have and pkg in want and have != want[pkg]:
            other.append(f"{pkg} {have} (tested with {want[pkg]})")
    except Exception as e:  # noqa: BLE001
        bad.append(f"{pkg}: {e.__class__.__name__}: {e}")
if bad:
    req = pathlib.Path(__file__).resolve().parent / "requirements.txt"
    print("NOT READY:\n  " + "\n  ".join(bad))
    inst = pathlib.Path(__file__).resolve().parent / "install_env.py"
    print("\nStart the install in the background, write part.py while it runs, then check that the last line of "
          "install.log reads INSTALL DONE:\n"
          f"  python3 {inst} > install.log 2>&1 &\n"
          "Then run everything with .venv/bin/python.")
    sys.exit(1)
print(f"ready: Python {sys.version.split()[0]} at {sys.executable}")
if other:
    print("but with untested versions, results may differ: " + ", ".join(other) +
          "; install scripts/requirements.txt for the tested set")
