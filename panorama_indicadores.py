"""Indicadores comparáveis no mês, ano até a data e fechamento projetado."""
from calendar import monthrange
from datetime import date,timedelta
import math

def num(v):
    try:
        x=float(v)
        return x if math.isfinite(x) else None
    except (ValueError,TypeError):return None

def lookup(table,y,m):
    return num(table.get(str(y),{}).get(str(m)))

def combine(rows):
    """GSF em fator percentual, ponderado pela energia de GF ajustada."""
    if not rows or any(f is None or gf is None or gf<=0 or days<=0 for f,gf,days in rows):return None
    return sum(f*gf*days for f,gf,days in rows)/sum(gf*days for _,gf,days in rows)

def gsf_indicators(mre,nw,asof,obs):
    t=mre.get("tabelas",{});meta=mre.get("meta",{});y,m=asof.year,asof.month
    obs=min(obs,asof)
    ag=num(meta.get("g_default"));agf=num(meta.get("gf_default"))
    forecasts={}
    for p,v in zip(nw.get("periodos",[]),nw.get("mensal",{}).get("GSF",[])):
        if not p.get("realizado") and p.get("ano")==y and isinstance(v,dict) and num(v.get("media")) is not None:
            forecasts[int(p["mes"])]=100+float(v["media"])
    def actual(i):
        adj=lookup(t.get("gsf",{}),y,i)
        gf=lookup(t.get("gf_aj",{}),y,i)
        if adj is None or gf is None or gf<=0:return None,None
        return (1+adj)*100,gf
    def estimate(i):
        # Módulo Ajuste MRE: mesma GF e fatores padrão; não substituir realização disponível.
        h=lookup(mre.get("ons",{}),y,i)
        gf=lookup(mre.get("gf_projetada",{}),y,i)
        if gf is None:gf=lookup(t.get("gf_sem",{}),y,i)
        gf_adj=gf*agf if gf is not None and agf is not None and gf>0 and agf>0 else None
        return ((h*ag/gf_adj)*100 if h is not None and ag is not None and gf_adj else None),gf_adj
    rows=[];est_months=[];missing=[];month_value=None;month_status="indisponível";month_days=0
    month_weights={}
    for i in range(1,m+1):
        f,gf=actual(i);days=monthrange(y,i)[1]
        if f is not None:
            status="realizado"
        else:
            f,gf=estimate(i);status="estimado ONS"
            if obs.year!=y or i>obs.month:f=None
            if obs.year==y and i==obs.month: days=obs.day
            if f is not None:est_months.append(i)
        if f is not None and gf is not None and days>0:
            rows.append((f,gf,days));month_weights[i]=(f,gf,days)
        else:missing.append(i)
        if i==m:
            month_value=f;month_days=days if f is not None else 0
            month_status=status if f is not None else "indisponível"
    ytd=combine(rows) if not missing else None
    annual=None;annual_status="sem projeção verificável";annual_months=[]
    if ytd is not None and m==12:
        annual=ytd;annual_status="igual ao acumulado até a data (sem meses futuros)" if est_months else "realizado"
    elif ytd is not None and all(i in forecasts for i in range(m+1,13)):
        future=[];valid=True
        for i in range(m+1,13):
            gf=lookup(mre.get("gf_projetada",{}),y,i)
            if gf is None:gf=lookup(t.get("gf_sem",{}),y,i)
            if gf is None or gf<=0 or agf is None or agf<=0:valid=False;break
            future.append((forecasts[i],gf*agf,monthrange(y,i)[1]))
        if valid:
            # Estende a taxa observada no mês corrente apenas no cenário anual.
            current_to_full=[(v,gf,monthrange(y,i)[1]) for i,(v,gf,days) in month_weights.items()]
            annual=combine(current_to_full+future);annual_months=list(range(m+1,13));annual_status="VE NEWAVE + realizado/estimado; ritmo do mês corrente"
    return dict(mes=f"{y:04}-{m:02}",mensal=month_value,mensal_status=month_status,mensal_dias=month_days,
                ytd=ytd,meses_estimados=est_months,meses_ausentes=missing,fechamento=annual,fechamento_status=annual_status,
                meses_projetados=annual_months,ons_ate=obs.isoformat(),projecao_mes=month_value if month_status=="estimado ONS" else None,
                metodo="GSF = geração MRE/GF ajustada; acumulado ponderado por GF ajustada × dias; estimativa ONS com premissas do Ajuste MRE")

def curtailment_indicators(series,daily,asof):
    """Corte (MWh) dos CSV Constrained-off/GNRa sobre potencial = geração SIN integral + corte.
    Não usar denominador só das linhas de restrição. Dias sem registro não são zero.
    """
    daygen={};dups=set()
    for row in daily:
        if len(row)!=7:continue
        try:d=date.fromisoformat(row[0])
        except (ValueError,TypeError):continue
        if d.year!=asof.year or d>asof:continue
        if d in daygen:dups.add(d)
        daygen[d]={"Eólica":num(row[2]),"Solar":num(row[3])} # ordem METRICS de atualizar_operacao.py
    cut={};dupcut=set()
    for row in series:
        try:d=date.fromisoformat(row["data"]);f=row["fonte"]
        except (ValueError,KeyError,TypeError):continue
        if d.year!=asof.year or d>asof or f not in ("Eólica","Solar"):continue
        k=(d,f)
        if k in cut:dupcut.add(k)
        cut[k]=num(row.get("mwh"))
    days={f:set() for f in ("Eólica","Solar")}
    for (d,f),v in cut.items():
        g=daygen.get(d,{}).get(f)
        if v is not None and v>=0 and g is not None and g>=0 and v+g*24>0 and d not in dups and (d,f) not in dupcut:days[f].add(d)
    common=days["Eólica"]&days["Solar"]
    cutoff=max(common,default=None)
    def period(f,start,end):
        if end is None or end<start:return dict(pct=None,dias=0,esperados=0)
        expected=(end-start).days+1; valid=[start+timedelta(days=i) for i in range(expected) if start+timedelta(days=i) in days[f]]
        c=sum(cut[d,f] for d in valid);generated=sum(daygen[d][f]*24 for d in valid)
        pct=100*c/(c+generated) if len(valid)==expected and c+generated>0 else None
        return dict(pct=pct,dias=len(valid),esperados=expected,corte_mwh=round(c,2) if valid else None,potencial_mwh=round(c+generated,2) if valid else None)
    rows=[]
    for f in ("Eólica","Solar"):
        month=period(f,asof.replace(day=1),cutoff);ytd=period(f,asof.replace(month=1,day=1),cutoff)
        rows.append(dict(fonte=f,mes=month,ytd=ytd,fechamento=ytd["pct"],
                         fechamento_status="igual ao acumulado; sem projeção oficial" if asof.month==12 else "cenário de referência: manutenção da taxa YTD (não previsão oficial)"))
    return dict(data=cutoff.isoformat() if cutoff else None,mes=asof.strftime("%Y-%m"),linhas=rows,
                metodo="GNRa Constrained-off (MWh) / (geração integral ONS + GNRa); mesma data e fonte. Percentuais de mês/ano somente com todos os dias; não comparar diretamente ao painel diário ONS quando critérios diferem.")
