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

def gsf_summary(mre, asof):
    """MRE guarda ajuste GSF = Geração MRE/GF ajustada−1; reporta fator GSF.

    Histórico da planilha somente se efetivamente disponível; estimativa do mês
    corrente replica as premissas padrão do módulo Ajuste MRE, sem inputs manuais.
    Média YTD realizada ponderada por dias dos meses publicados.
    """
    meta, tables = mre["meta"], mre["tabelas"]
    y, m = asof.year, asof.month
    current = (y, m)
    entries = []
    for yy, ms in tables.get("gsf", {}).items():
        for mm, v in ms.items():
            if (int(yy), int(mm)) <= current and numeric(v) is not None:
                entries.append((int(yy), int(mm), (1+float(v))*100))
    entries.sort()
    last = entries[-1] if entries else None
    curr = next((v for yy, mm, v in entries if (yy, mm) == current), None)
    year_entries = [(yy,mm,v) for yy,mm,v in entries if yy == y]
    days = sum(monthrange(yy, mm)[1] for yy,mm,v in year_entries)
    ytd = sum(v*monthrange(yy, mm)[1] for yy,mm,v in year_entries)/days if days else None
    ys, ms = str(y), str(m)
    h = numeric(mre.get("ons", {}).get(ys, {}).get(ms))
    gf = numeric((mre.get("gf_projetada", {}) if y >= 2027 else tables.get("gf_sem", {})).get(ys, {}).get(ms))
    ag, agf = numeric(meta.get("g_default")), numeric(meta.get("gf_default"))
    forecast = h*ag/(gf*agf)*100 if None not in (h,gf,ag,agf) and gf>0 and agf>0 else None
    return dict(mes=f"{y:04d}-{m:02d}", realizado_mes=curr,
                ultimo_realizado=(dict(mes=f"{last[0]:04d}-{last[1]:02d}", valor=last[2]) if last else None),
                ytd_realizado=ytd, meses_realizados=len(year_entries),
                ytd_ate=f"{year_entries[-1][0]:04d}-{year_entries[-1][1]:02d}" if year_entries else None,
                ytd_meses=[f"{yy:04d}-{mm:02d}" for yy,mm,v in year_entries],
                projecao_mes=forecast, hidraulica_ons_mwmed=h, gf_sem_mwmed=gf,
                fator_g=ag, fator_gf=agf, fonte="Ajuste MRE — premissas padrão; fator GSF = geração MRE/GF ajustada")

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
    gsf=gsf_summary(mre,asof)
    gsf["ons_ate"]=mod["ultima_geracao"]
    # YTD estimado até o último dia ONS, sem atribuir estimativa a meses fechados.
    obs=date.fromisoformat(gsf["ons_ate"])
    if (obs.year,obs.month)==(asof.year,asof.month) and gsf["realizado_mes"] is None and gsf["meses_realizados"]==asof.month-1 and gsf["projecao_mes"] is not None:
        previous_days=sum(monthrange(asof.year,m)[1] for m in range(1,asof.month))
        if previous_days==0 or gsf["ytd_realizado"] is not None:
            gsf["ytd_estimado_mtd"]=((gsf["ytd_realizado"] or 0)*previous_days+gsf["projecao_mes"]*obs.day)/(previous_days+obs.day)
    else:
        gsf["ytd_estimado_mtd"]=None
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
                ipdo_data=ip["ipdo"]["data"], ipdo=ins, ena=ena, ear=ear, gsf=gsf,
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
    def histavg(r):
        return val(r.get("media_5"),1)+"%" if r.get("anos_anteriores")==5 else "—"
    def histdelta(r):
        return val(r.get("delta_pp"),1,True)+" p.p." if r.get("anos_anteriores")==5 and r.get("delta_pp") is not None else "—"
    hyd=[]
    for label,e,a in (("SIN","earsin","enasinpp"),("SE/CO","earse","enasepp"),("Sul","earsu","enasupp"),("NE","earne","enanepp"),("Norte","earn","enanpp")):
        k="Nordeste" if label=="NE" else label
        er, nr=eh.get(k,{}),nh.get(k,{})
        rank=f'{er["posicao"]}º de 6' if er.get("anos_anteriores")==5 and er.get("posicao") is not None else "—"
        hyd.append(f'<tr><td>{label}</td><td><b>{val(d["ear"].get(e),1)}%</b></td><td>{histavg(er)}</td><td class="{css_sign(er.get("delta_pp"))}">{histdelta(er)}</td><td>{rank}</td><td>{val(d["ena"].get(a),1)}%</td><td><b>{val(nr.get("atual"),1)}%</b></td><td>{histavg(nr)}</td></tr>')
    mod=[]
    for fonte,sub in (("solar","SE/CO"),("hidraulica","SE/CO"),("eolica","NE")):
        r=next(x for x in d["modulacao"] if (x["fonte"],x["submercado"])==(fonte,sub))
        mod.append(f'<div class="stat"><div>{NOMES[fonte]} · {SUB_LABEL[sub]}</div><strong class="{css_sign(r["valor_rs_mwh"])}">{val(r["valor_rs_mwh"],2,True)}</strong><small>R$/MWh · {r["dias_validos"]}/{r["dias_calendario"]} dias</small></div>')
    most=gsf.get("ultimo_realizado") or {}
    month_actual=gsf.get("realizado_mes")
    current_factor=month_actual if month_actual is not None else most.get("valor")
    actual_heading=f'{mes_ext(gsf["mes"])} · realizado' if month_actual is not None else f'Último realizado · {mes_ext(most.get("mes"))}'
    last_note=f'GSF {pct(current_factor)} · {mtd_month}: realizado ainda não publicado' if month_actual is None else f'GSF {pct(current_factor)} · dado realizado'
    ytd_range=f'GSF {pct(gsf.get("ytd_realizado"))} · até {mes_ext(gsf.get("ytd_ate"))} ({gsf["meses_realizados"]} meses)'
    if gsf.get("ytd_estimado_mtd") is not None:
        ytd_range+=f' · ajuste estimado no ano até {brdate(gsf["ons_ate"])}: {pct(gsf["ytd_estimado_mtd"],True)}'
    ytd_value=pct(gsf.get("ytd_realizado"),True)
    forecast=pct(gsf.get("projecao_mes"),True)
    curr_label=pct(current_factor,True)
    def ajuste_class(v):return css_sign(numeric(v)-100 if numeric(v) is not None else None)
    structural=d.get("analise_insumos",{}).get("estrutura",{})
    market_deck=structural.get("mercado",{})
    mmgd_deck=structural.get("mmgd",{})
    def sin_years(g):
        return {r["ano"]:next((v.get("atual") for v in r.get("linhas",[]) if v.get("nome")=="SIN"),None) for r in g.get("anual",[])}
    demand,distributed=sin_years(market_deck),sin_years(mmgd_deck)
    struct_rows=[]
    for y,v in sorted(demand.items()):
        prior=demand.get(y-1)
        growth=(v/prior-1)*100 if numeric(v) is not None and numeric(prior) not in (None,0) else None
        struct_rows.append(f'<tr><td>{y}</td><td>{val(v,0)}</td><td>{val(growth,1,True)+"%" if growth is not None else "—"}</td><td>{val(distributed.get(y),0)}</td></tr>')
    struct_table="".join(struct_rows) or '<tr><td colspan="4">Sem projeção anual verificável.</td></tr>'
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
    payload=json.dumps(d,ensure_ascii=False,allow_nan=False).replace("</","<\\/")
    return f'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Panorama diário · Energia Elétrica</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#eef4f4;color:#193b42;font:13px "Century Gothic",Arial,sans-serif}}main{{max-width:1050px;margin:auto;background:white;padding:18px;min-width:0}}h1,h2,p{{margin:0}}h1{{font-size:clamp(26px,4vw,36px);line-height:1.05}}h2{{font-size:16px;color:#00646a;margin:0 0 5px}}small,.small{{font-size:11px;color:#567178;line-height:1.35}}.head{{padding:20px;background:#005c61;color:white;border-bottom:5px solid #dfb443;border-radius:8px 8px 0 0}}.head p{{margin-top:8px;color:#d4eeeb}}.tools{{display:flex;gap:8px;justify-content:flex-end;margin:7px 0;flex-wrap:wrap}}button,a.action{{font:inherit;padding:7px 12px;color:white;background:#007e80;border:0;border-radius:6px;cursor:pointer;text-decoration:none}}.stats{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px;margin:8px 0 12px}}.stat{{border-top:3px solid #007e80;padding:8px;background:#edf6f4;min-width:0}}.stat strong{{display:block;font-size:clamp(19px,2.9vw,25px);color:#005c61;margin:3px 0;overflow-wrap:anywhere}}.stat small{{display:block}}.pos{{color:#00766b!important}}.neg{{color:#a74434!important}}
