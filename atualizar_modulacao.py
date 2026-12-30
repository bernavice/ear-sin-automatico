"""Modulação horária ONS × CCEE; a base publicada é a única fonte de entrada."""
from pathlib import Path
from datetime import date, datetime
from zoneinfo import ZoneInfo
from calendar import monthrange
import argparse
import hashlib
import json
import math
import re
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
SUBS = ("SE/CO", "SUL", "NE", "N")
FONTES = ("hidraulica", "eolica", "solar")
NOMES = {"hidraulica": "Hidráulica", "eolica": "Eólica", "solar": "Solar"}
START = "2021-01-01"


def load_pld(root):
    p = pd.read_csv(root / "dados/pld_historico_long.csv", sep=";", decimal=",",
                    dtype={"data": str, "submercado": str})
    p = p[p.data >= START].copy()
    p["data"] = pd.to_datetime(p.data, format="%Y-%m-%d", errors="raise")
    p["hora"] = pd.to_numeric(p.hora, errors="raise")
    p["pld"] = pd.to_numeric(p.pld, errors="coerce")
    if (not p.submercado.isin(SUBS).all() or not p.hora.isin(range(24)).all()
        or p.duplicated(["data", "hora", "submercado"]).any()):
        raise ValueError("PLD: chave horária duplicada/inválida")
    p.loc[~np.isfinite(p.pld), "pld"] = np.nan
    if p.empty:
        raise ValueError("PLD horário ausente")
    return p


def load_generation(root):
    files = sorted((root / "dados/operacao_sin").glob("operacao_subsistemas_*.csv.gz"))
    files = [f for f in files if int(f.stem.split("_")[-1].split(".")[0]) >= 2021]
    if not files:
        raise ValueError("Geração horária ONS não encontrada")
    g = pd.concat([pd.read_csv(f, usecols=["datahora", "subsistema", *FONTES]) for f in files], ignore_index=True)
    ts = pd.to_datetime(g.pop("datahora"), errors="raise")
    if ((ts.dt.minute != 0) | (ts.dt.second != 0)).any():
        raise ValueError("Operação: horário não alinhado à hora cheia")
    g["data"] = ts.dt.normalize()
    g["hora"] = ts.dt.hour
    g["submercado"] = g.pop("subsistema").replace({"SE": "SE/CO", "S": "SUL"})
    if not g.submercado.isin(SUBS).all() or g.duplicated(["data", "hora", "submercado"]).any():
        raise ValueError("Operação: chave horária duplicada/inválida")
    for k in FONTES:
        g[k] = pd.to_numeric(g[k], errors="coerce")
        g.loc[~np.isfinite(g[k]), k] = np.nan
    return g[g.data >= START].copy()


