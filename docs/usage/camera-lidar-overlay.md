# LiDAR auf Kamerabilder projizieren

Ein Overlay zeichnet räumliche LiDAR-Messpunkte an ihre erwarteten Positionen
im Kamerabild. Dafür braucht jedes Kamera-/LiDAR-Paar eine passende Kalibrierung
und zeitlich zusammengehörige Aufnahmen. Die optionale Objekterkennung ergänzt
das Bild unabhängig davon um Klassen und 2D-Boxen.

## Umfang des Veröffentlichungsexports

`rosbag2-analysis` enthält die Projektionsrechnung und den Paarvergleich.
Optionale Detektionen liefert ein eigener Detektor. Für jedes Sensorpaar ist
eine eigene freigegebene Kalibrierung erforderlich. Kalibrierdateien und
Verfahren zur Kalibrierung sind einer separaten Veröffentlichung vorbehalten.
Der [Versuchsleitfaden](../research/reproducibility.md) erklärt die Prüfung
mit separat bereitgestellten Eingaben.

## Grundprinzip

1. Bild und Punktwolke anhand ihrer **Sensor-Headerzeiten** zuordnen.
   Die exakte Aufnahmereferenz bleibt für den Datenabruf erhalten.
2. LiDAR-Punkte mit der ermittelten Überlagerungsmatrix in das
   Kamerakoordinatensystem transformieren.
3. Punkte mit Kamera-Intrinsik und Verzerrungsparametern auf Bildpixel projizieren.
   Ungültige Punkte, Punkte hinter der Kamera und außerhalb des Bildes entfallen.
4. Optional auf dem Originalbild Objekte erkennen und anschließend Punkte,
   Boxen und Beschriftungen gemeinsam anzeigen.

Zeitliche Paarung und räumliche Kalibrierung lösen verschiedene Aufgaben.
Ein zeitlich passendes Paar bestätigt keine räumliche Genauigkeit. Fehlende
Kalibrierungen werden nicht durch die Matrix einer anderen Kamera ersetzt.

## Im Standalone-Viewer verwenden

Kamera-/LiDAR-Abfragen und `plots.show_camera_viewer` aktivieren. Passe das
folgende Beispiel an deine registrierten Sensorpaare an.

```yaml
camera:
  topics: [/aft/camera/image_raw/compressed, /right/camera/image_raw/compressed]
  mode: stream
  lidar_overlay: true
  overlay_matches_only: true
  overlay_max_delta_ms: 25
lidar:
  point_topics: [/lidar_aft/points_raw, /lidar_front/points_raw]
```

`overlay_max_delta_ms` begrenzt den Headerzeit-Abstand inklusiv (Default 25 ms,
ganze Werte 0–1000). `overlay_matches_only` zeigt nur bestätigte Paare; ohne
Filter bleiben ungepaarte Originalbilder mit Hinweis sichtbar. Andere Kameras
können zeitlich mitlaufen, erhalten ohne eigenes Profil aber keine Projektion.
Topic-Auswahl, Start und Quellrate: [Kamera](camera.md), [LiDAR](lidar.md),
[Konfiguration](configuration.md).

## Ergebnis

Der Viewer zeigt Originalbild, projizierte Punkte und gegebenenfalls
Modellvorhersagen. `quality.lidar_overlay` nennt Paarungen und verworfene
Zuordnungen; pro Bild bleiben Kalibrierungs-ID, LiDAR-Referenz und Zeitabstand
erhalten. Leere Punktwolken sind gültige Paare. 2D-Erkennungsboxen bestimmen
keine belastbaren 3D-Objektgrenzen oder Kollisionsabstände.
So bindest du eine [eigene Objekterkennung](camera.md#detector-plugin) ein.
