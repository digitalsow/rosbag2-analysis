"""Excel exports with explicit identity matching and template coverage reports."""
import json
import logging
import os
import re
import tempfile
from collections import defaultdict
from copy import copy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Any

import openpyxl
from openpyxl.utils.cell import get_column_letter, range_boundaries

logger = logging.getLogger(__name__)


@dataclass
class ExcelWriteReport:
    written_cells: int = 0
    matched_bags: int = 0
    metadata_bags: int = 0
    created_bags: dict[str, int] = field(default_factory=dict)
    missing_bags: list[str] = field(default_factory=list)
    ambiguous_bags: list[str] = field(default_factory=list)
    missing_topics: list[str] = field(default_factory=list)
    extra_topics: list[str] = field(default_factory=list)
    extra_cells: int = 0
    ambiguous_headers: list[str] = field(default_factory=list)
    unresolved_rows: list[int] = field(default_factory=list)
    missing_counts: list[str] = field(default_factory=list)
    error: str | None = None

    def __bool__(self):
        return self.error is None and (self.written_cells > 0 or bool(self.created_bags))

    @property
    def partial(self):
        return any((self.missing_bags, self.ambiguous_bags, self.missing_topics,
                    self.ambiguous_headers, self.unresolved_rows, self.missing_counts))

    def to_dict(self):
        return asdict(self)


def _identity(value: str) -> str:
    # Metadata uses server paths, potentially on a different OS from this client.
    return str(value).strip().replace("\\", "/").rstrip("/")


def _basename_rosbag_key(bag_key: str) -> str:
    return _identity(bag_key).rsplit("/", 1)[-1]


def _build_counts_by_bag(metadata: Dict[str, Any]) -> Dict[str, Dict[str, int | None]]:
    # Retain full metadata keys: many recordings have the same basename 'rosbag'.
    out = {}
    for bag_key, md in metadata.items():
        identity = _identity(bag_key)
        if not identity:
            raise ValueError("Empty bag identity in metadata")
        if identity in out:
            raise ValueError(f"Duplicate normalized bag identity: {identity}")
        topics = md.get("topics_with_message_count", []) or []
        topic_counts = {}
        for entry in topics:
            name = (entry.get("topic_metadata") or {}).get("name")
            count = entry.get("message_count")
            if name is None:
                raise ValueError(f"Missing topic identity in metadata for {identity}")
            if count is not None and (isinstance(count, bool) or int(count) != float(count) or int(count) < 0):
                raise ValueError(f"Invalid message count for {name}")
            name = str(name)
            if name in topic_counts:
                raise ValueError(f"Duplicate topic in metadata for {identity}: {name}")
            topic_counts[name] = int(count) if count is not None else None
        out[identity] = topic_counts
    return out


# Only resolve this known table-reference shape, never arbitrary Excel formulas.
# Formula caches are often absent after saving with openpyxl. The source table
# lets us recover the identity without changing the formula or requiring Excel.
_THIS_ROW = re.compile(r"^=([\w]+)\[\[#This Row\],\[([^\]]+)\]\]$", re.IGNORECASE)


def _bag_label(wb, cell):
    value = cell.value
    if value is None:
        return None
    if cell.data_type != "f":
        return _identity(value) or None
    match = _THIS_ROW.fullmatch(str(value).strip())
    if not match:
        return None
    table_name, column_name = match.groups()
    for sheet in wb:
        for table in sheet.tables.values():
            if table.name.casefold() != table_name.casefold():
                continue
            left, top, right, bottom = range_boundaries(table.ref)
            data_top = top + (table.headerRowCount or 0)
            data_bottom = bottom - (table.totalsRowCount or 0)
            if not data_top <= cell.row <= data_bottom:
                return None
            columns = [col for col in range(left, right + 1)
                       if str(sheet.cell(top, col).value).strip() == column_name]
            if len(columns) != 1:
                return None
            source = sheet.cell(cell.row, columns[0])
            # Recursive or calculated identities need Excel's evaluator; skip safely.
            if source.data_type == "f" or source.value is None:
                return None
            return _identity(source.value) or None
    return None


def _index_headers(ws, header_row):
    headers = defaultdict(list)
    for cell in ws[header_row]:
        if cell.value is not None:
            headers[str(cell.value).strip()].append(cell.column)
    return headers


def _index_bag_rows(wb, ws, column, first_data_row):
    rows, unresolved = defaultdict(list), []
    for row in range(first_data_row, ws.max_row + 1):
        cell = ws.cell(row, column)
        name = _bag_label(wb, cell)
        if name:
            rows[name].append(row)
        elif cell.value is not None:
            unresolved.append(row)
    return rows, unresolved


