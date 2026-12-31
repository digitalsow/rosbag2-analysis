"""Repository release identity; independent from payload schema versions."""
from pathlib import Path
import re

__version__ = (Path(__file__).resolve().parents[2] / "VERSION").read_text(encoding="utf-8").strip()
if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", __version__):
    raise ValueError("VERSION must contain MAJOR.MINOR.PATCH")
