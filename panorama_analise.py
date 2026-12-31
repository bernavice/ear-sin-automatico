"""Insumos auditáveis e publicação de análise IA sem reutilizar texto desatualizado.

A análise interpretativa é gravada pelo agente autorizado em dados/panorama/analise_ia.json.
O GitHub Actions não chama um modelo externo: se os insumos mudarem, a leitura
automática baseada em regras é exibida, claramente identificada, até nova análise.
"""
from pathlib import Path
from datetime import date
import hashlib
import json
import math
import re
import pandas as pd

MONTHS = ("JAN","FEV","MAR","ABR","MAI","JUN","JUL","AGO","SET","OUT","NOV","DEZ")
IDS = ("curto","medio","longo")

def read_optional(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}

def num(x):
    try:
        v=float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None

def date_pt(x):
    try: return date.fromisoformat(x).strftime("%d/%m/%Y")
    except (TypeError, ValueError): return "—"

def fmt(x,n=1):
    return "—" if num(x) is None else f"{float(x):,.{n}f}".replace(",","X").replace(".",",").replace("X",".")

def mkey(y,m):
    return y*12+m-1

def monthfmt(k):
    y,m=divmod(k,12)
    return f"{y:04}-{m+1:02}"

def delivery(product):
    if re.fullmatch(r"20\d\d",product):
        y=int(product); return mkey(y,1),mkey(y,12)
    a=re.fullmatch(r"([A-Z]{3})/(\d\d)",product)
    if a and a[1] in MONTHS:
        k=mkey(2000+int(a[2]),MONTHS.index(a[1])+1);return k,k
    a=re.fullmatch(r"Q([1-4])_(\d\d)",product)
    if a:
        k=mkey(2000+int(a[2]),(int(a[1])-1)*3+1);return k,k+2
    return None

def market_curve(root,asof):
    try:
        t=pd.read_csv(root/"dados/precos_mercado_diario.csv",dtype={"APELIDO":str,"DIA":str})
    except (OSError,ValueError):
        return []
    start=mkey(asof.year,asof.month)+1
    t=t[t.DIA.le(asof.isoformat())]
    out=[]
    for prod,a in t.groupby("APELIDO"):
        p=prod.upper().strip(); rng=delivery(p)
        if rng is None or rng[1]<start:continue
        a=a.sort_values("DIA");r=a.iloc[-1];prev=a.iloc[-2] if len(a)>1 else None
        v=num(r.PRECO_MEDIO)
        if v is None:continue
        x=num(prev.PRECO_MEDIO) if prev is not None else None
        out.append(dict(produto=p,inicio=monthfmt(rng[0]),fim=monthfmt(rng[1]),
                        data=str(r.DIA),preco=v,volume_mwh=num(r.get("VOLUME_MWH")),
                        negocios=num(r.get("NEGOCIOS")),delta_pct=(v/x-1)*100 if x else None,
                        dias_desde_negocio=(asof-date.fromisoformat(str(r.DIA))).days))
    return sorted(out,key=lambda r:(r["inicio"],r["fim"],r["produto"]))

def pick(d,keys):
    return {k:d.get(k) for k in keys}

SUBS_HIDRO = (
    ("SIN","earsin","enasinabs","enasinmlt"),
    ("SE/CO","earse","enaseabs","enasemlt"),
    ("Sul","earsu","enasuabs","enasunmlt"),
    ("Nordeste","earne","enaneabs","enanenmlt"),
    ("Norte","earn","enanabs","enannmlt"),
)

