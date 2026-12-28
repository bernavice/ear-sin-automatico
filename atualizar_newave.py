#!/usr/bin/env python3
"""Painel Projeções Newave (2.000 séries) — integração GitHub Pages.

Entrada: dados/Produtos Novo.xlsx (ou dados/Produto Novo.xlsx)
Realizados: dados/pld_historico_long.csv e dados/ear_diaria.csv
Saídas: graficos/newave.html, dados/newave_resumo.json e atualização do index.html.

Leitura do XLSX via ZIP/XML nativo para não precisar instalar bibliotecas Excel
adicionais. Processamento dos cenários via NumPy. Não altera a planilha original.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import json
import math
import re
import sys
import zipfile
from collections import defaultdict
from datetime import date, datetime
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
from plotly.offline import get_plotlyjs

ROOT = Path(__file__).resolve().parent
DADOS = ROOT / 'dados'
GRAFICOS = ROOT / 'graficos'
ARQUIVOS_XLSX = [DADOS / 'Produtos Novo.xlsx', DADOS / 'Produto Novo.xlsx', ROOT / 'Produtos Novo.xlsx', ROOT / 'Produto Novo.xlsx']
PLD = DADOS / 'pld_historico_long.csv'
EAR = DADOS / 'ear_diaria.csv'
MERCADO_DIARIO = DADOS / 'precos_mercado_diario.csv'
PAGINA = GRAFICOS / 'newave.html'
RESUMO = DADOS / 'newave_resumo.json'
INDEX = GRAFICOS / 'index.html'
VARIAVEIS = {'cmarg001':'SE/CO', 'cmarg002':'Sul', 'cmarg003':'Nordeste', 'cmarg004':'Norte', 'GSF':'GSF', 'ear_sin':'EAR SIN'}
SUBMERCADOS = ['SE/CO','Sul','Nordeste','Norte']
CORES = {'SE/CO':'#2563EB','Sul':'#D97706','Nordeste':'#DC2626','Norte':'#0D9488'}
MESES = ['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez']
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
NSR = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
RELS = '{http://schemas.openxmlformats.org/package/2006/relationships}'


def excel_col(s):
    n=0
    for c in s:
        n=n*26+ord(c)-64
    return n-1


def periodo(texto):
    s=str(texto).lower().strip().replace('ç','c')
    m=re.fullmatch(r'([a-z]{3})[/\-](\d{2}|\d{4})',s)
    pt={'jan':1,'fev':2,'mar':3,'abr':4,'mai':5,'jun':6,'jul':7,'ago':8,'set':9,'out':10,'nov':11,'dez':12}
    if not m or m.group(1) not in pt:
        raise ValueError(f'Cabeçalho de mês não reconhecido: {texto!r}')
    ano=int(m.group(2))
    return (ano+2000 if ano<100 else ano,pt[m.group(1)])


def ler_xlsx(caminho, incluir_ids=False):
    """Lê somente A:BI; ignora fórmulas/quadros auxiliares além dos 60 meses.

    Cabeçalho B:BI: meses; A2:A2001: identificadores da série. Suporta
    valores numericamente armazenados, compartilhados ou cacheados de fórmula.
    """
    resultados={}
    with zipfile.ZipFile(caminho) as z:
        compartilhadas=[]
        if 'xl/sharedStrings.xml' in z.namelist():
            r=ET.fromstring(z.read('xl/sharedStrings.xml'))
            compartilhadas=[''.join(el.itertext()) for el in r.findall(NS+'si')]
        wb=ET.fromstring(z.read('xl/workbook.xml'))
        relroot=ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
        rels={x.get('Id'):x.get('Target') for x in relroot.findall(RELS+'Relationship')}
        folhas={x.get('name'):rels.get(x.get(NSR+'id')) for x in wb.find(NS+'sheets')}
        ausentes=set(VARIAVEIS)-set(folhas)
        if ausentes:
            raise ValueError('Faltam guias obrigatórias: '+', '.join(sorted(ausentes)))
        base_periodos=None
        for aba in VARIAVEIS:
            target=folhas[aba]
            target=target.lstrip('/').replace('../','')
            if not target.startswith('xl/'):target='xl/'+target
            if target not in z.namelist():
                raise ValueError(f'Arquivo interno da guia {aba} ausente: {target}')
            cols=[]; series=[]; ids=[]
            with z.open(target) as stream:
                for _,row in ET.iterparse(stream,events=('end',)):
                    if row.tag != NS+'row':continue
                    linha={}
                    for cell in row.findall(NS+'c'):
                        match=re.match(r'([A-Z]+)',cell.get('r',''))
                        if not match:continue
                        ix=excel_col(match.group(1))
                        if ix>120:continue # planilha pode conter quadros auxiliares à direita
                        v=cell.find(NS+'v')
                        inline=cell.find(NS+'is')
                        val=v.text if v is not None else (''.join(inline.itertext()) if inline is not None else '')
                        if cell.get('t')=='s' and val!='':val=compartilhadas[int(val)]
                        linha[ix]=val
                    if row.get('r')=='1':
                        cols=[]
                        for c in range(1,200):
                            if c not in linha or not str(linha[c]).strip():break
                            try:cols.append(periodo(linha[c]))
                            except ValueError:break
                        if len(cols)<12:raise ValueError(f'{aba}: cabeçalho de meses muito curto: {cols}')
                        if len(set(cols))!=len(cols):raise ValueError(f'{aba}: meses duplicados')
                        if base_periodos is None:base_periodos=cols
                        elif cols!=base_periodos:raise ValueError(f'{aba}: meses diferentes da guia principal')
                    elif row.get('r') and int(row.get('r'))>1:
                        if not cols:raise ValueError(f'{aba}: cabeçalho não encontrado')
                        try:ident=int(float(linha.get(0,'')))
                        except (ValueError,TypeError):continue
                        valores=[]
                        for c in range(1,len(cols)+1):
                            try:valores.append(float(linha.get(c,'')))
                            except (ValueError,TypeError):valores.append(np.nan)
                        ids.append(ident);series.append(valores)
                    row.clear()
            if len(ids)<100:
                raise ValueError(f'{aba}: foram reconhecidas apenas {len(ids)} séries')
            if len(set(ids))!=len(ids):raise ValueError(f'{aba}: IDs das séries duplicados')
            ordem=np.argsort(ids)
            resultados[aba]={'ids':np.asarray(ids)[ordem], 'valores':np.array(series,dtype=float)[ordem]}
            print(f'Newave {aba}: {len(ids)} séries × {len(cols)} meses; {np.isfinite(resultados[aba]["valores"]).sum()} valores válidos')
        for name in list(resultados):
            if not np.array_equal(resultados[name]['ids'],resultados['cmarg001']['ids']):
                raise ValueError('IDs das séries diferem entre guias; não é seguro consolidar anos.')
        ids_series = resultados['cmarg001']['ids']
        base = (base_periodos, {VARIAVEIS[k]:v['valores'] for k,v in resultados.items()}, len(ids_series))
        return (*base, ids_series.copy()) if incluir_ids else base


def ler_preco_realizado():
    """Média das horas disponíveis por submercado, somente meses completos."""
    if not PLD.exists():raise FileNotFoundError(f'PLD histórico ausente: {PLD}')
    cnt=defaultdict(int);som=defaultdict(float);dias=defaultdict(set);horas=defaultdict(set)
    mapa={'SE/CO':'SE/CO','SUL':'Sul','NE':'Nordeste','N':'Norte'}
    with PLD.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f,delimiter=';'):
            dt=row['data'][:10];sub=mapa.get(row.get('submercado'))
            if not sub or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',dt):continue
            ano,mes=map(int,dt.split('-')[:2]);k=(ano,mes,sub)
            try:valor=float(row['pld'].replace(',','.'));hora=int(row['hora'])
            except (ValueError,KeyError):continue
            if not np.isfinite(valor) or not 0<=hora<=23:continue
            cnt[k]+=1;som[k]+=valor;dias[k].add(dt);horas[k].add((dt,hora))
    realizado={}
    hoje=date.today()
    for (ano,mes,sub),n in cnt.items():
        esperado=calendar.monthrange(ano,mes)[1]*24
        if (ano,mes)>=(hoje.year,hoje.month):continue
        if n==esperado and len(horas[(ano,mes,sub)])==esperado:
            realizado[(ano,mes,sub)]=som[(ano,mes,sub)]/n
    return realizado


def ler_ear_realizado():
    if not EAR.exists():raise FileNotFoundError(f'EAR histórico ausente: {EAR}')
    ultimo={}
    with EAR.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f,delimiter=';'):
            try:
                d=date.fromisoformat(row['data'][:10]);v=float(row['earsin'].replace(',','.'))
            except (KeyError,ValueError):continue
            if np.isfinite(v) and 0<=v<=105:
                ultimo[(d.year,d.month)]=(d,v)
    realizado={}
    hoje=date.today()
    for (ano,mes),(d,valor) in ultimo.items():
        if (ano,mes)>=(hoje.year,hoje.month):continue
        # EAR mensal usa último dia do mês; não preencher mês incompleto
        if d.day==calendar.monthrange(ano,mes)[1]:realizado[(ano,mes)]=valor
    return realizado



def ler_precos_mercado_anuais(anos):
    """Preço mais recente de cada produto anual SE/CO do módulo Mercado.

    Utiliza a média diária ponderada por volume já calculada por
    atualizar_mercado.py. Não confunde data da negociação com ano de entrega.
    A base acompanhada atualmente não contém contratos anuais dos outros
    submercados; para eles não é estimado preço de mercado.
    """
    if not MERCADO_DIARIO.is_file():
        print(f'Newave: base diária de Mercado não encontrada: {MERCADO_DIARIO}; sem comparação de mercado.')
        return {}
    anos_esperados={str(ano) for ano in anos}
    resultado={}
    with MERCADO_DIARIO.open(encoding='utf-8-sig', newline='') as f:
        leitor=csv.DictReader(f)
        exigidas={'APELIDO','DIA','PRECO_MEDIO'}
        if not exigidas.issubset(set(leitor.fieldnames or [])):
            print(f'Newave: cabeçalho inesperado na base de Mercado: {leitor.fieldnames}; sem comparação de mercado.')
            return {}
        for row in leitor:
            ano=str(row.get('APELIDO','')).strip()
            dia=str(row.get('DIA','')).strip()[:10]
            if ano not in anos_esperados:continue
            try:
                data=date.fromisoformat(dia)
                preco=float(str(row['PRECO_MEDIO']).strip().replace(',','.'))
            except (TypeError,ValueError,KeyError):continue
            if not np.isfinite(preco) or preco<=0 or data>date.today():continue
            anterior=resultado.get(ano)
            if anterior is None or dia>anterior['data']:
                resultado[ano]={'preco':round(preco,3),'data':dia,
                                'submercado':'SE/CO',
                                'produto':f'FEN - SE CON ANU JAN/{ano[-2:]} DEZ/{ano[-2:]} - Preço Fixo'}
    print('Newave: preços anuais de mercado identificados:',
          ', '.join(f'{ano}: R$ {d["preco"]:.2f}/MWh em {d["data"]}' for ano,d in sorted(resultado.items())) or 'nenhum')
    return resultado


def risco(a,tipo):
    vals=np.asarray(a,dtype=float)
    vals=np.sort(vals[np.isfinite(vals)])
    if vals.size==0:return {'media':None,'cvar':None,'epar':None,'n':0}
    n=max(1,int(math.ceil(vals.size*.05)))
    # Preço: risco de ALTA (maiores 5%); GSF / EAR: risco de BAIXA (menores 5%).
    cima=tipo=='preco'
    return {'media':round(float(vals.mean()),3),
            'cvar':round(float(vals[-n:].mean() if cima else vals[:n].mean()),3),
            'epar':round(float(vals[:n].mean() if cima else vals[-n:].mean()),3),'n':int(vals.size)}


def arr_json(a):
    return [None if not np.isfinite(v) else round(float(v),3) for v in a]


def evar_superior(valores, alpha=0.05):
    """EVaR de cauda superior da distribuição empírica equiprovável.

    Resolve inf_{t>0} log(E[exp(t*X)]/alpha)/t sem overflow.
    A escala é normalizada e o máximo é subtraído antes da exponenciação.
    """
    x = np.asarray(valores, dtype=float)
    x = x[np.isfinite(x)]
    if not x.size:
        return None
    hi, lo = float(x.max()), float(x.min())
    amplitude = hi-lo
    if amplitude == 0:
        return hi
    # Se a massa no máximo já excede a cauda, o ínfimo é o máximo.
    if np.count_nonzero(x == hi) / x.size >= alpha:
        return hi
    z = (x-hi)/amplitude
    limite = -math.log(alpha)
    def avaliar(t):
        w = np.exp(t*z)
        sw = float(w.sum())
        log_m = math.log(sw/x.size)
        media_t = float(np.dot(w,z)/sw)
        return t*media_t-log_m-limite, (log_m+limite)/t
    a, b = 0.0, 1.0
    while avaliar(b)[0] < 0 and b < 1e12:
        b *= 2
    for _ in range(80):
        t = (a+b)/2
        if avaliar(t)[0] < 0:
            a = t
        else:
            b = t
    return min(hi, hi+amplitude*avaliar((a+b)/2)[1])


def estatisticas_descolamento(valores):
    """Cauda superior do spread assinado: maiores 5%, sem valor absoluto."""
    x = np.asarray(valores, dtype=float)
    x = np.sort(x[np.isfinite(x)])
    if not x.size:
        return dict(media=None,cvar=None,evar=None,minimo=None,maximo=None,n=0)
    peso = x.size/20.0
    k = int(math.floor(peso))
    total = float(x[-k:].sum()) if k else 0.0
    if peso > k:
        total += (peso-k)*float(x[-k-1])
    return dict(media=float(x.mean()),cvar=total/peso,evar=evar_superior(x),
                minimo=float(x[0]),maximo=float(x[-1]),n=int(x.size))


def referencia_historica_descolamento(precos_realizados):
    """Anos civis completos, cada ano com peso igual e sem misturar cenários."""
    precos = dict(precos_realizados)
    arquivo = DADOS / 'pld_historico_mensal.csv'
    if arquivo.exists():
        mapa = {'SE/CO':'SE/CO','SUL':'Sul','NE':'Nordeste','N':'Norte'}
        with arquivo.open(encoding='utf-8-sig', newline='') as f:
            chaves = set()
            for row in csv.DictReader(f, delimiter=';'):
                dt = datetime.strptime(row['data'], '%Y-%m-%d').date()
                sub = mapa[row['submercado']]
                valor = float(row['pld'].replace(',', '.'))
                chave = (dt.year, dt.month, sub)
                if chave in chaves or dt.day != 1 or not np.isfinite(valor):
                    raise ValueError('Histórico mensal PLD inválido ou duplicado')
                chaves.add(chave)
                precos[chave] = valor
    anos = [a for a in sorted({a for a,m,s in precos}) if
            all((a,m,s) in precos and np.isfinite(precos[a,m,s])
                for m in range(1,13) for s in SUBMERCADOS)]
    medias = {s:[float(np.mean([precos[a,m,s] for m in range(1,13)]))
                 for a in anos] for s in SUBMERCADOS}
    pares = {s1:{s2:estatisticas_descolamento(np.asarray(medias[s1])-np.asarray(medias[s2]))
                 for s2 in SUBMERCADOS} for s1 in SUBMERCADOS}
    return {'anos':anos,'precos':medias,'pares':pares}


def base_descolamento(periodos, mat, ids_series):
    """Média aritmética dos meses do horizonte anual, preservando IDs e lacunas.

    Um cenário só entra em um par se ambos os submercados têm todos os meses
    do respectivo ano disponíveis no horizonte. Não usa nanmean por região,
    pois isso poderia comparar períodos diferentes para o mesmo cenário.
    """
    saida = {}
    for ano in sorted({a for a,_ in periodos}):
        cols = [j for j,(a,m) in enumerate(periodos) if a == ano]
        medias = {}
        for sub in SUBMERCADOS:
            bloco = np.asarray(mat[sub][:,cols], dtype=float)
            if bloco.shape[0] != len(ids_series):
                raise ValueError(f'{sub}: número de IDs incompatível')
            validos = np.all(np.isfinite(bloco),axis=1)
            v = np.full(len(ids_series),np.nan)
            v[validos] = bloco[validos].mean(axis=1)
            medias[sub] = v
        pares = {s1:{s2:estatisticas_descolamento(medias[s1]-medias[s2])
                     for s2 in SUBMERCADOS} for s1 in SUBMERCADOS}
        saida[str(ano)] = {
            'meses':[periodos[j][1] for j in cols],
            'precos':{s:[float(v) if np.isfinite(v) else None for v in medias[s]] for s in SUBMERCADOS},
            'pares':pares,
        }
    return saida


def precos_mensais_descolamento(mat):
    """Matriz original por ID × mês. Mantém valores ausentes como null no JSON."""
    return {sub: [[float(v) if np.isfinite(v) else None for v in linha]
                  for linha in mat[sub]] for sub in SUBMERCADOS}


def percentis_distribuicao(valores):
    """P0 a P100 com interpolação linear, excluindo cenários não finitos."""
    vals = np.asarray(valores, dtype=float)
    vals = vals[np.isfinite(vals)]
    if not vals.size:
        return {'n': 0, 'valores': [None]*101}
    return {'n': int(vals.size), 'valores': np.percentile(vals, np.arange(101)).tolist()}


def consolidar(periodos,mat,nseries,ids_series=None):
    # Captura a projeção original antes de substituir os meses realizados.
    # main fornece os IDs reais; fallback mantém a compatibilidade da função.
    if ids_series is None:
        ids_series = np.arange(1,nseries+1)
    ids_series = np.asarray(ids_series)
    if len(ids_series)!=nseries or len(set(ids_series.tolist()))!=nseries:
        raise ValueError('IDs de séries inválidos para o descolamento.')
    descolamento_original = base_descolamento(periodos,mat,ids_series)
    mensais_originais = precos_mensais_descolamento(mat)
    mensais_realizados = {}
    precos=ler_preco_realizado();ears=ler_ear_realizado()
    # Qual é o último mês com PLD completo nos quatro submercados E EAR de fechamento?
    completos={p for p in ears if all((p[0],p[1],s) in precos for s in SUBMERCADOS)}
    disponiveis=sorted(set(periodos).intersection(completos))
    # Uma rodada cujo horizonte começa no mês corrente ou no futuro ainda
    # não tem realizados por definição; manter todas as séries da planilha.
    # Se o horizonte já inclui meses encerrados, a ausência total de dados
    # comuns continua sendo uma falha de qualidade, não uma projeção válida.
    hoje=date.today()
    if not disponiveis and any(p<(hoje.year,hoje.month) for p in periodos):
        raise ValueError('Sem mês completo comum de PLD e EAR no horizonte com meses encerrados.')
    ultimo=disponiveis[-1] if disponiveis else None
    if ultimo is None:
        ref_ano,ref_mes=periodos[0]
        print('Newave: horizonte sem meses encerrados; nenhuma série será substituída por realizados.')
    else:
        ref_ano=ultimo[0]+(1 if ultimo[1]==12 else 0)
        ref_mes=ultimo[1]%12+1
    # Se não houver algum mês intermediário realizado, deixar os valores projetados,
    # mas não usá-lo como se tivesse sido efetivamente realizado.
    referencias={}
    for j,(ano,mes) in enumerate(periodos):
        if ultimo is None or (ano,mes)>ultimo:continue
        if (ano,mes) in completos:
            for s in SUBMERCADOS:
                mat[s][:,j]=precos[(ano,mes,s)]
            mensais_realizados[f'{ano}-{mes:02}'] = {s:float(precos[(ano,mes,s)]) for s in SUBMERCADOS}
            mat['EAR SIN'][:,j]=ears[(ano,mes)]
            referencias[f'{ano}-{mes:02}']={'pld':{s:round(precos[(ano,mes,s)],2) for s in SUBMERCADOS},'ear':round(ears[(ano,mes)],2)}
    # GSF -1 em todas as séries nos meses realizados é placeholder do arquivo.
    # Não inventar GSF realizado ou tratar -1 como uma perda de 100%.
    gsf=mat['GSF'].copy()
    meses_nao_informados=[]
    for j,(ano,mes) in enumerate(periodos):
        if ultimo is not None and (ano,mes)<=ultimo and np.all(np.isclose(gsf[:,j],-1.0,equal_nan=False)):
            gsf[:,j]=np.nan
            meses_nao_informados.append(f'{ano}-{mes:02}')
    mat['GSF']=gsf*100.0 # arquivo usa fração; ex.: -0,08 = -8%
    anos=sorted({a for a,_ in periodos})
    mercado=ler_precos_mercado_anuais(anos)
    medias_mensais={};resumos_anuais={}; caixas={}; percentis_painel={}
    for nome,values in mat.items():
        tipo='preco' if nome in SUBMERCADOS else 'baixa'
        medias_mensais[nome]=[risco(values[:,j],tipo) for j in range(len(periodos))]
        resumos_anuais[nome]={};caixas[nome]={}
        if nome in SUBMERCADOS or nome=='GSF':
            percentis_painel[nome] = {
                'mensal': [percentis_distribuicao(values[:,j]) for j in range(len(periodos))],
                'anual': {},
            }
        for a in anos:
            ids=[i for i,(ano,mes) in enumerate(periodos) if ano==a]
            if not ids:continue
            if nome=='EAR SIN':
                idx=next((i for i,(ano,mes) in enumerate(periodos) if ano==a and mes==9),None)
                if idx is None:continue
                vals=values[:,idx]
                pcount=int(np.isfinite(vals).sum())
                parcial=False
                nome_periodo='Setembro'
            else:
                bloco=values[:,ids]
                contagem=np.isfinite(bloco).sum(axis=1)
                vals=np.full(values.shape[0],np.nan)
                validos=contagem>0
                vals[validos]=np.nanmean(bloco[validos,:],axis=1)
                parcial=not bool(np.all(np.isfinite(bloco)))
                nome_periodo='Ano' if not parcial else 'Período disponível'
                pcount=int(validos.sum())
            out=risco(vals,tipo)
            out['parcial']=parcial
            out['periodo']=nome_periodo
            resumos_anuais[nome][str(a)]=out
            caixas[nome][str(a)]=arr_json(vals[np.isfinite(vals)])
            if nome in percentis_painel:
                dist = percentis_distribuicao(vals)
                dist['parcial'] = parcial or len(ids)!=12
                dist['meses_horizonte'] = len(ids)
                dist['meses_com_dados'] = sum(bool(np.any(np.isfinite(values[:,j]))) for j in ids)
                percentis_painel[nome]['anual'][str(a)] = dist
    return {
        'periodos': [{'ano':a,'mes':m,'rotulo':f'{MESES[m-1]}/{str(a)[-2:]}','realizado':f'{a}-{m:02}' in referencias} for a,m in periodos],
        'anos':anos,'quantidade_series':nseries,
        'newave_referencia':f'{MESES[ref_mes-1]}/{ref_ano}',
        'ultimo_realizado':f'{ultimo[0]}-{ultimo[1]:02}' if ultimo is not None else None,
        'referencias_realizadas':referencias,
        'gsf_mes_sem_realizado':meses_nao_informados,
        'mensal':medias_mensais,'anual':resumos_anuais,'caixas':caixas,
        'mercado_anual':mercado,
        'percentis_painel':percentis_painel,
        'descolamento':{'ids':ids_series.tolist(),
                        'original':descolamento_original,
                        'historico':referencia_historica_descolamento(precos),
                        'mensais_originais':mensais_originais,
                        'mensais_realizados':mensais_realizados,
                        'consolidada':base_descolamento(periodos,mat,ids_series)},
    }


def html_espera():
    return '''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{font-family:Century Gothic,Arial,sans-serif;color:#344054;margin:0}.barra{background:#007E80;color:#fff;padding:18px;text-align:center;font-weight:bold;border-radius:12px}.card{background:#f8fafb;border:1px solid #dce5ea;border-radius:12px;padding:28px;margin:20px 12px}</style><main><div class="barra">Projeções Newave</div><div class="card"><b>Aguardando planilha</b><p>Envie <code>dados/Produtos Novo.xlsx</code> ao repositório e execute a atualização do GitHub Actions. Os demais módulos permanecem funcionando normalmente.</p></div></main></html>'''


HTML_TEMPLATE = r'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Projeções Newave · Acompanhamento de mercado</title>
<style>
:root{--verde:#007E80;--borda:#e1e8ef;--texto:#263b4d;--suave:#687b8e}
*{box-sizing:border-box}body{font-family:'Century Gothic',CenturyGothic,Arial,sans-serif;color:var(--texto);background:#fff;margin:0}
main{max-width:1520px;margin:auto;padding:4px 10px 25px}
.section{border:1px solid var(--borda);border-radius:14px;margin:0 0 18px;overflow:hidden;background:#fff}
.bar{background:var(--verde);color:#fff;text-align:center;font-size:17px;font-weight:700;padding:13px 12px}
.desc{margin:13px 19px 4px;color:var(--suave);font-size:12px;line-height:1.65}
.info{display:flex;gap:12px;flex-wrap:wrap;margin:14px 16px 12px}
.pill{border:1px solid #dce8e8;border-radius:9px;padding:11px 14px;background:#f5faf9;min-width:170px;flex:1}
.pill small{color:#64788a;display:block;font-size:11px;margin-bottom:5px}.pill b{color:#007E80;font-size:19px}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;padding:14px}
.card{border:1px solid var(--borda);border-radius:13px;background:#f9fbfc;padding:13px;min-width:0}
.year{font-weight:800;font-size:20px;color:#007E80;margin:0 0 8px}.card table{border-collapse:collapse;width:100%;font-size:11px;font-variant-numeric:tabular-nums}
.card th{text-align:right;color:#687586;padding:5px 3px;white-space:nowrap;font-size:10px}.card th:first-child,.card td:first-child{text-align:left}
.card td{text-align:right;border-top:1px solid #e3eaf0;padding:7px 3px;white-space:nowrap}.card td:first-child{font-weight:700;color:#344054}
.card td.market-price{font-weight:700;color:#007E80}.card .market-date{font-size:10px;color:#687b8e;margin-top:8px}
.card .partial{font-size:10px;color:#9a621a;margin-top:8px}
.toolbar{display:flex;gap:13px;align-items:center;flex-wrap:wrap;padding:13px 18px 5px;font-size:12px;color:#425367}
.toolbar select{font:inherit;background:#fff;border:1px solid #cfdae4;border-radius:8px;padding:8px 12px;min-width:120px;color:#253a4a}
.chart{height:510px;width:100%}.chart.short{height:420px}
.box-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px;padding:0 12px 12px}
.boxitem{border:1px solid var(--borda);border-radius:11px;overflow:hidden}.boxitem h3{text-align:center;color:#284659;margin:11px 0 0;font-size:14px}
.legend{padding:10px 17px;font-size:11px;color:#6d7d8f;line-height:1.65}
.caveat{background:#f8fafb;border-top:1px solid #edf1f4;padding:10px 17px;font-size:11px;line-height:1.7;color:#607185}
@media(max-width:1150px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:700px){.cards,.box-grid{grid-template-columns:1fr}.chart{height:480px}.card table{font-size:11px}.info{gap:5px} .pill{min-width:120px}}

.spread-controls{display:flex;flex-wrap:wrap;align-items:end;gap:12px 20px;padding:16px 18px 4px}
.spread-controls label{display:flex;flex-direction:column;gap:6px;font-size:11px;font-weight:700;color:#425367}
.spread-controls select{font:inherit;font-weight:400;min-width:145px;border:1px solid #cfdae4;background:#fff;border-radius:8px;padding:9px;color:#263b4d}
.spread-sign{font-size:20px;color:var(--verde);padding:0 0 7px;font-weight:700}
.spread-pair{font-size:13px;font-weight:700;color:var(--verde);padding:10px 18px 0}
.spread-cards{grid-template-columns:repeat(auto-fit,minmax(205px,1fr));gap:10px}
.spread-card{cursor:pointer;text-align:left;color:inherit;font:inherit;appearance:none;transition:background .15s,border-color .15s;outline-offset:3px}
.spread-card:hover{border-color:#007E80}.spread-card[aria-pressed=true]{background:#edf8f7;border:2px solid #007E80;padding:12px}
.spread-card table{font-size:12px}.spread-card td{padding:6px 3px}.spread-card td:first-child{font-weight:500}
.spread-n{font-size:11px;color:#64788a;margin:8px 0 0}.spread-caption{font-size:12px;color:#425367;margin:13px 18px 4px;font-weight:700}
.spread-actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:4px 18px 14px}
.spread-actions button{font:inherit;font-size:12px;color:#007E80;background:white;border:1px solid #007E80;padding:8px 12px;border-radius:7px;cursor:pointer}
.spread-actions span{font-size:11px;color:#64788a}.spread-chart{height:420px}.spread-prices{height:480px}
@media(max-width:700px){.spread-cards{grid-template-columns:repeat(2,minmax(0,1fr));padding:10px}.spread-card{padding:10px}.spread-card[aria-pressed=true]{padding:9px}.spread-controls select{min-width:105px}.spread-chart,.spread-prices{height:420px}}
@media(max-width:420px){.spread-cards{grid-template-columns:1fr}}
.spread-table-wrap{overflow:auto;margin:8px 18px 16px;border:1px solid var(--borda);border-radius:9px;max-height:560px}
.spread-percentiles{border-collapse:separate;border-spacing:0;width:100%;min-width:360px;font-size:12px;font-variant-numeric:tabular-nums}
.spread-percentiles th,.spread-percentiles td{padding:8px 14px;text-align:right;border-bottom:1px solid #e5ebef;white-space:nowrap}
.spread-percentiles thead th{position:sticky;top:0;background:#edf5f5;color:#285157;z-index:2}
.spread-percentiles th:first-child{text-align:left;background:#f5f8fa;position:sticky;left:0;color:#425367;z-index:1}
.spread-percentiles thead th:first-child{z-index:3;background:#edf5f5}
.spread-percentiles tbody tr:last-child>*{border-bottom:0}
.percentile-scale{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:8px 18px;color:#64788a;font-size:11px}
.percentile-gradient{width:112px;height:10px;border-radius:3px;background:linear-gradient(90deg,#c4e8d7,#f8fafc,#f6c6c6)}
.monthly-controls{padding-top:10px}.monthly-controls select{min-width:110px}

.metrics-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:14px;padding:8px 14px 14px}
.metric-box{border:1px solid var(--borda);border-radius:12px;background:#fff;overflow:hidden;min-width:0}
.metric-box h3{margin:0;padding:11px 14px;background:#f2f7f7;color:#1f4d53;font-size:14px}
.metric-box .mini-note{padding:8px 14px 0;color:#6b7c8d;font-size:11px;line-height:1.5}
.metric-box .spread-table-wrap{margin:8px 12px 12px;max-height:560px}
.metric-table{min-width:950px;font-size:11px}
.metric-table th,.metric-table td{padding:7px 10px}
.metric-table td:last-child,.metric-table th:last-child{font-weight:700;border-left:2px solid #a9c6c7}
.metric-table thead th:last-child{background:#dcecec}
.metric-table .count-row th,.metric-table .count-row td{font-size:10px;background:#f5f8fa;color:#64788a}

</style></head><body><main>
<section class="section"><div class="bar">Projeções Newave — Resumo</div>
<div class="info"><div class="pill"><small>Referência do estudo</small><b id="refnewave"></b></div>
<div class="pill"><small>Cenários</small><b id="nseries"></b></div><div class="pill"><small>Realizados até</small><b id="realizado"></b></div></div>

<div id="year-cards" class="cards"></div>
</section>
<section class="section"><div class="bar">Preços — Projeções mensais e consolidado anual</div>
<div class="toolbar"><label for="select-ano-preco">Ano</label><select id="select-ano-preco"></select><span>Quatro submercados · barras agrupadas · último ponto = média anual</span></div>
<div id="precos-chart" class="chart"></div></section>
<section class="section"><div class="bar">GSF — Evolução mensal e consolidado anual</div>
<div class="toolbar"><label for="select-ano-gsf">Ano</label><select id="select-ano-gsf"></select><span>CVaR: 5% menores valores · EPaR: 5% maiores valores</span></div>
<div id="gsf-chart" class="chart"></div></section>
<section class="section"><div class="bar">Armazenamento do SIN — Projeção mensal</div>
<div class="toolbar"><label for="select-ano-ear">Ano</label><select id="select-ano-ear"></select><span>Média · CVaR 95% (menores níveis) · EPaR 95% (maiores níveis)</span></div>
<div id="ear-chart" class="chart"></div></section>
<section class="section"><div class="bar">Distribuições anuais dos preços — Boxplots por submercado</div>
<div class="box-grid"><div class="boxitem"><h3>SE/CO</h3><div id="box-se" class="chart short"></div></div><div class="boxitem"><h3>Sul</h3><div id="box-sul" class="chart short"></div></div>
<div class="boxitem"><h3>Nordeste</h3><div id="box-ne" class="chart short"></div></div><div class="boxitem"><h3>Norte</h3><div id="box-n" class="chart short"></div></div></div></section>
<section class="section"><div class="bar">GSF — Boxplot anual</div><div id="box-gsf" class="chart"></div></section>
<section class="section"><div class="bar">Armazenamento do SIN — Boxplot de setembro</div><div id="box-ear" class="chart"></div>
<div class="caveat">EAR: os valores das distribuições correspondem a setembro de cada ano (último mês do período seco de SE/CO). Para o ano já realizado, todos os cenários coincidem com o valor observado.</div></section>
<section class="section" id="sec-metric-tables"><div class="bar">Distribuições mensais e anuais — Percentis de PLD e GSF</div>
<div class="desc">Distribuição dos cenários da base consolidada do painel (realizados + projeções). Selecione o ano e o intervalo de percentis para as cinco tabelas.</div>
<div class="toolbar"><label for="metrics-year">Ano</label><select id="metrics-year"></select><label for="metrics-step">Intervalo de percentis</label><select id="metrics-step"><option value="1">1%</option><option value="5" selected>5%</option><option value="10">10%</option></select></div>
<div class="percentile-scale"><span>Menor</span><span class="percentile-gradient" aria-hidden="true"></span><span>Maior</span><span>Escala independente por coluna; valores iguais recebem cor neutra. As cores indicam magnitude, não risco.</span></div>
<div class="metrics-grid">
<div class="metric-box"><h3>SE/CO — PLD (R$/MWh)</h3><div class="mini-note" id="note-seco"></div><div class="spread-table-wrap"><table class="spread-percentiles metric-table" id="table-seco" aria-label="Percentis SE/CO — PLD (R$/MWh)"></table></div></div>
<div class="metric-box"><h3>Sul — PLD (R$/MWh)</h3><div class="mini-note" id="note-sul"></div><div class="spread-table-wrap"><table class="spread-percentiles metric-table" id="table-sul" aria-label="Percentis Sul — PLD (R$/MWh)"></table></div></div>
<div class="metric-box"><h3>Nordeste — PLD (R$/MWh)</h3><div class="mini-note" id="note-ne"></div><div class="spread-table-wrap"><table class="spread-percentiles metric-table" id="table-ne" aria-label="Percentis Nordeste — PLD (R$/MWh)"></table></div></div>
<div class="metric-box"><h3>Norte — PLD (R$/MWh)</h3><div class="mini-note" id="note-norte"></div><div class="spread-table-wrap"><table class="spread-percentiles metric-table" id="table-norte" aria-label="Percentis Norte — PLD (R$/MWh)"></table></div></div>
<div class="metric-box"><h3>GSF (%)</h3><div class="mini-note" id="note-gsf"></div><div class="spread-table-wrap"><table class="spread-percentiles metric-table" id="table-gsf" aria-label="Percentis GSF (%)"></table></div></div>
</div><div class="caveat">Percentis empíricos com interpolação linear: 0% = mínimo, 50% = mediana, 100% = máximo. O percentil anual é calculado sobre as médias anuais de cada cenário, e não pela média dos percentis mensais. Meses sem dados válidos ficam em branco (—); o GSF segue o tratamento de ausências do painel. A contagem de cenários válidos e eventuais anos parciais são identificados nas tabelas.</div></section>
<section class="section" id="sec-descolamento"><div class="bar">Descolamento anual de preços entre submercados</div>
<div class="desc">Média anual de cada série, pareada pelo identificador do cenário. Diferença com sinal: Submercado 1 − Submercado 2. Selecione um card de ano para explorar todas as séries.</div>
<div class="spread-controls">
<label>Submercado 1<select id="spread-sub1"></select></label><span class="spread-sign" aria-hidden="true">−</span>
<label>Submercado 2<select id="spread-sub2"></select></label>
<label>Base de cálculo<select id="spread-base"><option value="consolidada">Consolidada (realizado + projeção)</option><option value="original">Planilha original (Newave)</option></select></label>
<label style="display:flex;align-items:center;gap:7px;flex-direction:row"><input type="checkbox" id="spread-historico"> Considerar histórico realizado</label>
<label>Histórico — de<select id="spread-hist-de" disabled aria-label="Ano inicial do histórico"></select></label>
<label>Histórico — até<select id="spread-hist-ate" disabled aria-label="Ano final do histórico"></select></label>
</div><div id="spread-pair" class="spread-pair"></div><div id="spread-historico-nota" class="caveat" hidden></div><div id="spread-cards" class="cards spread-cards"></div>
<div class="spread-caption" id="spread-title"></div><div id="spread-chart" class="chart spread-chart"></div>
<div class="spread-actions"><button type="button" id="spread-export">Exportar séries do ano (CSV)</button><span id="spread-selected" role="status"></span></div>
<div class="spread-caption" id="spread-percentile-title">Distribuição anual do descolamento — percentis</div>
<div class="toolbar"><label for="spread-percentile-step">Intervalo de percentis</label><select id="spread-percentile-step"><option value="1">1%</option><option value="5" selected>5%</option><option value="10">10%</option></select><span>Todos os anos · R$/MWh</span></div>
<div class="percentile-scale"><span>Menor</span><span class="percentile-gradient" aria-hidden="true"></span><span>Maior</span><span>Escala independente por coluna; valores iguais recebem cor neutra.</span></div>
<div class="spread-table-wrap"><table class="spread-percentiles" id="spread-percentiles" aria-label="Percentis anuais do descolamento"></table></div>
<div class="caveat">R$/MWh. Média aritmética dos meses disponíveis no horizonte (mesmo critério mensal do Newave). CVaR 95%: média dos maiores 5% dos descolamentos com sinal; EVaR 95%: Entropic Value-at-Risk, cauda superior. Mínimo e máximo consideram todos os pares válidos. Um cenário com mês ausente em qualquer um dos dois submercados não entra nas estatísticas; o ID é preservado no gráfico. Ano parcial: calculado apenas sobre os meses presentes no horizonte.</div>
</section>
<section class="section" id="sec-spread-monthly"><div class="bar">Preços mensais por série — quatro submercados</div>
<div class="desc">Selecione o ano e o identificador da série abaixo ou clique em um ponto do gráfico de descolamento. O último ponto é a média anual da mesma série. Use a legenda para ocultar ou exibir cada submercado.</div>
<div class="spread-controls monthly-controls"><label>Ano<select id="spread-month-year"></select></label><label>Série<select id="spread-series"></select></label><span id="spread-month-base" class="spread-n"></span></div>
<div id="spread-price-title" class="spread-caption"></div><div id="spread-prices" class="chart spread-prices"></div>
<div class="caveat">Média aritmética dos meses presentes no horizonte. Quando há valores mensais ausentes na série, o consolidado anual do respectivo submercado fica indisponível. Na base consolidada, os meses substituídos por realizados seguem o mesmo critério do painel.</div></section>
<div class="caveat">Fontes: Processamento do Newave · PLD CCEE e EAR ONS provenientes do histórico do painel.</div>
</main><script>__PLOTLY__</script><script>
const D=__DADOS__;
const nomes={'SE/CO':'SE/CO','Sul':'Sul','Nordeste':'Nordeste','Norte':'Norte','GSF':'GSF','EAR SIN':'EAR SIN'};
const meses=['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];
const cores={'SE/CO':'#2563EB','Sul':'#D97706','Nordeste':'#DC2626','Norte':'#0D9488'};
const config={responsive:true,displaylogo:false,modeBarButtonsToRemove:['lasso2d','select2d']};
const layout0={font:{family:'Century Gothic,CenturyGothic,Arial,sans-serif',color:'#344054',size:11},paper_bgcolor:'#fff',plot_bgcolor:'#fff',margin:{l:92,r:22,t:24,b:90},hovermode:'closest',legend:{orientation:'h',x:.5,xanchor:'center',y:-.23,yanchor:'top'},xaxis:{showgrid:false,showline:true,linecolor:'#61758a'},yaxis:{gridcolor:'#e9eef2',zeroline:false,title:{standoff:15}}};
function fmt(x,p=2){return x==null||!Number.isFinite(Number(x))?'—':Number(x).toLocaleString('pt-BR',{minimumFractionDigits:p,maximumFractionDigits:p});}
function unit(k){return k==='GSF'||k==='EAR SIN'?'%':'R$/MWh'}
function info(k,year){return D.anual[k]?.[String(year)]||null}
function renderCards(){const el=document.getElementById('year-cards');const vars=['SE/CO','Sul','Nordeste','Norte','GSF','EAR SIN'];
 el.innerHTML=D.anos.map(y=>{const mk=D.mercado_anual?.[String(y)]||null;
 let linhas=vars.map(k=>{let d=info(k,y);if(!d)return '';
 const precoMercado=k==='SE/CO'&&mk?fmt(mk.preco):'—';
 const mercadoTitle=k==='SE/CO'&&mk?` title="Último preço médio diário do contrato anual SE/CO em ${mk.data.slice(8,10)}/${mk.data.slice(5,7)}/${mk.data.slice(0,4)}"`:'';
 return `<tr><td>${k}${k==='EAR SIN'?' · Set':''}</td><td>${fmt(d.media)}</td><td>${fmt(d.cvar)}</td><td>${fmt(d.epar)}</td><td class="${k==='SE/CO'&&mk?'market-price':''}"${mercadoTitle}>${precoMercado}</td></tr>`}).join('');
 const dataMercado=mk?`<div class="market-date">Mercado SE/CO · contrato anual · ${mk.data.slice(8,10)}/${mk.data.slice(5,7)}/${mk.data.slice(0,4)}</div>`:'';
 return `<article class="card"><div class="year">${y}</div><table><thead><tr><th>Variável</th><th>Média</th><th>CVaR 95%</th><th>EPaR 95%</th><th>Mercado</th></tr></thead><tbody>${linhas}</tbody></table>${dataMercado}<div class="partial" style="color:#64748b">Preços: R$/MWh · GSF e EAR: %</div></article>`;}).join('');}
function populate(){['select-ano-preco','select-ano-gsf','select-ano-ear'].forEach(id=>{let sel=document.getElementById(id);sel.innerHTML=D.anos.map(y=>`<option value="${y}">${y}</option>`).join('');sel.value=String(D.anos.includes(2027)?2027:D.anos.at(-1));sel.addEventListener('change',()=>id==='select-ano-preco'?drawPrices():(id==='select-ano-gsf'?drawGSF():drawEAR()))});
 document.getElementById('refnewave').textContent='Newave '+D.newave_referencia;
 document.getElementById('nseries').textContent=Number(D.quantidade_series).toLocaleString('pt-BR');
 const realizado=document.getElementById('realizado');
 if(D.ultimo_realizado){const [a,m]=D.ultimo_realizado.split('-');realizado.textContent=meses[Number(m)-1]+'/'+a;}
 else{realizado.textContent='Nenhum no horizonte';}
}
function graphLayout(y){return {...layout0,margin:{...layout0.margin},xaxis:{...layout0.xaxis},yaxis:{...layout0.yaxis,title:{text:y,standoff:16}}};}
function drawPrices(){const year=Number(document.getElementById('select-ano-preco').value);const ids=D.periodos.map((p,i)=>p.ano===year?i:-1).filter(i=>i>=0);
 const labels=ids.map(i=>meses[D.periodos[i].mes-1]).concat('Ano');
 const traces=['SE/CO','Sul','Nordeste','Norte'].map(k=>{
 const dados=ids.map(i=>D.mensal[k][i]);const anual=info(k,year);
 const y=dados.map(x=>x.media).concat(anual?.media??null);
 const custom=dados.map((x,i)=>D.periodos[ids[i]].realizado?'Realizado':'Cenário').concat('Média anual por série');
 return {type:'bar',name:k,x:labels,y,marker:{color:cores[k],opacity:dados.map((x,i)=>D.periodos[ids[i]].realizado?1:.8).concat(1)},customdata:custom,
 hovertemplate:`<b>${k}</b><br>%{x}<br>R$ %{y:,.2f}/MWh<br>%{customdata}<extra></extra>`};});
 const lay=graphLayout('Preço (R$/MWh)');lay.barmode='group';lay.margin.b=72;
 lay.xaxis={...lay.xaxis,title:{text:'Mês / Consolidado anual',standoff:14},type:'category',categoryorder:'array',categoryarray:labels};
 Plotly.react('precos-chart',traces,lay,config);
}
function drawGSF(){const year=Number(document.getElementById('select-ano-gsf').value);const ids=D.periodos.map((p,i)=>p.ano===year?i:-1).filter(i=>i>=0);
 const xx=ids.map(i=>meses[D.periodos[i].mes-1]);const mensal=ids.map(i=>D.mensal.GSF[i]);const annual=info('GSF',year);
 const defs=[['Média','media','#2563EB'],['CVaR 95%','cvar','#DC2626'],['EPaR 95%','epar','#0D9488']];
 const trs=[];for(let [nm,key,color] of defs){trs.push({type:'scatter',mode:'lines+markers',name:nm,legendgroup:nm,x:xx,y:mensal.map(v=>v[key]),line:{color,width:2.8,shape:'spline'},marker:{size:6},hovertemplate:'%{x}<br>%{y:.2f}%<extra>'+nm+'</extra>'});
 trs.push({type:'scatter',mode:'markers',name:nm+' · Ano',legendgroup:nm,showlegend:false,x:['Ano'],y:[annual?.[key]??null],marker:{symbol:'diamond',size:12,color},hovertemplate:'Consolidado anual<br>%{y:.2f}%<extra>'+nm+'</extra>'});}
 const lay=graphLayout('GSF (%)');lay.xaxis={...lay.xaxis,title:{text:'Mês',standoff:14},categoryorder:'array',categoryarray:[...xx,'Ano']};
 Plotly.react('gsf-chart',trs,lay,config);
}
function drawEAR(){const year=Number(document.getElementById('select-ano-ear').value);const ids=D.periodos.map((p,i)=>p.ano===year?i:-1).filter(i=>i>=0);
 const labels=ids.map(i=>meses[D.periodos[i].mes-1]);const arr=ids.map(i=>D.mensal['EAR SIN'][i]);
 const defs=[['Média','media','#2563EB'],['CVaR 95%','cvar','#DC2626'],['EPaR 95%','epar','#0D9488']];
 const tr=defs.map(([nm,k,c])=>({type:'scatter',mode:'lines+markers',name:nm,x:labels,y:arr.map(v=>v[k]),line:{color:c,width:2.6,shape:'spline'},marker:{size:6},hovertemplate:'%{x}<br>%{y:.2f}%<extra>'+nm+'</extra>'}));
 const lay=graphLayout('Níveis dos reservatórios (%)');lay.xaxis={...lay.xaxis,title:{text:'Mês'},categoryorder:'array',categoryarray:labels};
 Plotly.react('ear-chart',tr,lay,config);
}
function drawBox(id,k,cor){const tr=D.anos.map(y=>({type:'box',name:String(y),y:D.caixas[k]?.[String(y)]||[],boxpoints:false,quartilemethod:'linear',line:{width:1.7,color:cor},fillcolor:cor==='#2563EB'?'rgba(37,99,235,.18)':cor==='#D97706'?'rgba(217,119,6,.16)':cor==='#DC2626'?'rgba(220,38,38,.14)':cor==='#0D9488'?'rgba(13,148,136,.18)':'rgba(80,110,160,.16)',
 hovertemplate:'Ano '+y+'<br>%{y:.2f}<extra>'+k+'</extra>'}));
 const lay=graphLayout(unit(k)==='%'?k+' (%)':'Preço (R$/MWh)');lay.showlegend=false;lay.margin={l:80,r:20,t:20,b:48};lay.xaxis={...lay.xaxis,title:{text:'Ano'}};
 Plotly.react(id,tr,lay,config);}

const spreadSubs=['SE/CO','Sul','Nordeste','Norte'];
const spreadNames={'SE/CO':'SE/CO','Sul':'Sul','Nordeste':'NE','Norte':'Norte'};
let spreadYear=null, spreadSelected=null;
function spreadState(){
 const s1=document.getElementById('spread-sub1').value,s2=document.getElementById('spread-sub2').value;
 const base=document.getElementById('spread-base').value;

 const hist=document.getElementById('spread-historico').checked?D.descolamento.historico:null;
 const de=Number(document.getElementById('spread-hist-de').value),ate=Number(document.getElementById('spread-hist-ate').value);
 const indices=hist?hist.anos.map((a,i)=>a>=de&&a<=ate?i:-1).filter(i=>i>=0):[];
 const histAnos=indices.map(i=>hist.anos[i]);
 const histValores=indices.map(i=>hist.precos[s1][i]-hist.precos[s2][i]).filter(Number.isFinite);
 return {s1,s2,base,years:D.descolamento[base],hist,histAnos,histValores,histStats:spreadHistStats(histValores),de,ate,pair:spreadNames[s1]+' − '+spreadNames[s2]};
}
function spreadValues(st,year=spreadYear){const d=st.years[String(year)];return d.precos[st.s1].map((v,i)=>v===null||d.precos[st.s2][i]===null?null:v-d.precos[st.s2][i]);}
function spreadHistValues(st){return st.histValores.slice();}
function spreadHistStats(values){
 const x=values.filter(Number.isFinite).sort((a,b)=>a-b),n=x.length;
 if(!n)return {media:null,cvar:null,evar:null,minimo:null,maximo:null,n:0};
 const lo=x[0],hi=x.at(-1),amp=hi-lo,alpha=.05,peso=n/20,k=Math.floor(peso);
 const cvar=((k?x.slice(-k).reduce((a,b)=>a+b,0):0)+(peso-k)*(x[n-k-1]??0))/peso;
 let evar=hi;
 if(amp>0&&x.filter(v=>v===hi).length/n<alpha){
  const z=x.map(v=>(v-hi)/amp),lim=-Math.log(alpha);
  function avaliar(t){let sw=0,sz=0;for(const v of z){const w=Math.exp(t*v);sw+=w;sz+=v*w;}const m=Math.log(sw/n);return [t*sz/sw-m-lim,(m+lim)/t];}
  let a=0,b=1;while(avaliar(b)[0]<0&&b<1e12)b*=2;
  for(let i=0;i<80;i++){const t=(a+b)/2;if(avaliar(t)[0]<0)a=t;else b=t;}
  evar=Math.min(hi,hi+amp*avaliar((a+b)/2)[1]);
 }
 return {media:x.reduce((a,b)=>a+b,0)/n,cvar,evar,minimo:lo,maximo:hi,n};
}
function renderSpreadCards(){
 const st=spreadState();document.getElementById('spread-pair').textContent=st.pair+' · R$/MWh';
 const metrics=[['Média','media'],['CVaR 95%','cvar'],['EVaR 95%','evar'],['Mínimo','minimo'],['Máximo','maximo']];
 document.getElementById('spread-cards').innerHTML=D.anos.map(y=>{const d=st.years[String(y)],p=d.pares[st.s1][st.s2];
 const period=d.meses.length===12?'12 meses':d.meses.length+' meses · parcial';
 return `<button type="button" class="card spread-card" data-year="${y}" aria-pressed="${y===spreadYear}"><div class="year">${y}</div><table><tbody>${metrics.map(([name,key])=>`<tr><td>${name}</td><td>${fmt(p[key])}</td></tr>`).join('')}</tbody></table><div class="spread-n">${p.n.toLocaleString('pt-BR')} / ${D.descolamento.ids.length.toLocaleString('pt-BR')} séries · ${period}</div></button>`;}).join('');
 const nota=document.getElementById('spread-historico-nota');
 nota.hidden=!st.hist;
 if(st.hist){
  const p=st.histStats,anos=st.histAnos;
  nota.textContent=anos.length?'Histórico: '+anos[0]+'–'+anos.at(-1)+' · '+anos.length+' anos completos. Média simples dos 12 meses de cada ano; cada ano é uma observação. Referência separada, não altera as probabilidades nem os cálculos dos cenários Newave.':'Sem anos históricos completos no período selecionado.';
  if(anos.length)document.getElementById('spread-cards').insertAdjacentHTML('afterbegin',`<article class="card"><div class="year">Histórico</div><table><tbody>${metrics.map(([name,key])=>`<tr><td>${name}</td><td>${fmt(p[key])}</td></tr>`).join('')}</tbody></table><div class="spread-n">${anos.length} anos completos · ${anos[0]}–${anos.at(-1)}</div></article>`);
 }
 document.querySelectorAll('.spread-card').forEach(b=>b.addEventListener('click',()=>{selectSpreadYear(Number(b.dataset.year));}));
}
function selectSpreadYear(y){
 spreadYear=y;document.getElementById('spread-month-year').value=String(y);
 document.querySelectorAll('.spread-card').forEach(c=>c.setAttribute('aria-pressed',String(Number(c.dataset.year)===y)));
 drawSpread();
}
function percentile(sorted,p){
 if(!sorted.length)return null;
 const h=(sorted.length-1)*p/100,i=Math.floor(h),f=h-i;
 return sorted[i]+f*(sorted[Math.min(i+1,sorted.length-1)]-sorted[i]);
}
function percentileColor(v,lo,hi){
 if(v===null||lo===hi)return '#f8fafc';
 const t=Math.max(0,Math.min(1,(v-lo)/(hi-lo)));
 const mid=[248,250,252],low=[196,232,215],high=[246,198,198];
 const a=t<=.5?low:mid,b=t<=.5?mid:high,f=t<=.5?2*t:2*t-1;
 return 'rgb('+a.map((x,i)=>Math.round(x+(b[i]-x)*f)).join(',')+')';
}
function renderPercentiles(){
 const st=spreadState(),step=Number(document.getElementById('spread-percentile-step').value)||5;
 const ps=Array.from({length:100/step+1},(_,i)=>i*step);
 const cols=D.anos.map(y=>spreadValues(st,y).filter(Number.isFinite).sort((a,b)=>a-b));
 const labels=D.anos.map(String);
 if(st.hist){cols.unshift(spreadHistValues(st).sort((a,b)=>a-b));labels.unshift('Histórico '+st.de+'–'+st.ate);}
 document.getElementById('spread-percentile-title').textContent='Distribuição anual do descolamento — '+st.pair+' (R$/MWh)';
 document.getElementById('spread-percentiles').innerHTML='<thead><tr><th scope="col">Percentil</th>'+labels.map(y=>`<th scope="col">${y}</th>`).join('')+'</tr></thead><tbody>'+ps.map(p=>`<tr><th scope="row">${p}%</th>${cols.map(c=>{const v=percentile(c,p);return `<td style="background:${percentileColor(v,c[0],c.at(-1))}">${fmt(v)}</td>`}).join('')}</tr>`).join('')+'</tbody>';
}
function drawSpread(){
 const st=spreadState(),ids=D.descolamento.ids,delta=spreadValues(st);
 document.getElementById('spread-title').textContent=`${spreadYear} · ${st.pair} · ${ids.length.toLocaleString('pt-BR')} séries`;
 const lay=graphLayout('Descolamento (R$/MWh)');lay.margin.b=65;lay.showlegend=false;lay.xaxis={...lay.xaxis,title:{text:'Identificador da série'},type:'linear'};lay.yaxis={...lay.yaxis,zeroline:true,zerolinecolor:'#8292a2',zerolinewidth:1.4};
 if(st.hist&&st.histAnos.length){
  const media=st.histStats.media;
  if(Number.isFinite(media)){
   lay.shapes=[{type:'line',xref:'paper',x0:0,x1:1,y0:media,y1:media,line:{color:'#64748b',dash:'dash',width:2}}];
   lay.annotations=[{xref:'paper',x:1,y:media,text:'Média histórica ('+st.de+'–'+st.ate+'): '+fmt(media),showarrow:false,xanchor:'right',yanchor:'bottom',bgcolor:'rgba(255,255,255,.85)'}];
  }
 }
 const tr={type:'scatter',mode:'markers',name:'Descolamento',x:ids,y:delta,marker:{size:4,color:delta.map(v=>v===null?'#94a3b8':v<0?'#DC2626':v>0?'#007E80':'#94a3b8'),opacity:.75},hovertemplate:'Série %{x}<br>Diferença: %{y:.2f} R$/MWh<extra></extra>'};
 const el=document.getElementById('spread-chart');
 Plotly.react(el,[tr],lay,config).then(()=>{
  el.removeAllListeners('plotly_click');el.on('plotly_click',e=>{if(e.points?.length){selectSpreadSeries(e.points[0].x);}});
  markSpread();ajustarAltura();
 });
 drawMonthly();
}
function selectSpreadSeries(id){
 spreadSelected=Number(id);document.getElementById('spread-series').value=String(spreadSelected);markSpread();drawMonthly();
}
function markSpread(){
 const st=spreadState(),i=D.descolamento.ids.indexOf(spreadSelected);
 const shapes=i<0?[]:[{type:'line',xref:'x',yref:'paper',x0:spreadSelected,x1:spreadSelected,y0:0,y1:1,line:{color:'#475569',width:1.5,dash:'dot'}}];
 Plotly.relayout('spread-chart',{shapes});
 document.getElementById('spread-selected').textContent=i<0?'Nenhuma série selecionada':`Série ${spreadSelected} · ${st.pair}: ${fmt(spreadValues(st)[i])} R$/MWh`;
}
function drawMonthly(){
 const st=spreadState(),d=st.years[String(spreadYear)],i=D.descolamento.ids.indexOf(spreadSelected);
 const cols=D.periodos.map((p,j)=>p.ano===spreadYear?j:-1).filter(j=>j>=0);
 const monthLabels=cols.map(j=>meses[D.periodos[j].mes-1]);
 const labels=monthLabels.concat('Ano');
 const old=document.getElementById('spread-prices').data||[];
 const visibility=Object.fromEntries(old.filter(t=>t.showlegend!==false).map(t=>[t.name,t.visible??true]));
 const traces=[];
 spreadSubs.forEach(k=>{
  const values=cols.map(j=>{const p=D.periodos[j],key=`${p.ano}-${String(p.mes).padStart(2,'0')}`;
   const r=st.base==='consolidada'?D.descolamento.mensais_realizados?.[key]:null;
   return r?r[k]:D.descolamento.mensais_originais[k][i]?.[j]??null;});
  const annual=d.precos[k][i]??null;
  const name=spreadNames[k];
  const vis=visibility[name]??true;
  traces.push({type:'scatter',mode:'lines+markers',name,x:monthLabels,y:values,connectgaps:false,visible:vis,legendgroup:name,line:{color:cores[k],width:2.8,shape:'spline',smoothing:1},marker:{color:cores[k],size:9,symbol:'circle'},hovertemplate:`${name} · Série ${spreadSelected}<br>%{x}: %{y:.2f} R$/MWh<extra></extra>`});
  traces.push({type:'scatter',mode:'markers',name,showlegend:false,x:['Ano'],y:[annual],connectgaps:false,visible:vis,legendgroup:name,marker:{color:cores[k],size:15,symbol:'diamond'},hovertemplate:`${name} · Série ${spreadSelected}<br>Consolidado anual: %{y:.2f} R$/MWh<extra></extra>`});
 });
 const lay=graphLayout('Preço (R$/MWh)');lay.margin.b=85;lay.xaxis={...lay.xaxis,title:{text:'Mês / Consolidado anual'},type:'category',categoryorder:'array',categoryarray:labels};lay.legend={...lay.legend,y:-.19,groupclick:'togglegroup'};lay.uirevision='spread-monthly';
 document.getElementById('spread-price-title').textContent=`${spreadYear} · Série ${spreadSelected} · ${d.meses.length===12?'12 meses':d.meses.length+' meses (parcial)'}`;
 document.getElementById('spread-month-base').textContent=st.base==='original'?'Planilha original (Newave)':'Consolidada (realizado + projeção)';
 Plotly.react('spread-prices',traces,lay,config).then(ajustarAltura);
}
function exportSpread(){
 const st=spreadState(),d=st.years[String(spreadYear)],delta=spreadValues(st);
 const num=v=>v===null?'':String(v).replace('.',',');
 const rows=[['Ano','Série','SE/CO','Sul','NE','Norte',st.pair,'Base de cálculo'].join(';')];
 D.descolamento.ids.forEach((id,i)=>rows.push([spreadYear,id,...spreadSubs.map(k=>num(d.precos[k][i])),num(delta[i]),st.base].join(';')));
 const url=URL.createObjectURL(new Blob(['\ufeff'+rows.join('\r\n')],{type:'text/csv;charset=utf-8;'}));
 const a=document.createElement('a');a.href=url;a.download=`newave_descolamento_${spreadYear}_${st.s1.replace('/','-')}_${st.s2.replace('/','-')}_${st.base}.csv`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function renderDistributionTable(tableId,noteId,serie,year,step){
 const dist=D.percentis_painel[serie];
 const yearCols=D.periodos.map((p,j)=>({p,j})).filter(x=>x.p.ano===year);
 const annual=dist.anual[String(year)];
 const cols=Array.from({length:12},(_,i)=>{
  const found=yearCols.find(x=>x.p.mes===i+1);
  const d=found?dist.mensal[found.j]:null;
  return {label:meses[i],d};
 }).concat({label:annual?.parcial?'Ano*':'Ano',d:annual});
 const ps=Array.from({length:100/step+1},(_,i)=>i*step);
 const head='<thead><tr><th scope="col">Percentil</th>'+cols.map(c=>`<th scope="col">${c.label}</th>`).join('')+'</tr></thead>';
 const body=ps.map(p=>`<tr><th scope="row">${p}%</th>${cols.map(c=>{
  const v=c.d?.valores?.[p]??null,lo=c.d?.valores?.[0]??null,hi=c.d?.valores?.[100]??null;
  return `<td style="background:${percentileColor(v,lo,hi)}">${fmt(v)}</td>`;
 }).join('')}</tr>`).join('');
 const count='<tr class="count-row"><th scope="row">Séries válidas</th>'+cols.map(c=>`<td>${(c.d?.n??0).toLocaleString('pt-BR')}</td>`).join('')+'</tr>';
 document.getElementById(tableId).innerHTML=head+'<tbody>'+body+count+'</tbody>';
 document.getElementById(noteId).textContent=annual?.parcial?`${year} · *Ano parcial: ${annual.meses_com_dados} de ${annual.meses_horizonte} meses do horizonte com dados; médias por série dos meses válidos.`:`${year} · ${annual?.meses_horizonte??0} meses no horizonte · consolidado anual por cenário.`;
}
function renderMetricTables(){
 const year=Number(document.getElementById('metrics-year').value),step=Number(document.getElementById('metrics-step').value)||5;
 [['seco','SE/CO'],['sul','Sul'],['ne','Nordeste'],['norte','Norte'],['gsf','GSF']].forEach(([id,k])=>renderDistributionTable('table-'+id,'note-'+id,k,year,step));
 ajustarAltura();
}
function initMetricTables(){
 const sel=document.getElementById('metrics-year');
 if(!sel)return;
 sel.innerHTML=D.anos.map(y=>`<option value="${y}">${y}</option>`).join('');
 sel.value=String(D.anos.includes(2027)?2027:D.anos.at(-1));
 sel.addEventListener('change',renderMetricTables);
 document.getElementById('metrics-step').addEventListener('change',renderMetricTables);
 renderMetricTables();
}

function initSpread(){
 if(!D.descolamento)return;
 ['spread-sub1','spread-sub2'].forEach(id=>{document.getElementById(id).innerHTML=spreadSubs.map(s=>`<option value="${s}">${spreadNames[s]}</option>`).join('');});
 document.getElementById('spread-sub1').value='SE/CO';document.getElementById('spread-sub2').value='Norte';
 const base=document.getElementById('spread-base');if(!D.descolamento.consolidada){base.querySelector('[value="consolidada"]').disabled=true;base.value='original';}
 spreadYear=D.anos.includes(2027)?2027:D.anos[0];spreadSelected=D.descolamento.ids[0];
 const yearSel=document.getElementById('spread-month-year');yearSel.innerHTML=D.anos.map(y=>`<option value="${y}">${y}</option>`).join('');yearSel.value=String(spreadYear);
 const seriesSel=document.getElementById('spread-series');seriesSel.innerHTML=D.descolamento.ids.map(id=>`<option value="${id}">${id}</option>`).join('');seriesSel.value=String(spreadSelected);
 yearSel.addEventListener('change',()=>selectSpreadYear(Number(yearSel.value)));seriesSel.addEventListener('change',()=>selectSpreadSeries(seriesSel.value));

 const histToggle=document.getElementById('spread-historico'),histAnos=D.descolamento.historico?.anos||[];
 const histDe=document.getElementById('spread-hist-de'),histAte=document.getElementById('spread-hist-ate');
 histToggle.disabled=!histAnos.length;
 const histOptions=histAnos.map(a=>`<option value="${a}">${a}</option>`).join('');
 histDe.innerHTML=histOptions;histAte.innerHTML=histOptions;
 if(histAnos.length){histDe.value=String(histAnos[0]);histAte.value=String(histAnos.at(-1));}
 function atualizarHistorico(){
  histDe.disabled=histAte.disabled=!histToggle.checked||!histAnos.length;
  renderSpreadCards();renderPercentiles();drawSpread();
 }
 ['spread-sub1','spread-sub2','spread-base','spread-historico'].forEach(id=>document.getElementById(id).addEventListener('change',atualizarHistorico));
 histDe.addEventListener('change',()=>{if(Number(histDe.value)>Number(histAte.value))histAte.value=histDe.value;atualizarHistorico();});
 histAte.addEventListener('change',()=>{if(Number(histAte.value)<Number(histDe.value))histDe.value=histAte.value;atualizarHistorico();});
 document.getElementById('spread-percentile-step').addEventListener('change',renderPercentiles);
 document.getElementById('spread-export').addEventListener('click',exportSpread);
 renderSpreadCards();renderPercentiles();drawSpread();
}

renderCards();populate();drawPrices();drawGSF();drawEAR();drawBox('box-se','SE/CO',cores['SE/CO']);drawBox('box-sul','Sul',cores['Sul']);drawBox('box-ne','Nordeste',cores['Nordeste']);drawBox('box-n','Norte',cores['Norte']);drawBox('box-gsf','GSF','#64748B');drawBox('box-ear','EAR SIN','#64748B');initMetricTables();initSpread();
function ajustarAltura(){if(window.parent!==window)window.parent.postMessage({tipo:'altura-painel-ons',id:'newave',altura:document.body.scrollHeight+24},'*');}
window.addEventListener('load',ajustarAltura);window.addEventListener('resize',()=>{ajustarAltura();document.querySelectorAll('.js-plotly-plot').forEach(x=>Plotly.Plots.resize(x))});
if(window.ResizeObserver)new ResizeObserver(ajustarAltura).observe(document.body);
setTimeout(ajustarAltura,600);
</script></body></html>'''


def pagina_html(dados):
    js=json.dumps(dados,ensure_ascii=False,separators=(',',':'),allow_nan=False).replace('</','<\\/')
    return HTML_TEMPLATE.replace('__PLOTLY__',get_plotlyjs()).replace('__DADOS__',js)


def integrar_index():
    if not INDEX.exists():
        print('Newave: graficos/index.html não encontrado; gerado apenas newave.html')
        return
    txt=INDEX.read_text(encoding='utf-8')
    if 'id="botao-newave"' not in txt:
        botao='<button role="tab" id="botao-newave" aria-selected="false" aria-controls="aba-newave" onclick="selecionar(\'newave\')">Projeções Newave</button>'
        secao='<section class="aba" id="aba-newave" role="tabpanel" aria-labelledby="botao-newave"><div class="molde"><iframe id="quadro-newave" title="Projeções Newave" src="newave.html" loading="lazy" style="height:4200px"></iframe></div></section>'
        txt=txt.replace('</nav>',botao+'\n</nav>',1)
        txt=txt.replace('</main>',secao+'\n</main>',1)
    # Atualiza listas explícitas de abas do menu (e detecção de altura).
    pat=re.compile(r'\[(?:\s*[\'\"](?:ear|ena|pld|mercado|operacao|newave)[\'\"]\s*,?)+\]')
    def inserir(m):
        s=m.group(0)
        nomes=re.findall(r"['\"](ear|ena|pld|mercado|operacao|newave)['\"]",s)
        if 'newave' not in nomes and {'ear','ena','pld'}.issubset(nomes):return s[:-1]+",'newave']"
        return s
    txt=pat.sub(inserir,txt)
    # Integração de impressão existente: adicionar o sexto painel.
    txt=re.sub(r"(\['mercado','Preço de Mercado'\])(?=\s*\])",r"\1,['newave','Projeções Newave']",txt)
    INDEX.write_text(txt,encoding='utf-8')
    print('Newave: botão e iframe integrados no painel principal.')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--somente-local',action='store_true',help='Apenas lê arquivos locais, sem download')
    args=parser.parse_args()
    GRAFICOS.mkdir(parents=True,exist_ok=True);DADOS.mkdir(parents=True,exist_ok=True)
    candidato=next((p for p in ARQUIVOS_XLSX if p.exists()),None)
    if not candidato:
        PAGINA.write_text(html_espera(),encoding='utf-8')
        integrar_index()
        print('Newave: aguardando dados/Produtos Novo.xlsx — gerada página informativa.')
        return
    print('Newave: lendo',candidato)
    periodos,mat,n,ids_series=ler_xlsx(candidato,incluir_ids=True)
    print(f'Newave: horizonte {MESES[periodos[0][1]-1]}/{periodos[0][0]} a {MESES[periodos[-1][1]-1]}/{periodos[-1][0]} ({len(periodos)} meses).')
    resumo=consolidar(periodos,mat,n,ids_series)
    RESUMO.write_text(json.dumps(resumo,ensure_ascii=False,separators=(',',':'),allow_nan=False),encoding='utf8')
    PAGINA.write_text(pagina_html(resumo),encoding='utf8')
    integrar_index()
    print(f'Newave: referência Newave {resumo["newave_referencia"]}, {len(resumo["anos"])} anos, {n} cenários.')
    print(f'Newave: {len(resumo["referencias_realizadas"])} meses substituídos por realizados do PLD e EAR; GSF sem realizado em {len(resumo["gsf_mes_sem_realizado"])} meses.')
    print('Newave: arquivos gerados',PAGINA,RESUMO)

if __name__=='__main__':main()
