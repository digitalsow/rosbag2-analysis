// Build only the new sheets. assemble_survey.py keeps native tables in the source workbook.
import {Workbook, SpreadsheetFile} from '@oai/artifact-tool';
import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';

const root = process.argv[2];
const file = name => path.join(root,name);
const specs = JSON.parse(await fs.readFile(file('survey.json'),'utf8'));
const wb = Workbook.create();
const front = wb.worksheets.add('Jahresbilanz');
const navy='#16344E', teal='#007870', ink='#1B354C', gray='#52697D', snow='#EFF5F9', ice='#E2F3F0';
const amber='#FFEDD4', red='#9E3D22';
const column = n => n>26 ? column(Math.floor((n-1)/26))+column((n-1)%26+1) : String.fromCharCode(64+n);
const font = (size=10,bold=false,color=ink) => ({name:'Calibri',size,bold,color});
const set = (s,address,val) => {s.getRange(address).values=[[val]]};
const meta={};
const preview=async (sheet,range)=>{
  const im=await wb.render({sheetName:sheet.name,range,format:'png',scale:1});
  await fs.writeFile(file(sheet.name+'.png'),new Uint8Array(await im.arrayBuffer()));
};
function title(s,title,last) {
  s.showGridLines=false;
  s.getRange('A1').format.columnWidth=2.8;
  s.getRange('A1').format.rowHeight=6;
  s.getRange('A4').format.rowHeight=6;
  const r=s.getRange('B2:'+(last.length>1||last>'K'?'K':last)+'2');
  r.merge();
  set(s,'B2',title);
  r.format.font=font(14,true,navy);
  r.format.rowHeight=26;
  r.format.borders={bottom:{style:'thin',color:teal}};
  set(s,'B3',s.name);
  s.getRange('B3').format.font=font(10,true,teal);
  s.getRange('B3').format.rowHeight=18;
  s.getRange('A2').format.fill=teal;
}
function header(r) {
  r.format.fill=navy;
  r.format.font=font(10,true,'#FFFFFF');
  r.format.wrapText=true;
  r.format.horizontalAlignment='center';
  r.format.verticalAlignment='center';
  r.format.rowHeight=39;
}
function note(s,addr,text,bg,fg=navy,size=10,bold=false){
  const r=s.getRange(addr);
  r.merge();
  set(s,addr.split(':')[0],text);
  r.format.fill=bg;
  r.format.font=font(size,bold,fg);
  r.format.verticalAlignment='center';
  r.format.wrapText=true;
}
function color(s,addr,bg,fg){
  let r=s.getRange(addr);
  r.format.fill=bg;
  r.format.font=font(10,true,fg);
}
const drives=specs.Fahrten.rows;
const last=drives.length+5;
const days=[...new Set(drives.map(r=>r[1]))];
const endDay=5+days.length;
for(const [name, spec] of Object.entries(specs)){
  const s=wb.worksheets.add(name);
  if(name==='Fahrten'){
    spec.cols.push('Heck-Fixes geprüft','Ungültig n','Doppelt Header','Doppelt Bag');
    spec.widths.push(13,12,12,12);
    spec.rows.forEach((row,i)=>{
      const t=specs.Zeitvergleich.rows[i], g=specs.Routen.rows[i];
      assert.equal(t[0],row[0]);assert.equal(g[0],row[0]);
      row.push(g[2],g[4],t[4],t[3]);
    });
  }
  const right=column(spec.cols.length+1), lastRow=5+spec.rows.length;
  meta[name]={right,lastRow};
  title(s,spec.title,right);
  spec.widths.forEach((w,i)=>{s.getRange(column(i+2)+'5').format.columnWidth=w});
  const h=s.getRange('B5:'+right+'5');
  h.values=[spec.cols];header(h);
  if(!spec.rows.length) continue;
  const body=s.getRange('B6:'+right+lastRow);
  // Protect full-resolution timestamps from Excel date inference.
  body.values=spec.rows.map(row=>row.map(v=>typeof v==='string' && /^\d{4}-\d\d-\d\dT/.test(v)
      ? 'UTC '+v.replace('+00:00','').replace('T',' ') : v));
  body.format.font=font();
  body.format.rowHeight=14;
  body.format.verticalAlignment='center';
  body.setNumberFormat('#,##0');
  if(name==='Methodik'||name==='Pruefliste'){
    body.format.rowHeight=name==='Methodik'?43:31;
    body.format.wrapText=true;
  }
  if(name==='Fahrten'){
    body.format.rowHeight=32;
    s.getRange('T6:U'+lastRow).format.wrapText=true;
    s.getRange('C6:C'+lastRow).format.horizontalAlignment='center';
  }
  if(name==='Modelle'||name==='Frames'){
    body.format.rowHeight=29;
    body.format.wrapText=true;
  }
  for(const [letter,fmt] of Object.entries(spec.formats))
    s.getRange(letter+'6:'+letter+lastRow).setNumberFormat(fmt==='dd.mm.yyyy'?'yyyy-mm-dd':fmt);
  if(name==='Topics'){
    let start=0,group=0;
    for(let i=1;i<=spec.rows.length;i++){
      if(spec.rows[i]?.[0]!==spec.rows[start][0]){
        if(group%2===1)s.getRange('B'+(start+6)+':'+right+(i+5)).format.fill=snow;
        start=i;group++;
      }
    }
  }else{
    for(let i=1;i<spec.rows.length;i+=2)s.getRange('B'+(i+6)+':'+right+(i+6)).format.fill=snow;
  }
  const key=s.getRange('B6:B'+lastRow);key.format.font=font(10,true,teal);
  for(const [i,row] of spec.rows.entries()){
    const n=6+i;
    if(name==='Sensoren') {
      row.slice(2).forEach((value,j)=>{
        const cell=column(j+4)+n;
        if(value===0) color(s,cell,amber,red);
        else if(value>0) s.getRange(cell).format.fill=ice;
      });
    }
    if(name==='Fahrten'){
      color(s,'P'+n,row[14]==='lesbar'?ice:amber,row[14]==='lesbar'?teal:red);
      if(row[13]!==1)color(s,'O'+n,amber,red);
      if(row[17]==null)color(s,'Q'+n,amber,red);
    }
    if(name==='Zeitvergleich' && row[4]>0)color(s,'F'+n,amber,red);
    if(name==='Routen' && row[4]>0)color(s,'G'+n,amber,red);
    if(name==='Modelle')color(s,'F'+n,row[4]==='lesbar'?ice:amber,row[4]==='lesbar'?teal:red);
  }
  s.freezePanes.freezeRows(5);
}
const titles=['Tag UTC','Einträge','Dateien','Dauer h','Meldungen','GB belegt','Heck-Fixes geprüft','Doppelt Bag','Doppelt Header','Routen mit Weg','Weg 1 Hz km'];
const w=[15,11,11,11,16,13,16,12,13,12,14];
title(front,'Boris Kluge    /    Messfahrten 2026','L');
w.forEach((a,i)=>{front.getRange(column(i+2)+'5').format.columnWidth=a});
const h=front.getRange('B5:L5');
h.values=[titles];header(h);
const sum=endDay+1;
const block=front.getRange('B6:L'+sum);
block.format.font=font(11);block.format.rowHeight=24;
block.format.verticalAlignment='center';
block.setNumberFormat('#,##0');
front.getRange('B6:B'+endDay).setNumberFormat('yyyy-mm-dd');
front.getRange('B6:B'+endDay).format.horizontalAlignment='center';
for(let c of ['E','G','L'])front.getRange(c+'6:'+c+sum).setNumberFormat('#,##0.00');
const src=c=>'Fahrten!$'+c+'$6:$'+c+'$'+last;
for(const [i,day] of days.entries()){
  const n=6+i;
  const subtotal=c=>'SUMIF('+src('C')+',B'+n+','+src(c)+')';
  const tally=c=>'COUNTIFS('+src('C')+',B'+n+','+src(c)+',">=0",'+src(c)+',"<>")';
  set(front,'B'+n,day);
  if(i%2===1) front.getRange('B'+n+':L'+n).format.fill=snow;
  front.getRange('C'+n+':L'+n).formulas=[[
    'COUNTIF('+src('C')+',B'+n+')',subtotal('H'),subtotal('G')+'/60',subtotal('J'),'IF('+tally('I')+'>0,'+subtotal('I')+',"")',
    subtotal('V'),'IF(H'+n+'>0,'+subtotal('Y')+',"")','IF(H'+n+'>0,'+subtotal('X')+',"")',
    tally('S'),'IF(K'+n+'>0,'+subtotal('S')+',"")'].map(f=>'='+f)];
}
set(front,'B'+sum,'Gesamt');
front.getRange('C'+sum+':L'+sum).formulas=[w.slice(1).map((_,i)=>'=SUM('+column(3+i)+'6:'+column(3+i)+endDay+')')];
color(front,'B'+sum+':L'+sum,ice,teal);
let row=sum+2;
note(front,'B'+row+':L'+row,'Was ist durch Messdaten belegt?',navy,'#FFFFFF',11,true);
front.getRange('B'+row).format.rowHeight=24;
const stats=[
  ['=COUNT(Fahrten!I6:I'+last+')','Verzeichnisse mit belegter Größe. Die Summe in GB enthält nur diese Einträge.'],
  ['=COUNTIF(Fahrten!O6:O'+last+',1)','Verzeichnisse mit derselben Gesamtzahl in Katalog und Nachrichtenindex. Den Vergleich je Topic zeigt das Blatt Topics.'],
  ['=COUNTIF(Fahrten!P6:P'+last+',"Fehler")','Verzeichnisse mit XML-Fehler im Hauptmodell. Das Blatt Modelle enthält die genaue Fundstelle.'],
  ['=COUNT(Fahrten!V6:V'+last+')','Verzeichnisse mit vollständig eingelesenem Heck-GNSS. Doppelte Zeiten zählen weitere Vorkommen pro Verzeichnis und Topic.'],
  ['=SUM(Fahrten!W6:W'+last+')','Ungültige Heck-Fixes in den geprüften Reihen. An solchen Stellen wird der Weg unterbrochen.']
];
for(const [formula,legend] of stats){
  row++;
  const r=front.getRange('B'+row);
  r.formulas=[[formula]]; r.setNumberFormat('#,##0');r.format.horizontalAlignment='center';
  color(front,'B'+row,ice,teal);
  note(front,'C'+row+':L'+row,legend,row%2?snow:'#FFFFFF');
  r.format.rowHeight=26;
}
row+=2;
note(front,'B'+row+':L'+row,'Blätter der Jahresauswertung',navy,'#FFFFFF',11,true);
front.getRange('B'+row).format.rowHeight=24;
const nav=[];
for(const [i,name] of Object.keys(specs).entries()){
  if(i%2===0) row++;
  const bounds=i%2===0?['B','C','D','F']:['G','H','I','L'];
  const [a,b,c,d]=bounds;
  note(front,a+row+':'+b+row,name,ice,teal,10,true);
  nav.push([a+row,name]);
  note(front,c+row+':'+d+row,['Manöver, Start, Ende und Bilanz','Verfügbarkeit je Sensor','Positionen und Weglängen','Zeitbasen und Geschwindigkeit','URDF und XML-Prüfung','Größen und Split-Zeiten','Beobachtete Sensorframes','Inventar und zeitliche Lücken','Befunde und nächste Prüfungen','Aktive Quellen und Takt','Exakte GNSS-Prüfpaare','Definitionen und Datenquellen'][i],snow);
  front.getRange(a+row).format.rowHeight=24;
}
row+=2;
note(front,'B'+row+':L'+row,'Stand der Erhebung   16.12.2026     /     Zeitangaben in UTC     /     Leere Felder kennzeichnen fehlende Nachweise. Die vier bisherigen Arbeitsblätter bleiben separat erhalten.',snow,gray);
front.getRange('B'+row).format.rowHeight=32;
meta.Jahresbilanz={right:'L',lastRow:row,nav};
front.freezePanes.freezeRows(5);
wb.recalculate();
const get=cell=>front.getRange(cell).values[0][0];
const total=idx=>drives.reduce((a,r)=>a+(r[idx]||0),0);
const checks=()=>{for(const [cell,target] of [['C',drives.length],['D',total(6)],['F',total(8)],['H',total(20)],['I',total(23)],['J',total(22)],['K',drives.filter(r=>r[17]!=null).length]]){
  assert.equal(get(cell+sum),target,cell+' expected '+target+' got '+get(cell+sum));
}};
console.log((await wb.inspect({kind:'region',sheetId:front.name,range:'B5:L'+sum,maxChars:650})).ndjson);
checks();
const driver=wb.worksheets.getItem('Fahrten').getRange('J6');
const old=driver.values[0][0];
driver.values=[[old+1]];wb.recalculate();assert.equal(get('F'+sum),total(8)+1);
driver.values=[[old]];wb.recalculate();checks();
await fs.writeFile(file('layout.json'),JSON.stringify(meta));
await (await SpreadsheetFile.exportXlsx(wb)).save(file('sheets.xlsx'));
await preview(front,'A1:L'+row);
for(const [k,v] of Object.entries(specs)){
 const s=wb.worksheets.getItem(k);
 await preview(s,'A1:'+column(Math.min(v.cols.length+1,12))+Math.min(11,5+v.rows.length));
}
