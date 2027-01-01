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
DRIVERS = ("conjuntural","estrutural","regulatorio")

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
                balanco_estrutural=read_optional(root/"dados/panorama/balanco_estrutural.json"),curtailment_periodos=pano.get("curtailment_periodos",{}),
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
    """Leitura sucinta de contingência, sem rótulo IA."""
    hist=x.get("hidrologia_historica",{})
    eh=next((r for r in hist.get("ear",{}).get("linhas",[]) if r["submercado"]=="SIN"),{})
    nh=next((r for r in hist.get("ena",{}).get("linhas",[]) if r["submercado"]=="SIN"),{})
    e=num(eh.get("atual"));en=num(nh.get("atual"))
    h=f'EAR SIN {fmt(e)}%'
    if eh.get("anos_anteriores")==5 and e is not None:
        h+=f' ({fmt(eh["min_5"])}–{fmt(eh["max_5"])}% nos cinco anos anteriores)'
    h+=f'; ENA do mês {fmt(en)}% MLT'
    if nh.get("anos_anteriores")==5 and en is not None:
        h+=f' ({fmt(nh["min_5"])}–{fmt(nh["max_5"])}% anteriores)'
    else:h+=' (faixa histórica indisponível)'
    p=next((r for r in x.get("pld_diario",[]) if r.get("submercado")=="SE/CO"),{})
    short=f'{h}. PLD SE/CO R$ {fmt(p.get("media"),2)}/MWh; hidrologia e intercâmbio condicionam o spot.'
    market=x.get("mercado",[]);months=x.get("newave",{}).get("mensal",[]);med=x["periodos"]["medio"]
    mvals=[r["pld_seco"]["media"] for r in months if med[0]<=r["mes"]<=med[1] and num(r.get("pld_seco",{}).get("media")) is not None]
    medium=f'NEWAVE no médio prazo: R$ {fmt(min(mvals),2)}–{fmt(max(mvals),2)}/MWh.' if mvals else 'Sem projeção mensal verificável.'
    gsf=x.get("gsf",{});g=num(gsf.get("ytd"))
    if g is not None:medium+=f' Ajuste GSF acumulado {fmt(g-100,1)}%.'
    medium+=' Recuperação dos reservatórios reduz risco do período seco e pode comprimir a curva futura; reversão das chuvas muda o cenário.'
    rows=[r for r in x.get("balanco_estrutural",{}).get("linhas",[]) if num(r.get("saldo_mwmed")) is not None]
    long='Saldo estrutural sem fontes comparáveis.'
    if rows:
        first,last=rows[0],rows[-1];long=f'Cenário GF/PLAN: {first["classificacao"]} de {fmt(abs(first["saldo_mwmed"]),0)} MWm em {first["ano"]} e {last["classificacao"]} de {fmt(abs(last["saldo_mwmed"]),0)} MWm em {last["ano"]}. Não equivale a sobrecontratação ou segurança de suprimento.'
    cuts=x.get("curtailment_periodos",{}).get("linhas",[])
    cvals=[f'{r["fonte"]} {fmt(r["ytd"]["pct"])}%' for r in cuts if num(r.get("ytd",{}).get("pct")) is not None]
    if cvals:long+=' Corte acumulado: '+', '.join(cvals)+'.'
    return [
      dict(id="curto",vies="Hidrologia e PLD",texto=short,atencao="Acompanhar chuvas e descolamentos regionais."),
      dict(id="medio",vies="Transmissão do risco hídrico à curva",texto=medium,atencao="Acompanhar armazenamento ao fim da estação úmida."),
      dict(id="longo",vies="Oferta energética e crescimento da carga",texto=long,atencao="Acompanhar entradas de usinas, transmissão, demanda e preço de captura.")
    ]