def calculate(generation, pld, asof):
    """Por fonte/submercado/dia, somente 24 pares únicos; não preenche ausências.

    Ganho = receita do perfil real – receita de energia flat diária.
    MW horários × 1 h = MWh. A razão mensal é soma R$ / soma MWh, não média
    aritmética dos índices diários. Pequenos valores negativos oficiais de geração
    são preservados; denominador não positivo não gera índice.
    """
    keys = ["data", "hora", "submercado"]
    g = generation[generation.data <= pd.Timestamp(asof)]
    p = pld.copy()
    if g.empty or p.empty:
        raise ValueError("Sem séries horárias")
    common_end = min(g.data.max(), p.data.max(), pd.Timestamp(asof))
    joined = g.merge(p, on=keys, how="inner", validate="one_to_one")
    joined = joined[joined.data <= common_end]
    daily = []
    for fonte in FONTES:
        a = joined.dropna(subset=[fonte, "pld"]).copy()
        grp = ["data", "submercado"]
        complete = a.groupby(grp)["hora"].transform("nunique").eq(24)
        a = a[complete].copy()
        a["media"] = a.groupby(grp)[fonte].transform("mean")
        a["desvio_mwh"] = a[fonte] - a.media
        a["ganho_rs"] = a.desvio_mwh * a.pld
        a["receita_real"] = a[fonte] * a.pld
        a["receita_flat"] = a.media * a.pld
        d = a.groupby(grp, as_index=False).agg(
            energia_mwh=(fonte, "sum"), ganho_rs=("ganho_rs", "sum"),
            desvio_mwh=("desvio_mwh", "sum"), receita_real=("receita_real", "sum"),
            receita_flat=("receita_flat", "sum"), horas=("hora", "count"))
        if (d.horas != 24).any() or not np.allclose(d.desvio_mwh, 0, atol=1e-7):
            raise ValueError("Energia flat não conserva a geração diária")
        if not np.allclose(d.ganho_rs, d.receita_real - d.receita_flat, atol=1e-5):
            raise ValueError("Diferença de receitas não confere")
        d["fonte"] = fonte
        daily.append(d)
    daily = pd.concat(daily, ignore_index=True)
    daily["mes"] = daily.data.dt.strftime("%Y-%m")
    months = pd.period_range("2021-01", pd.Timestamp(asof).strftime("%Y-%m"), freq="M").astype(str)
    idx = pd.MultiIndex.from_product([months, FONTES, SUBS], names=["mes", "fonte", "submercado"])
    m = daily.groupby(["mes", "fonte", "submercado"]).agg(
        energia_mwh=("energia_mwh", "sum"), ganho_rs=("ganho_rs", "sum"),
        dias_validos=("data", "nunique"), ultimo_dia=("data", "max")).reindex(idx).reset_index()
    rows = []
    for x in m.itertuples(index=False):
        year, month = map(int, x.mes.split("-"))
        end = date(year, month, monthrange(year, month)[1])
        start = date(year, month, 1)
        elapsed = max(0, (min(end, asof) - start).days+1)
        available = max(0, (min(end, common_end.date()) - start).days+1)
        n = 0 if pd.isna(x.dias_validos) else int(x.dias_validos)
        energy = None if not n else float(x.energia_mwh)
        gain = None if not n else float(x.ganho_rs)
        result = gain/energy if energy is not None and energy > 0 else None
        rows.append(dict(mes=x.mes, fonte=x.fonte, submercado=x.submercado,
                         valor_rs_mwh=result, ganho_rs=gain, energia_mwh=energy,
                         dias_validos=n, dias_calendario=monthrange(year, month)[1],
                         dias_decorridos=elapsed, dias_ate_corte=available,
                         ultimo_dia=x.ultimo_dia.strftime("%Y-%m-%d") if n else None))
    # PLD diário por submercado, incluindo o D+1 se publicado. Não usa o corte da geração.
    complete = p.dropna(subset=["pld"]).groupby(["data", "submercado"]).agg(
        horas=("hora", "nunique"), media=("pld", "mean"), minimo=("pld", "min"), maximo=("pld", "max"))
    complete = complete[complete.horas == 24].reset_index()
    days = complete.groupby("data").submercado.nunique()
    dates = days[days == 4].index
    latest = max(dates) if len(dates) else None
    prices = []
    if latest is not None:
        for row in complete[complete.data == latest].itertuples():
            prices.append(dict(submercado=row.submercado, media=float(row.media),
                               minimo=float(row.minimo), maximo=float(row.maximo),
                               amplitude=float(row.maximo-row.minimo)))
    # MTD PLD: médias e extremos de horas em dias completos até o último dia publicado
    # do mês de referência; não inclui o D+1 de outro mês.
    period = pd.Timestamp(asof).strftime("%Y-%m")
    p_mtd = p[p.data.dt.strftime("%Y-%m").eq(period) & (p.data <= pd.Timestamp(asof))]
    p_mtd = p_mtd.merge(complete[["data", "submercado"]], on=["data", "submercado"], how="inner")
    mtd = []
    for sub, a in p_mtd.groupby("submercado"):
        mtd.append(dict(submercado=sub, media=float(a.pld.mean()), minimo=float(a.pld.min()),
                        maximo=float(a.pld.max()), amplitude=float(a.pld.max()-a.pld.min()),
                        dias=int(a.data.nunique()), ultimo_dia=a.data.max().strftime("%Y-%m-%d")))
    return dict(schema=1, inicio="2021-01", mes_atual=period,
                data_referencia=asof.isoformat(), horizonte_comum=common_end.strftime("%Y-%m-%d"),
                ultima_geracao=g.data.max().strftime("%Y-%m-%d"),
                ultimo_pld=p.data.max().strftime("%Y-%m-%d"), 
                pld_dia=latest.strftime("%Y-%m-%d") if latest is not None else None,
                pld_diario=prices, pld_mtd=mtd, meses=list(months), linhas=rows,
                metodo="Σ[(geração horária − média diária) × PLD horário] / Σ geração (MWh), em dias completos.")


