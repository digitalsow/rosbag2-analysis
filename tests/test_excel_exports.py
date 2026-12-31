"""Exercise real workbook reads/writes on disposable templates, never user files."""
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

import openpyxl
from openpyxl.worksheet.table import Table

from src.exports.write_results import write_message_counts_to_excel, write_calculation_summaries_to_excel
from src.exports.excel_template import create_excel_template


class ExcelExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "template.xlsx"
        self.metadata = self.root / "metadata.json"

    def workbook(self, labels, topics=("/gps",)):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Message_Counts"
        ws.append(["Rosbag Foldername", *topics])
        for label in labels:
            ws.append([label, *([999] * len(topics))])
        wb.save(self.path)
        wb.close()

    def counts(self, bags):
        self.metadata.write_text(json.dumps({key: {"topics_with_message_count": [
            {"topic_metadata": {"name": topic}, "message_count": count}
            for topic, count in counts.items()]} for key, counts in bags.items()}), encoding="utf-8")

    def report(self, **kwargs):
        return write_message_counts_to_excel(self.path, self.metadata, return_report=True, **kwargs)

    def values(self):
        wb = openpyxl.load_workbook(self.path)
        try:
            return list(wb["Message_Counts"].values)
        finally:
            wb.close()

    def test_extra_counts_keep_distinct_paths_and_literal_topics_without_editing_headers(self):
        self.workbook([])
        self.counts({"/a/rosbag": {"/gps": 2, "/extra": 0}, "/b/rosbag": {"/extra": 42, "=1+2": 1}})
        report = self.report(include_extra_topics=True)
        self.assertTrue(report)
        self.assertFalse(report.partial)
        self.assertEqual((report.matched_bags, report.written_cells, report.extra_cells), (2, 4, 3))
        self.assertEqual(report.extra_topics, ["/extra", "=1+2"])
        self.assertEqual(self.values()[0], ("Rosbag Foldername", "/gps"))
        wb = openpyxl.load_workbook(self.path)
        try:
            sheet = wb["Message_Counts_Extra"]
            self.assertEqual(list(sheet.values)[1:], [("/a/rosbag", "/extra", 0), ("/b/rosbag", "/extra", 42),
                                                      ("/b/rosbag", "=1+2", 1)])
            self.assertEqual(sheet["B4"].data_type, "s")
            self.assertEqual(sheet.auto_filter.ref, "A1:C4")
        finally:
            wb.close()
        saved = self.path.read_bytes()
        self.assertFalse(self.report(include_extra_topics=True))
        self.assertEqual(self.path.read_bytes(), saved)

    def test_extra_counts_do_not_fabricate_unknown_counts(self):
        self.workbook(["known"])
        self.counts({"/a/known": {"/new": 5, "/unknown": None}})
        report = self.report(include_extra_topics=True)
        self.assertTrue(report.partial)
        self.assertEqual(report.missing_counts, ["/a/known: /unknown"])
        self.assertEqual(report.extra_cells, 1)

    def test_exact_paths_distinguish_same_basename_and_accept_unique_short_names(self):
        self.workbook(["/recordings/a/rosbag", "/recordings/b/rosbag", "unique"])
        self.counts({"/recordings/a/rosbag": {"/gps": 1},
                     "/recordings/b/rosbag": {"/gps": 2}, "/recordings/unique": {"/gps": 3}})
        report = self.report()
        self.assertTrue(report)
        self.assertFalse(report.partial)
        self.assertEqual(report.metadata_bags, 3)
        self.assertEqual([row[1] for row in self.values()[1:]], [1, 2, 3])

    def test_ambiguous_short_name_never_overwrites_and_is_reported_as_partial(self):
        self.workbook(["rosbag", "unique"])
        self.counts({"/a/rosbag": {"/gps": 1}, "/b/rosbag": {"/gps": 2},
                     "/unique": {"/gps": 3}})
        report = self.report()
        self.assertTrue(report.partial)
        self.assertEqual(report.ambiguous_bags, ["/a/rosbag", "/b/rosbag"])
        self.assertEqual([row[1] for row in self.values()[1:]], [999, 3])

    def test_duplicate_rows_and_headers_are_not_silently_resolved(self):
        self.workbook(["bag", "bag", "other"], topics=("/gps", "/gps", "/imu"))
        self.counts({"/bag": {"/gps": 1, "/imu": 2}, "/other": {"/gps": 3, "/imu": 4}})
        report = self.report()
        self.assertEqual(report.ambiguous_bags, ["/bag"])
        self.assertEqual(report.ambiguous_headers, ["/gps"])
        self.assertEqual(self.values()[-1], ("other", 999, 999, 4))

    def test_table_reference_without_cached_value_resolves_and_formula_survives(self):
        formula = "=Tabelle1[[#This Row],[Rosbag Foldername]]"
        self.workbook([formula])
        wb = openpyxl.load_workbook(self.path)
        source = wb.create_sheet("Source")
        source.append(["Rosbag Foldername"])
        source.append(["bag"])
        source.add_table(Table(displayName="Tabelle1", ref="A1:A2"))
        wb.save(self.path)
        wb.close()
        self.counts({"/data/bag": {"/gps": 42}})
        report = self.report()
        self.assertFalse(report.partial)
        self.assertEqual(self.values()[1], (formula, 42))

    def test_unsupported_formula_and_missing_topics_are_reported_without_new_columns(self):
        self.workbook(["bag", '=CONCAT("ba","g")'])
        self.counts({"/bag": {"/gps": 0, "/new": 123}, "/missing": {"/gps": 6}})
        report = self.report(append_missing_bags=False)
        self.assertTrue(report.partial)
        self.assertEqual(report.missing_topics, ["/new"])
        self.assertEqual(report.missing_bags, ["/missing"])
        self.assertEqual(report.unresolved_rows, [3])
        self.assertEqual(self.values()[1], ("bag", 0))
        self.assertEqual(len(self.values()[0]), 2)
        json.dumps(report.to_dict(), allow_nan=False)

    def test_no_match_and_failed_replacement_leave_original_bytes_intact(self):
        self.workbook(["bag"])
        before = self.path.read_bytes()
        self.counts({"/different": {"/gps": 1}})
        self.assertFalse(self.report(append_missing_bags=False))
        self.assertEqual(self.path.read_bytes(), before)
        self.counts({"/bag": {"/gps": 1}})
        with patch("src.exports.write_results.os.replace", side_effect=PermissionError("locked")):
            self.assertFalse(self.report())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["metadata.json", "template.xlsx"])

    def test_missing_bags_are_appended_with_full_paths_and_repeat_run_updates_same_rows(self):
        self.workbook(["known"])
        self.counts({"/data/known": {"/gps": 1}, "/a/rosbag": {"/gps": 2}, "/b/rosbag": {"/gps": 3}})
        report = self.report()
        self.assertTrue(report)
        self.assertFalse(report.partial)
        self.assertEqual(report.created_bags, {"/a/rosbag": 3, "/b/rosbag": 4})
        self.assertEqual(report.matched_bags, 3)
        self.assertEqual(self.values()[2:], [("/a/rosbag", 2), ("/b/rosbag", 3)])
        repeated = self.report()
        self.assertEqual(repeated.created_bags, {})
        self.assertEqual(len(self.values()), 4)

    def test_appended_table_rows_extend_filter_copy_style_but_not_formulas_or_counts(self):
        from openpyxl.styles import Font
        self.workbook(["known"], topics=("/gps", "/imu", "note"))
        wb = openpyxl.load_workbook(self.path)
        ws = wb["Message_Counts"]
        ws["B2"].font = Font(bold=True, color="FF0000")
        ws["C2"] = 12345
        ws["D2"] = '=Source!A2'
        ws.add_table(Table(displayName="Counts", ref="A1:D2"))
        ws.auto_filter.ref = "A1:D2"
        source = wb.create_sheet("Source")
        source["A2"] = "manual annotation"
        wb.save(self.path)
        wb.close()
        self.counts({"/new": {"/gps": 42}})
        report = self.report()
        self.assertFalse(report.partial)
        self.assertEqual(report.created_bags, {"/new": 3})
        wb = openpyxl.load_workbook(self.path)
        self.addCleanup(wb.close)
        ws = wb["Message_Counts"]
        self.assertEqual(tuple(cell.value for cell in ws[3]), ("/new", 42, None, None))
        self.assertEqual(ws.tables["Counts"].ref, "A1:D3")
        self.assertEqual(ws.tables["Counts"].autoFilter.ref, "A1:D3")
        self.assertEqual(ws.auto_filter.ref, "A1:D3")
        self.assertTrue(ws["B3"].font.bold)
        self.assertEqual(ws["D2"].value, '=Source!A2')
        self.assertEqual(wb["Source"]["A2"].value, "manual annotation")

    def test_header_only_sheet_accepts_new_identity_even_without_known_topic_columns(self):
        self.workbook([])
        self.counts({"/new": {"/unknown": 5}})
        report = self.report()
        self.assertTrue(report)
        self.assertTrue(report.partial)
        self.assertEqual(report.written_cells, 0)
        self.assertEqual(self.values()[1], ("/new", None))
        self.assertEqual(report.missing_topics, ["/unknown"])

    def test_identity_starting_with_equals_is_stored_as_text(self):
        self.workbook([])
        self.counts({"=1+1": {"/gps": 3}})
        self.assertTrue(self.report())
        wb = openpyxl.load_workbook(self.path)
        self.addCleanup(wb.close)
        self.assertEqual(wb["Message_Counts"]["A2"].data_type, "s")

    def test_footer_and_totals_table_are_rejected_without_changing_workbook(self):
        for totals in (False, True):
            with self.subTest(totals=totals):
                self.workbook(["known"])
                wb = openpyxl.load_workbook(self.path)
                ws = wb["Message_Counts"]
                ws.add_table(Table(displayName="Counts", ref="A1:B2", totalsRowShown=totals))
                if not totals:
                    ws["A3"] = "manual footer"
                wb.save(self.path)
                wb.close()
                before = self.path.read_bytes()
                self.counts({"/new": {"/gps": 1}})
                self.assertFalse(self.report())
                self.assertEqual(self.path.read_bytes(), before)

    def test_unknown_count_does_not_become_zero_or_unqualified_success(self):
        self.workbook(["bag"], topics=("/gps", "/imu"))
        self.counts({"/bag": {"/gps": None, "/imu": 0}})
        report = self.report()
        self.assertTrue(report.partial)
        self.assertEqual(report.missing_counts, ["/bag: /gps"])
        self.assertEqual(self.values()[1], ("bag", 999, 0))

    def test_calculations_reject_missing_or_duplicate_rows_and_append_results(self):
        for labels in (["other"], ["bag", "bag"], ["bag"]):
            with self.subTest(labels=labels):
                self.workbook(labels)
                before = self.path.read_bytes()
                ok = write_calculation_summaries_to_excel(self.path, {"distance": 3.5},
                    bagfolder_name="bag", sheet_name="Message_Counts")
                self.assertEqual(ok, labels == ["bag"])
                if not ok:
                    self.assertEqual(self.path.read_bytes(), before)
                else:
                    self.assertEqual(self.values()[1], ("bag", 999, 3.5))

    def test_new_calculation_columns_extend_offset_table_metadata_and_filters(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Measurements"
        ws.append(["Unrelated note"])
        ws["B3"], ws["C3"] = "Record", "existing"
        ws["B4"], ws["B5"] = "bag", "other"
        ws["C5"] = "=1+2"
        ws.add_table(Table(displayName="Results", ref="B3:C5"))
        ws.auto_filter.ref = "B3:C5"
        wb.save(self.path)
        wb.close()
        for metrics in ({"distance": 3.5, "=1+1": 5}, {"distance": 4, "speed": 2}):
            self.assertTrue(write_calculation_summaries_to_excel(
                self.path, metrics, bagfolder_name="bag", sheet_name="Measurements",
                rosbag_col_header="Record", header_row=3, first_data_row=4))
        wb = openpyxl.load_workbook(self.path)
        self.addCleanup(wb.close)
        ws = wb["Measurements"]
        table = ws.tables["Results"]
        self.assertEqual(table.ref, "B3:F5")
        self.assertEqual(table.autoFilter.ref, "B3:F5")
        self.assertEqual(ws.auto_filter.ref, "B3:F5")
        self.assertEqual([col.name for col in table.tableColumns],
                         ["Record", "existing", "distance", "=1+1", "speed"])
        self.assertEqual(len({col.id for col in table.tableColumns}), 5)
        self.assertEqual(tuple(ws.cell(4, col).value for col in range(4, 7)), (4, 5, 2))
        self.assertEqual(ws["E3"].data_type, "s")
        self.assertEqual(ws["C5"].value, "=1+2")
        self.assertEqual(ws["A1"].value, "Unrelated note")

    def test_calculation_header_starting_with_equals_is_literal_without_table(self):
        self.workbook(["bag"])
        self.assertTrue(write_calculation_summaries_to_excel(
            self.path, {"=1+1": 5}, bagfolder_name="bag", sheet_name="Message_Counts"))
        wb = openpyxl.load_workbook(self.path)
        self.addCleanup(wb.close)
        self.assertEqual(wb["Message_Counts"]["C1"].value, "=1+1")
        self.assertEqual(wb["Message_Counts"]["C1"].data_type, "s")
        self.assertEqual(wb["Message_Counts"]["C2"].value, 5)

    def test_blocked_table_expansion_preserves_workbook(self):
        for blocker in ("manual note", "other table", "duplicate header"):
            with self.subTest(blocker=blocker):
                self.workbook(["bag"])
                wb = openpyxl.load_workbook(self.path)
                ws = wb["Message_Counts"]
                ws.add_table(Table(displayName="Results", ref="A1:B2"))
                if blocker == "manual note":
                    ws["C2"] = "keep this note"
                elif blocker == "other table":
                    ws["D1"], ws["D2"] = "Other", "keep this value"
                    ws.add_table(Table(displayName="Other", ref="D1:D2"))
                wb.save(self.path)
                wb.close()
                before = self.path.read_bytes()
                metrics = {"distance": 3, "speed": 4} if blocker != "duplicate header" else {"/GPS": 3}
                self.assertFalse(write_calculation_summaries_to_excel(
                    self.path, metrics, bagfolder_name="bag", sheet_name="Message_Counts"))
                self.assertEqual(self.path.read_bytes(), before)

    def test_generated_template_supports_both_standalone_writers(self):
        create_excel_template(self.path, bags=["bag"], topics=["/gps"])
        self.counts({"/data/bag": {"/gps": 42}})
        report = self.report()
        self.assertTrue(report)
        self.assertFalse(report.partial)
        self.assertTrue(write_calculation_summaries_to_excel(
            self.path, {"distance": 3.5}, bagfolder_name="bag", sheet_name="Berechnungen"))
        wb = openpyxl.load_workbook(self.path)
        self.addCleanup(wb.close)
        self.assertEqual(wb.sheetnames, ["Message_Counts", "Berechnungen"])
        self.assertEqual(wb["Message_Counts"]["B2"].value, 42)
        self.assertEqual(wb["Berechnungen"]["B2"].value, 3.5)

    def test_template_cli_and_refusal_to_overwrite(self):
        script = Path(__file__).resolve().parents[1] / "scripts/create_excel_template.py"
        command = [sys.executable, "-B", str(script), "--bag", "=1+1", "--topic", "=2+2"]
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = self.root / "var/results.xlsx"
        wb = openpyxl.load_workbook(path)
        self.assertEqual(wb["Message_Counts"]["B1"].data_type, "s")
        self.assertEqual(wb["Message_Counts"]["A2"].data_type, "s")
        self.assertEqual(wb["Berechnungen"]["A2"].value, "=1+1")
        wb.close()
        before = path.read_bytes()
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(path.read_bytes(), before)

    def test_empty_template_and_invalid_labels(self):
        create_excel_template(self.path)
        wb = openpyxl.load_workbook(self.path)
        self.assertEqual([ws["A1"].value for ws in wb], ["Rosbag Foldername"] * 2)
        self.assertEqual([ws.max_row for ws in wb], [1, 1])
        wb.close()
        invalid_path = self.root / "invalid.xlsx"
        for arguments in ({"bags": [" "]}, {"bags": ["/bag/", "/bag"]},
                          {"topics": ["/gps", "/gps"]}, {"topics": ["Rosbag Foldername"]}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                create_excel_template(invalid_path, **arguments)
            self.assertFalse(invalid_path.exists())


if __name__ == "__main__":
    unittest.main()
