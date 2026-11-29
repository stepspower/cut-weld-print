#!/usr/bin/env python3
"""Make .venv in the current folder with the pinned packages (needs network once). Run it in the background:

    python3 <skill>/scripts/install_env.py > install.log 2>&1 &

and write part.py meanwhile. The last line of install.log is INSTALL DONE or INSTALL FAILED.

Everything goes into the current folder; nothing is installed into the system Python:
- with uv on PATH: `uv venv .venv --python 3.11` (uv may download a Python 3.11 build) and `uv pip install`;
- without uv: uv is first installed into its own folder .venv-uv (python -m venv + pip), then used as above;
- if that fails: `python -m venv .venv` + pip, which needs this Python to be 3.11 or newer.
"""
import shutil
import subprocess
import sys
from pathlib import Path

REQ = Path(__file__).resolve().parent / "requirements.txt"
VENV = Path(".venv")
TOOLS = Path(".venv-uv")
BIN = "Scripts" if sys.platform == "win32" else "bin"


def run(*cmd):
    print("+", " ".join(map(str, cmd)), flush=True)
    return subprocess.run([str(c) for c in cmd]).returncode == 0


def uv():
    if shutil.which("uv"):
        return "uv"
    if run(sys.executable, "-m", "venv", TOOLS) and run(TOOLS / BIN / "python", "-m", "pip", "install", "-q", "uv"):
        exe = TOOLS / BIN / ("uv.exe" if sys.platform == "win32" else "uv")
        return str(exe) if exe.exists() else None
    return None


def main():
    u = uv()
    ok = bool(u) and run(u, "venv", VENV, "--python", "3.11") and \
        run(u, "pip", "install", "--python", VENV / BIN / "python", "-r", REQ)
    if not ok:
        print("uv route failed or not available: falling back to venv + pip", flush=True)
        if sys.version_info < (3, 11):
            print(f"this Python is {sys.version.split()[0]}; code-cad needs 3.11 or newer", flush=True)
        else:
            ok = run(sys.executable, "-m", "venv", "--clear", VENV) and \
                run(VENV / BIN / "python", "-m", "pip", "install", "-q", "-r", REQ)
    print("INSTALL DONE" if ok else "INSTALL FAILED", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
