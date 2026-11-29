#!/usr/bin/env python3
"""Build a part and all its outputs: python scripts/make.py path/to/part.py [--out DIR] [--house DIR]"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from codecad.make import main  # noqa: E402

sys.exit(main())