def _append_bag_row(ws, identity, column, header_row, first_data_row):
    """Append one identity without copying counts, formulas or manual annotations.

    Expand the target Excel table/filter so Excel displays the new records as
    table rows. Do not insert worksheet rows: that could invalidate cross-sheet
    references. Unusual layouts are rejected before the atomic workbook save.
    """
    tables = []
    for candidate in ws.tables.values():
        left, top, right, _ = range_boundaries(candidate.ref)
        if top == header_row and left <= column <= right:
            tables.append(candidate)
    if len(tables) > 1:
        raise ValueError("Multiple Excel tables cover the bag identity column")
    table = tables[0] if tables else None
    if table is not None:
        left, top, right, bottom = range_boundaries(table.ref)
        if table.totalsRowCount or table.totalsRowShown:
            raise ValueError("Cannot append bag rows to a table with a totals row; remove the totals row first")
        row = max(first_data_row, bottom + 1)
        # Never absorb footer notes or overwrite another table's cells.
        for other in ws.tables.values():
            if other is table:
                continue
            ol, ot, oright, ob = range_boundaries(other.ref)
            if ot <= row <= ob and not (oright < left or ol > right):
                raise ValueError("Another Excel table blocks new bag rows")
        if any(ws.cell(row, col).value is not None for col in range(left, right + 1)):
            raise ValueError("Nonempty cells below the Excel table block new bag rows")
    else:
        left, right = 1, ws.max_column
        row = max(first_data_row, ws.max_row + 1)
    if row > 1_048_576:
        raise ValueError("Excel worksheet row limit reached")

    # Carry formatting only. In particular, a structured reference to the manual
    # overview must not be copied: that table has no corresponding new bag row.
    if row > first_data_row:
        for col in range(left, right + 1):
            ws.cell(row, col)._style = copy(ws.cell(row - 1, col)._style)
        ws.row_dimensions[row].height = ws.row_dimensions[row - 1].height
    cell = ws.cell(row, column)
    cell.value = identity
    cell.data_type = "s"  # Keep every bag identity literal, including a leading '='.
    if table is not None:
        table.ref = f"{get_column_letter(left)}{top}:{get_column_letter(right)}{row}"
        if table.autoFilter is not None:
            table.autoFilter.ref = table.ref
    if ws.auto_filter.ref:
        fl, ft, fr, fb = range_boundaries(ws.auto_filter.ref)
        if ft == header_row and fl <= column <= fr and fb == row - 1:
            ws.auto_filter.ref = f"{get_column_letter(fl)}{ft}:{get_column_letter(fr)}{row}"
    return row


def _save_workbook(wb, path):
    # Write a complete replacement beside the target. A locked workbook or failed
    # serialization leaves the original intact instead of truncating it in place.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as stream:
            temporary = Path(stream.name)
        wb.save(temporary)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _extra_counts_sheet(wb):
    """Keep the original template columns and structured references intact."""
    name = "Message_Counts_Extra"
    if any(sheet.casefold() == name.casefold() for sheet in wb.sheetnames):
        raise ValueError(f"Cannot replace existing worksheet {name}")
    extra = wb.create_sheet(name)
    extra.append(["Rosbag Foldername", "Topic", "Message count"])
    extra.freeze_panes = "C2"
    for column, width in (("A", 60), ("B", 64), ("C", 20)):
        extra.column_dimensions[column].width = width
    return extra


