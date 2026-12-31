"""Build a private, offline page that checks the two B29 starboard selections."""
import argparse
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from scripts.check_boris_pairing import analyse
from src.core.boris_retrieval import (
    CAMERAS, LIDARS, TOPICS, anchors, identity, index, manifest, require,
)


def token(key):
    """Pseudonymise the full reference so the HTML needs no private archive paths."""
    return sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()


def single_hash(path, key):
    with np.load(path, allow_pickle=False) as single:
        meta = json.loads(single["meta"].item())
        require(identity(meta["reference"]) == key and meta["search_diff_ms"] == 0,
                "Unexpected exact download")
        return sha256(single["data"].tobytes()).hexdigest()


def selected_file(path, frame, expected):
    with ZipFile(path) as archive:
        buf = archive.read(frame["file"])
    require(sha256(buf).hexdigest() == expected, "Payload differs from single download")
    return b64encode(buf).decode("ascii")


def selection(folder):
    keys = index(folder / "window.zip", TOPICS)
    image = anchors(keys)[0]
    example = analyse(folder)["starboard"]
    chosen = [example[name]["scan_ns"] for name in ("recording", "header")]
    require(len(set(chosen)) == 2 and example["image_ns"] == str(image[3]), "Expected two scans")
    photo_hash = single_hash(folder / "camera_0.npz", image)
    variants = []
    for group in ("full", "paged", "filtered"):
        pages, found = [], []
        for i, path in enumerate(sorted(folder.glob(group + "_*.zip"))):
            frames = manifest(path)["frames"]
            pages.append([token(identity(f["reference"])) for f in frames])
            for f in frames:
                if identity(f["reference"]) == image:
                    require(str(f["metadata"]["header_timestamp_ns"]) == example["image_header_ns"],
                            "Image header changed")
                    found.append(selected_file(path, f, photo_hash))
        require(len(found) == 1, "Image missing or repeated")
        variants.append(dict(pages=pages, jpeg=found[0]))
    scans = [k for k in keys if k[2] in LIDARS]
    lookup = {identity(f["reference"]): (p, f) for p in folder.glob("mixed*.zip")
              for f in manifest(p)["frames"]}
    candidates, payloads = [], {}
    for i, k in enumerate(scans):
        if k[2] != LIDARS[0]:
            continue
        path, frame = lookup[k]
        meta = frame["metadata"]
        candidates.append([token(k), str(k[3]), str(meta["header_timestamp_ns"])])
        if str(k[3]) in chosen:
            digest = single_hash(folder / f"scan_{i:02d}.npz", k)
            payloads[token(k)] = dict(points=int(meta["width"]) * int(meta["height"]),
                                      data=selected_file(path, frame, digest), digest=digest)
    require(len(candidates) == 5 and len(payloads) == 2, "Unexpected comparison")
    return dict(image=[token(image), str(image[3]), example["image_header_ns"]],
                photo_hash=photo_hash, variants=variants, scans=candidates, payloads=payloads)


PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Boris Kluge | Bild und Scan</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f6f7;color:#152e3f;font:16px/1.48 system-ui}
main{max-width:970px;margin:4vh auto;padding:24px}h1{font-size:clamp(23px,3.8vw,33px);line-height:1.16;margin:.45em 0}
small,.key,aside{color:#405c6b}small{font-weight:650;letter-spacing:1px}strong{color:#006454}
section,form{display:flex;gap:20px;flex-wrap:wrap;margin:23px 0}
label{flex:1;min-width:220px;font-weight:600}select{font:inherit;border:1px solid #9aadb8;border-radius:5px;
color:#162e40;width:100%;margin-top:5px;background:white;padding:8px}
img{display:block;width:100%;height:auto}figure{margin:0;flex:1.15;min-width:250px}
article{flex:1;min-width:250px;background:white;padding:15px 20px;border-top:4px solid #00796a}
figcaption,aside{font-size:.91rem}figcaption{padding:9px 0}output{font-size:32px;font-weight:680;display:block}
.key{font-size:.86rem}code{display:block;font-size:.95rem;margin-bottom:.6em;overflow-wrap:anywhere}
footer{padding-top:12px;border-top:1px solid #bacbd0}p{margin:.65em 0}
</style></head><body><main>
<small>BORIS KLUGE &nbsp; / &nbsp; STEUERBORD &nbsp; / &nbsp; 9. SEPTEMBER 2026</small>
<h1>Welcher Scan liegt dem Bild am nächsten?</h1>
<p>Das erste Steuerbordbild ab 11:10:00 UTC bleibt fest. Zur Wahl stehen dieselben fünf Scans.
Je nach Zeitfeld ist ein anderer Scan der nächste.</p>
<form><label>Gespeicherte Kameraseiten<select id="pages">
<option>Alle 97 Bilder auf einer Seite</option><option>Vier Seiten mit 7, 23, 11 und 56 Bildern</option>
<option>Gefiltert auf 2 Bilder/s je Kamera</option></select></label>
<label>Zeitfeld für den Vergleich<select id="basis">
<option>Aufzeichnungszeit</option><option>Kopfzeit der Nachrichten</option></select></label></form>
<section><figure><img id="image" alt="Blick der Steuerbordkamera"><figcaption id="caption"></figcaption></figure>
<article><small>SCAN MINUS BILD</small><output id="delta"></output><p id="points"></p>
<div class="key">Aufzeichnungszeit des Bildes in ns</div><code id="photo"></code>
<div class="key">Aufzeichnungszeit des Scans in ns</div><code id="scan"></code>
<aside id="result">Prüfung läuft …</aside></article></section>
<footer><strong id="checks">Daten werden geprüft …</strong>
<p>Der Browser vergleicht die SHA-256-Werte der JPEG- und Punktdaten mit den Prüfsummen der Einzelabrufe.
Beide Abrufwege nutzen dasselbe Archiv. Die Zeitdifferenz belegt keine physikalische Synchronisation.</p>
<aside>Lokale Prüfkopie mit privaten Messdaten. Alle Antworten sind gespeichert. Es erfolgt kein Netzwerkabruf.</aside></footer>
</main><script type="application/json" id="data">DATA_HERE</script><script>
const el=id=>document.getElementById(id);
const db=JSON.parse(el("data").textContent);
const abs=n=>n<0n?-n:n;
function choose(axis){
 const candidates=db.scans.map(s=>({id:s[0],stamp:s[1],dt:BigInt(s[axis])-BigInt(db.image[axis])}));
 candidates.sort((a,b)=>abs(a.dt)<abs(b.dt)?-1:abs(a.dt)>abs(b.dt)?1:0);
 if(abs(candidates[0].dt)===abs(candidates[1].dt)) throw Error("Uneindeutige Auswahl");
 return candidates[0];
}
function locate(v){
 const indices=v.pages.flat().filter(x=>x===db.image[0]);
 if(indices.length!==1)throw Error("Bild nicht eindeutig");
 const page=v.pages.findIndex(a=>a.includes(db.image[0]));
 return "Seite "+(page+1)+" von "+v.pages.length+" · Bild "+(v.pages[page].indexOf(db.image[0])+1)+" von "+v.pages[page].length;
}
async function check(encoded,expected){
 const buf=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
 const hash=await crypto.subtle.digest("SHA-256",buf);
 if(Array.from(new Uint8Array(hash),x=>x.toString(16).padStart(2,"0")).join("")!==expected)
   throw Error("Abweichende Nutzdaten");
}
function show(){
 const v=db.variants[el("pages").selectedIndex],s=choose(el("basis").selectedIndex+1);
 el("image").src="data:image/jpeg;base64,"+v.jpeg;
 el("caption").textContent=locate(v)+" · Steuerbordkamera";
 el("delta").textContent=(s.dt>0n?"+":"")+(Number(s.dt)/1e6).toFixed(3).replace(".",",")+" ms";
 el("points").textContent=db.payloads[s.id].points.toLocaleString("de-DE")+" Punkte · LiDAR an Steuerbord";
 el("photo").textContent=db.image[1]; el("scan").textContent=s.stamp;
}
async function verify(){
 show();
 let count=0;
 for(const v of db.variants){
  locate(v); await check(v.jpeg,db.photo_hash);
  for(const axis of [1,2]){
   const payload=db.payloads[choose(axis).id];
   await check(payload.data,payload.digest); count++;
  }
 }
 if(choose(1).id===choose(2).id)throw Error("Kein Wechsel");
 el("result").textContent="Bild und Punktdaten stimmen mit den Einzelabrufen überein.";
 el("checks").textContent=count+" von 6 Kombinationen erfolgreich geprüft";
}
el("pages").onchange=el("basis").onchange=show;
verify().catch(e=>{el("checks").textContent="Prüfung fehlgeschlagen";el("result").textContent=e.message});
</script></body></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    content = json.dumps(selection(args.raw), separators=(",", ":"))
    require("<" not in content, "Unsafe HTML input")
    with args.output.open("x", encoding="utf-8") as file:
        file.write(PAGE.replace("DATA_HERE", content))
