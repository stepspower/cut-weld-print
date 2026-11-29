"""Data files (materials, profiles, thickness tolerances): from the house folder if it has the file, else from the
skill's assets."""
from __future__ import annotations

import pathlib
import tomllib

SKILL = pathlib.Path(__file__).resolve().parents[2]
ASSETS = SKILL / "assets"


def load_toml(name, house=None):
    for base in ([pathlib.Path(house)] if house else []) + [ASSETS]:
        p = base / name
        if p.exists():
            return tomllib.loads(p.read_text(encoding="utf-8")), p
    raise FileNotFoundError(f"{name} not found in {house or ''} or {ASSETS}")


def load_profile(name, house=None):
    """A profile by name (file stem in profiles/) or by path to a .toml file."""
    p = pathlib.Path(name)
    if p.suffix == ".toml" and p.exists():
        return tomllib.loads(p.read_text(encoding="utf-8")), p
    try:
        return load_toml(f"profiles/{name}.toml", house)
    except FileNotFoundError:
        have = sorted({q.stem for base in ([pathlib.Path(house) / "profiles"] if house else []) + [ASSETS / "profiles"]
                       if base.exists() for q in base.glob("*.toml")})
        raise SystemExit(f"profile {name!r} not found; available: {', '.join(have)} (or give a path to a .toml)")