def _calculation_columns(ws, headers, keys, identity_column, header_row, data_row):
    """Append literal metric headers, keeping an existing Excel table complete."""
    tables = [table for table in ws.tables.values()
              if (bounds := range_boundaries(table.ref))[1] == header_row
              and bounds[0] <= identity_column <= bounds[2]]
    if len(tables) > 1:
        raise ValueError("Multiple Excel tables cover the bag identity column")
    table = tables[0] if tables else None
    old_right = ws.max_column
    if table is not None:
        left, top, old_right, bottom = range_boundaries(table.ref)
        if not top + (table.headerRowCount or 0) <= data_row <= bottom - (table.totalsRowCount or 0):
            raise ValueError("Calculation row is outside the Excel table data range")
        if len(table.tableColumns) != old_right - left + 1:
            raise ValueError("Excel table column metadata does not match its range")
    next_column = old_right + 1
    columns = {}
    for key in keys:
        column = headers.get(key, [None])[0]
        if column is None:
            column = next_column
            next_column += 1
        elif table is not None and not left <= column <= old_right:
            raise ValueError("Existing calculation header is outside the target Excel table")
        columns[key] = column
    new_right = next_column - 1
    if new_right > 16_384:
        raise ValueError("Excel worksheet column limit reached")
    if table is not None and new_right > old_right:
        # Never absorb manual notes, formulas or another table when widening.
        if any(ws.cell(row, col).value is not None
               for row in range(top, bottom + 1)
               for col in range(old_right + 1, new_right + 1)):
            raise ValueError("Nonempty cells beside the Excel table block new calculation columns")
        for other in ws.tables.values():
            if other is table:
                continue
            ol, ot, oright, ob = range_boundaries(other.ref)
            if not (oright < left or ol > new_right or ob < top or ot > bottom):
                raise ValueError("Another Excel table blocks new calculation columns")
        names = [col.name.casefold() for col in table.tableColumns]
        names.extend(key.casefold() for key, col in columns.items() if col > old_right)
        if len(names) != len(set(names)):
            raise ValueError("Excel table headers must be unique ignoring case")
        from openpyxl.worksheet.table import TableColumn
        next_id = max(col.id for col in table.tableColumns) + 1
        for key, column in columns.items():
            if column > old_right:
                table.tableColumns.append(TableColumn(id=next_id, name=key))
                next_id += 1
        table.ref = f"{get_column_letter(left)}{top}:{get_column_letter(new_right)}{bottom}"
        if table.autoFilter is not None:
            fl, ft, _, fb = range_boundaries(table.autoFilter.ref)
            table.autoFilter.ref = f"{get_column_letter(fl)}{ft}:{get_column_letter(new_right)}{fb}"
    for key, column in columns.items():
        if column > old_right:
            ws.cell(header_row, column, key).data_type = "s"
    if new_right > old_right and ws.auto_filter.ref:
        fl, ft, fr, fb = range_boundaries(ws.auto_filter.ref)
        if ft == header_row and fl <= identity_column <= fr and fr == old_right:
            ws.auto_filter.ref = f"{get_column_letter(fl)}{ft}:{get_column_letter(new_right)}{fb}"
    return columns


def write_message_counts_to_excel(
    excel_path: str | Path,
    metadata_json_path: str | Path,
    sheet_name: str = "Message_Counts",
    rosbag_col_header: str = "Rosbag Foldername",
    header_row: int = 1,
    first_data_row: int = 2,
    *,
    return_report: bool = False,
    append_missing_bags: bool = True,
    include_extra_topics: bool = False,
) -> bool | ExcelWriteReport:
    """Update known bags and append missing bags using full metadata identities.

    Prefer exact full paths. A short name is accepted only if unique across all
    metadata. Studio can store counts without template columns on a separate
    sheet in a fresh job copy. Ambiguous matches are always skipped and reported.
    Set append_missing_bags=False to retain the existing-rows-only behavior.
    The legacy API returns bool; the pipeline requests coverage via return_report.
    """
    path = Path(excel_path)
    report = ExcelWriteReport()
    wb = None
    try:
        from src.core.metadata_cache import resolve_metadata_path
        metadata = json.loads(resolve_metadata_path(metadata_json_path).read_text(encoding="utf-8"))
        counts = _build_counts_by_bag(metadata)
        report.metadata_bags = len(counts)
        by_basename = defaultdict(list)
        for identity in counts:
            by_basename[_basename_rosbag_key(identity)].append(identity)

        wb = openpyxl.load_workbook(path)
        ws = wb[sheet_name]
        headers = _index_headers(ws, header_row)
        if len(headers[rosbag_col_header]) != 1:
            raise ValueError(f"Missing or ambiguous Excel header: {rosbag_col_header}")
        rows, report.unresolved_rows = _index_bag_rows(
            wb, ws, headers[rosbag_col_header][0], first_data_row)
        missing_topics, ambiguous_headers, extra_topics = set(), set(), set()
        extra = None
        for identity, topic_counts in counts.items():
            candidates = rows.get(identity, [])
            if not candidates:
                short_name = _basename_rosbag_key(identity)
                short_rows = rows.get(short_name, [])
                if short_rows and len(by_basename[short_name]) > 1:
                    report.ambiguous_bags.append(identity)
                    continue
                candidates = short_rows
            if len(candidates) > 1:
                report.ambiguous_bags.append(identity)
                continue
            if not candidates:
                if not append_missing_bags:
                    report.missing_bags.append(identity)
                    continue
                row = _append_bag_row(ws, identity, headers[rosbag_col_header][0],
                                      header_row, first_data_row)
                rows[identity] = candidates = [row]
                report.created_bags[identity] = row
            report.matched_bags += 1
            for topic, count in topic_counts.items():
                if count is None:
                    report.missing_counts.append(f"{identity}: {topic}")
                    continue
                columns = headers.get(topic, [])
                if not columns and include_extra_topics:
                    if extra is None:
                        extra = _extra_counts_sheet(wb)
                    if report.extra_cells >= 1_048_575 or max(len(identity), len(topic)) > 32_767:
                        raise ValueError("Excel limits exceeded for additional topic counts")
                    row = report.extra_cells + 2
                    for column, text in enumerate((identity, topic), 1):
                        extra.cell(row, column, text).data_type = "s"
                    extra.cell(row, 3, count)
                    extra_topics.add(topic)
                    report.extra_cells += 1
                    report.written_cells += 1
                elif not columns:
                    missing_topics.add(topic)
                elif len(columns) > 1 or topic == rosbag_col_header:
                    ambiguous_headers.add(topic)
                else:
                    ws.cell(candidates[0], columns[0]).value = count
                    report.written_cells += 1
        if extra is not None:
            extra.auto_filter.ref = f"A1:C{report.extra_cells + 1}"
        report.extra_topics = sorted(extra_topics)
        report.missing_topics = sorted(missing_topics)
        report.ambiguous_headers = sorted(ambiguous_headers)
        if not report:
            raise ValueError("No unambiguous message-count cells matched; workbook was not saved")
        _save_workbook(wb, path)
    except Exception as error:
        report.error = str(error)
        logger.error("Message-count Excel export failed: %s", error)
    finally:
        if wb is not None:
            wb.close()

    if report:
        log = logger.warning if report.partial else logger.info
        log("Excel message counts: wrote %d cells, matched %d/%d bags, created rows=%d; "
            "missing bags=%d, ambiguous bags=%d, missing topics=%d, "
            "ambiguous headers=%d, unresolved rows=%d, missing counts=%d",
            report.written_cells, report.matched_bags, report.metadata_bags, len(report.created_bags),
            len(report.missing_bags), len(report.ambiguous_bags), len(report.missing_topics),
            len(report.ambiguous_headers), len(report.unresolved_rows), len(report.missing_counts))
        # Full coverage detail is available in the JSON result; keep console logs short.
        logger.debug("Excel coverage: %s", report.to_dict())
    return report if return_report else bool(report)