def history_summary(root, pano, asof):
    """Compara a mesma época do ano, sem assumir dados ausentes como zero.
    EAR: estoque na data exata. ENA: soma da ENA diária / soma da MLT
    diária, do início do mês à mesma data de corte; exige todos os dias.
    Cada fonte tem sua própria data. Anos anteriores ausentes ficam explícitos.
    """
    result={}
    for key in ("ear","ena"):
        ref=(pano.get(key) or {}).get("data")
        try:
            cutoff=date.fromisoformat(ref)
            if cutoff>asof: continue
            t=pd.read_csv(root/f"dados/{key}_diaria.csv",sep=";",decimal=",")
            t["data"]=pd.to_datetime(t["data"],format="%Y-%m-%d",errors="coerce")
            t=t.dropna(subset=["data"])
        except (OSError,ValueError,TypeError,KeyError):
            continue
        rows=[]
        for sub,ear_col,abs_col,mlt_col in SUBS_HIDRO:
            vals=[]
            for year in range(cutoff.year-5,cutoff.year+1):
                try: end=date(year,cutoff.month,cutoff.day)
                except ValueError: continue
                if key=="ear":
                    a=t.loc[t.data.eq(pd.Timestamp(end))]
                    value=num(a.iloc[0].get(ear_col)) if len(a)==1 else None
                    if value is not None and not 0<=value<=100: value=None
                else:
                    a=t.loc[t.data.between(pd.Timestamp(end.replace(day=1)),pd.Timestamp(end))]
                    if len(a)!=end.day or a.data.nunique()!=end.day or not {abs_col,mlt_col}.issubset(a.columns):
                        continue
                    av=[num(v) for v in a[abs_col]]; mv=[num(v) for v in a[mlt_col]]
                    value=100*sum(av)/sum(mv) if all(v is not None and v>=0 for v in av) and all(v is not None and v>0 for v in mv) else None
                if value is not None: vals.append({"ano":year,"valor":round(value,3)})
            current=next((v["valor"] for v in vals if v["ano"]==cutoff.year),None)
            prev=[v["valor"] for v in vals if v["ano"]<cutoff.year]
            avg=round(sum(prev)/len(prev),3) if prev else None
            rows.append(dict(submercado=sub,atual=current,anos=vals,anos_anteriores=len(prev),
                             media_5=avg,min_5=min(prev) if prev else None,max_5=max(prev) if prev else None,
                             delta_pp=round(current-avg,3) if current is not None and avg is not None else None,
                             posicao=1+sum(v>current for v in prev) if current is not None and prev else None))
        result[key]={"data":ref,"metodo":"estoque na mesma data" if key=="ear" else "ENA/MLT ponderada desde o primeiro dia do mês até a data de corte",
                     "anos_referencia":list(range(cutoff.year-5,cutoff.year)),"linhas":rows}
    return result

def structural_inputs(deck, asof):
    """Primeiro componente (demanda do deck) e MMGD em separado.
    Não inferir sobra de energia/contratos sem oferta comparável validada.
    """
    result={}
    for g in deck.get("grupos",[]):
        kind=g.get("tipo")
        if kind not in ("mercado","mmgd"): continue
        result[kind]={"referencia":g.get("atual",{}).get("referencia"),"arquivo":g.get("atual",{}).get("arquivo"),
                      "unidade":g.get("unidade"),"anual":[a for a in g.get("anual",[]) if a.get("ano",0)>asof.year and a.get("meses_atual")==12]}
    return result