def fmt(v, n=2, signed=False):
    if v is None:
        return "—"
    if abs(v) < 0.5*10**(-n):
        v = 0
    s = f"{v:+,.{n}f}" if signed else f"{v:,.{n}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def render(data):
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    # Gráfico por fonte, 4 séries, e histórico tabular completo. Sem dependência de
    # API remota; somente o Plotly já empregado no dashboard para os gráficos.
    return """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Modulação · Geração × PLD</title><script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f7fa;color:#17384c;font:15px Arial,sans-serif}
main{max-width:1250px;margin:auto;padding:14px;min-width:0}h1{font-size:28px;margin:0 0 7px}h2{font-size:20px;margin:0 0 12px}
.banner{background:linear-gradient(125deg,#12364b,#007e80);padding:24px;color:#fff;border-radius:15px}.banner p{margin:0;line-height:1.5}
.panel{background:#fff;border:1px solid #dce6ec;border-radius:12px;padding:16px;margin:14px 0;min-width:0}
.controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:12px 0}select,button,a.action{font:inherit;padding:9px 12px;border-radius:7px;border:1px solid #b8d0d5;color:#19424c;background:white}button,a.action{background:#007e80;color:white;border:none;text-decoration:none;cursor:pointer}
.table-wrap{max-width:100%;overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:9px 10px;text-align:right;white-space:nowrap;border-bottom:1px solid #e3edf0}th{background:#173e50;color:white;font-size:13px}td:first-child,th:first-child{text-align:left}td small{display:block;color:#657d87;font-size:11px;font-weight:400}
.pos{color:#08746a;font-weight:bold}.neg{color:#ac4a39;font-weight:bold}.zero{color:#416573}.na{color:#839099}
.plot{height:320px;max-width:100%}.note{font-size:13px;line-height:1.5;color:#536c7a}.history th{position:sticky;top:0}
@media(max-width:600px){main{padding:8px}.panel{padding:10px}.banner{padding:16px}h1{font-size:23px}th,td{padding:7px 8px}.plot{height:300px}}
@media print{body{background:#fff}.panel{break-inside:avoid;border:0;padding:0}.controls{display:none}.table-wrap{overflow:visible}.history{font-size:9px}.history td,.history th{padding:4px}main{max-width:none}}
</style></head><body><main><header class="banner"><h1>Modulação da geração</h1>
<p>Valor do perfil horário de geração em relação à entrega flat diária · Jan/2021 em diante</p></header>
<section class="panel"><h2>Resultado mensal (R$/MWh)</h2><p id="data-cut" class="note"></p>
<div class="controls"><label for="mes">Mês de referência</label><select id="mes"></select><a class="action" href="modulacao.csv" download>Exportar histórico CSV</a></div>
<div class="table-wrap"><table id="monthly-matrix"><thead><tr><th>Fonte</th><th>SE/CO</th><th>Sul</th><th>NE</th><th>Norte</th></tr></thead><tbody></tbody></table></div>
<p class="note">Positivo: perfil real vale mais que flat; negativo: perfil real vale menos. Abaixo de cada número: dias com 24 horas de geração e PLD / dias do mês. Sem energia positiva ou sem dados: —.</p>
</section><section class="panel"><h2>Histórico mensal · Hidráulica</h2><div class="plot" id="mod-hidraulica"></div></section>
<section class="panel"><h2>Histórico mensal · Eólica</h2><div class="plot" id="mod-eolica"></div></section>
<section class="panel"><h2>Histórico mensal · Solar</h2><div class="plot" id="mod-solar"></div></section>
<section class="panel"><h2>Tabela mensal · 12 combinações</h2><div class="table-wrap"><table class="history" id="history"><thead></thead><tbody></tbody></table></div></section>
<section class="panel"><h2>Metodologia</h2><p>Para cada fonte, submercado e dia completo: média diária da geração (MW). Para cada hora, geração real menos média diária, multiplicada pelo PLD horário daquele submercado. Soma dos desvios precificados em R$ dividida pela soma de geração em MWh, apenas dos dias válidos do mês.</p>
<p class="note">ONS: Balanço de Energia Horário por Subsistema. CCEE: PLD horário. O índice é um valor de perfil energético, não lucro líquido de contratos, GSF ou custos comerciais. MWh mensais e valor monetário estão no CSV; não há imputação de horas ausentes. Valores preliminares/revisáveis.</p></section></main>
<script id="mod-data" type="application/json">""" + payload + """</script><script>
const d=JSON.parse(document.getElementById('mod-data').textContent),s=['SE/CO','SUL','NE','N'],f=['hidraulica','eolica','solar'],names=['Hidráulica','Eólica','Solar'],colors=['#007e80','#dda33c','#347dc0','#8766b0'];
const lookup=new Map(d.linhas.map(x=>[[x.mes,x.fonte,x.submercado].join('|'),x]));
const get=(m,k,u)=>lookup.get([m,k,u].join('|')),fmt=v=>v==null?'—':(Math.abs(v)<.005?0:v).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2,signDisplay:'exceptZero'});
const cls=v=>v==null?'na':Math.abs(v)<.005?'zero':v>0?'pos':'neg';
const month=document.getElementById('mes');month.innerHTML=d.meses.slice().reverse().map(m=>'<option value="'+m+'">'+m.slice(5)+'/'+m.slice(0,4)+'</option>').join('');month.value=d.mes_atual;
const cell=(r,coverage)=>'<td class="'+cls(r.valor_rs_mwh)+'" title="'+r.dias_validos+' dias de '+r.dias_calendario+'; '+(r.ultimo_dia||'sem dados')+'">'+fmt(r.valor_rs_mwh)+(coverage?'<small>'+r.dias_validos+'/'+r.dias_calendario+' dias</small>':'')+'</td>';
function matrix(){document.querySelector('#monthly-matrix tbody').innerHTML=f.map((k,i)=>'<tr><td>'+names[i]+'</td>'+s.map(u=>cell(get(month.value,k,u),true)).join('')+'</tr>').join('')}
month.addEventListener('change',matrix);matrix();document.getElementById('data-cut').textContent='Geração ONS até '+d.ultima_geracao.split('-').reverse().join('/')+' · PLD até '+d.ultimo_pld.split('-').reverse().join('/')+' · corte comum '+d.horizonte_comum.split('-').reverse().join('/');
document.querySelector('#history thead').innerHTML='<tr><th rowspan="2">Mês</th>'+names.map(n=>'<th colspan="4">'+n+'</th>').join('')+'</tr><tr>'+f.map(()=>s.map(u=>'<th>'+u+'</th>').join('')).join('')+'</tr>';
document.querySelector('#history tbody').innerHTML=d.meses.slice().reverse().map(m=>'<tr><td>'+m.slice(5)+'/'+m.slice(0,4)+'</td>'+f.map(k=>s.map(u=>cell(get(m,k,u),false)).join('')).join('')+'</tr>').join('');
if(window.Plotly){for(const k of f){const traces=s.map((u,i)=>({type:'scatter',mode:'lines+markers',name:u,x:d.meses.map(m=>m+'-01'),y:d.meses.map(m=>get(m,k,u).valor_rs_mwh),customdata:d.meses.map(m=>get(m,k,u).dias_validos),connectgaps:false,line:{color:colors[i],width:2},marker:{size:4},hovertemplate:'%{x|%m/%Y}<br>%{y:.2f} R$/MWh<br>%{customdata} dias<extra>%{fullData.name}</extra>'}));Plotly.newPlot('mod-'+k,traces,{margin:{l:72,r:16,t:12,b:65},yaxis:{title:'R$/MWh',zeroline:true,zerolinecolor:'#566e79'},xaxis:{tickformat:'%m/%y',nticks:7},legend:{orientation:'h',y:-.22},paper_bgcolor:'white',plot_bgcolor:'white'},{responsive:true,displaylogo:false})}}
document.querySelector('main').dataset.pronto='true';
</script></body></html>"""


