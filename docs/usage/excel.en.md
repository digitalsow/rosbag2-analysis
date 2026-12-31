---
translation_of: docs/usage/excel.md
translation_source_sha256: 103198c479c3a2531e3ecded36d48e76ae9cfaba0ccdd77112dc9166f38cd6b8
---

# Excel outputs {#excel-ausgaben}

Both Excel jobs require an existing workbook with the expected worksheets
and headers. An arbitrary empty `.xlsx` is not a substitute for this template.
Use a working copy for your own runs and set its local path under
`paths.excel_path`. If omitted, `./Versuchsuebersicht.xlsx` is modified.

## Create a neutral template {#neutrale-vorlage-erstellen}

After installing the project dependencies, run from the repository root:

```bash
python scripts/create_excel_template.py --output var/results.xlsx --bag example --topic /gps/fix --topic /imu/data
```

The generator creates `Message_Counts` with the supplied topic columns and
`Berechnungen` for metrics added later. It contains no experimental data and
refuses to overwrite existing files. Repeat `--bag` and `--topic` as needed;
without these options, only the required headers are created.

Replace `example` with the value of `time_window.bagfolder_name`; copy topic names
exactly from the API metadata. The bag row is added to both sheets. Then set
`paths.excel_path: ./var/results.xlsx` in your own configuration. The count job
adds further bags itself; before exporting metrics, the matching row must also
exist in `Berechnungen`.

![Excel data paths: all cached bags to Message_Counts, calculated GNSS metrics to an existing Berechnungen row; publication through a temporary file and replacement.](../assets/illustrations/excel-update-paths.svg)

## Write message counts {#message-counts-schreiben}

1. Prepare the API and metadata as in the [quickstart](quickstart.en.md).
2. Enable `jobs.write_message_counts_excel: true`. GPS acquisition is not
   required for this.
3. Close the workbook in Excel and start the run:

```bash
python scripts/main.py --config var/config.local.yaml --json
```

The job processes `Message_Counts` for **all bags in the metadata cache**,
regardless of the current UI bag selection. Unambiguous existing rows are
updated; missing bags are appended with their full normalized path.
The template columns stay intact. In the job copy Waterway Studio writes
additional counts to `Message_Counts_Extra`, with one row per full bag path,
topic and message count. The report lists them under `extra_topics` and
`extra_cells`. Standalone runs report unmatched topics under `missing_topics`.

In the result's `quality`, check `written_cells`, `created_bags`,
`missing_topics` and ambiguities. Incomplete coverage produces `partial`
even when the workbook was saved successfully. A repeat run does not add
further bag rows for full paths already assigned.

## Write calculated metrics {#berechnete-kennwerte-schreiben}

Enable `aquisition.fetch_gps_data` and `jobs.write_calculation_results_excel`.
A valid raw time window and `time_window.bagfolder_name` must match the
analysis. Standalone runs require exactly one matching bag row in `Berechnungen`.
Waterway Studio adds a missing row using the full catalog path only in the job's
private workbook copy. Ambiguous matches stop the export in both cases.
New metric columns may be added.
Missing metrics remain unknown.
New columns also extend an existing Excel table, including its column definitions
and filters. Occupied cells or other tables to its right block this expansion;
the file then remains unchanged. Metric names are stored as text, even when they
start with `=`.

## Assignment, tables and error cases {#zuordnung-tabellen-und-fehlerfalle}

Full normalized paths take precedence. A short bag name works only with
unambiguous metadata identity; different `.../rosbag` paths are not merged.
Ambiguous rows/columns are skipped. New rows inherit formatting, not counts,
formulas or manual entries from the previous row. The associated Excel table
and its filters are extended. Other worksheets such as
`Uebersicht_Manuell` remain unchanged. Tables with a totals
row or occupied cells directly below them are explicitly rejected when
appending; the file then remains unchanged. Existing worksheet rows are not
shifted. The template's formula
`=Tabelle1[[#This Row],[Rosbag Foldername]]` is resolved using the source
table, even without a formula cache. Other formulas are neither evaluated
nor changed. For the semantics, see
[Microsoft: table references](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oe376/bcd72180-31a3-423b-8f83-d224b2286da3).

The job reports `written_cells`, `matched_bags`, `metadata_bags`,
`created_bags` (full path → new row number), `missing_bags`,
`ambiguous_bags`, `missing_topics`, `ambiguous_headers`, `unresolved_rows`
and `missing_counts` in `quality`. Incomplete coverage yields `partial`/exit
3 with a usable Excel artifact. No written counts and no new bag rows, or
a save failure, produces `failed`/exit 1 for a required job. A bag can be
added even when matching columns do not yet exist for its topics; missing
topic coverage remains a partial result and count cells remain empty.
Missing counts remain unknown; existing values are not replaced with zero.
The console shows a summary; `--json` provides details.

## Direct Python calls and saving {#direkte-python-aufrufe-und-speichern}

The direct writer retains its Boolean return value; with
`return_report=True`, it returns an `ExcelWriteReport`.
With `append_missing_bags=False`, direct Python callers can explicitly
limit writing to existing bag rows, retaining the former behaviour. The normal pipeline
invocation allows new rows by default.

Both writers first save a temporary file next to the destination and replace
it only after writing is complete. A locked destination or failed replacement
preserves the original file.

## Annual survey for Boris Kluge {#jahresauswertung-fur-boris-kluge}

The separate survey selects 2026 raw recordings using the `boris_kluge`
recording profile. Start from a copy of the original four-sheet survey
workbook. Annual sheets are a snapshot. The regular Excel jobs do not
refresh them.

1. Create a fresh local workspace under `var/` for each catalog snapshot.
   Back up the unchanged workbook there as `Original.xlsx`. Downloads
   already present in the workspace are reused.
2. Replace `BASE_URL` with the API address. Fetch the configuration and
   index sequentially. An all-topic index may take substantial time and
   space. The stern GNSS analysis also needs full position messages.

```bash
python -m scripts.fetch_survey var/jahr BASE_URL --part config
python -m scripts.fetch_survey var/jahr BASE_URL --part index
python -m scripts.fetch_survey var/jahr BASE_URL --part fix
python -m scripts.boris_survey var/jahr --book var/jahr/Original.xlsx --plots var/jahr/plots
```

Alternatively, collect only the matching raw stern GNSS tables from Studio
in a separate folder. Run
`python -m scripts.import_studio_fixes var/jahr DOWNLOAD_FOLDER --since 2026-01-01T00:00:00Z`
and repeat the analysis. The cutoff applies to local download times.
Use `--archive PATH` for a Parquet archive with a manifest. Complete
Studio series in the workspace take precedence.

The survey writes `survey.json` and optionally three figures. It counts
repeated nanosecond values per topic and recording. Speed comparisons use
adjacent valid positions in the same file with positive intervals on both
clocks. Blank cells indicate unavailable evidence. Agreement between the
index and catalog describes the recorded messages. Losses before recording
cannot be assessed from these counts.

### Add annual sheets {#jahresblatter-erganzen}

This optional step requires Node.js with `@oai/artifact-tool` and Python
with `lxml` for assembly. Regular analysis does not need these tools.

```bash
node scripts/survey_workbook.mjs var/jahr
python -m scripts.assemble_survey var/jahr var/jahr/Original.xlsx var/jahr/Pruefstand.xlsx
python -m scripts.verify_survey var/jahr var/jahr/Original.xlsx var/jahr/Pruefstand.xlsx
```

Check for concurrent edits before replacing a live workbook. To refresh,
start from the backup without annual sheets and reconcile edits to the
historical sheets first.
