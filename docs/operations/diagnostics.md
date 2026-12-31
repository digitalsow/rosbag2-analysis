# Laufkennungen und Diagnosemetriken

Diese Referenz erklärt die Messwerte eines Analyselaufs. Status und
Exitcodes stehen unter [Pipeline](pipeline.md), HTTP-Messgrenzen im
[Transportvertrag](http-client.md#laufzuordnung-und-phasenmessungen).

Das bestehende Ergebnisschema enthält zusätzlich `run_id`, `started_at_utc`
und `metrics`. Jeder Schritt ergänzt `duration_s` und `diagnostics` mit
verfügbaren HTTP-Kennungen, Methode, Endpunkt und Status. Übersprungene Schritte
haben eine Ausführungsdauer von 0 Sekunden. Die Ergänzungen ändern weder
Statusbewertung noch Exitcodes.

`metrics` gruppiert Messungen nach Schritt, Phase, Einheit sowie gegebenenfalls
Topic und Endpunkt. Jeder Eintrag enthält `count`, `total`, `min`, `max`,
`p50`, `p95` und `percentile_sample_count`. Zähler und Summen umfassen alle
Beobachtungen; die Perzentile verwenden die jüngsten höchstens 512 Werte
je Gruppe. Damit wächst der Samplespeicher nicht mit der Framezahl.
Zeitwerte verwenden eine monotone Uhr und Sekunden; Byte- und Queuewerte
tragen ihre eigene Einheit. Fehlende Messungen bleiben fehlend.

Neben den [HTTP-Phasen](http-client.md#laufzuordnung-und-phasenmessungen)
werden Schrittgesamtdauer, Parquet-Decodierung, Kameraentzerrung,
Punkttransformation, Overlayprojektion/-zeichnung und lokale Anzeigeupdates
gemessen. `prefetch.producer_wait`, `prefetch.consumer_wait` und
`prefetch.depth` beschreiben Queue-Wartezeiten bzw. beobachtete Belegung.
Parallel laufende Phasen können sich überlappen; ihre Summen sind keine
Gesamtlaufzeit. CPU-Aufwand und Netzwerkwartezeit sind ebenfalls keine
GPU-Messung. `camera.draw_latency` reicht von `draw_idle` bis zum
Matplotlib-Zeichenereignis; `lidar.render_update` misst das Übergeben der
gebündelten Szenen-/Legendenänderung an Open3D.

Das Ergebnis enthält einen Messstand bei Rückgabe. Nach lokalem Abbruch
kann eine bereits laufende HTTP-Anfrage im Worker später enden; ihr abschließendes
Log trägt weiter dieselbe Laufkennung, ergänzt aber kein bereits ausgegebenes
JSON. Es werden keine neuen HTTP-Endpunkte oder Servermessungen vorausgesetzt.
