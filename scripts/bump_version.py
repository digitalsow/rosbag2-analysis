"""Advance the repository version; compatibility must be confirmed separately."""
import argparse
from pathlib import Path
import re


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", choices=("patch", "minor", "major"), default="patch")
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "VERSION"
    current = path.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", current):
        parser.error("Invalid VERSION")
    numbers = list(map(int, current.split(".")))
    index = {"major": 0, "minor": 1, "patch": 2}[args.part]
    numbers[index] += 1
    numbers[index + 1:] = [0] * (2 - index)
    updated = ".".join(map(str, numbers))
    path.write_text(updated + "\n", encoding="utf-8")
    print(f"{current} -> {updated}; update release notes and explicitly review compatibility.json")


if __name__ == "__main__":
    main()
