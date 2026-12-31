# Auswertung mit post_processing_raw_data reproduzieren

Öffentlicher Quellcode ermöglicht Prüfung. Für ein numerisches Ergebnis werden
zusätzlich passende Eingaben, Umgebung, Konfiguration und Abnahmekriterien
benötigt. Synthetische Tests und ein Repository allein sind kein offener nativer
maritimer Benchmark.

## Versuche des eingereichten Post-Processing-Manuskripts

*Multisensor Data Post-Processing for Maritime Robotics on Inland Waterways*
beschreibt den Client `post_processing_raw_data` 0.2.0 (Export `rosbag2-analysis`).
Der Datenzugriff läuft über `db3_rest_api` 0.1.2 (Export `rosbag2-api`).
Die hier beschriebenen Skripte prüfen die Ergebnisse der Einreichung mit den
jeweils passenden Eingaben. Sie setzen keine laufende API voraus.

Im Client-Stamm mit Headless- und Testabhängigkeiten und ohne `-O` arbeiten.
`python -m pytest tests` prüft mit synthetischen Beispielen unter anderem
Zeitstempel, Abdeckung, GNSS-Bewegung und die Auswahl der Sensorpaare.
Die folgenden Befehle brauchen gesondert zugängliche Projektdaten.

```bash
python -m scripts.paper.repetitions SURVEY EARLY REPEATS_CSV
python -m scripts.paper.inventory BOOK REPEATS_CSV RUN
python -m scripts.paper.storage RUN COUNTS_JSON LAYOUTS_JSON --indices SURVEY
python -m scripts.paper.trial RUN SURVEY RAW B06_PARQUET B29_PARQUET WORLD BOXES_CSV
python -m scripts.paper.plots RUN --world WORLD
python -m scripts.paper.overlay RAW R03_YAML
```

- **Tabellen I und II.** `SURVEY` enthält `survey.json`, Topic-Indizes,
  Konfigurationen und Heckpositionen. `EARLY` enthält die übrigen Parquet-Dateien.
  `BOOK` ist die Versuchsübersicht im Studienformat. Neue Pfade für `REPEATS_CSV`
  und `RUN` wählen. Die B-Kennungen bezeichnen Verzeichnisse. Von 34 Verzeichnissen
  mit 47 MCAP-Dateien haben 32 bestätigte Größen und 31 auswertbare Heckspuren.
  Aktiv, gelistet ohne Meldungen und nicht gelistet bleiben getrennt.
- **Strecke und Speicher.** `scripts.fetch_survey` und `scripts.boris_survey`
  dienen der Beschaffung und Tabellenbildung. Für die Strecke je Abschnitt
  den ersten gültigen Fix jeder belegten UTC-Sekunde und den Endpunkt wählen.
  Ungültige Fixes, Dateiwechsel und Lücken über einer Sekunde trennen Abschnitte.
  Dies unterscheidet sich von `gnss.sample_every`. `COUNTS_JSON` und `LAYOUTS_JSON`
  stehen für `camera_inventory.json` und `payload_meta.json`. 24 Stichproben
  bei 10, 50 und 90 Prozent erlauben eine Hochrechnung der RGB-Nutzdaten.
  Die geschätzten 12,09 GB/min beschreiben keinen gemessenen Anteil der MCAP-Dateien.
  `python -m scripts.paper.camera_samples SURVEY NEW_DIR` ermittelt die
  Kanalzahlen und wählt die 24 Referenzen offline. Nur mit `--base-url URL`
  ruft das Skript die zugehörigen Bildnachrichten ab und speichert zusätzlich
  die Formate und Prüfsummen. Die Bilddaten selbst bleiben im Arbeitsspeicher.
- **Abb. 1 und 4.** `RAW` enthält archivierte Antworten, `WORLD` den Kartenbezug
  und Wasserflächen. Der Kartenausschnitt nutzt drei Scans und einen aus der
  Heckspur über ±5 s geschätzten Kurs. `B06_PARQUET` und `B29_PARQUET` enthalten
  die Heckpositionen für Auslaufversuch und Kanalfahrt. 5.623 Positionen ergeben
  5.622 Geschwindigkeitswerte. 729 Markierungen gehen der Interpolation auf
  50 Hz und dem quadratischen Savitzky-Golay-Filter mit 151 Werten voraus.
