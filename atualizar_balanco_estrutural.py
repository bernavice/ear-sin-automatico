"""Cenário indicativo de balanço energético do SIN em MWmed, não balanço de potência.
EPE (GF certificada) cruzada com SIGA e datas RALIE. Fonte PLAN: carga global e MMGD.
A oferta inclui apenas GF identificada no SIN, com entrada datada; não é despacho.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
import argparse, io, json, re, urllib.request
from zoneinfo import ZoneInfo
import pandas as pd
import openpyxl

ROOT=Path(__file__).resolve().parent
EPE_PAGE="https://www.epe.gov.br/pt/publicacoes-dados-abertos/publicacoes/garantias-fisicas-vigentes-e-futuras"
EPE_BASE="https://www.epe.gov.br/sites-pt/publicacoes-dados-abertos/publicacoes/PublicacoesArquivos/publicacao-755/"
SIGA_URL="https://dadosabertos.aneel.gov.br/dataset/6d90b77c-c5f5-4d81-bdec-7bc619494bb9/resource/11ec447d-698d-4ab8-977f-b424d5deee6a/download/siga-empreendimentos-geracao.csv"
RALIE_URL="https://dadosabertos.aneel.gov.br/dataset/57e4b8b5-a5db-40e6-9901-27ca629d0477/resource/8a794ee4-3d41-4ce7-a80a-ae7702a16b7b/download/ralie-unidade-geradora-atual.csv"
PLAN_URL="https://www.epe.gov.br/sites-pt/publicacoes-dados-abertos/publicacoes/PublicacoesArquivos/publicacao-305/topico-875/Apresentacao_Carga_PLAN%202027-2031.pdf"
# PLAN 2027–2031, publicado em 08/12/2026: tabelas carga global e MMGD total.
PLAN={2027:(89268,9409),2028:(92538,10098),2029:(97686,10793),2030:(102577,11478),2031:(106239,12102)}
SOURCES=("Hidráulica","Eólica","Solar","Biomassa","Térmica","Nuclear")
def fetch(url):
    req=urllib.request.Request(url,headers={"User-Agent":"Painel-Energia/1.0 (consulta de dados abertos)"})
    with urllib.request.urlopen(req,timeout=35) as f:
        return f.read()
def keys(value):
    return tuple(sorted(set(re.findall(r'\d{6}-\d',str(value)))))
def stamp(value):
    try:
        d=date.fromisoformat(str(value)[:10])
        return d if d.year>=2000 else None
    except ValueError:return None
def csvdata(blob):
    try:return pd.read_csv(io.BytesIO(blob),sep=";",dtype=str,encoding="utf-8-sig")
    except UnicodeDecodeError:return pd.read_csv(io.BytesIO(blob),sep=";",dtype=str,encoding="cp1252")
def source(plant):
    t=plant["SigTipoGeracao"]
    if t in ("UHE","PCH","CGH"):return "Hidráulica"
    if t=="EOL":return "Eólica"
    if t=="UFV":return "Solar"
    if t=="UTN":return "Nuclear"
    if t=="UTE":return "Biomassa" if str(plant["DscOrigemCombustivel"]).casefold()=="biomassa" else "Térmica"
    return None
def annual_weight(year,entry):
    start=date(year,1,1);end=date(year+1,1,1)
    return max(0,(end-max(start,entry)).days)/(end-start).days
def build(epe,siga,ralie,asof,epe_url,plan=PLAN):
    w=openpyxl.load_workbook(io.BytesIO(epe),read_only=True,data_only=True)
    obs=" ".join(str(r[0]) for r in w["Observações"].values if r[0])
    ref=re.search(r"Data de Referência:\s*(\d{2}/\d{2}/\d{4})",obs)
    if not ref: raise ValueError("Referência oficial EPE ausente")
    gf_date=datetime.strptime(ref[1],"%d/%m/%Y").date()
    s=csvdata(siga);r=csvdata(ralie)
    sigad=stamp(s.DatGeracaoConjuntoDados.iloc[0]);ralied=stamp(r.DatRalie.iloc[0])
    if not sigad or not ralied or max(gf_date,sigad,ralied)>asof:raise ValueError("Snapshot futuro/inválido")
    # Chave CEG sem versão do ato; grupos EPE são tratados como uma única parcela GF.
    s["key"]=s.CodCEG.map(lambda x:next(iter(keys(x)),None))
    stocks={}
    for k,a in s.dropna(subset=["key"]).groupby("key"):
        if a.DscFaseUsina.nunique()==1 and a.SigTipoGeracao.nunique()==1:
            stocks[k]=a.iloc[0]
    schedules={}
    r["key"]=r.CodCEG.map(lambda x:next(iter(keys(x)),None))
    for k,a in r.dropna(subset=["key"]).groupby("key"):
        ds=[stamp(v) for v in a.DatPrevisaoOpComercialSFG]
        # Sem todas as datas não inventar entrada; só usinas novas, não ampliações da base.
        if ds and all(d is not None and d>=sigad for d in ds): schedules[k]=max(ds)
    g=defaultdict(lambda:defaultdict(float))
    for sh in list(w)[1:]:
        if tuple(next(sh.values))[:3]!=("CEG","Nome","Garantia Física (MWmed)"):raise ValueError("Layout GF alterado")
        for row in list(sh.values)[1:]:
            ceg,name,gf,act=row[:4]
            k=keys(ceg)
            if not k or not isinstance(gf,(int,float)) or gf<0 or not act:continue
            # parcelas distintas do mesmo ato (ex. Belo Monte) somadas; atos alternativos nunca somados.
            g[k][str(act).strip()]+=gf
    base=defaultdict(float); future=[]; missing=defaultdict(float); ambiguous=0; acts_delta=0.0
    for k,acts in g.items():
        # Sem início de vigência dos atos no arquivo EPE: variante conservadora, menor GF por CEG/grupo.
        gf=min(acts.values())
        if len(acts)>1:
            ambiguous+=1;acts_delta+=max(acts.values())-gf
        if not all(i in stocks for i in k):
            missing["sem_correspondencia_siga"]+=gf;continue
        plants=[stocks[i] for i in k];srcs={source(p) for p in plants};phases={p["DscFaseUsina"] for p in plants}
        if len(srcs)!=1 or None in srcs:
            missing["fonte_indefinida"]+=gf;continue
        src=srcs.pop()
        if phases=={"Operação"}:base[src]+=gf
        elif len(k)==1 and phases.issubset({"Construção","Construção não iniciada"}) and k[0] in schedules:
            future.append((src,gf,schedules[k[0]]))
        else:missing["sem_cronograma_validado"]+=gf
    if len(base)!=len(SOURCES) or sum(base.values())<50000:raise ValueError("Cobertura insuficiente de GF")
    rows=[]
    for y,(load,mmgd) in sorted(plan.items()):
        if y<asof.year:continue
        src={k:round(base[k]+sum(gf*annual_weight(y,entry) for name,gf,entry in future if name==k),3) for k in SOURCES}
        offer=round(sum(src.values())+mmgd,3);balance=round(load-offer,3)
        rows.append(dict(ano=y,carga_mwmed=load,**{"geracao_por_fonte":src},mmgd_mwmed=mmgd,oferta_mwmed=offer,
                         saldo_mwmed=balance,saldo_pct=round(100*balance/load,3),classificacao="sobra" if balance<0 else "déficit" if balance>0 else "equilíbrio"))
    return dict(schema=1,referencias={"gf":gf_date.isoformat(),"siga":sigad.isoformat(),"ralie":ralied.isoformat(),"plan":"2026-12-08"},
                fontes={"gf":epe_url,"siga":SIGA_URL,"ralie":RALIE_URL,"plan":PLAN_URL},
                base_gf_mwmed={k:round(v,3) for k,v in base.items()},expansao_gf_mwmed=round(sum(v for _,v,_ in future),3),
                gf_excluida_mwmed={k:round(v,3) for k,v in missing.items()},ceg_atos_alternativos=ambiguous,
                amplitude_atos_mwmed=round(acts_delta,3),linhas=rows,
                metodo="Carga global PLAN menos GF certificada de usinas em operação (SIGA), entradas novas com previsão completa RALIE ponderada por dias do ano, e MMGD total PLAN. Para atos alternativos de GF sem vigência explícita usa-se a menor GF; atos iguais de parcelas são somados. Cenário estático: não inclui GF não cadastrada, ampliação de usina já em operação, novas outorgas, desativações, revisões futuras ou restrições operativas; saldo indicativo, não garantia de suprimento nem contratação.",
                data_coleta=asof.isoformat())
def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=ROOT);p.add_argument("--asof",type=date.fromisoformat,default=datetime.now(ZoneInfo("America/Sao_Paulo")).date());p.add_argument("--local",nargs=3,type=Path);p.add_argument("--force",action="store_true");a=p.parse_args()
    out=a.root/"dados/panorama/balanco_estrutural.json"
    if out.exists() and not(a.force or a.local):
        old=json.loads(out.read_text())
        if (a.asof-date.fromisoformat(old["data_coleta"])).days<7:return
    if a.local:
        e,s,r=[x.read_bytes() for x in a.local];url=EPE_BASE+"GarantiasFisicas_2026_10.xlsx"
    else:
        html=fetch(EPE_PAGE).decode("utf-8",errors="replace")
        candidates=sorted(set(re.findall(r"GarantiasFisicas_20\d\d_\d\d\.xlsx",html)))
        if not candidates:raise ValueError("Nenhuma planilha de garantia física encontrada")
        url=EPE_BASE+candidates[-1];e,s,r=fetch(url),fetch(SIGA_URL),fetch(RALIE_URL)
    v=build(e,s,r,a.asof,url)
    if not v["linhas"]:raise ValueError("Atualizar projeção PLAN antes de publicar o saldo")
    # Não substituir uma publicação anterior por fontes regredidas.
    if out.exists():
        old=json.loads(out.read_text())
        if any(v["referencias"][k]<old["referencias"][k] for k in ("gf","siga","ralie")):raise ValueError("Referência oficial regrediu")
    out.parent.mkdir(parents=True,exist_ok=True);tmp=out.with_suffix(".tmp")
    tmp.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding="utf-8");tmp.replace(out)
    print("Balanço estrutural",v["referencias"],[(r["ano"],r["saldo_mwmed"]) for r in v["linhas"]])
if __name__=="__main__":main()