def fundamental_rules(x):
    """Explicita a condição operativa e seu mecanismo de preço, sem notícias presumidas."""
    hist=x.get("hidrologia_historica",{})
    def row(kind,sub):
        return next((r for r in hist.get(kind,{}).get("linhas",[]) if r.get("submercado")==sub),{})
    ear,ena=row("ear","SIN"),row("ena","SIN")
    e=num(ear.get("atual")); n=num(ena.get("atual"))
    eavg=num(ear.get("media_5"))
    est="não classificado" if e is None or eavg is None or ear.get("anos_anteriores")!=5 else ("acima" if e>eavg else "abaixo" if e<eavg else "em linha")+" da média histórica"
    afl="sem ENA mensal verificável" if n is None else ("favoráveis" if n>100 else "desfavoráveis" if n<100 else "em linha com a MLT")
    text=f'EAR SIN {fmt(e)}% ({est}); afluências {afl}, ENA {fmt(n)}% MLT.'
    if n is not None:
        text+=(" ENA acima da MLT tende a reduzir o custo de oportunidade da água e o PLD, se persistir." if n>100 else " ENA abaixo da MLT, se persistir, tende a elevar o valor da água e o risco de despacho térmico." if n<100 else " A direção do PLD depende da recuperação dos estoques, carga e restrições.")
    regional=[f'{sub}: {fmt(row("ena",sub).get("atual"))}% MLT' for sub in ("SE/CO","Sul","Nordeste","Norte") if num(row("ena",sub).get("atual")) is not None]
    if regional:text+=" "+ "; ".join(regional)+"."
    text+=" Calor pode elevar a carga; clima/ENSO requer boletim oficial atualizado."
    rows=[r for r in x.get("balanco_estrutural",{}).get("linhas",[]) if num(r.get("saldo_mwmed")) is not None]
    st="Balanço estrutural sem dados comparáveis."
    if rows:
        a,b=rows[0],rows[-1]
        st=f'Cenário GF/PLAN: {a["classificacao"]} de {fmt(abs(a["saldo_mwmed"]),0)} MWm em {a["ano"]} e {b["classificacao"]} de {fmt(abs(b["saldo_mwmed"]),0)} em {b["ano"]}.'
    st+=" Renováveis e MMGD podem reduzir a carga líquida e o preço diurno, mas intermitência e gargalos exigem flexibilidade, podem elevar preços em rampas e restringir geração. Sobra indicativa não garante suprimento nem sobrecontratação."
    return [
        dict(id="conjuntural",vies="Condição operativa e hidrometeorologia",texto=text,atencao="Chuvas por bacia, ENA, armazenamento, carga, intercâmbio e despacho."),
        dict(id="estrutural",vies="Oferta, demanda e flexibilidade",texto=st,atencao="Novas usinas, MMGD, transmissão, cortes e preço de captura."),
        dict(id="regulatorio",vies="Status regulatório não verificado nesta leitura",texto="CVaR, mínimos operativos e demais parâmetros de NEWAVE/DECOMP/DESSEM podem modificar o valor da água, despacho e CMO/PLD. Maior aversão ao risco tende a favorecer preservação de estoques; efeito no preço depende das restrições e cenários. Não se presume alteração em vigor sem fonte oficial.",atencao="Deliberações CMSE, CT PMO/PLD, MME, ANEEL, ONS e CCEE; vigência e simulações.")
    ]

def valid_rows(rows, ids):
    return (isinstance(rows,list) and len(rows)==len(ids) and all(isinstance(r,dict) for r in rows)
            and tuple(r.get("id") for r in rows)==ids
            and all(isinstance(r.get(k),str) and 1<=len(r[k])<=lim for r in rows for k,lim in (("vies",90),("texto",850),("atencao",350))))

def valid_sources(sources):
    return isinstance(sources,list) and len(sources)<=8 and all(
        isinstance(s,dict) and isinstance(s.get("titulo"),str) and 1<=len(s["titulo"])<=180
        and isinstance(s.get("url"),str) and re.fullmatch(r"https://[^\s<>]{1,1000}",s["url"])
        for s in sources)

def apply_analysis(pano,x,note,asof):
    h=digest(x); rows=note.get("horizontes",[]); drivers=note.get("fundamentos",[]); sources=note.get("fontes",[])
    valid=(note.get("schema")==2 and note.get("insumos_sha256")==h and note.get("data")==asof.isoformat()
           and valid_rows(rows,IDS) and valid_rows(drivers,DRIVERS) and valid_sources(sources))
    pano["analise_insumos"]=x
    pano["analise_insumos_hash"]=h
    pano["analise_mercado"]=dict(origem="ia" if valid else "regras",data=asof.isoformat(),
               horizontes=rows if valid else rules(x), fundamentos=drivers if valid else fundamental_rules(x),
               fontes=sources if valid else [],insumos_sha256=h,ultima_ia=note.get("data") if note.get("schema") in (1,2) else None)
    return pano

def enrich(root,pano,asof):
    return apply_analysis(pano,build_inputs(root,pano,asof),read_optional(root/"dados/panorama/analise_ia.json"),asof)
