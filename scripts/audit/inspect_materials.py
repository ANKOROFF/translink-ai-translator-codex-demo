#!/usr/bin/env python3
"""Read-only structural inventory for Phase 0 source materials."""
from __future__ import annotations

import csv, hashlib, json, mimetypes, re, subprocess, sys, zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from docx import Document
from langdetect import DetectorFactory, detect
from openpyxl import load_workbook
from pypdf import PdfReader
import extract_msg

DetectorFactory.seed = 0
ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "samples/raw"
DOCS = ROOT / "docs"
NS = {"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

def sha(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024), b""): h.update(b)
    return h.hexdigest()
def cmd_type(p):
    try: return subprocess.check_output(["file","--brief","--mime-type",str(p)], text=True).strip()
    except Exception as e: return f"ERROR: {e}"
def text_lang(s):
    s=" ".join(s.split())
    if len(s)<25:return "UNKNOWN"
    try:return detect(s[:4000])
    except:return "UNKNOWN"
def sample(s,n=420): return " ".join(s.split())[:n]
def xml_text(el): return "".join(el.itertext()).strip()

def docx(p):
    d=Document(p); paras=[x.text for x in d.paragraphs if x.text.strip()]
    tables=[]; cells=0
    for t in d.tables:
      rows=[]
      for r in t.rows:
       rr=[c.text.strip() for c in r.cells]; cells+=len(rr); rows.append(rr)
      tables.append({"rows":len(rows),"columns_max":max(map(len,rows),default=0),"sample":rows[:2]})
    with zipfile.ZipFile(p) as z:
      names=z.namelist(); document_xml=z.read("word/document.xml").decode("utf-8",errors="ignore")
      comments="word/comments.xml" in names
      tracked=bool(re.search(r"<w:(ins|del|moveFrom|moveTo)\b",document_xml))
      ids=sorted(set(re.findall(r"(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b(?:segment|seg(?:ment)?|uuid)[ _:-]*[A-Za-z0-9-]+)",document_xml,re.I)))[:20]
      headers=len([n for n in names if n.startswith("word/header") and n.endswith(".xml")])
      footers=len([n for n in names if n.startswith("word/footer") and n.endswith(".xml")])
      media=len([n for n in names if n.startswith("word/media/")])
      styles=[]
      if "word/styles.xml" in names:
       root=ET.fromstring(z.read("word/styles.xml")); styles=[x.attrib.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}styleId") for x in root.findall("w:style",NS)]
    alltext=" ".join(paras+sum(([" ".join(r) for r in t.get("sample",[])] for t in tables),[]))
    bilingual=any(len(r.get("sample",[])) and r["columns_max"]>=2 for r in tables)
    return {"paragraphs":len(d.paragraphs),"meaningful_paragraphs":len(paras),"tables":len(d.tables),"table_cells":cells,"table_samples":tables[:5],"headers":headers,"footers":footers,"media":media,"style_count":len(styles),"comments":comments,"tracked_changes":tracked,"id_markers":ids,"bilingual_structure_possible":bilingual,"language":text_lang(alltext),"text_sample":sample(alltext)}

def xlsx(p):
    wb=load_workbook(p,read_only=False,data_only=False); out=[]
    for ws in wb.worksheets:
      vals=[]; formulas=0
      for row in ws.iter_rows():
       rendered=[]
       for c in row:
        if isinstance(c.value,str) and c.value.startswith("="): formulas+=1
        rendered.append(c.value)
       if any(v not in (None,"") for v in rendered) and len(vals)<5: vals.append(rendered[:12])
      out.append({"title":ws.title,"state":ws.sheet_state,"dimensions":ws.calculate_dimension(),"merged_ranges":len(ws.merged_cells.ranges),"formula_cells":formulas,"sample_rows":vals})
    return {"sheets":out,"language":text_lang(" ".join(str(x) for s in out for r in s["sample_rows"] for x in r if x)),"text_sample":sample(" ".join(str(x) for s in out for r in s["sample_rows"] for x in r if x))}