def inject_index(root, generated):
    path = root / "graficos/index.html"
    html = path.read_text(encoding="utf-8")
    for key, title, file in generated:
        version = hashlib.sha256((path.parent/file).read_bytes()).hexdigest()[:12]
        button = f'<button role="tab" id="botao-{key}" aria-selected="false" aria-controls="aba-{key}" onclick="selecionar(\'{key}\')">{title}</button>'
        section = f'<section class="aba" id="aba-{key}" role="tabpanel" aria-labelledby="botao-{key}"><div class="molde"><iframe id="quadro-{key}" title="{title}" src="{file}?v={version}" loading="lazy" style="height:1600px"></iframe></div></section>'
        if f'id="botao-{key}"' not in html:
            anchor = '<button role="tab" id="botao-pld"' if key == "modulacao" else '<button role="tab" id="botao-operacao"'
            # Modulação após o PLD, Panorama antes de Operação.
            if key == "modulacao":
                html, n = re.subn(r'(<button role="tab" id="botao-pld".*?</button>)', lambda m:m[0]+"\n"+button, html, count=1)
            else:
                n = int(anchor in html)
                html = html.replace(anchor, button+"\n"+anchor, 1)
            if not n:
                raise ValueError("Menu principal não encontrado")
        if f'id="aba-{key}"' in html:
            html, n = re.subn(r'<section class="aba[^"]*" id="aba-'+key+r'".*?</section>', lambda _:section, html, count=1, flags=re.S)
            if not n:
                raise ValueError("Aba existente não reconhecida")
        else:
            if "</main>" not in html:
                raise ValueError("main ausente")
            html = html.replace("</main>", section+"\n</main>", 1)
    path.write_text(html, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--asof", type=date.fromisoformat, default=datetime.now(ZoneInfo("America/Sao_Paulo")).date())
    ap.add_argument("--validar", action="store_true")
    args = ap.parse_args()
    root = args.root
    if args.validar:
        saved = json.loads((root/"graficos/modulacao.json").read_text(encoding="utf-8"))
        payload = calculate(load_generation(root), load_pld(root), date.fromisoformat(saved["data_referencia"]))
        if payload != saved:
            raise ValueError("Modulação publicada não corresponde às bases horárias atuais")
        print("Modulação recalculada e validada integralmente:", len(payload["linhas"]), "linhas")
        return
    payload = calculate(load_generation(root), load_pld(root), args.asof)
    graf = root / "graficos"
    graf.mkdir(exist_ok=True)
    (graf / "modulacao.json").write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=None), encoding="utf-8")
    pd.DataFrame(payload["linhas"]).to_csv(graf / "modulacao.csv", sep=";", decimal=",", index=False, encoding="utf-8-sig", float_format="%.8f")
    (graf / "modulacao.html").write_text(render(payload), encoding="utf-8")
    inject_index(root, [("modulacao", "Modulação", "modulacao.html")])
    print(f"Modulação: {len(payload['meses'])} meses, {len(payload['linhas'])} combinações; corte {payload['horizonte_comum']}")


if __name__ == "__main__":
    main()
