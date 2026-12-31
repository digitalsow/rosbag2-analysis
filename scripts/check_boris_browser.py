"""Produce a local, self-contained browser check without exposing images or bag paths."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from src.core.boris_retrieval import CAMERAS, TOPICS, identity, index, manifest, require


def render(folder):
    expected = index(folder / "window.zip", TOPICS)
    frames = [f for path in [folder / "full_0.zip", *folder.glob("mixed*.zip")]
              for f in manifest(path)["frames"]]
    wire = {identity(f["reference"]): f["reference"]["timestamp_ns"] for f in frames}
    require(len(wire) == len(frames) and set(wire) == set(expected), "Manifest selection differs")
    rows = {}
    for i, topic in enumerate(CAMERAS):
        with ZipFile(folder / f"fetch_{i}.zip") as z:
            for image in json.loads(z.read("export_report.json"))["images"]:
                k = identity(dict(image, topic=topic))
                require(k not in rows, "Duplicate timestamp in export")
                rows[k] = image["timestamp_ns"]
    require(set(rows) == {k for k in expected if k[2] in CAMERAS}, "Image export selection differs")
    arrays = [[str(k[3]), wire[k], rows.get(k)] for k in expected]
    return PAGE.replace("DATA_HERE", json.dumps(arrays, separators=(",", ":")))


PAGE = """<!doctype html><html lang="de"><meta charset="utf-8">
<title>Boris Kluge | Zeitstempel im Browser</title>
<style>body{font:18px/1.5 system-ui;color:#172e42;max-width:740px;margin:6vh auto;padding:2em}
h1{font-size:1.55em}small{color:#33596c}td,th{padding:.7em;text-align:left;border-bottom:1px solid #c9d4db}
table{width:100%;border-collapse:collapse}strong{color:#006454}code{font-size:16px}</style>
<small>BORIS KLUGE &nbsp; / &nbsp; 9. SEPTEMBER 2026 &nbsp; / &nbsp; B29</small>
<h1>Bleibt die Aufzeichnungszeit exakt erhalten?</h1>
<p>Offlinevergleich mit ganzzahligen Nanosekunden aus dem Parquet-Index.
Die Eingaben enthalten nur Zeitwerte aus den Antworten der API.</p>
<table><thead><tr><th>JSON-Feld</th><th>Exakt</th><th>Geändert</th></tr></thead><tbody id="results"></tbody></table>
<p id="example"></p><small id="ua"></small>
<script type="application/json" id="data">DATA_HERE</script>
<script>
const data=JSON.parse(document.getElementById("data").textContent);
const table=document.getElementById("results");
for(const [field,label] of [[1,"Manifest · Zeichenkette"],[2,"Bildexportbericht · Zahl"]]){
 const entries=data.filter(r=>r[field]!==null);
 const correct=entries.filter(r=>BigInt(r[field])===BigInt(r[0])).length;
 const row=table.insertRow();
 for(const item of [label,correct+" / "+entries.length, entries.length-correct])row.insertCell().textContent=item;
}
const sample=data.find(([r,s,n])=>n!==null && BigInt(r)!==BigInt(n));
if(sample) document.getElementById("example").textContent="Beispiel mit JSON.parse und BigInt · "+sample[0]+" → "+BigInt(sample[2]).toString()+" ns";
document.getElementById("ua").textContent=navigator.userAgent;
</script></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(render(args.raw), encoding="utf-8")
