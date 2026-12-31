# Wie viele Kamera- und LiDAR-Frames werden geladen?

Die ROSbag-Daten-API `db3_rest_api` wählt für diesen Client die Frames aus dem
Server-Bag aus. Die API-
[Quellraten-Anleitung](https://github.com/digitalsow/rosbag2-api/blob/main/docs/usage/source-rate.md)
beschreibt das Auswahlraster; hier stehen die Einstellungen des Clients.

In beiden Sensorbereichen des Konfigurationsdialogs steht die Quellrate
**oberhalb der Reiter**, auch wenn **Transport / Puffer** geöffnet ist.
Bei LiDAR **Quellrate: Punktwolken je**, bei Kamera **Quellrate: Bilder je**
einstellen. Das Zahlenfeld bleibt leer, wenn alle
Frames geladen werden sollen. Andernfalls eine positive ganze Anzahl und die
Einheit `s`, `min` oder `h` wählen:

| Eingabe | Auswahl je Topic und Aufnahmezeit |
| --- | --- |
| leer | Alle Frames, einschließlich gleicher Zeitstempel |
| `10 / s` | Zehn Bilder/Punktwolken pro Sekunde |
| `2 / min` | Zwei Frames pro Minute, entsprechend 1/30 FPS |
| `3 / min` | Drei Punktwolken/Bilder pro Minute Aufnahmezeit und Topic |
| `1 / h` | Ein Frame pro Stunde |

Die Anzahl darf 1–1000000000 betragen. Die Rate gilt unabhängig für jedes
ausgewählte Topic. Sie erzeugt keine zusätzlichen Frames und keine Ersatzdaten.
Für LiDAR muss `aquisition.fetch_lidar_timestamps` aktiv sein; die Quellrate
ist auch ohne aktivierten LiDAR-Viewer für die Datenauswahl einstellbar.
Die Kamera- und LiDAR-Auswahl sind separat konfigurierbar:

```yaml
camera:
  source_rate: {count: 10, unit: s}
  max_fps: 10
lidar:
  source_rate: {count: 2, unit: min}
```

`source_rate: null` oder Weglassen bedeutet alle Frames. Die API teilt die
Aufnahmezeit ab dem gewählten Beginn in gleich große Intervalle und behält
je Topic den ersten Originalframe eines belegten Intervalls. Leere Intervalle
werden nicht aufgefüllt. Es ist keine Mindestabstandsregel zwischen zwei
Frames über Intervallgrenzen. Referenzen, Aufnahmezeiten, Split und Ordinal
bleiben unverändert; gleiche ns behalten bei aktiver Rate nur den ersten
physischen Frame im jeweiligen Intervall. Ohne Rate bleiben auch Dubletten
erhalten. Kamera-Cursor und Teilfenster verwenden denselben festen Rasterbeginn.

Die Kamera-API wählt vor dem Payloadlesen und Verpacken aus. Bei LiDAR filtert
`/topic_index` die Referenzen serverseitig vor den Batchabrufen; der Client
prüft dessen Bestätigung in den Parquet-Metadaten. Eine ältere API darf die
gewünschte Rate nicht still ignorieren: bei fehlender Unterstützung abbrechen
und die API aktualisieren. MCAP kann weiterhin ganze komprimierte Chunks lesen
müssen; die I/O-Zeit sinkt deshalb nicht zwingend proportional zur Framezahl.

Beide Viewer zeigen die ausgewählten Frames **so schnell wie möglich**. Zwei
Frames pro Minute Aufnahmezeit bedeuten keine 30 Sekunden Wartezeit zwischen
den Anzeigen. `Max. Neuzeichnungen/s` begrenzt weiterhin allein die gemeinsame
Kameraanzeige; Anzeigezwischenbilder können ausgelassen und gezählt werden.
„Erster Frame“ bleibt das echte erste Kamerabild je Topic. Beim Overlay findet
das Matching zwischen den nach beiden Quellraten verbliebenen Kandidaten statt.

Die frühere Wiedergabegeschwindigkeit und die adaptive LiDAR-Verlangsamung sind
entfernt. Alte `playback_rate`-/`adaptive_playback`-Einträge werden für vorhandene
Konfigurationen ignoriert und beim Speichern im Dialog entfernt; sie werden
nicht in eine Quellrate umgerechnet. Prefetch und Batch-/Seitengrenzen bleiben
separate Ressourcenlimits unter **Transport / Puffer**.

**Fahrtübersicht in Waterway Studio.** Für zehn Bilder pro Minute im
Kameramodus „Zeitfenster“ die Quellrate auf `10` und `min` setzen. Pro Kamera
und belegtem Sechs-Sekunden-Intervall erscheint ein Bild mit seiner eigenen
Aufnahmezeit. Die Übersicht gruppiert Bilder desselben Intervalls, auch wenn
ihre Zeitstempel abweichen. Fehlende Bilder werden nicht ergänzt. Bei zwei
Kameras und 96 Minuten sind das bis zu 1.920 Bilder. Die Auftragsgrenzen für
Bildzahl, Speicher und Laufzeit gelten weiterhin.

Bei begrenzter Kamerarate deaktiviert Studio „Nur Matches plotten“. Ohne
zeitlich passende Punktwolke bleibt das Originalbild sichtbar. Für mehr
LiDAR-Treffer die LiDAR-Quellrate unbegrenzt lassen. Die Zuordnung verwendet
weiterhin die Headerzeiten und standardmäßig höchstens 25 ms Abstand.

Vor der Überlagerung prüft Studio für R03 und E14 das Aufnahmeprofil, das
Topic-Paar, das aufgezeichnete URDF, die Sensor-Frames und die Bildgröße
(640 × 480) gegen die Kalibrierungsaufnahme vom 9. September 2026.
Ohne eindeutige Referenz oder bei abweichender Geometrie bleibt die Option
gesperrt. Die normale Kameraansicht kann weiterhin verwendet werden.

## API lehnt die neuen Felder ab

HTTP 400 mit `Expected camera selection JSON; unknown or missing fields` bei
einer Quellraten-Anfrage weist auf einen inkompatiblen laufenden API-Stand hin.
Der Client meldet dafür `unsupported_api` mit Updatehinweis; er wiederholt die
Anfrage nicht ohne die konfigurierte Rate.

Den aktuellen API-Checkout auf dem Docker-Host übernehmen und den laufenden
API-Prozess beenden. Anschließend in der Container-Shell neu starten:

```bash
cd /ws/api
python3 create_app.py
```

Im vorhandenen Compose-Setup ist `./api` nach `/ws/api` eingebunden. Für diese
Python-Codeänderung genügt nach dem Übernehmen der Dateien der Prozessneustart;
ein Image-Rebuild ist dafür nicht nötig. Ein aktualisierter Doku-Service allein
aktualisiert den laufenden Python-Prozess nicht.
