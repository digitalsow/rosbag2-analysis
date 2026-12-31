"""Create a neutral workbook for the standalone pipeline, without research data."""
from pathlib import Path

import openpyxl
from openpyxl.styles import Font

from src.exports.write_results import _identity


def create_excel_template(excel_path, *, bags=(), topics=()):
    """Create Message_Counts and Berechnungen; never replace an existing file.

    Bags seed both sheets. Topics become Message_Counts columns; calculation
    columns are added by the writer. Values starting with '=' remain text.
    """
    bags = [_identity(bag) for bag in bags]
    topics = [str(topic).strip() for topic in topics]
    for label, values in (("bag", bags), ("topic", topics)):
        if any(not value or len(value) > 32_767 for value in values):
            raise ValueError(f"Empty or overlong {label} label")
        if len(values) != len(set(values)):
            raise ValueError(f"Duplicate {label} label")
    if "Rosbag Foldername" in topics:
        raise ValueError("Topic conflicts with the bag identity header")
    if len(topics) > 16_383 or len(bags) > 1_048_575:
        raise ValueError("Excel worksheet size limit exceeded")
    path = Path(excel_path)
    if path.suffix.lower() != ".xlsx":
        raise ValueError("Template output must have the .xlsx extension")
    wb = openpyxl.Workbook()
    try:
        wb.active.title = "Message_Counts"
        wb.create_sheet("Berechnungen")
        for ws in wb:
            headers = ["Rosbag Foldername", *(topics if ws.title == "Message_Counts" else [])]
            for col, header in enumerate(headers, 1):
                cell = ws.cell(1, col, header)
                cell.data_type = "s"
                cell.font = Font(bold=True)
            for row, bag in enumerate(bags, 2):
                ws.cell(row, 1, bag).data_type = "s"
            ws.freeze_panes = "B2"
            ws.column_dimensions["A"].width = 60
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            wb.save(stream)
    finally:
        wb.close()
    return path
