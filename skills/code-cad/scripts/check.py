#!/usr/bin/env python3
"""Check DXF files against a fabricator profile: python scripts/check.py DXF_OR_FOLDER [--profile NAME] [--t MM]"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from codecad.check import main  # noqa: E402

sys.exit(main())
