# Excel-Ausgaben

Beide Excel-Jobs benötigen eine vorhandene Arbeitsmappe mit den erwarteten
Blättern und Headern. Eine beliebige leere `.xlsx` ersetzt diese Vorlage nicht.
Für eigene Läufe eine Arbeitskopie verwenden und deren lokalen Pfad unter
`paths.excel_path` setzen. Ohne Angabe wird `./Versuchsuebersicht.xlsx` verändert.

## Neutrale Vorlage erstellen

Nach Installation der Projektabhängigkeiten aus dem Repository-Root ausführen:

```bash
python scripts/create_excel_template.py --output var/results.xlsx --bag example --topic /gps/fix --topic /imu/data
```

Der Generator erzeugt `Message_Counts` mit den angegebenen Topic-Spalten und
`Berechnungen` für später ergänzte Kennwerte. Er enthält keine Versuchsdaten und
überschreibt keine vorhandene Datei. `--bag` und `--topic` lassen sich wiederholen;
ohne diese Optionen entstehen nur die Pflichtüberschriften.

`example` durch den Wert von `time_window.bagfolder_name` ersetzen; Topic-Namen
exakt aus den API-Metadaten übernehmen. Die Bag-Zeile wird auf beiden Blättern
angelegt. Danach in der eigenen Konfiguration `paths.excel_path: ./var/results.xlsx`
setzen. Weitere Bags ergänzt der Count-Job selbst; vor einem Kennwert-Export muss
die passende Zeile auch auf `Berechnungen` vorhanden sein.

![Excel-Datenwege: alle Cache-Bags nach Message_Counts, berechnete GNSS-Kennwerte in eine vorhandene Zeile von Berechnungen; Veröffentlichung über temporäre Datei und Austausch.](../assets/illustrations/excel-update-paths.svg)

## Message Counts schreiben

1. API und Metadaten wie im [Schnellstart](quickstart.md) vorbereiten.
2. `jobs.write_message_counts_excel: true` aktivieren. GPS-Akquisition ist dafür
   nicht erforderlich.
3. Arbeitsmappe in Excel schließen und den Lauf starten:

```bash
python scripts/main.py --config var/config.local.yaml --json
```

Der Job bearbeitet `Message_Counts` für **alle Bags des Metadatencaches**,
unabhängig von der aktuellen UI-Bag-Auswahl. Eindeutige vorhandene Zeilen werden
aktualisiert; fehlende Bags werden mit vollständigem normalisiertem Pfad
angehängt. Die Spalten der Vorlage bleiben unverändert. Waterway Studio schreibt
Zahlen für weitere Topics in der Auftragskopie auf `Message_Counts_Extra`.
Jede Zeile enthält den vollen Bag-Pfad, das Topic und die Nachrichtenzahl.
`extra_topics` und `extra_cells` dokumentieren diese Ergänzungen. Im Standalone-Betrieb
bleiben Topics ohne Vorlagenspalte unter `missing_topics` ausgewiesen.

Im Ergebnis `quality` auf `written_cells`, `created_bags`, `missing_topics` und
Mehrdeutigkeiten prüfen. Unvollständige Abdeckung erzeugt `partial`, auch wenn
die Mappe erfolgreich gespeichert wurde. Ein Wiederholungslauf legt für bereits
zugeordnete vollständige Pfade keine weiteren Bag-Zeilen an.

## Berechnete Kennwerte schreiben

`aquisition.fetch_gps_data` und `jobs.write_calculation_results_excel` aktivieren.
Ein gültiges Rohzeitfenster sowie `time_window.bagfolder_name` müssen zur
Auswertung passen. Im Standalone-Betrieb muss auf `Berechnungen` genau eine passende
Bag-Zeile vorhanden sein. Waterway Studio ergänzt fehlende Zeilen mit dem vollständigen
Katalogpfad ausschließlich in der Arbeitskopie des Auftrags. Mehrdeutige Zuordnungen
führen in beiden Fällen zum Abbruch des Exports.
Neue Kennwertspalten können ergänzt werden. Fehlende Kennwerte bleiben unbekannt.
Neue Spalten erweitern auch eine vorhandene Excel-Tabelle einschließlich ihrer
Spaltendefinitionen und Filter. Belegte Zellen oder andere Tabellen rechts daneben
verhindern diese Erweiterung; die Datei bleibt dann unverändert. Kennwertnamen
werden als Text gespeichert, auch wenn sie mit `=` beginnen.

## Zuordnung, Tabellen und Fehlerfälle

Vollständige normalisierte Pfade haben Vorrang. Ein kurzer Bag-Name funktioniert
nur bei eindeutiger Metadatenidentität; viele verschiedene `.../rosbag`-Pfade
werden nicht zusammengeführt. Mehrdeutige Zeilen/Spalten werden übersprungen.
Neue Zeilen übernehmen die Formatierung, keine Counts, Formeln oder manuellen
Angaben der vorherigen Zeile. Die zugehörige Excel-Tabelle und ihre Filter werden
erweitert. Andere Blätter wie `Uebersicht_Manuell` bleiben unberührt.
Tabellen mit Ergebniszeile oder belegten Zellen
direkt darunter werden beim Anfügen ausdrücklich abgelehnt; die Datei bleibt
dann unverändert. Es werden keine bestehenden Worksheet-Zeilen verschoben.
Die in der Vorlage verwendete Formel
`=Tabelle1[[#This Row],[Rosbag Foldername]]` wird anhand der Quelltabelle aufgelöst,
auch ohne Formelcache. Andere Formeln werden nicht ausgewertet oder verändert.
Zur Semantik siehe [Microsoft: Tabellenverweise](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oe376/bcd72180-31a3-423b-8f83-d224b2286da3).

