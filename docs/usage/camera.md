# Kamera-Viewer, Stream und Bildexport

Die ROSbag-Daten-API `db3_rest_api`, Original-Bag und Rohzeitfenster wie im
[Schnellstart](quickstart.md) einrichten. Die API liest Bilder aus dem Server-Bag;
dieser Client decodiert und zeigt sie an. Ihr
[Kameraseiten-Vertrag](https://github.com/digitalsow/rosbag2-api/blob/main/docs/usage/camera-frames.md)
beschreibt Manifest, Seitenlimits und Cursor.
Der Viewer unterstützt frei benannte `sensor_msgs/msg/Image`- und
`sensor_msgs/msg/CompressedImage`-Topics über `POST /camera_frames`, Vertrag **1.0**.
Der laufende API-Prozess muss diesen Endpunkt anbieten.

![Kamera-Datenfluss: bagabhängige Topic-Auswahl mit Compressed-Präferenz, Abruf mit exakten Quellreferenzen, begrenztes Vorladen und separate Decodierung, Mehrkamera-Anzeige als Vorschau oder Stream.](../assets/illustrations/camera-playback-flow.svg)

## Kamera-Viewer einstellen

Im Konfigurationsdialog die Bildtopics des gewählten Bags übernehmen oder
`camera.topics` ausdrücklich setzen. Die Automatik bevorzugt `/compressed`
gegenüber dem zugehörigen Raw-Topic und lässt `/zstd` sowie LiDAR-/Sonar-/Radar-
Bildtopics aus. Andere Bildtopics bleiben manuell auswählbar. Eigene Auswahlen
bleiben innerhalb des Dialogs je Bag erhalten; beim erneuten Öffnen gilt die Automatik.

```yaml
camera:
  topics: [/vessel/front/image/compressed, /vessel/aft/image]
  mode: stream
  max_fps: 10
  source_rate: null  # alle Frames; alternativ {count: 10, unit: s}
  prefetch_pages: 2
  page_max_frames: 128
  page_max_bytes: 16777216
  window_seconds: 30
aquisition:
  fetch_camera_timestamps: true
plots:
  show_camera_viewer: true
```

`first_frame` sucht das erste Bild je Topic, `stream` liest alle ausgewählten
Bilder. Die Optionsbereiche und Defaults stehen in der
[Konfigurationsreferenz](configuration.md#kamera-topics-und-wiedergabe).
`source_rate` reduziert die übertragenen Bilder je Topic und **Aufnahmezeit**;
`max_fps` begrenzt nur Neuzeichnungen. Ausgelassene Bildwechsel werden gezählt.
Siehe [Quellrate](source-rate.md).

Jede Kachel zeigt das letzte Bild ihres Topics mit exakter UTC-Aufnahmezeit.
Die Kameras sind nicht synchronisiert. Fehlende Topics werden erst nach dem
gesamten Abruf unter `quality.topics_without_frames` abschließend ausgewiesen
(`partial`); nach vorzeitigem Schließen bleibt ihre Abwesenheit unbekannt.
Der Viewer speichert keine Bilder und bleibt nach Wiedergabeende bis zum Schließen offen.

## LiDAR-Overlay

Beide Sensorabfragen und den Kamera-Viewer aktivieren. Kalibrierung, Headerzeit-
Matching und **Nur Matches plotten** beschreibt die
[Overlay-Anleitung](camera-lidar-overlay.md).

## Leistung, Bildformate und Schließen

Der Client liest begrenzte ZIP-Seiten in aufeinanderfolgenden Zeitfenstern
(Default 30 s). Inklusive Grenzen schließen mit `end_ns + 1` aneinander an;
jedes neue Fenster beginnt ohne Cursor. `first_frame` sucht über die Fenster
hinweg, bis jedes Topic gefunden oder der Gesamtbereich ausgeschöpft ist.

Bei `camera_source_limit` mit „Window covers more than … MCAP chunks“ halbiert
er ein noch nicht begonnenes Fenster bis zu achtmal je Zweig. Kleinere
Seitenlimits verkleinern den Katalogaufbau nicht. Andere Fehler lösen keine
Unterteilung aus; identische HTTP-Anfragen werden nicht automatisch wiederholt.

Manifest, ZIP/CRC, Auswahl, Reihenfolge und Quellreferenzen werden vor Übernahme
geprüft. Alle Seiten behalten dieselbe Quellsignatur und dasselbe Splitinventar.
Cursor bleiben unverändert und werden erst nach geprüfter Übernahme fortgesetzt.
Ein neuer Lauf beginnt ohne Cursor. Transport-/Decodefehler beenden den Lauf;
es gibt keinen stillen Legacy-Fallback. Bei 404 auf `/camera_frames` API-Adresse
und tatsächlich gestarteten Serverstand prüfen.

Transport und Decoder arbeiten getrennt. Höchstens `prefetch_pages` kodierte
Seiten warten, eine wird gelesen und eine geladen; die Pixelqueue hält zwei
Ereignisse. Empfangskopien, Pixel, Darstellung und Overlaypuffer kommen hinzu:
Die Queuegrenzen sind kein Gesamt-RAM-Limit. Die Wiedergabe läuft mit verfügbarem
Durchsatz, ohne garantierte Originalgeschwindigkeit. Schließen verhindert neue
Abrufe; eine laufende Anfrage kann bis zum Timeout weiterlaufen. Kein globaler API-Stopp.

| Format | Desktopdecoder |
| --- | --- |
| CompressedImage | Original-JPEG/PNG; kein Zstd |
| Raw-Image-NPZ | RGB/BGR/RGBA/BGRA8, Mono8/16 (`8UC1`/`16UC1`), Bayer-RGGB/BGGR/GRBG/GBRG8; Stride und Endianness bleiben maßgeblich |
| Andere Raw-Encodings | `unsupported_encoding`, auch wenn die API sie transportieren kann |

Mono16 wird fest auf den 8-Bit-Vollbereich abgebildet. Graustufen werden nicht
anhand des Sensornamens als Bayer interpretiert.
`quality` nennt `pages_read`, `windows_read`, `window_splits`, `source_signature`
sowie `frames_received`, `frames_displayed`, `frames_skipped_for_display`.
Bei vollständiger Wiedergabe gilt received = displayed + skipped.

## Bilder als ZIP laden

In der lokalen Config nicht benötigte Jobs/Plots deaktivieren und ergänzen:

```yaml
jobs:
  download_camera_images_zip:
    enabled: true
    max_items: 20
```

```bash
python scripts/main.py --config var/config.local.yaml --json
```

Je `camera.topics` entsteht ein Rohbild-Bundle mit exakten Referenzen. Nur ohne
explizite Auswahl gilt die historische Links-/Rechts-Auswahl; ein zusätzlicher
Kameraindexabruf ist nicht nötig. `artifacts.bundles` nennt `zip_path`,
`file_count`, `complete` je Topic. Fehlende Bilder ergeben Teilresultate bzw.
bei vollständig fehlenden Bildern keinen Erfolg. `export_report.json` ordnet
Dateien ihren Quellen zu und zählt nicht als Bild. ZIPs werden nicht automatisch
entpackt. Zielpfade und Kollisionen: [Ausgaben](outputs.md).

## Eigene Objekterkennung im Veröffentlichungsexport {#detector-plugin}

`rosbag2-analysis` enthält die Schnittstelle, die Anzeige und die Auswertung
der Treffer. Die projektspezifische Objekterkennung, Modellgewichte und
Trainingsdaten sind ausgeschlossen. Standardmäßig ist die Erkennung mit
`enabled: false` und `model: none` ausgeschaltet. Der Kamera-Viewer benötigt
dafür weder ein Modell noch eine Kalibrierung. Die Kalibrierdateien und das
Verfahren zur Kalibrierung sind einer separaten Veröffentlichung vorbehalten.

### Eigenes Python-Paket anbinden

Verwende nur vertrauenswürdige Pakete. Sie führen lokalen Python-Code aus
und erhalten die Bilddaten. Ergänze in der `pyproject.toml` deines eigenen
Pakets diesen Eintrag und installiere das Paket in derselben Python-Umgebung
wie den Viewer.

```toml
[project.entry-points."rosbag2_analysis.detectors"]
my_detector = "my_detector:create"
```

Die Funktion `create` in `my_detector/__init__.py` übergibt die registrierte
Modell-ID und die geprüfte Gewichtsdatei als `pathlib.Path` an deine eigene
Klasse `Detector`. Ohne Datei ist `weights` gleich `None`. Pro Kamera-Leser
wird eine Instanz erzeugt und für die folgenden Bilder weiterverwendet.

```python
from my_detector.backend import Detector

def create(*, model_id, weights):
    return Detector(model_id=model_id, weights=weights)
```

Implementiere `predict(rgb, *, confidence)` in deiner Klasse. `rgb` ist eine
Kopie des unveränderten Bildinhalts als RGB-Array mit `uint8` und der Form
`(H, W, 3)`. Gib eine Liste mit höchstens 100 Treffern zurück. Eine leere
Liste `[]` bedeutet, dass es keine Treffer gab. Beispiel für das Datenformat

```json
[{"class_id": 2, "class_name": "example", "confidence": 0.9, "xyxy": [10, 20, 90, 60]}]
```

`class_id` ist eine nichtnegative ganze Zahl, `class_name` ein nicht leerer
Text mit höchstens 128 Zeichen. `confidence` liegt zwischen 0 und 1.
`xyxy` enthält linke, obere, rechte und untere Kante in Pixeln des
Originalbildes. Rechne eine interne Skalierung vor der Rückgabe zurück.
Der Viewer begrenzt die Boxen auf das Bild und verwirft leere Boxen und
Treffer unter dem Schwellwert. Die Beschriftung erfolgt nach einem optionalen
LiDAR-Overlay. Fehler beim Laden oder Vorhersagen werden als Fehler gemeldet.

### Gewichte lokal zuordnen

Lege im Stammverzeichnis des Exports `var/detectors/models.json` an.
Kopiere deine eigene Datei `local.bin` in dasselbe Verzeichnis und ersetze
`<sha256>` durch die 64-stellige SHA-256-Prüfsumme in Kleinbuchstaben.
Ohne separate Gewichtsdatei entferne die beiden Felder `file` und `sha256`.

```json
{
  "harbor": {
    "provider": "my_detector",
    "label": "Harbor",
    "file": "local.bin",
    "sha256": "<sha256>"
  }
}
```

`provider` muss genau einem installierten Eintrag entsprechen. `label` ist
optional. Nutze als Modell-ID und Anbietername jeweils 1 bis 96 Zeichen
aus `A-Z`, `a-z`, `0-9`, `_`, `-` und `.`, beginnend mit einem Buchstaben
oder einer Ziffer. `none` ist reserviert. Erlaubt ist nur ein lokaler
Dateiname ohne Verzeichnisse. Der Adapter lädt keine Gewichte herunter.
`var/` ist von Git ausgeschlossen. Prüfe die Registrierung im Exportordner

```bash
python -c "from src.core.camera_detection import model_catalog; print(model_catalog())"
```

`available` zeigt die Verfügbarkeit des Anbieters und der Datei an. Erst
beim Start der Erkennung wird die Prüfsumme geprüft und das Paket geladen.

### Im Viewer aktivieren

Ergänze die folgenden Schlüssel in deiner lokalen Konfiguration und passe
das Kamera-Topic an die Aufnahme an. Starte die Oberfläche nach einer
Registrierung neu und wähle die Modell-ID `harbor` aus. Die Konfiguration
wählt nur eine registrierte ID. Das Paket und die Gewichte bleiben lokal.

```yaml
aquisition:
  fetch_camera_timestamps: true
plots:
  show_camera_viewer: true
camera:
  topics: [/camera/image_raw]
  lidar_overlay: false
  detection: {enabled: true, model: harbor, confidence: 0.25}
```

Der Schwellwert muss größer als 0 und höchstens 1 sein. Pro Bild enthält
`detection` die Modell-ID, `model_sha256`, den Koordinatenraum
`original_image_pixels` und `detections`. Die Zusammenfassung zählt Bilder
und Treffer. Mit `enabled: false` schaltest du die Erkennung wieder ab.
Der Offline-Test `tests/test_public_camera_detection.py` prüft die Anbindung
anhand synthetischer Daten.

## Identität und Grenzen der Quellreferenzen

Bag, Split, Topic, exakte Aufnahme-Nanosekunden und Ordinal erhalten;
DB3 kann zusätzlich eine echte `message_id` liefern, MCAP keine SQL-ID.
Keine Identitäten aus Float- oder Anzeigezeiten ableiten. Details:
[Formatreferenz](../operations/api-formats.md), [Fehlersuche](troubleshooting.md).
