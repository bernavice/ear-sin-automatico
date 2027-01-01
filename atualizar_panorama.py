"""Infográfico executivo diário, gerado exclusivamente das bases do painel."""
from pathlib import Path
from datetime import date, datetime
from zoneinfo import ZoneInfo
from calendar import monthrange
from html import escape
import argparse
import json
import math
import pandas as pd
from atualizar_modulacao import fmt, inject_index, SUBS, NOMES
from panorama_analise import enrich
from panorama_indicadores import gsf_indicators, curtailment_indicators

ROOT = Path(__file__).resolve().parent
MES = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")
MES_EXT = ("janeiro","fevereiro","março","abril","maio","junho","julho","agosto","setembro","outubro","novembro","dezembro")
SUB_LABEL = {"SE/CO": "SE/CO", "SUL": "Sul", "NE": "Nordeste", "N": "Norte"}

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def brdate(s):
    return "/".join(str(s)[:10].split("-")[::-1]) if s else "—"

def numeric(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None

def latest_csv(path):
    t = pd.read_csv(path, sep=";", decimal=",").dropna(subset=["data"]).sort_values("data")
    if t.empty:
        raise ValueError(f"Base vazia: {path}")
    row = t.iloc[-1]
    return {k: (str(v) if k=="data" else numeric(v)) for k,v in row.items()}

def market_summary(path, asof):
    t = pd.read_csv(path)
    out = []
    for product in ("JAN/"+str(asof.year+1)[-2:], "Q1_"+str(asof.year+1)[-2:], str(asof.year+1)):
        a = t[t.APELIDO.astype(str).str.upper() == product].sort_values("DIA")
        if a.empty: continue
        last = a.iloc[-1]; prev = a.iloc[-2] if len(a)>1 else None
        p, pp = numeric(last.PRECO_MEDIO), numeric(prev.PRECO_MEDIO) if prev is not None else None
        out.append(dict(produto=product, data=str(last.DIA), preco=p, anterior_data=str(prev.DIA) if prev is not None else None,
                        delta_pct=(p/pp-1)*100 if p is not None and pp else None))
    return out

def next_projection(root, asof):
    path = root/"dados/bd_rodada_decomp.xlsx"
    if not path.exists(): return []
    t = pd.read_excel(path)
    rows=[]
    if not {"Time","Variável","Valor"}.issubset(t.columns):return rows
    if asof.month==12: y,m=asof.year+1,1
    else: y,m=asof.year,asof.month+1
    month=f"{MES[m-1]}/{y}"
    for scenario in ("VE","LI","LS"):
        a=t[t.Time.astype(str).str.lower().str.strip().eq(month)&t["Variável"].astype(str).str.upper().str.strip().eq("PLD SE/CO "+scenario)]
        if len(a)==1:
            rows.append(dict(mes=month,cenario=scenario,pld=numeric(a.iloc[0].Valor)))
    return rows

def build(root, asof):
    graf=root/"graficos"
    mod=read_json(graf/"modulacao.json")
    ip=read_json(graf/"ipdo.json")
    ins=ip.get("panorama_insumos", {})
    mre=read_json(graf/"ajuste_mre.json")
    nw_data=read_json(root/"dados/newave_resumo.json")
    gsf=gsf_indicators(mre,nw_data,asof,date.fromisoformat(mod["ultima_geracao"]))
    ops=read_json(graf/"operacao_sin/resumo.json")
    cut_periods=curtailment_indicators(ip.get("curtailment",{}).get("series",[]),ops.get("daily",[]),asof)
    ena=latest_csv(root/"dados/ena_diaria.csv")
    ear=latest_csv(root/"dados/ear_diaria.csv")
    market=market_summary(root/"dados/precos_mercado_diario.csv",asof)
    decks=read_json(root/"dados/comparativo_decks_newave.json")
    nw=next((a for g in decks.get("grupos",[]) if g["tipo"]=="mercado" for a in g.get("anual",[]) if a["ano"]==asof.year+1),None)
    nwline=next((x for x in nw["linhas"] if x["nome"]=="SIN"),None) if nw else None
    highlight=[r for r in mod["linhas"] if r["mes"]==mod["mes_atual"]
               and (r["fonte"],r["submercado"]) in {("solar","SE/CO"),("hidraulica","SE/CO"),("eolica","NE")}]
    if len(highlight)!=3 or len(mod["pld_diario"])!=4:
        raise ValueError("Panorama: os três índices de modulação e quatro preços são obrigatórios")
    return dict(schema=1, data=asof.isoformat(), mes=mod["mes_atual"], mod_ate=mod["horizonte_comum"],
                modulacao=highlight, pld_data=mod["pld_dia"], pld_diario=mod["pld_diario"], pld_mtd=mod["pld_mtd"],
                ipdo_data=ip["ipdo"]["data"], ipdo=ins, ena=ena, ear=ear, gsf=gsf, curtailment_periodos=cut_periods,
                mercado=market, newave=dict(ano=nw["ano"],**nwline) if nwline else None,
                decomp=next_projection(root,asof))

def val(v,n=2,sign=False):
    return fmt(numeric(v), n, sign)

def mes_ext(data):
    try:
        return f"{MES_EXT[int(data[5:7])-1]} de {data[:4]}"
    except (ValueError,TypeError,IndexError):
        return "mês não identificado"

def pct(v, ajuste=False):
    v=numeric(v)
    return "—" if v is None else val(v-100 if ajuste else v,2,ajuste)+"%"

def css_sign(v):
    v=numeric(v)
    return "neg" if v is not None and v<-.005 else "pos" if v is not None and v>.005 else ""

def esc(v):
    return escape(str(v)) if v is not None else "—"

def render(d):
    ip=d["ipdo"]; cargo=next((r for r in ip.get("balanco",[]) if r["fonte"]=="Carga"),{})
    peak=ip.get("demanda_maxima") or {}
    cut=ip.get("curtailment_painel_ons") or {}
    cutrows={r["fonte"]:r for r in cut.get("fontes",[])}
    gsf=d["gsf"]; date_ip=brdate(d["ipdo_data"])
    period=d["mes"][5:]+"/"+d["mes"][:4]
    pld={r["submercado"]:r for r in d["pld_diario"]}
    mtd={r["submercado"]:r for r in d["pld_mtd"]}
    se=pld["SE/CO"]["media"]; sem=mtd.get("SE/CO",{}).get("media")
    mtd_end={r.get("ultimo_dia") for r in d["pld_mtd"] if r.get("ultimo_dia")}
    mtd_days={r.get("dias") for r in d["pld_mtd"]}
    mtd_month=mes_ext(d["mes"])
    mtd_title=(f'Média de {mtd_month} até {brdate(next(iter(mtd_end)))}'
               if len(mtd_end)==1 else f'Média de {mtd_month} · cortes por submercado')
    coverage=(f'{next(iter(mtd_days))} dias completos' if len(mtd_days)==1 and None not in mtd_days else "cobertura conforme cada submercado")
    if len(mtd_end)!=1 or len(mtd_days)!=1:
        coverage=" · ".join(f'{SUB_LABEL[r["submercado"]]}: {r.get("dias","—")} dias até {brdate(r.get("ultimo_dia"))}' for r in d["pld_mtd"])
    bal={r["fonte"]:r.get("verificado") for r in ip.get("balanco",[])}
    mix=[("Hídrica",sum(bal.get(x,0) or 0 for x in ("Hidro Nacional","Itaipu Binacional")),"#007e80"),
         ("Eólica",bal.get("Eólica") or 0,"#69afa0"),("Solar",bal.get("Solar") or 0,"#e7b84e"),
         ("Térmica + nuclear",sum(bal.get(x,0) or 0 for x in ("Termo Convencional","Termo Nuclear")),"#879aa4")]
    den=sum(x[1] for x in mix)
    prices=[]; price_mtd=[]
    for s in SUBS:
        r=pld[s]; q=mtd.get(s,{})
        spread=r["media"]-se; spread_mtd=q["media"]-sem if sem is not None and q.get("media") is not None else None
        prices.append(f'<tr><td>{SUB_LABEL[s]}</td><td><b>{val(r["media"])}</b></td><td>{val(r["minimo"])}</td><td>{val(r["maximo"])}</td><td>{val(r["amplitude"])}</td><td class="{css_sign(spread)}">{val(spread,2,True)}</td></tr>')
        price_mtd.append(f'<tr><td>{SUB_LABEL[s]}</td><td><b>{val(q.get("media"))}</b></td><td>{val(q.get("minimo"))}</td><td>{val(q.get("maximo"))}</td><td>{val(q.get("amplitude"))}</td><td class="{css_sign(spread_mtd)}">{val(spread_mtd,2,True)}</td></tr>')
    history=d.get("analise_insumos",{}).get("hidrologia_historica",{})
    eh={r["submercado"]:r for r in history.get("ear",{}).get("linhas",[])}
    nh={r["submercado"]:r for r in history.get("ena",{}).get("linhas",[])}
    def bound(r,key):
        return pct(r.get(key)) if r.get("anos_anteriores")==5 else "—"
    hyd=[]
    for label,e,a in (("SIN","earsin","enasinpp"),("SE/CO","earse","enasepp"),("Sul","earsu","enasupp"),("NE","earne","enanepp"),("Norte","earn","enanpp")):
        k="Nordeste" if label=="NE" else label
        er,nr=eh.get(k,{}),nh.get(k,{})
        hyd.append(f'<tr><td>{label}</td><td>{bound(er,"min_5")}</td><td><b>{pct(er.get("atual"))}</b></td><td>{bound(er,"max_5")}</td><td>{bound(nr,"min_5")}</td><td><b>{pct(nr.get("atual"))}</b></td><td>{bound(nr,"max_5")}</td></tr>')
    mod=[]
    for fonte,sub in (("solar","SE/CO"),("hidraulica","SE/CO"),("eolica","NE")):
        r=next(x for x in d["modulacao"] if (x["fonte"],x["submercado"])==(fonte,sub))
        mod.append(f'<div class="stat"><div>{NOMES[fonte]} · {SUB_LABEL[sub]}</div><strong class="{css_sign(r["valor_rs_mwh"])}">{val(r["valor_rs_mwh"],2,True)}</strong><small>R$/MWh · {r["dias_validos"]}/{r["dias_calendario"]} dias</small></div>')
    current_factor=gsf.get("mensal")
    month_label=mes_ext(gsf.get("mes"))
    ytd_factor=gsf.get("ytd")
    forecast=gsf.get("fechamento")
    ytd_label=f'Janeiro a {month_label}'
    ytd_note=(f'GSF {pct(ytd_factor)} · ONS até {brdate(gsf.get("ons_ate"))}; meses estimados: '+", ".join(MES[i-1] for i in gsf.get("meses_estimados",[])) if gsf.get("meses_estimados") else f'GSF {pct(ytd_factor)} · realizado')
    if gsf.get("meses_ausentes"):ytd_note="Meses sem dados verificáveis: "+", ".join(MES[i-1] for i in gsf["meses_ausentes"])
    def ajuste_class(v):return css_sign(numeric(v)-100 if numeric(v) is not None else None)
    cut_periods=d.get("curtailment_periodos",{})
    cutoff=brdate(cut_periods.get("data"))
    def cutcell(r,k):
        v=r.get(k) or {}
        return f'<strong>{pct(v.get("pct"))}</strong><small>{v.get("dias",0)}/{v.get("esperados",0)} dias</small>'
    cut_table="".join(f'<tr><td><b>{esc(r["fonte"])}</b></td><td>{cutcell(r,"mes")}</td><td>{cutcell(r,"ytd")}</td><td><strong>{pct(r.get("fechamento"))}</strong><small>{esc(r.get("fechamento_status"))}</small></td></tr>' for r in cut_periods.get("linhas",[]))
    structural=d.get("analise_insumos",{}).get("balanco_estrutural",{})
    struct_rows=[];source_rows=[]
    for r in structural.get("linhas",[]):
        saldo=r.get("saldo_mwmed")
        src=r.get("geracao_por_fonte",{})
        cells="".join(f'<td>{val(src.get(k),0)}</td>' for k in ("Hidráulica","Eólica","Solar","Biomassa","Térmica","Nuclear"))
        struct_rows.append(f'<tr><td>{r["ano"]}</td><td>{val(r["carga_mwmed"],0)}</td><td><b>{val(r["oferta_mwmed"],0)}</b></td><td class="{css_sign(-saldo)}"><b>{val(saldo,0,True)}</b><small>{esc(r["classificacao"])} · {val(r["saldo_pct"],1,True)}%</small></td></tr>')
        source_rows.append(f'<tr><td>{r["ano"]}</td>{cells}<td>{val(r["mmgd_mwmed"],0)}</td></tr>')
    struct_table="".join(struct_rows) or '<tr><td colspan="4">Sem saldo estrutural verificável para o horizonte.</td></tr>'
    refs=structural.get("referencias",{})
    source_links=" · ".join(f'<a href="{esc(structural.get("fontes",{}).get(k))}" target="_blank" rel="noopener noreferrer">{label} {brdate(refs.get(k))}</a>' for k,label in (("gf","EPE GF"),("siga","SIGA"),("ralie","RALIE"),("plan","PLAN")) if refs.get(k))
    mkt="".join(f'<tr><td>{esc(x["produto"])}</td><td>{val(x["preco"])}</td><td class="{css_sign(x["delta_pct"])}">{val(x["delta_pct"],1,True)}%</td><td>{brdate(x["data"])}</td></tr>' for x in d["mercado"])
    dec="".join(f'<tr><td>{esc(x["cenario"])}</td><td>{val(x["pld"])}</td></tr>' for x in d["decomp"])
    decomp_month=esc(d["decomp"][0]["mes"]) if d["decomp"] else "—"
    total=cutrows.get("Total",{})
    cut_lines="".join(f'<tr><td>{k}</td><td>{val(cutrows.get(k,{}).get("corte_mwmed"),0)}</td><td>{val(cutrows.get(k,{}).get("pct"),1)}%</td></tr>' for k in ("Eólica","Solar"))
    t=ip.get("termicas_por_motivo",{}).get("sin",{})
    mix_html="".join(f'<span style="width:{100*v/den:.4f}%;background:{c}"></span>' for _,v,c in mix) if den else ""
    mix_legend="".join(f'<span><i style="background:{c}"></i>{n} <b>{val(100*v/den,1)}%</b></span>' for n,v,c in mix) if den else "Sem dados"
    news="".join(f'<li>{esc(n)}</li>' for n in ip.get("destaques",[])[:3])
    delta=peak.get("verificada_mw",0)-peak.get("recorde_mw",0) if peak.get("verificada_mw") is not None and peak.get("recorde_mw") is not None else None
    analysis=d["analise_mercado"]
    labels={"curto":"Curto prazo · até 3 meses","medio":"Médio prazo · do 4º ao 12º mês","longo":"Longo prazo · acima de 12 meses"}
    analysis_source=("Análise da IA · edição "+brdate(analysis["data"]) if analysis["origem"]=="ia" else "Leitura automática por regras · aguardando revisão da IA")
    analysis_cards="".join(
        f'<article class="horizonte" data-horizonte="{esc(r["id"])}"><h3>{labels[r["id"]]}</h3>'
        f'<b class="vies">{esc(r["vies"])}</b><p>{esc(r["texto"])}</p>'
        f'<p class="atencao"><b>Monitorar:</b> {esc(r["atencao"])}</p></article>'
        for r in analysis["horizontes"])
    driver_labels={"conjuntural":"Conjuntural · condição operativa","estrutural":"Estrutural · oferta, demanda e renováveis","regulatorio":"Regulatório · operação e precificação"}
    driver_cards="".join(
        f'<article class="horizonte" data-fundamento="{esc(r["id"])}"><h3>{driver_labels[r["id"]]}</h3>'
        f'<b class="vies">{esc(r["vies"])}</b><p>{esc(r["texto"])}</p>'
        f'<p class="atencao"><b>Monitorar:</b> {esc(r["atencao"])}</p></article>'
        for r in analysis["fundamentos"])
    sources=" · ".join(f'<a href="{esc(r["url"])}" target="_blank" rel="noopener noreferrer">{esc(r["titulo"])}</a>' for r in analysis["fontes"])
    sources_html=f'<p class="small atencao">Fontes externas: {sources}</p>' if sources else ""
    payload=json.dumps(d,ensure_ascii=False,allow_nan=False).replace("</","<\\/")
    return f'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Panorama diário · Energia Elétrica</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#eef4f4;color:#193b42;font:13px "Century Gothic",Arial,sans-serif}}main{{max-width:1050px;margin:auto;background:white;padding:18px;min-width:0}}h1,h2,p{{margin:0}}h1{{font-size:clamp(26px,4vw,36px);line-height:1.05}}h2{{font-size:16px;color:#00646a;margin:0 0 5px}}small,.small{{font-size:11px;color:#567178;line-height:1.35}}.head{{padding:20px;background:#005c61;color:white;border-bottom:5px solid #dfb443;border-radius:8px 8px 0 0}}.head p{{margin-top:8px;color:#d4eeeb}}.tools{{display:flex;gap:8px;justify-content:flex-end;margin:7px 0;flex-wrap:wrap}}button,a.action{{font:inherit;padding:7px 12px;color:white;background:#007e80;border:0;border-radius:6px;cursor:pointer;text-decoration:none}}.stats{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px;margin:8px 0 12px}}.stat{{border-top:3px solid #007e80;padding:8px;background:#edf6f4;min-width:0}}.stat strong{{display:block;font-size:clamp(19px,2.9vw,25px);color:#005c61;margin:3px 0;overflow-wrap:anywhere}}.stat small{{display:block}}.pos{{color:#00766b!important}}.neg{{color:#a74434!important}}
.record{{margin:10px 0;background:#edf6f4;border-left:4px solid #007e80;padding:12px}}.recordgrid{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.recordgrid strong{{font-size:clamp(20px,3.6vw,34px);color:#005c61;display:block}}.recordgrid b{{font-size:12px}}.report-grid{{display:grid;grid-template-columns:1fr 1fr;gap:20px 16px}}.panel{{border:1px solid #dce9e6;border-top:3px solid #007e80;border-radius:8px;padding:14px;min-width:0;background:#fff}}.full{{grid-column:1/-1}}.table-wrap{{overflow-x:auto;max-width:100%}}.pricegrid{{display:grid;grid-template-columns:1fr;gap:16px}}.pricegrid>div{{padding:10px;background:#f5f9f8;border-radius:6px}}.pricegrid b{{display:inline-block;margin-bottom:4px}}.section-title{{grid-column:1/-1;border-bottom:2px solid #c7dcd8;padding:10px 0 6px;margin-top:4px;font-size:19px}}.hyd-table{{min-width:590px}}.cut-table{{min-width:420px}}.cut-table strong{{display:block;color:#005c61;font-size:18px}}.cut-table small,.struct-table small{{display:block;white-space:normal}}.cut-table td{{vertical-align:top;white-space:normal}}.cut-table td:not(:first-child){{background:#edf6f4;min-width:105px}}.struct-table{{min-width:660px}}#panorama-balanco small{{display:block;white-space:normal}}.source-detail{{margin-top:8px}}.source-detail summary{{cursor:pointer;font-weight:bold;color:#00646a;padding:6px 0}}.struct-note{{margin-top:8px;padding:9px;background:#edf6f4;border-left:3px solid #007e80}}.pricegrid>div{{min-width:0}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}td,th{{padding:5px 5px;text-align:center;border-bottom:1px solid #dce9e6;white-space:nowrap}}th{{color:#42636b;font-size:11px;white-space:normal}}.big{{font-size:24px;font-weight:bold;color:#005c61;margin:4px 0}}.line{{display:flex;justify-content:space-between;gap:6px;border-bottom:1px solid #dce9e6;padding:5px 0}}.mix{{display:flex;height:13px;gap:2px;margin:8px 0}}.mixlegend{{display:grid;grid-template-columns:1fr 1fr;gap:4px;font-size:11px}}.mixlegend i{{display:inline-block;width:8px;height:8px;margin-right:4px}}.news{{background:#edf6f4;padding:10px;margin-top:8px}}.news ul{{margin:5px 0 0;padding-left:15px}}.news li{{margin-bottom:4px}}footer{{border-top:1px solid #dce9e6;margin-top:10px;padding-top:7px;font-size:10px;color:#567178}}
.analise{{margin-top:22px;border-top:3px solid #007e80;padding-top:9px}}.horizontes{{display:grid;grid-template-columns:1fr;gap:12px;margin-top:12px}}.horizonte{{padding:15px;background:#edf6f4;border-top:3px solid #007e80;min-width:0;overflow-wrap:anywhere}}.horizonte h3{{font-size:13px;margin:0 0 6px;color:#005c61}}.vies{{display:block;color:#193b42;margin-bottom:5px}}.horizonte p{{line-height:1.6}}.atencao{{font-size:11px;color:#42636b;margin-top:7px}}
@media(max-width:640px){{main{{padding:10px}}.report-grid{{grid-template-columns:1fr;gap:10px}}.full{{grid-column:auto}}.stats{{grid-template-columns:1fr;gap:8px}}.stat{{padding:10px}}.panel{{padding:11px}}.stat strong{{font-size:19px}}.recordgrid{{gap:7px}}.recordgrid strong{{font-size:21px}}.pricegrid{{grid-template-columns:1fr}}.price-table{{min-width:320px}}.cut-table{{min-width:0}}.cut-table td:not(:first-child){{min-width:0}}.cut-table strong{{font-size:16px}}.cut-table small{{font-size:10px}}.horizontes{{grid-template-columns:1fr}}}}
@page{{size:A4 portrait;margin:8mm}}@media print{{body{{background:white}}main{{padding:0;max-width:none;font-size:9px;line-height:1.2}}.tools{{display:none}}.head{{padding:10px}}h1{{font-size:24px}}h2{{font-size:13px}}small,.small{{font-size:8px}}.record{{padding:8px;margin:5px 0}}.recordgrid strong{{font-size:22px}}.report-grid{{grid-template-columns:1fr 1fr;gap:5px 10px}}.full{{grid-column:1/-1}}.panel{{padding:5px 0 3px;break-inside:avoid}}.stats{{margin:4px 0;gap:5px}}.stat{{padding:4px}}.stat strong{{font-size:18px}}td,th{{padding:3px;font-size:9px}}.pricegrid{{grid-template-columns:1fr 1fr;gap:6px}}.pricegrid>div{{padding:4px}}.hyd-table,.struct-table,.cut-table{{min-width:0}}.section-title{{font-size:12px;padding:4px 0}}.panel{{border-radius:0}}.price-table{{min-width:0}}.table-wrap{{overflow:visible}}.big{{font-size:17px}}.mix{{height:9px;margin:4px 0}}.mixlegend{{font-size:8px}}.line{{padding:3px 0}}.news{{padding:5px;margin-top:4px}}.horizontes{{grid-template-columns:1fr;gap:5px}}.horizonte{{padding:5px;break-inside:avoid}}.horizonte h3{{font-size:10px;margin-bottom:4px}}.horizonte p{{line-height:1.25}}.atencao{{font-size:8px;margin-top:4px}}.analise{{margin-top:6px;padding-top:5px}}footer{{font-size:7.5px;margin-top:5px}}*{{print-color-adjust:exact;-webkit-print-color-adjust:exact}}}}
</style></head><body><main id="panorama"><header class="head"><div>ACOMPANHAMENTO DE MERCADO · ENERGIA</div><h1>Panorama de Mercado<br>Energia Elétrica</h1><p>Operação, preços e perspectivas · Edição {brdate(d["data"])}</p></header>
<div class="tools"><button onclick="window.print()">Imprimir / salvar PDF</button><a class="action" href="index.html?visao=modulacao" target="_top">Ver Modulação completa</a></div>
<div class="record"><h2>Demanda máxima instantânea · SIN</h2><div class="recordgrid"><div>Recorde histórico<strong>{val(peak.get("recorde_mw"),0)} MW</strong><b>{esc(peak.get("recorde_dia_semana"))}, {brdate(peak.get("recorde_data"))} · {esc(peak.get("recorde_hora"))}</b></div><div>Pico do último IPDO<strong>{val(peak.get("verificada_mw"),0)} MW</strong><b>{date_ip} · {esc(peak.get("hora"))}</b><div class="small">Δ recorde: {val(delta,0,True)} MW</div></div></div></div>
<div class="report-grid">
<h2 class="section-title">Preços e exposição</h2>
<section class="panel full"><h2>PLDs</h2><p class="small">R$/MWh · Δ = diferença da média frente ao SE/CO</p>
<div class="pricegrid"><div class="table-wrap"><b>Diário · {brdate(d["pld_data"])}</b><table class="price-table" id="panorama-pld"><thead><tr><th>Sub</th><th>Média</th><th>Mín.</th><th>Máx.</th><th>Amplitude</th><th>Δ</th></tr></thead><tbody>{"".join(prices)}</tbody></table></div><div class="table-wrap"><b>{mtd_title}</b><p class="small">{coverage} · média dos preços horários; mín., máx. e amplitude no período observado.</p><table class="price-table" id="panorama-pld-mtd"><thead><tr><th>Sub</th><th>Média</th><th>Mín.</th><th>Máx.</th><th>Amplitude</th><th>Δ</th></tr></thead><tbody>{"".join(price_mtd)}</tbody></table></div></div></section>
<section class="panel full"><h2>Modulação · {mtd_month} até {brdate(d["mod_ate"])}</h2><p class="small">Perfil real − flat diário, precificado pelo PLD horário; geração e PLD até {brdate(d["mod_ate"])}</p><div class="stats" id="panorama-modulacao">{"".join(mod)}</div></section>
<section class="panel full"><h2>GSF · ajuste em relação à garantia física</h2><div class="stats" id="panorama-gsf">
<div class="stat">{month_label} · mês corrente<strong class="{ajuste_class(current_factor)}">{pct(current_factor,True)}</strong><small>GSF {pct(current_factor)} · {esc(gsf.get("mensal_status"))} · {gsf.get("mensal_dias",0)} dias</small></div><div class="stat">Acumulado · {ytd_label}<strong class="{ajuste_class(ytd_factor)}">{pct(ytd_factor,True)}</strong><small>{ytd_note}</small></div><div class="stat">Expectativa de fechamento · {d["data"][:4]}<strong class="{ajuste_class(forecast)}">{pct(forecast,True)}</strong><small>GSF {pct(forecast)} · {esc(gsf.get("fechamento_status"))}</small></div></div><p class="small">Ajuste GSF = (geração MRE / GF ajustada − 1) × 100%. Acumulado ponderado por GF ajustada × dias. Estimativas ONS não são liquidação oficial.</p></section>
<section class="panel full"><h2>Curtailment · eólica e solar</h2><p class="small">Cortes de geração até {cutoff} · ONS Constrained-off/GNRa e geração integral ONS.</p><div class="table-wrap"><table id="panorama-curtailment" class="cut-table"><thead><tr><th>Fonte</th><th>{month_label}</th><th>Acumulado {d["data"][:4]}</th><th>Expectativa de fechamento {d["data"][:4]}</th></tr></thead><tbody>{cut_table}</tbody></table></div><p class="small">Corte / (geração integral + corte), em MWh. Cobertura completa obrigatória para calcular o percentual; não é média simples das taxas diárias. Fechamento é cenário de referência, não previsão oficial.</p><p class="small">Último painel diário GNRa · {brdate(cut.get("data"))}: eólica {pct(cutrows.get("Eólica",{}).get("pct"))}, solar {pct(cutrows.get("Solar",{}).get("pct"))} (critério/cobertura do painel oficial).</p></section>
<h2 class="section-title">Fundamentos operativos e hidrológicos</h2>
<section class="panel full"><h2>Hidrologia · faixa dos cinco anos anteriores</h2><p class="small">EAR na mesma data de cada ano ({brdate(d["ear"]["data"])}) · ENA média de {mes_ext(d["ena"]["data"])} até {brdate(d["ena"]["data"])}.</p><div class="table-wrap"><table class="hyd-table"><thead><tr><th rowspan="2">Submercado</th><th colspan="3">EAR (%)</th><th colspan="3">ENA (% MLT)</th></tr><tr><th>Mín. 5 anos</th><th>Atual</th><th>Máx. 5 anos</th><th>Mín. 5 anos</th><th>Atual</th><th>Máx. 5 anos</th></tr></thead><tbody>{"".join(hyd)}</tbody></table></div><p class="small">Extremos dos cinco anos anteriores na mesma data (EAR) ou no mesmo período do mês (ENA = soma ENA / soma MLT). Anos incompletos não formam faixa histórica.</p></section>
<section class="panel full"><h2>Operação do SIN</h2><p class="small">IPDO · {date_ip}</p><div class="big">{val(cargo.get("verificado"),0)} MWmed</div><p>Carga verificada</p><div class="mix" role="img" aria-label="Composição da geração">{mix_html}</div><div class="mixlegend">{mix_legend}</div>
<div class="line"><span>Carga líquida (proxy) · {brdate(ip.get("operacao_data"))}</span><b>{val(ip.get("carga_liquida_proxy"),0)} MWmed</b></div>
<div class="line"><span>Despacho térmico · ordem mérito</span><b>{val(t.get("merito"),0)} MWmed</b></div><div class="line"><span>Inflexibilidade</span><b>{val(t.get("inflexibilidade"),0)} MWmed</b></div></section>
<h2 class="section-title">Curva de mercado e projeções</h2>
<section class="panel"><h2>Mercado futuro</h2><p class="small">Média dos negócios · Δ ante sessão anterior disponível</p><table><thead><tr><th>Produto</th><th>R$/MWh</th><th>Δ</th><th>Data</th></tr></thead><tbody>{mkt}</tbody></table></section><section class="panel"><h2>Projeções</h2><div class="small">DECOMP · PLD SE/CO {decomp_month} (R$/MWh)</div><table><tbody>{dec}</tbody></table></section>
<h2 class="section-title">Balanço estrutural do sistema</h2>
<section class="panel full"><h2>Oferta energética × carga global · SIN</h2><p class="small">Cenário indicativo em MW médios · carga − oferta: negativo = sobra, positivo = déficit. {source_links}</p><div class="table-wrap"><table id="panorama-balanco"><thead><tr><th>Ano</th><th>Carga</th><th>Oferta total</th><th>Saldo</th></tr></thead><tbody>{struct_table}</tbody></table></div><details class="source-detail"><summary>Oferta por fonte · MW médios</summary><div class="table-wrap"><table class="struct-table"><thead><tr><th>Ano</th><th>Hidráulica</th><th>Eólica</th><th>Solar</th><th>Biomassa</th><th>Térmica</th><th>Nuclear</th><th>MMGD</th></tr></thead><tbody>{"".join(source_rows)}</tbody></table></div></details><p class="small struct-note">{esc(structural.get("metodo"))} {val(sum(structural.get("gf_excluida_mwmed",{}).values()),0)} MWm de GF não alocados por falta de correspondência ou cronograma. GF é proxy energética, não geração efetivamente despachada.</p></section>
</div><section class="news"><h2>Destaques do IPDO · {date_ip}</h2><ul>{news or "<li>Sem destaques verificáveis na edição disponível.</li>"}</ul></section>
<section class="analise" id="panorama-analise"><h2>Análise de mercado</h2><p class="small">{analysis_source} · Cenários e negócios observados; leitura qualitativa, não previsão garantida.</p><div class="horizontes">{driver_cards}</div>{sources_html}<h2 style="margin-top:20px">Tendência de preços por horizonte</h2><div class="horizontes">{analysis_cards}</div></section>
<footer>Fontes: ONS (IPDO, Operação, ENA/EAR, GNRa), CCEE (PLD horário), bases de mercado, NEWAVE, DECOMP e Ajuste MRE do painel. Dados preliminares/revisáveis. Datas de referência podem diferir.</footer></main><script id="panorama-data" type="application/json">{payload}</script></body></html>'''

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=ROOT);p.add_argument("--asof",type=date.fromisoformat,default=datetime.now(ZoneInfo("America/Sao_Paulo")).date());a=p.parse_args()
    d=enrich(a.root,build(a.root,a.asof),a.asof);g=a.root/"graficos"
    (g/"panorama.json").write_text(json.dumps(d,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    (g/"panorama.html").write_text(render(d),encoding="utf-8")
    inject_index(a.root,[("panorama","Panorama · Diário","panorama.html")])
    print("Panorama gerado:",d["data"],"IPDO",d["ipdo_data"],"modulação",d["mod_ate"])

if __name__=="__main__":main()