Der Job berichtet `written_cells`, `matched_bags`, `metadata_bags`,
`created_bags` (vollständiger Pfad → neue Zeilennummer), `missing_bags`,
`ambiguous_bags`, `missing_topics`, `ambiguous_headers`,
`unresolved_rows` und `missing_counts` in `quality`. Unvollständige Abdeckung
ergibt `partial`/Exit 3 mit nutzbarem Excel-Artefakt. Ohne geschriebene Counts und
ohne neue Bag-Zeilen oder bei Speicherfehlern entsteht `failed`/Exit 1 bei
erforderlichem Job. Ein Bag kann auch angelegt werden, wenn für seine Topics
noch keine passenden Spalten existieren; fehlende Topic-Abdeckung bleibt ein
Teilresultat und die Countzellen bleiben leer. Fehlende
Counts bleiben unbekannt; vorhandene Werte werden dabei nicht durch Null ersetzt.
Die Konsole zeigt eine Zusammenfassung, Details liefert `--json`.

## Direkte Python-Aufrufe und Speichern

Der direkte Writer behält seinen booleschen Rückgabewert bei; mit
`return_report=True` liefert er einen `ExcelWriteReport`.
Mit `append_missing_bags=False` können direkte Python-Aufrufer ausdrücklich das
frühere Verhalten auf bereits vorhandene Bag-Zeilen begrenzen. Der normale
Pipeline-Aufruf erlaubt neue Zeilen standardmäßig.

Beide Writer speichern zunächst eine temporäre Datei neben dem Ziel und ersetzen es erst
nach vollständigem Schreiben. Ein gesperrtes Ziel oder fehlgeschlagener Austausch
lässt die Originaldatei bestehen.

## Jahresauswertung für Boris Kluge

Die separate Jahresauswertung prüft den Rohdatenkatalog des Jahres 2026 mit
dem Aufnahmeprofil `boris_kluge`. Sie benötigt eine Arbeitskopie der
Versuchsübersicht mit den bisherigen vier Tabellen. Die Jahresblätter sind
eine Momentaufnahme. Die normalen Excel-Jobs aktualisieren sie nicht.

1. Einen neuen lokalen Arbeitsordner unter `var/` anlegen und die unveränderte
   Ausgangsmappe als `Original.xlsx` sichern. Für jeden Katalogstand einen
   eigenen Ordner verwenden. Die Skripte verwenden fertige Downloads erneut.
2. Die eigene API-Adresse als `BASE_URL` einsetzen. Konfiguration und Index
   nacheinander abrufen. Der Index aller Topics kann bei langen Fahrten
   beträchtliche Zeit und Speicher beanspruchen. Das Heck-GNSS benötigt
   zusätzlich die vollständigen Positionsmeldungen.

```bash
python -m scripts.fetch_survey var/jahr BASE_URL --part config
python -m scripts.fetch_survey var/jahr BASE_URL --part index
python -m scripts.fetch_survey var/jahr BASE_URL --part fix
python -m scripts.boris_survey var/jahr --book var/jahr/Original.xlsx --plots var/jahr/plots
```

Alternativ lassen sich ausschließlich die zugehörigen Heck-GNSS-Rohdaten
aus Studio in einem getrennten Downloadordner sammeln. Für den Import
`python -m scripts.import_studio_fixes var/jahr DOWNLOADORDNER --since 2026-01-01T00:00:00Z`
ausführen und den letzten Auswertungsschritt wiederholen. Die Zeitgrenze
bezieht sich auf den lokalen Download. Ein bestehender Parquet-Bestand mit
Manifest lässt sich über `--archive PFAD` hinzufügen. Vollständige
Studio-Reihen im Arbeitsordner haben Vorrang.

Die Auswertung erzeugt `survey.json` und auf Wunsch drei Abbildungen. Die
Zeitprüfung zählt wiederholte Nanosekundenwerte innerhalb eines Topics je
Aufzeichnung. Geschwindigkeit wird nur für benachbarte gültige Positionen
derselben Datei mit positiven Zeitabständen beider Uhren verglichen.
Leere Zellen kennzeichnen fehlende Nachweise. Eine Übereinstimmung der
Index- und Katalogzahlen belegt die erfassten Nachrichten. Über mögliche
Verluste vor der Aufzeichnung gibt sie keine Auskunft.

### Jahresblätter ergänzen

Für diesen optionalen Schritt muss Node.js das Paket `@oai/artifact-tool`
auflösen können. Der Zusammenbau benötigt zusätzlich das Python-Paket
`lxml`. Die normale Auswertung funktioniert ohne diese beiden Werkzeuge.

```bash
node scripts/survey_workbook.mjs var/jahr
python -m scripts.assemble_survey var/jahr var/jahr/Original.xlsx var/jahr/Pruefstand.xlsx
python -m scripts.verify_survey var/jahr var/jahr/Original.xlsx var/jahr/Pruefstand.xlsx
```

Vor der Übernahme prüfen, dass sich die Ausgangsmappe zwischenzeitlich
nicht geändert hat. Für eine Aktualisierung immer von der gesicherten
Fassung ohne Jahresblätter ausgehen. Änderungen in den historischen
Blättern vorher in die Arbeitskopie übernehmen.