- **Abb. 2 und 3.** Modell, Foto, Trainingsdaten, Gewichte, Projektdetektor,
  Kalibrierdateien und Kalibrierverfahren sind ausgeschlossen. Die
  [Detektorschnittstelle](../usage/camera.md#detector-plugin) ermöglicht
  eigene Vorhersagen. `BOXES_CSV` enthält
  schon berechnete Detektionen für 28 Bilder aus 14 Fenstern. Die vier
  zusätzlichen Paare verwenden gegenseitig nächste Headerzeiten innerhalb
  von 25 ms für Steuerbordkamera und Front-LiDAR. `R03_YAML` ist die passende
  Kalibrierung. Die Geometrieprüfung vergleicht 3.807 projizierte Punkte
  unabhängig von der Inferenz. Bei LiDAR-Zeit minus Kamerazeit ergeben sich
  +1,86 ms nach Header und +183,88 ms nach Recorder.

Die optionale Excel-Erstellung benötigt eine Ausgangsmappe mit den ursprünglichen
Tabellen, Node.js mit `@oai/artifact-tool` für `scripts/survey_workbook.mjs`
und lxml für `scripts.assemble_survey`. `scripts.verify_survey` kontrolliert
den Zusammenbau. Die Arbeitsmappe und diese Node-Bibliothek werden nicht verteilt.

### Abgleich mit der API-Studie

```bash
python -m scripts.check_boris_retrieval RAW SURVEY
python -m scripts.check_boris_pairing RAW
python -m scripts.check_boris_integrity verify RAW SURVEY BASELINE --anchors ANCHORS_JSON
python -m scripts.check_boris_browser RAW TIMES_HTML
python -m scripts.check_boris_selection RAW SELECTION_HTML
```

`BASELINE` und `ANCHORS_JSON` bezeichnen die separat gesicherte Referenz und
deren vertrauenswürdige Prüfsummen. Eine neue Referenz lässt sich mit
`python -m scripts.check_boris_integrity freeze RAW SURVEY NEW_BASELINE` anlegen.
Die HTML-Dateien lokal halten, besonders `SELECTION_HTML` enthält Messdaten.
Der Vergleich von 133 JPEGs und 17 Scans prüft den Abruf. Bei der Zeitzuordnung
auf derselben Seite sind 77 von 97 Bildern auf beiden Zeitachsen eindeutig und
beidseitig von Scans umgeben. 25 davon wechseln den zugeordneten Scan.
Diese Regel gilt nicht für die Projektion in Abb. 3.
Der [API-Leitfaden](https://github.com/digitalsow/rosbag2-api/blob/main/docs/research/reproducibility.md)
beschreibt den Speichervergleich und den Loopback-Benchmark.

## Software und Umgebung erfassen

Den eigenständigen Erfasser mit ausschließlich Standardbibliothek **mit dem
Interpreter des Experiments** im Root jedes Repositories ausführen:

```bash
python -B tools/capture_environment.py --output var/reproduction/run-001 --python-runtimes --feature analysis --feature docs --feature tests
```

Für die API `--feature api --feature tests --feature schema-validation` statt
`--feature analysis` verwenden. Optionale Profile sind `desktop`, `yolo`, `laz`
und `mcap-compression`; `--feature` für tatsächlich verwendete Funktionen
wiederholen. Der Schalter erfasst installierte Paketmetadaten, installiert und
aktiviert aber keine Funktion. `--python-runtimes` importiert Zahlen-/Bildbibliotheken
ohne Viewer, Gewichte oder Inferenz und hält geladene Versionen sowie Hashes
fest, einschließlich verfügbarer OpenCV-/Arrow-Binärdateien.

Im neuen Zielordner entstehen `environment.json` (`research-environment.v1`) und
`python-packages.txt`. Vorhandene Aufzeichnungen werden nicht überschrieben.
Erfasst werden Interpreter, OS-/CPU-Architektur, alle sichtbaren Python-Paketversionen,
ausgewählte und fehlende optionale Abhängigkeiten, Commit/Änderungsstand,
Requirements-/Quellhashes und Decoderherkunft. Direkte Quell-URLs und Pfade,
Umgebungsvariablenwerte, Hostnamen, GPU-Seriennummern und Credentials fehlen.
Direkt-/Editable-Abhängigkeiten und widersprüchliche Paketmetadaten bleiben
erkennbar und werden nicht in scheinbar portable Pins umgewandelt.

### Native ROS-Umgebung und Modellhardware

In der tatsächlichen API-Runtime nach dem Laden von ROS Jazzy und generierten Interfaces:

```bash
source /opt/ros/jazzy/setup.bash
source /opt/rosbag-interfaces/setup.bash
python3 -B tools/capture_environment.py --output var/reproduction/api-run-001 --feature api --python-runtimes --ros --images var/reproduction/images.json
```

`--ros` erfasst gesourcte Distribution, installierte package.xml-Versionen/-Hashes
von Readern, SQLite3-/MCAP-Plugins und Nachrichtenpaketen, registrierte Reader
sowie verfügbare Debian-ROS-Paketversionen. Geprüfte Quellschemas und exakte
Commits von `imp_bridge` / `anemometer_msg` stammen aus `interfaces/provenance.json`;
abweichende Schemahashes stoppen die Erfassung. Ein geladener Reader ist kein
nativer Bagtest. Ein installiertes package.xml belegt allein keinen Quellcommit
einer Binärdatei. Native Tests und Image-/Build-Provenienz sind eigene Nachweise.

Bei GPU-/Modellergebnissen im selben Container und derselben Gerätezuweisung
wie das Ergebnis zusätzlich `--feature yolo --gpu` verwenden. Das importiert
ausdrücklich PyTorch und fragt `nvidia-smi` ab: GPU-Namen/VRAM, Treiber,
Torch-/CUDA-/HIP-/cuDNN-Versionen, sichtbare CUDA-Geräte, Compute Capability und
Einstellung deterministischer Algorithmen. Training und Modellinferenz starten
nicht. Modellhash, Geräteauswahl, Präzision, Seeds und numerische Abnahmekriterien
gehören zusätzlich zum konkreten Experiment.
Die optionalen YOLO-Requirements wählen CPU-Wheels; GPU-Training verwendet eine
andere Umgebung und benötigt einen eigenen Umgebungsnachweis.

### Image-Nachweise mit laufenden Containern verbinden

Der Erfasser greift auf keine Container-Engine zu. Auf dem Linux-Host des bereits
laufenden Experiments die Beispielnamen durch tatsächliche Container ersetzen.
Der folgende Block liest ausschließlich Imagekennungen, keine Container-
Umgebungsvariablen, Mounts oder Logs; er startet, baut und pullt nichts:

```bash
mkdir -p var/reproduction
python3 - var/reproduction/images.json api=my_running_api <<'PY'
import json, subprocess, sys
from pathlib import Path
items = []
fmt = '{"image_id":{{json .Id}},"repo_digests":{{json .RepoDigests}},"os":{{json .Os}},"architecture":{{json .Architecture}}}'
for selection in sys.argv[2:]:
    role, container = selection.split('=', 1)
    image_id = json.loads(subprocess.check_output([
        'docker', 'inspect', '--type', 'container', '--format', '{{json .Image}}', container]))
    item = json.loads(subprocess.check_output(['docker', 'image', 'inspect', '--format', fmt, image_id]))
    items.append(dict(item, role=role, container_image_id=image_id))
with Path(sys.argv[1]).open('x', encoding='utf-8') as stream:
    json.dump(items, stream, indent=2)
PY
```

Die Datei beim Erfassen in jeder Runtime mit `--images` übergeben. Der Erfasser
prüft übereinstimmende Container-/Image-IDs und unveränderliche
`repository@sha256`-Digests. Eine lokale Image-ID ohne RepoDigests wird erfasst,
ist aber kein abrufbares Registry-Release. Dockerfile-`FROM`-Referenzen sind
Deklarationen; tatsächlich beim Build verwendete Basis-Digests benötigen dessen
Build-Provenienz. Späteres Auflösen eines beweglichen Tags rekonstruiert keine
früher verwendete Basis. Passenden Buildnachweis oder Image separat archivieren;
der Erfasser erfindet keine fehlenden Digests.

### Geprüfter lokaler Stand und ausstehende Nachweise

`reproducibility/windows-cpu-offline/` enthält Umgebungsinventar, Paketstand und
`evidence.json` mit tatsächlich ausgeführten ausgewählten Testbefehlen,
JUnit-Zählern und Hashes. Der lokale Stand verwendet CPython 3.12.16 auf
Windows 11 AMD64. Geladen wurden unter anderem NumPy 1.26.4, pandas 3.0.1,
PyArrow 16.1.0, SciPy 1.13.1, OpenCV 4.10.0 und PyYAML 6.0.3.
Quell-/Decoderhashes binden den Datensatz an den beobachteten Checkout samt
lokalem Änderungsstand.

Dieser Interpreter übernimmt Systempakete und hat widersprüchliche
NumPy-/PyYAML-Metadaten. Die API-Prüfung bindet zusätzlich die bereits vorhandenen
isolierten Pakete zur Schemaprüfung ein. Nachgewiesen sind **synthetische
Offline-Verträge**, gegebenenfalls mit ROS-Shims und gemockten Detektionen.
Desktopviewer, echte YOLO-/GPU-Inferenz, native Jazzy-/DB3-/MCAP-Ausführung,
Cluster-Image-Digests und eine frische Installation sind nicht validiert.
Installierte Metadaten sind kein Umgebungs-Lockfile und ersetzen keine
Requirements eines anderen Profils oder einer anderen Runtime.

Erfassung setzt immer `validation.status=not_run`; zugehörige Test-/Experiment-
nachweise werden separat geführt. REL-06 bleibt für die reale Linux-/ROS-/
Modellruntime und eine rekonstruierte frische Umgebung offen. API-/Client-Paar,
Umgebungsinventar und Ergebnisnachweis gemeinsam aufbewahren.

## Eingaben und Methoden erfassen

| Gegenstand | Erforderlicher Nachweis |
| --- | --- |
| Aufnahme | Stabile Experiment-ID, alle Splits/Storage-Formate mit SHA-256, Zugang und Weitergaberechte |
| Auswahl | Exakte UTC-/Offset-Grenzen, Topics und Konfiguration; Aufnahmezeit von Sensor-Headerzeit trennen |
| Sampling | GNSS-Modus/Abstand, Kamera-/LiDAR-Quellrate samt Rasterbeginn; ursprüngliche Auswahl, Zähler und Ausschlüsse |
| Geometrie | Quell-/Zielframe, URDF-/Transformationsrevision, Einheiten und Kalibrierungshash; fehlende Kalibrierung nicht erraten |
| Detektion | Modell-ID, Checkpoint-SHA-256, Runtime, Klassen, Konfidenz; Trainings-/Auswertungssplits und gegebenenfalls Zufallsseeds |
| Ergebnis | Aufruf, Exitstatus, Schritt-/Qualitätsbericht, Zähler, Manifest/Hashes und numerische Toleranzen |

Die API-Signatur `stat-v1` bindet ein beobachtetes Quelleninventar; sie ist kein
kryptografischer Inhaltshash eines Bags. Für unveränderliche wissenschaftliche
Herkunft Daten separat hashen. Nanosekunden und große IDs als Integer bzw.
Dezimalstrings erhalten, nicht über Float umwandeln.

## Wiederholen und vergleichen

Vor dem gesamten Experiment ein kleines rechtlich zugängliches Beispiel prüfen.
Gesicherte Config und Eingabeidentitäten verwenden, nicht ungeprüfte UI-Entwürfe
oder bewegliche Branches. Exakte IDs/Zähler und numerische Toleranzen prüfen.
HTML-IDs, Rendermetadaten oder hardwareabhängige Bilder können variieren, obwohl
zugrunde liegende Zahlen gleich bleiben; erwartete Byteidentität vorher festlegen.

Bei GNSS Lücken, verworfene Fixes und Ausdünnung dokumentieren. Zeitliche Kamera-/
LiDAR-Paarung belegt keine räumliche Kalibrierung. YOLO-Konfidenz ist ein Modellscore,
keine unabhängig bestätigte Messgenauigkeit. Geänderte Quellrate, Kalibrierung
oder Gewichte ändern die Versuchsbedingungen.

## Reproduktionspaket bereitstellen

Bereinigte Config, Codekennungen, Umgebung, Eingabemanifest/Zugang, erwartete
Ausgaben und Qualitätsevidenz bereitstellen. Credentials, private Hostpfade und
fremde Metadatencaches nicht veröffentlichen. Daten dürfen eingeschränkt bleiben,
obwohl Code offen ist; Einschränkung und reproduzierbaren Teil ausdrücklich
benennen. Im Paper tatsächliche Releasekennungen verwenden;
Veröffentlichungsplan.