def pdf(p):
    r=PdfReader(p); texts=[]
    for page in r.pages[:3]: texts.append(page.extract_text() or "")
    return {"pages":len(r.pages),"encrypted":r.is_encrypted,"extractable_text_first_3_chars":sum(map(len,texts)),"likely_scanned":sum(map(len,texts))<80,"metadata":{str(k):str(v) for k,v in (r.metadata or {}).items()},"language":text_lang(" ".join(texts)),"text_sample":sample(" ".join(texts))}

def xliff(p):
    root=ET.parse(p).getroot(); units=[]
    for e in root.iter():
      if e.tag.rsplit('}',1)[-1] in ('trans-unit','unit'):
       src=tgt=None
       for c in e.iter():
        tag=c.tag.rsplit('}',1)[-1]
        if tag=='source':src=xml_text(c)
        elif tag=='target':tgt=xml_text(c)
       units.append({"id":e.attrib.get("id"),"source":sample(src or '',120),"target":sample(tgt or '',120),"target_present":bool(tgt and tgt.strip())})
    raw=p.read_text(errors="ignore")
    return {"root":root.tag,"namespace":root.tag.split('}')[0].strip('{') if '}' in root.tag else None,"attributes":root.attrib,"units":len(units),"translated_units":sum(x['target_present'] for x in units),"untranslated_units":sum(not x['target_present'] for x in units),"sample_units":units[:5],"placeholder_tags":dict(Counter(re.findall(r"<(?:ph|bpt|ept|it|pc|sc|ec)\b",raw))),"vendor_markers":[x for x in ['memoQ','mqxliff','SDL','Trados'] if x.lower() in raw.lower()],"language":"UNKNOWN"}

def msg(p):
    m=extract_msg.Message(str(p)); at=[]
    try: at=[a.longFilename or a.shortFilename for a in m.attachments]
    except: pass
    body=m.body or ""
    return {"subject":m.subject,"date":str(m.date),"sender_present":bool(m.sender),"recipient_count":len((m.to or '').split(';')) if m.to else 0,"attachments":at,"language":text_lang(body),"body_sample":sample(body)}

def txt(p):
    s=p.read_text(errors="replace"); return {"chars":len(s),"language":text_lang(s),"text_sample":sample(s,1000)}

def jpg(p):
    from PIL import Image
    im=Image.open(p); return {"dimensions":list(im.size),"mode":im.mode,"format":im.format,"exif_present":bool(im.getexif())}

def main():
  records=[]; errors=[]
  for p in sorted(x for x in RAW.rglob('*') if x.is_file()):
    rel=p.relative_to(RAW).as_posix(); ext=p.suffix.lower().lstrip('.'); project=Path(rel).parts[1] if len(Path(rel).parts)>1 else "dataset-root"
    rec={"relative_path":rel,"filename":p.name,"extension":ext or "[none]","detected_type":cmd_type(p),"bytes":p.stat().st_size,"sha256":sha(p),"project_client_folder":project}
    try:
      detail={"docx":docx,"xlsx":xlsx,"pdf":pdf,"mqxliff":xliff,"msg":msg,"txt":txt,"jpg":jpg,"jpeg":jpg}.get(ext)
      if detail: rec["inspection"]=detail(p)
      else: rec["inspection"]={"note":"non-content control file"}
    except Exception as e:
      rec["inspection"]={"error":f"{type(e).__name__}: {e}"}; errors.append({"path":rel,"error":rec["inspection"]["error"]})
    records.append(rec)
  DOCS.mkdir(exist_ok=True)
  with (DOCS/'raw_file_manifest.csv').open('w',newline='',encoding='utf-8') as f:
    w=csv.DictWriter(f,fieldnames=['relative_path','filename','extension','detected_type','bytes','sha256','project_client_folder']);w.writeheader();w.writerows([{k:r[k] for k in w.fieldnames} for r in records])
  (DOCS/'audit_structural_inspection.json').write_text(json.dumps({"generated_at":datetime.now(timezone.utc).isoformat(),"dependency_versions":{"python-docx":"1.2.0","openpyxl":"3.1.5","pypdf":"6.16.1","extract-msg":"0.56.1","langdetect":"1.0.9","Pillow":"12.3.0"},"records":records,"errors":errors},ensure_ascii=False,indent=2,default=str),encoding='utf-8')
  print(json.dumps({"files":len(records),"errors":errors},ensure_ascii=False))
if __name__=='__main__': main()
