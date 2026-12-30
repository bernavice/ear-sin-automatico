"""Leitura local das caixas de texto DrawingML da seção 4 do IPDO Editável.

Não executa macros, não acessa a rede, não grava os dados. O agente confere a edição
não editável do ONS e publica somente um resumo de conteúdo também divulgado no IPDO.
Uso local: python ipdo_excel_texto.py /caminho/IPDO-AAAA-MM-DD.xlsm
"""
from __future__ import annotations

import argparse
import io
import json
import posixpath
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
      "a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
RID = "{"+NS["r"]+"}id"

def read_xml(z, path):
    info = z.getinfo(path)
    if info.file_size > 64 * 1024 * 1024:
        raise ValueError("parte XML excessiva")
    return ET.fromstring(z.read(path))

def relationship(z, source, rel_id, expected):
    relfile = posixpath.join(posixpath.dirname(source), "_rels", posixpath.basename(source)+".rels")
    for rel in read_xml(z, relfile):
        if rel.get("Id") == rel_id and rel.get("Type","").endswith("/"+expected) and rel.get("TargetMode") != "External":
            target=rel.attrib["Target"]
            path=posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(posixpath.dirname(source),target))
            if not path.startswith("xl/"):
                raise ValueError("destino fora do documento")
            return path
    raise ValueError(f"relacionamento {expected} ausente")

def extract_section4(path):
    import openpyxl
    # BytesIO aceita também caminhos de download do navegador sem extensão.
    content = Path(path).read_bytes()
    book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
    try:
        sheet = book["IPDO"]
        start = end = None
        for i, cells in enumerate(sheet.iter_rows(max_col=3, values_only=True), 1):
            for value in cells:
                if not isinstance(value,str):
                    continue
                if re.match(r"^\s*4\s*[-–.]\s*Destaques da Opera",value,re.I):
                    start=i
                if start and re.match(r"^\s*5\s*[-–.]\s*Gera",value,re.I):
                    end=i
                    break
            if end:
                break
    finally:
        book.close()
    if not start or not end or start>=end:
        raise ValueError("limites da seção 4 não identificados")
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        wb=read_xml(z,"xl/workbook.xml")
        sheets=[n for n in wb.findall("s:sheets/s:sheet",NS) if n.get("name")=="IPDO"]
        if len(sheets)!=1:
            raise ValueError("aba IPDO não identificada")
        sheet_xml=relationship(z,"xl/workbook.xml",sheets[0].attrib[RID],"worksheet")
        sheet_tree=read_xml(z,sheet_xml)
        blocks=[]
        for drawing in sheet_tree.findall("s:drawing",NS):
            drawing_xml=relationship(z,sheet_xml,drawing.attrib[RID],"drawing")
            for anchor in read_xml(z,drawing_xml):
                row=anchor.find("xdr:from/xdr:row",NS)
                if row is None or not start <= int(row.text)+1 < end:
                    continue
                paras=[]
                for p in anchor.findall(".//a:p",NS):
                    value="".join(t.text or "" for t in p.findall(".//a:t",NS))
                    value=" ".join(value.split())
                    if value:
                        paras.append(value)
                if paras:
                    blocks.append((int(row.text)+1,paras))
    paragraphs=[p for _, block in sorted(blocks) for p in block]
    if not any("RESTRIÇÃO DE GERAÇÃO RENOVÁVEL" in p.upper() for p in paragraphs):
        raise ValueError("caixas de texto da seção 4 não confirmadas")
    return {"secao":4,"linhas":[start,end-1],"paragrafos":paragraphs}

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arquivo")
    args=parser.parse_args()
    print(json.dumps(extract_section4(args.arquivo),ensure_ascii=False,indent=2))