def write_calculation_summaries_to_excel(
    excel_path: str | Path,
    calculated_scalars: Dict[str, float],
    *,
    bagfolder_name: str,
    sheet_name: str = "Calculations",
    rosbag_col_header: str = "Rosbag Foldername",
    header_row: int = 1,
    first_data_row: int = 2,
    append_missing: bool = False,
) -> bool:
    """Write scalars to one uniquely identified row; append missing result columns.

    Only private job copies may opt into creating a missing row. Ambiguous
    identities always fail and table-reference labels remain intact.
    """
    path = Path(excel_path)
    wb = None
    try:
        name = _identity(bagfolder_name)
        if not name or not calculated_scalars:
            raise ValueError("Bag identity and nonempty calculation results are required")
        wb = openpyxl.load_workbook(path)
        ws = wb[sheet_name]
        headers = _index_headers(ws, header_row)
        if len(headers[rosbag_col_header]) != 1:
            raise ValueError(f"Missing or ambiguous Excel header: {rosbag_col_header}")
        rows, _ = _index_bag_rows(wb, ws, headers[rosbag_col_header][0], first_data_row)
        # This single-run API has no global metadata index; require exact identity.
        candidates = rows.get(name, [])
        if not candidates and append_missing:
            candidates = [_append_bag_row(ws, name, headers[rosbag_col_header][0], header_row, first_data_row)]
        if len(candidates) != 1:
            raise ValueError(f"Missing or ambiguous calculation row for {name}")
        # Validate before changing cells to avoid half-populated output.
        values = {str(key).strip(): float(value) if value is not None else None
                  for key, value in calculated_scalars.items()}
        if any(not key or key == rosbag_col_header or len(headers.get(key, [])) > 1
               for key in values):
            raise ValueError("Empty, reserved or ambiguous calculation header")
        columns = _calculation_columns(ws, headers, values, headers[rosbag_col_header][0],
                                       header_row, candidates[0])
        for key, value in values.items():
            ws.cell(candidates[0], columns[key]).value = value
        _save_workbook(wb, path)
        logger.info("Excel calculation results: wrote %d cells for %s", len(values), name)
        return True
    except Exception as error:
        logger.error("Calculation Excel export failed: %s", error)
        return False
    finally:
        if wb is not None:
            wb.close()
