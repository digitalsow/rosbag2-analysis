"""Create a neutral Excel workbook for standalone count and calculation jobs."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.exports.excel_template import create_excel_template


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("var/results.xlsx"),
                        help="New .xlsx path (default: var/results.xlsx); existing files are refused")
    parser.add_argument("--bag", action="append", default=[],
                        help="Bag identity for both sheets; repeat for more bags")
    parser.add_argument("--topic", action="append", default=[],
                        help="Exact topic name for a message-count column; repeat for more topics")
    args = parser.parse_args(argv)
    try:
        output = create_excel_template(args.output, bags=args.bag, topics=args.topic)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Cannot create Excel template: {error}\n")
    print(f"Created Excel template: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