.record{{margin:10px 0;background:#edf6f4;border-left:4px solid #007e80;padding:12px}}.recordgrid{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.recordgrid strong{{font-size:clamp(20px,3.6vw,34px);color:#005c61;display:block}}.recordgrid b{{font-size:12px}}.report-grid{{display:grid;grid-template-columns:1fr 1fr;gap:20px 16px}}.panel{{border:1px solid #dce9e6;border-top:3px solid #007e80;border-radius:8px;padding:14px;min-width:0;background:#fff}}.full{{grid-column:1/-1}}.table-wrap{{overflow-x:auto;max-width:100%}}.pricegrid{{display:grid;grid-template-columns:1fr;gap:16px}}.pricegrid>div{{padding:10px;background:#f5f9f8;border-radius:6px}}.pricegrid b{{display:inline-block;margin-bottom:4px}}.section-title{{grid-column:1/-1;border-bottom:2px solid #c7dcd8;padding:10px 0 6px;margin-top:4px;font-size:19px}}.hyd-table{{min-width:680px}}.struct-note{{margin-top:8px;padding:9px;background:#edf6f4;border-left:3px solid #007e80}}.pricegrid>div{{min-width:0}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}td,th{{padding:5px 5px;text-align:right;border-bottom:1px solid #dce9e6;white-space:nowrap}}td:first-child,th:first-child{{text-align:left}}th{{color:#42636b;font-size:11px;white-space:normal}}.big{{font-size:24px;font-weight:bold;color:#005c61;margin:4px 0}}.line{{display:flex;justify-content:space-between;gap:6px;border-bottom:1px solid #dce9e6;padding:5px 0}}.mix{{display:flex;height:13px;gap:2px;margin:8px 0}}.mixlegend{{display:grid;grid-template-columns:1fr 1fr;gap:4px;font-size:11px}}.mixlegend i{{display:inline-block;width:8px;height:8px;margin-right:4px}}.news{{background:#edf6f4;padding:10px;margin-top:8px}}.news ul{{margin:5px 0 0;padding-left:15px}}.news li{{margin-bottom:4px}}footer{{border-top:1px solid #dce9e6;margin-top:10px;padding-top:7px;font-size:10px;color:#567178}}
.analise{{margin-top:22px;border-top:3px solid #007e80;padding-top:9px}}.horizontes{{display:grid;grid-template-columns:1fr;gap:12px;margin-top:12px}}.horizonte{{padding:15px;background:#edf6f4;border-top:3px solid #007e80;min-width:0;overflow-wrap:anywhere}}.horizonte h3{{font-size:13px;margin:0 0 6px;color:#005c61}}.vies{{display:block;color:#193b42;margin-bottom:5px}}.horizonte p{{line-height:1.6}}.atencao{{font-size:11px;color:#42636b;margin-top:7px}}
@media(max-width:640px){{main{{padding:10px}}.report-grid{{grid-template-columns:1fr;gap:10px}}.full{{grid-column:auto}}.stats{{grid-template-columns:1fr;gap:8px}}.stat{{padding:10px}}.panel{{padding:11px}}.stat strong{{font-size:19px}}.recordgrid{{gap:7px}}.recordgrid strong{{font-size:21px}}.pricegrid{{grid-template-columns:1fr}}.price-table{{min-width:320px}}.horizontes{{grid-template-columns:1fr}}}}
@page{{size:A4 portrait;margin:8mm}}@media print{{body{{background:white}}main{{padding:0;max-width:none;font-size:9px;line-height:1.2}}.tools{{display:none}}.head{{padding:10px}}h1{{font-size:24px}}h2{{font-size:13px}}small,.small{{font-size:8px}}.record{{padding:8px;margin:5px 0}}.recordgrid strong{{font-size:22px}}.report-grid{{grid-template-columns:1fr 1fr;gap:5px 10px}}.full{{grid-column:1/-1}}.panel{{padding:5px 0 3px;break-inside:avoid}}.stats{{margin:4px 0;gap:5px}}.stat{{padding:4px}}.stat strong{{font-size:18px}}td,th{{padding:3px;font-size:9px}}.pricegrid{{grid-template-columns:1fr 1fr;gap:6px}}.pricegrid>div{{padding:4px}}.hyd-table{{min-width:0}}.section-title{{font-size:12px;padding:4px 0}}.panel{{border-radius:0}}.price-table{{min-width:0}}.table-wrap{{overflow:visible}}.big{{font-size:17px}}.mix{{height:9px;margin:4px 0}}.mixlegend{{font-size:8px}}.line{{padding:3px 0}}.news{{padding:5px;margin-top:4px}}.horizontes{{grid-template-columns:1fr;gap:5px}}.horizonte{{padding:5px;break-inside:avoid}}.horizonte h3{{font-size:10px;margin-bottom:4px}}.horizonte p{{line-height:1.25}}.atencao{{font-size:8px;margin-top:4px}}.analise{{margin-top:6px;padding-top:5px}}footer{{font-size:7.5px;margin-top:5px}}*{{print-color-adjust:exact;-webkit-print-color-adjust:exact}}}}
</style></head><body><main id="panorama"><header class="head"><div>ACOMPANHAMENTO DE MERCADO · ENERGIA</div><h1>Panorama de Mercado<br>Energia Elétrica</h1><p>Operação, preços e perspectivas · Edição {brdate(d["data"])}</p></header>
<div class="tools"><button onclick="window.print()">Imprimir / salvar PDF</button><a class="action" href="index.html?visao=modulacao" target="_top">Ver Modulação completa</a></div>
<div class="record"><h2>Demanda máxima instantânea · SIN</h2><div class="recordgrid"><div>Recorde histórico<strong>{val(peak.get("recorde_mw"),0)} MW</strong><b>{esc(peak.get("recorde_dia_semana"))}, {brdate(peak.get("recorde_data"))} · {esc(peak.get("recorde_hora"))}</b></div><div>Pico do último IPDO<strong>{val(peak.get("verificada_mw"),0)} MW</strong><b>{date_ip} · {esc(peak.get("hora"))}</b><div class="small">Δ recorde: {val(delta,0,True)} MW</div></div></div></div>
<div class="report-grid">
<h2 class="section-title">Preços e exposição</h2>
<section class="panel full"><h2>PLDs</h2><p class="small">R$/MWh · Δ = diferença da média frente ao SE/CO</p>
<div class="pricegrid"><div class="table-wrap"><b>Diário · {brdate(d["pld_data"])}</b><table class="price-table" id="panorama-pld"><thead><tr><th>Sub</th><th>Média</th><th>Mín.</th><th>Máx.</th><th>Amplitude</th><th>Δ</th></tr></thead><tbody>{"".join(prices)}</tbody></table></div><div class="table-wrap"><b>{mtd_title}</b><p class="small">{coverage} · média dos preços horários; mín., máx. e amplitude no período observado.</p><table class="price-table" id="panorama-pld-mtd"><thead><tr><th>Sub</th><th>Média</th><th>Mín.</th><th>Máx.</th><th>Amplitude</th><th>Δ</th></tr></thead><tbody>{"".join(price_mtd)}</tbody></table></div></div></section>
<section class="panel full"><h2>Modulação · {mtd_month} até {brdate(d["mod_ate"])}</h2><p class="small">Perfil real − flat diário, precificado pelo PLD horário; geração e PLD até {brdate(d["mod_ate"])}</p><div class="stats" id="panorama-modulacao">{"".join(mod)}</div></section>
<section class="panel full"><h2>GSF · ajuste em relação à garantia física</h2><div class="stats" id="panorama-gsf">
<div class="stat">{actual_heading}<strong class="{ajuste_class(current_factor)}">{curr_label}</strong><small>{last_note}</small></div><div class="stat">Média do ano · realizada<strong class="{ajuste_class(gsf.get("ytd_realizado"))}">{ytd_value}</strong><small>{ytd_range}</small></div><div class="stat">Estimativa de {mes_ext(gsf["mes"])}<strong class="{ajuste_class(gsf.get("projecao_mes"))}">{forecast}</strong><small>GSF {pct(gsf.get("projecao_mes"))} · ONS até {brdate(gsf["ons_ate"])}</small></div></div><p class="small">Ajuste GSF = (geração MRE / GF ajustada − 1) × 100%. Zero representa equilíbrio; −15% significa GSF de 85%. Média anual realizada ponderada pelos dias dos meses publicados. Estimativa do mês usa geração ONS e premissas do Ajuste MRE; não é liquidação oficial.</p></section>
<h2 class="section-title">Fundamentos operativos e hidrológicos</h2>
<section class="panel full"><h2>Hidrologia · comparação com os cinco anos anteriores</h2><p class="small">EAR na mesma data de cada ano ({brdate(d["ear"]["data"])}) · ENA diária e média de {mes_ext(d["ena"]["data"])} até {brdate(d["ena"]["data"])}</p><div class="table-wrap"><table class="hyd-table"><thead><tr><th rowspan="2">Submercado</th><th colspan="4">EAR (%)</th><th colspan="3">ENA (% MLT)</th></tr><tr><th>Atual</th><th>Média 5 anos</th><th>Δ vs média</th><th>Posição</th><th>Dia</th><th>Mês até a data</th><th>Média 5 anos</th></tr></thead><tbody>{"".join(hyd)}</tbody></table></div><p class="small">Posição do EAR entre o ano atual e os cinco anteriores na mesma data. ENA mensal: soma da ENA diária dividida pela soma da MLT diária; comparação com o mesmo período. Histórico incompleto não gera ranking nem média de cinco anos.</p></section>
<section class="panel"><h2>Operação do SIN</h2><p class="small">IPDO · {date_ip}</p><div class="big">{val(cargo.get("verificado"),0)} MWmed</div><p>Carga verificada</p><div class="mix" role="img" aria-label="Composição da geração">{mix_html}</div><div class="mixlegend">{mix_legend}</div>
<div class="line"><span>Carga líquida (proxy) · {brdate(ip.get("operacao_data"))}</span><b>{val(ip.get("carga_liquida_proxy"),0)} MWmed</b></div>
<div class="line"><span>Despacho térmico · ordem mérito</span><b>{val(t.get("merito"),0)} MWmed</b></div><div class="line"><span>Inflexibilidade</span><b>{val(t.get("inflexibilidade"),0)} MWmed</b></div></section>
<section class="panel"><h2>Curtailment</h2><p class="small">Painel ONS · GNRa · {brdate(cut.get("data"))}</p><div class="big">{val(total.get("corte_mwmed"),0)} MWmed</div><p>{val(total.get("pct"),1)}% da geração potencial</p><table><thead><tr><th>Fonte</th><th>MWmed</th><th>Corte (%)</th></tr></thead><tbody>{cut_lines}</tbody></table><p class="small">Motivo energético: {val(total.get("motivos",{}).get("energetico"),0)} MWmed</p></section>
<h2 class="section-title">Curva de mercado e projeções</h2>
<section class="panel"><h2>Mercado futuro</h2><p class="small">Média dos negócios · Δ ante sessão anterior disponível</p><table><thead><tr><th>Produto</th><th>R$/MWh</th><th>Δ</th><th>Data</th></tr></thead><tbody>{mkt}</tbody></table></section><section class="panel"><h2>Projeções</h2><div class="small">DECOMP · PLD SE/CO {decomp_month} (R$/MWh)</div><table><tbody>{dec}</tbody></table></section>
<h2 class="section-title">Fundamentos estruturais · demanda</h2>
<section class="panel full"><h2>Mercado de energia e microgeração / minigeração</h2><p class="small">Deck SISTEMA {esc(market_deck.get("referencia"))} · C_ADIC {esc(mmgd_deck.get("referencia"))} · projeções em MWm, anos completos</p><div class="table-wrap"><table><thead><tr><th>Ano</th><th>Mercado (MWm)</th><th>Variação anual</th><th>MMGD (MWm)</th></tr></thead><tbody>{struct_table}</tbody></table></div><p class="small struct-note">Este quadro apresenta os insumos de demanda e MMGD do deck, não um saldo de oferta. Não somar/subtrair MMGD sem reconciliar a definição de mercado. O balanço estrutural depende de oferta firme consistente, expansão, demanda e contratação ACL/ACR; não é possível afirmar sobrecontratação com estes dados isoladamente.</p></section>
</div><section class="news"><h2>Destaques do IPDO · {date_ip}</h2><ul>{news or "<li>Sem destaques verificáveis na edição disponível.</li>"}</ul></section>
<section class="analise" id="panorama-analise"><h2>Análise de mercado</h2><p class="small">{analysis_source} · Cenários e negócios observados; leitura qualitativa, não previsão garantida.</p><div class="horizontes">{analysis_cards}</div></section>
<footer>Fontes: ONS (IPDO, Operação, ENA/EAR, GNRa), CCEE (PLD horário), bases de mercado, NEWAVE, DECOMP e Ajuste MRE do painel. Dados preliminares/revisáveis. Datas de referência podem diferir.</footer></main><script id="panorama-data" type="application/json">{payload}</script></body></html>'''

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=ROOT);p.add_argument("--asof",type=date.fromisoformat,default=datetime.now(ZoneInfo("America/Sao_Paulo")).date());a=p.parse_args()
    d=enrich(a.root,build(a.root,a.asof),a.asof);g=a.root/"graficos"
    (g/"panorama.json").write_text(json.dumps(d,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    (g/"panorama.html").write_text(render(d),encoding="utf-8")
    inject_index(a.root,[("panorama","Panorama · Diário","panorama.html")])
    print("Panorama gerado:",d["data"],"IPDO",d["ipdo_data"],"modulação",d["mod_ate"])

if __name__=="__main__":main()