def build_inputs(root,pano,asof):
    nw=read_optional(root/"dados/newave_resumo.json")
    ep=read_optional(root/"graficos/ena_longo_prazo.json")
    start=mkey(asof.year,asof.month)+1
    monthly=[]
    for i,p in enumerate(nw.get("periodos",[])):
        if "ano" not in p or "mes" not in p:continue
        k=mkey(int(p["ano"]),int(p["mes"]))
        if not start<=k<start+12 or p.get("realizado"):continue
        row={"mes":monthfmt(k)}
        for var,field in (("SE/CO","pld_seco"),("Nordeste","pld_ne"),("Norte","pld_n"),("GSF","gsf_ajuste_pp"),("EAR SIN","ear_sin")):
            seq=nw.get("mensal",{}).get(var,[])
            if i<len(seq) and isinstance(seq[i],dict):
                row[field]=pick(seq[i],("media","cvar","epar","n"))
        monthly.append(row)
    annual=[]
    for y,row in nw.get("anual",{}).get("SE/CO",{}).items():
        if mkey(int(y),12)<start:continue
        annual.append(dict(ano=int(y),pld_seco=pick(row,("media","cvar","epar","n","parcial","periodo")),
                           gsf_ajuste_pp=nw.get("anual",{}).get("GSF",{}).get(y),
                           ear_sin=nw.get("anual",{}).get("EAR SIN",{}).get(y),
                           negocio=nw.get("mercado_anual",{}).get(y)))
    revs=ep.get("revisoes",[])
    curr=next((r for r in revs if r.get("label")==ep.get("atual")),{})
    prev=next((r for r in revs if r.get("label")==ep.get("anterior")),{})
    enap={}
    for sub,ms in curr.get("data",{}).get("VE",{}).items():
        before=prev.get("data",{}).get("VE",{}).get(sub,{})
        enap[sub]=[dict(mes=k[:7],pct_mlt=v,anterior_pct_mlt=before.get(k))
                   for k,v in sorted(ms.items()) if monthfmt(start)<=k[:7]<=monthfmt(start+12)]
    d=pano.get("ipdo",{})
    deck=read_optional(root/"dados/comparativo_decks_newave.json")
    mmgd=[]
    for g in deck.get("grupos",[]):
        if g.get("tipo")!="mmgd":continue
        for a in g.get("anual",[]):
            if a.get("ano",0)<asof.year:continue
            x=next((r for r in a.get("linhas",[]) if r.get("nome")=="SIN"),None)
            if x: mmgd.append(dict(ano=a["ano"],unidade=g.get("unidade"),**x))
    return dict(schema=1,edicao=asof.isoformat(),
                periodos={"curto":[monthfmt(start),monthfmt(start+2)],"medio":[monthfmt(start+3),monthfmt(start+11)],"longo":[monthfmt(start+12),None]},
                pld_data=pano.get("pld_data"),pld_diario=pano.get("pld_diario",[]),pld_mtd=pano.get("pld_mtd",[]),
                ear=pano.get("ear",{}),ena=pano.get("ena",{}),gsf=pano.get("gsf",{}),
                hidrologia_historica=history_summary(root,pano,asof),estrutura=structural_inputs(deck,asof),
                ipdo_data=pano.get("ipdo_data"),balanco=d.get("balanco",[]),destaques=d.get("destaques",[]),
                demanda=d.get("demanda_maxima"),curtailment=d.get("curtailment_painel_ons"),termicas=d.get("termicas_por_motivo",{}).get("sin"),
                modulacao=pano.get("modulacao",[]),mod_ate=pano.get("mod_ate"),
                mercado=market_curve(root,asof),decomp=pano.get("decomp",[]),
                newave={"referencia":nw.get("newave_referencia"),"series":nw.get("quantidade_series"),"mensal":monthly,"anual":annual,"mmgd":mmgd},
                ena_projecao={"revisao":ep.get("atual"),"anterior":ep.get("anterior"),"cenario":"VE","dados":enap})

