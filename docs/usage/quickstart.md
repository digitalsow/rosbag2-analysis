# Schnellstart

Dieser Weg führt von einer eingerichteten Datenquelle zu einem ersten
Metadatenabruf und anschließend zur eigenen Analyse. Er verwendet die vorhandene
Projekt-Venv. Beispieldatensätze und fertige Beispiel-Ergebnisse sind noch nicht
enthalten; die folgenden Schritte verwenden eigene, serverseitig verfügbare Bags.

![Schnellstart in fünf Schritten: API und Client, lokale Config, Metadaten, Bag und UTC-Zeitraum, anschließend gezielte Analyse.](../assets/illustrations/quickstart-flow.svg)

## 1. API und Client vorbereiten

Für diesen Ablauf werden zwei getrennt eingerichtete Programme verwendet:
Der Server [`db3_rest_api`](https://github.com/digitalsow/rosbag2-api)
liest die ROS-2-Aufzeichnungen; dieser Python-Client lädt deren Daten über HTTP
und wertet sie lokal aus. Die Clientinstallation unten startet keinen API-Server.

Falls noch kein Server bereitsteht, zunächst den
[Schnellstart der db3_rest_api](https://github.com/digitalsow/rosbag2-api/blob/main/docs/usage/quickstart.md)
auf dem Rechner mit Bag-Zugriff durchführen lassen. Bei einer vorhandenen
Installation vom Betreiber die vom Client erreichbare HTTP-Adresse erfragen,
zum Beispiel `http://api-server.local:5001`. Diese kommt später in `backend.base_url`;
der API-Port kann vom Standard 5000 abweichen. Die Wiki-Adresse und ihr Port
liefern keine Sensordaten. Die API-Endpunkte besitzen kein `/api`-Präfix.

Ein Bag ist eine serverseitige Aufnahme mit benannten Nachrichtenkanälen
(Topics) und Aufnahmezeiten. Die verfügbaren vollständigen Bag-Pfade, Topics
und Zeiträume werden in Schritt 3 über `GET /metadata` ermittelt; lokale
Dateipfade des Clients können diese Serverpfade nicht ersetzen.

Client klonen und in das Repository wechseln:

```bash
git clone https://github.com/digitalsow/rosbag2-analysis.git
cd rosbag2-analysis
python -m venv .venv
```

Das gepinnte Desktopprofil unterstützt Python 3.10–3.12; für eine neue Umgebung
Python 3.12 verwenden. Frühere lokale Prüfungen nutzten
Python 3.11; der nun erfasste Windows-Offline-Stand verwendet CPython 3.12.16.
Umgebung und Aussagegrenzen stehen im [Reproduktionsprotokoll](../research/reproducibility.md).
Die Verfügbarkeit nativer Pakete hängt von Plattform und Python-Version ab. Unter Windows PowerShell die Umgebung aktivieren:

```powershell
.\.venv\Scripts\Activate.ps1
```

Unter Linux/macOS stattdessen:

```bash
source .venv/bin/activate
```

Bei einer bereits aktivierten Projekt-Venv entfallen Erstellen und Aktivieren.
Abhängigkeiten einmalig in dieser Umgebung installieren:

```bash
python -m pip install -r requirements.txt
```

Die Installation schließt die Wiki-Pakete ein. Für den normalen Start sind
weder eine zweite Venv noch ein eigener Docker-Build nötig.

`requirements.txt` pinnt die direkten Desktopabhängigkeiten einschließlich
NumPy und Open3D. Es ist kein vollständiges Lockfile der transitiven Pakete.
Die Desktopumgebung verwendet `opencv-python`; das Headlessprofil verwendet
`opencv-python-headless`. Beide OpenCV-Varianten nicht in derselben Umgebung
installieren. Im Veröffentlichungsexport kannst du eine
[eigene Objekterkennung](camera.md#detector-plugin) ergänzen.

## 2. Eigene Konfiguration auswählen

Eine lokale Kopie verhindert, dass persönliche Einstellungen die getrackten
Defaults ersetzen. Dafür kann der ignorierte Ordner `var/` verwendet werden.
Unter PowerShell:

```powershell
New-Item -ItemType Directory -Force var
Copy-Item config/config.yaml var/config.local.yaml
```

Unter Linux/macOS:

```bash
mkdir -p var
cp config/config.yaml var/config.local.yaml
```

Öffne `var/config.local.yaml` im Texteditor. Angenommen, die API läuft auf
demselben Rechner unter `http://127.0.0.1:5001`: Ändere die **vorhandenen**
Einträge wie in diesem Ausschnitt. Die übrigen Einträge bleiben erhalten;
die Abschnitte nicht ein zweites Mal ans Dateiende anhängen.

```yaml
backend:
  base_url: http://127.0.0.1:5001
paths:
  cache_dir: ./var/cache
  preconditions_dir: ./config/preconditions
  rosbag_dir: ""
aquisition:
  fetch_lidar_timestamps: false
plots:
  show_lidar_viewer: false
```

- **API-Adresse:** Läuft die API auf einem anderen Rechner oder Port, ersetze
  Adresse und Port in `base_url`. Hier gehört der API-Port hinein, nicht der Wiki-Port.
- **Lokale Dateien:** Die abgerufenen Metadaten landen beim Client unter
  `./var/cache`. `preconditions_dir` verweist weiterhin auf die mitgelieferten
  Prüfregeln; deren Dateien nicht löschen.
- **Noch kein Bag auswählen:** `rosbag_dir: ""` bleibt für diesen ersten Lauf
  leer. Den vollständigen serverseitigen Bag-Pfad entnimmst du anschließend den Metadaten.

Die beiden gezeigten LiDAR-Schalter sind in der aktuellen Vorlage aktiviert;
setze sie auf `false`. Alle übrigen Schalter unter `aquisition`, `jobs` und
`plots` müssen ebenfalls `false` bleiben. Steht ein Schalter als Mapping da,
etwa `write_message_counts_excel: {enabled: true, required: true}`, ändere nur
`enabled` zu `false`. Die Schreibweise `aquisition` gehört zum Konfigurationsformat.

Entferne für den reinen Metadatenlauf außerdem vorübergehend die Zeile
`recording_profile: auto`. Ein Aufnahmeprofil wird erst nach Auswahl eines Bags
ermittelt und in Schritt 4 wieder eingeschaltet.

Relative Laufzeitpfade beziehen sich derzeit auf das Arbeitsverzeichnis,
auch wenn die Konfiguration in `var/` liegt. Alle folgenden Aufrufe deshalb
aus dem Repository-Root ausführen. Details stehen in der
[Konfigurationsreferenz](configuration.md).

## 3. Metadaten prüfen

```bash
python scripts/main.py --config var/config.local.yaml --json
```

Auch ohne aktive Verarbeitung ruft die Anwendung Metadaten ab. Auf stdout steht
die JSON-Zusammenfassung, auf stderr stehen Logs. Ein erfolgreicher Lauf liefert
`status: succeeded`, `exit_code: 0` und einen erfolgreichen Schritt
`metadata.refresh`. Im gewählten Cache entsteht ein validierter Metadaten-Snapshot.
Das ist eine Prüfung von Erreichbarkeit und Metadatenformat; noch keine
Auswertung der Sensordaten.

In der aktiven [Snapshot-Generation](outputs.md#metadaten-snapshots) enthält
`metadata.json` die vollständigen Bag-Pfade und Topics, `time_ranges.json` deren
Aufnahmezeiträume. Die beiden `post_process_…`-Dateien beschreiben Ergebnisbags.
Bei Fehlern anhand von Schrittcode und Meldung die
[Fehlersuche](troubleshooting.md) verwenden.

## 4. Gewünschte Analyse aktivieren

Den gefundenen Pfad als `paths.rosbag_dir` und ein gültiges UTC-Zeitfenster als
`time_window.start_utc`/`stop_utc` eintragen. `recording_profile: auto` wieder auf
oberster YAML-Ebene ergänzen. Anschließend die Anleitung für
[GPS-Karte](gps-route.md), [Excel](excel.md), [Kamera](camera.md) oder
[LiDAR](lidar.md) wählen und nur die dort benötigten Schalter aktivieren.
Die Aufrufe verarbeiten reale Daten und können Ausgabedateien verändern.

Für die Desktop-Auswahl kann dieselbe lokale Konfiguration geöffnet werden:

```bash
python scripts/main.py --config var/config.local.yaml --ui
```

Der Dialog bearbeitet dieselbe YAML-Konfiguration. Original- und Ergebnisbag
getrennt auswählen; Zeitfelder verwenden UTC. Sensor-Topics und verfügbare
Optionen hängen vom gewählten Bag und den aktiven Datenabfragen ab.
Auswahlregeln, Defaults und Einheiten stehen in der
[Konfigurationsreferenz](configuration.md), Sensorabläufe bei
[Kamera](camera.md) und [LiDAR](lidar.md).

Ein erfolgreiches Ergebnis wird anhand von Schrittstatus, Datenqualität und
den [beschriebenen Ausgaben](outputs.md) geprüft. Fehlende Daten werden
ausdrücklich ausgewiesen: Kamera-Topics ohne Frames ergeben beim Viewer ein
Teilresultat; gültige leere LiDAR-Frames können erfolgreich verarbeitet werden.
Ein unbekanntes Topic oder eine unpassende Quelle bleibt ein Fehler.

## Optional verfügbare Flags

Der Standardaufruf verwendet `config/config.yaml` und braucht keine Flags:

```bash
python scripts/main.py
```

| Optionales Flag | Wirkung |
| --- | --- |
| `--config <pfad>` | Andere YAML-Konfiguration statt `config/config.yaml` verwenden |
| `--ui` | Vor Verarbeitung den Desktop-Konfigurationshelfer öffnen; allein verwendbar |
| `--json` | Strukturierte Zusammenfassung auf stdout; kein abschließendes Warten auf Terminaleingabe |
| `--no-wait` | Abschließende Terminaleingabe überspringen; Fenster und Viewer bleiben möglich |

Flags können kombiniert werden. Plot-Schalter der Standalone-CLI können Fenster öffnen.