def digest(inputs):
    return hashlib.sha256(json.dumps(inputs,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def quote(r):
    return f'{r["produto"]}: R$ {fmt(r["preco"],2)}/MWh ({date_pt(r["data"])})'

def rules(x):
    """Leitura determinística de apoio, não rotulada como texto produzido por IA."""
    p=next((r for r in x.get("pld_diario",[]) if r.get("submercado")=="SE/CO"),{})
    e=x.get("ear",{});ena=x.get("ena",{});gsf=x.get("gsf",{})
    m=x.get("mercado",[]);nw=x.get("newave",{});months=nw.get("mensal",[])
    cur=x["periodos"]["curto"];med=x["periodos"]["medio"];lo=x["periodos"]["longo"][0]
    short=[r for r in m if cur[0]<=r["inicio"]<=cur[1] and r["fim"]<=cur[1]]
    medium=[r for r in m if med[0]<=r["inicio"]<=med[1] and r["fim"]<=med[1]]
    long=[r for r in m if r["inicio"]>=lo and re.fullmatch("20\\d\\d",r["produto"])]
    monthly_short=[r for r in months if cur[0]<=r["mes"]<=cur[1] and num(r.get("pld_seco",{}).get("media")) is not None]
    monthly_med=[r for r in months if med[0]<=r["mes"]<=med[1] and num(r.get("pld_seco",{}).get("media")) is not None]
    cut=(x.get("curtailment") or {}).get("fontes",[])
    c=next((r for r in cut if r.get("fonte")=="Total"),{})
    a=[r for r in nw.get("anual",[]) if str(r["ano"])>=lo[:4]]
    svals=[r["pld_seco"]["media"] for r in monthly_short]
    mvals=[r["pld_seco"]["media"] for r in monthly_med]
    spot=num(p.get("media"));e1=num(e.get("earsin"));en=num(ena.get("enasinpp"))
    short_vies=("Alívio no spot; prêmio futuro" if spot is not None and short and all(r["preco"]>spot for r in short) else "Monitorar reversões")
    medium_vies=("Pressão sazonal de alta" if svals and mvals and sum(mvals)/len(mvals)>sum(svals)/len(svals) else "Cenário sazonal a confirmar")
    long_vies="Risco estrutural e dispersão"
    short_text=f'PLD SE/CO de {date_pt(x.get("pld_data"))}: R$ {fmt(spot,2)}/MWh. EAR SIN {fmt(e1)}%; ENA diária SIN {fmt(en)}% MLT.'
    hist=x.get("hidrologia_historica",{})
    eh=next((r for r in hist.get("ear",{}).get("linhas",[]) if r["submercado"]=="SIN"),{})
    nh=next((r for r in hist.get("ena",{}).get("linhas",[]) if r["submercado"]=="SIN"),{})
    if eh.get("anos_anteriores")==5 and eh.get("delta_pp") is not None:
        short_text+=f' EAR SIN: {fmt(eh["atual"])}%, ante {fmt(eh["media_5"])}% na média da mesma data dos cinco anos anteriores.'
    if nh.get("atual") is not None:
        short_text+=f' ENA SIN média do mês até {date_pt(hist["ena"]["data"])}: {fmt(nh["atual"])}% MLT.'
    if short:short_text+=' Negócios recentes: '+ '; '.join(quote(r) for r in short[:2])+'.'
    if svals:short_text+=f' NEWAVE: médias mensais entre R$ {fmt(min(svals),2)} e {fmt(max(svals),2)}/MWh no horizonte.'
    medium_text=(f'NEWAVE: médias mensais entre R$ {fmt(min(mvals),2)} e {fmt(max(mvals),2)}/MWh nos meses disponíveis.' if mvals else 'Sem projeção mensal NEWAVE verificável neste horizonte.')
    if medium:medium_text+=' Negócios recentes: '+ '; '.join(quote(r) for r in medium[:2])+'.'
    if num(gsf.get("projecao_mes")) is not None:medium_text+=f' Ajuste GSF estimado no mês: {fmt(gsf["projecao_mes"]-100)}% (fator {fmt(gsf["projecao_mes"])}%), não realizado.'
    medium_text+=' O armazenamento que encerrar a estação úmida condiciona risco e despacho no período seco; revisões da hidrologia podem deslocar a curva futura.' 
    long_text='Negócios anuais: '+ '; '.join(quote(r) for r in long[:3])+'.' if long else 'Sem negócios anuais disponíveis para o horizonte.'
    if a:
        q=a[0];long_text+=f' NEWAVE {q["ano"]}: PLD médio SE/CO R$ {fmt(q["pld_seco"].get("media"),2)}/MWh.'
    if num(c.get("pct")) is not None:long_text+=f' Corte renovável de {fmt(c["pct"])}% na última leitura GNRa, não projeção.'
    demand=x.get("estrutura",{}).get("mercado",{}).get("anual",[])
    vals=[(r["ano"],next((v.get("atual") for v in r.get("linhas",[]) if v.get("nome")=="SIN"),None)) for r in demand]
    vals=[(y,v) for y,v in vals if num(v) is not None]
    if len(vals)>=2:
        long_text+=f' Mercado do deck: {fmt(vals[0][1],0)} MWm em {vals[0][0]} e {fmt(vals[-1][1],0)} MWm em {vals[-1][0]}; sem oferta e contratação compatíveis, não é evidência de sobra ou sobrecontratação.'
    return [
      dict(id="curto",vies=short_vies,texto=short_text,atencao="Acompanhar chuvas, descolamento regional, restrições e risco de modulação horária."),
      dict(id="medio",vies=medium_vies,texto=medium_text,atencao="Acompanhar armazenamento ao fim do período úmido, GSF e revisões de ENA e PLD."),
      dict(id="longo",vies=long_vies,texto=long_text,atencao="Acompanhar expansão da oferta e transmissão, preço de captura, liquidez e cenários extremos.")
    ]

def enrich(root,pano,asof):
    x=build_inputs(root,pano,asof);h=digest(x)
    f=root/"dados/panorama/analise_ia.json"; note=read_optional(f)
    rows=note.get("horizontes",[])
    valid=(note.get("schema")==1 and note.get("insumos_sha256")==h and note.get("data")==asof.isoformat()
           and isinstance(rows,list) and len(rows)==3 and all(isinstance(r,dict) for r in rows)
           and tuple(r.get("id") for r in rows)==IDS
           and all(isinstance(r.get(k),str) and 1<=len(r[k])<=lim for r in rows for k,lim in (("vies",90),("texto",850),("atencao",350))))
    pano["analise_insumos"]=x
    pano["analise_insumos_hash"]=h
    pano["analise_mercado"]=dict(origem="ia" if valid else "regras",data=asof.isoformat(),
               horizontes=rows if valid else rules(x),insumos_sha256=h,
               ultima_ia=note.get("data") if note.get("schema")==1 else None)
    return pano

