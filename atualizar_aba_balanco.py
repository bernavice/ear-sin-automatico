"""Matriz elétrica (BEN, potência MW) e balanço estrutural (SIN, MWmed).
Não confunde geração realizada, potência e garantia física. Cache verificável.
"""
from pathlib import Path
from datetime import date, datetime
from zoneinfo import ZoneInfo
from calendar import monthrange
from collections import defaultdict
from html.parser import HTMLParser
from urllib.parse import urljoin, quote
import argparse, io, json, math, re
import openpyxl
import pandas as pd
from atualizar_balanco_estrutural import EPE_PAGE,EPE_BASE,SIGA_URL,fetch,keys,source,csvdata,SOURCES
from atualizar_modulacao import inject_index
ROOT=Path(__file__).resolve().parent
BEN_PAGE='https://www.epe.gov.br/pt/publicacoes-dados-abertos/publicacoes/BEN-Series-Historicas-Completas'
CARGA_URL='https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/carga_energia_me/CARGA_MENSAL.csv'
MMGD_URL='https://epe.gov.br/sites-pt/publicacoes-dados-abertos/publicacoes/PublicacoesArquivos/publicacao-305/topico-783/Apresenta%C3%A7%C3%B5es_Workshop%20da%20Previs%C3%A3o%20de%20Carga%20-%20PLAN%202026-2030.pdf'
PLAN_2026_URL='https://www.epe.gov.br/sites-pt/publicacoes-dados-abertos/publicacoes/PublicacoesArquivos/publicacao-305/topico-783/Boletim_Tecnico_2RQ_2026_2030%20%281%29.pdf'
# Workshop PLAN 2026–2030, seção informações complementares (MMGD verificada mensal em MWmed).
MMGD={2023:[3282,3583,3646,3655,3491,3454,3655,4232,4187,4305,4397,4560],2024:[4676,5010,4999,4987,4720,4693,5005,5822,5782,5949,6056,6288],2025:[6303,6739,6702,6645,6250,6159,6495,7462,7304,7330,7259,7330]}
class Links(HTMLParser):
    def __init__(self):super().__init__();self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=='a':self.links.append(dict(attrs).get('href',''))
def ben_url():
    p=Links();p.feed(fetch(BEN_PAGE).decode('utf-8','replace'))
    urls=[urljoin(BEN_PAGE,quote(h,safe='/:?%=&')) for h in p.links if 'Anexo I - Capacidade instalada.xlsx' in h]
    if not urls:raise ValueError('Anexo I BEN não encontrado')
    return urls[0]
def num(v):
    if not isinstance(v,(int,float)) or not math.isfinite(v) or v<0:raise ValueError(f'Valor inválido {v!r}')
    return float(v)
def matrix(blob):
    w=openpyxl.load_workbook(io.BytesIO(blob),data_only=True,read_only=True)
    a=list(w['Tabela I.1'].values);b=list(w['Tabela I.2'].values);m=list(w['Tabela I.2.1'].values)
    if 'CAPACIDADE' not in str(a[0][0]).upper() or a[1][16]!='MW' or 'MMGD' not in str(m[0][0]):raise ValueError('Layout BEN inválido')
    def cols(rows):return {int(y):j for j,y in enumerate(rows[2]) if re.fullmatch(r'\d{4}',str(y)) and 1900<=int(y)<=2100}
    bc,mc=cols(b),cols(m);res=[]
    for r in a:
        if not isinstance(r[0],int) or r[0]<1900:continue
        y=r[0];v=dict(zip(('Hidráulica','Térmica','Eólica','Solar','Nuclear'),[num(r[j]) for j in (3,6,9,12,13)]));total=num(r[16]);dg=0.;bio=None
        if abs(sum(v.values())-total)>2:raise ValueError(f'BEN I.1 soma divergente {y}')
        if y in bc:
            i=bc[y];tb=num(b[36][i]);bio0=num(b[9][i]);fossil=num(b[20][i]);
            if abs(tb-total)>2:raise ValueError(f'BEN I.1/I.2 divergente {y}')
            if bio0>0 or fossil>0:bio=bio0
        if y in mc:
            i=mc[y];a_m={'Hidráulica':sum(num(m[j][i]) for j in (3,4,5)),'Eólica':num(m[6][i]),'Solar':num(m[7][i]),'Térmica':num(m[8][i])};dg=num(m[34][i]);
            if abs(sum(a_m.values())-dg)>2:raise ValueError(f'MMGD divergente {y}')
            for k,x in a_m.items():v[k]+=x
            if bio is not None:bio+=num(m[9][i])
        if bio is not None:v['Térmica']-=bio;v['Biomassa']=bio
        else:v['Biomassa']=None
        if any(x is not None and x<-.01 for x in v.values()):raise ValueError('Fonte negativa')
        total+=dg
        if abs(sum(x or 0 for x in v.values())-total)>2:raise ValueError('Soma da matriz divergente')
        res.append({'ano':y,'fontes_mw':{k:round(x,4) if x is not None else None for k,x in v.items()},'total_mw':round(total,4),'mmgd_mw':round(dg,4),'biomassa_discriminada':bio is not None})
    if len(res)<40 or [r['ano'] for r in res]!=list(range(res[0]['ano'],res[-1]['ano']+1)):raise ValueError('Histórico BEN incompleto')
    return res

def annual(values,y):return sum(x*monthrange(y,i)[1] for i,x in enumerate(values,1))/sum(monthrange(y,i)[1] for i in range(1,len(values)+1))
def carga(blob,asof):
    d=pd.read_csv(io.BytesIO(blob),sep=';');d['date']=pd.to_datetime(d.din_instante,errors='raise');d['sub']=d.id_subsistema.str.strip();d['v']=pd.to_numeric(d.val_cargaenergiamwmed,errors='raise');d=d[(d.date.dt.date<=asof)&(d.v>0)]
    if d.duplicated(['date','sub']).any():raise ValueError('Carga ONS duplicada')
    out={}
    for y,rows in d.groupby(d.date.dt.year):
        if y>=asof.year:continue
        g=rows.groupby('date');months=[]
        for dt,r in g:
            if set(r['sub'])=={'N','NE','S','SE'}:months.append((dt.month,r.v.sum()))
        if [m for m,_ in months]==list(range(1,13)):out[int(y)]=float(round(annual([v for _,v in months],y),3))
    if len(out)<20:raise ValueError('Carga histórica incompleta')
    return out

def historic_gf(blob,siga,year):
    w=openpyxl.load_workbook(io.BytesIO(blob),read_only=True,data_only=True);obs=' '.join(str(r[0]) for r in w['Observações'].values if r[0]);match=re.search(r'Data de Referência:\s*(\d{2}/\d{2}/\d{4})',obs)
    if not match or datetime.strptime(match[1],'%d/%m/%Y').date()!=date(year,12,31):raise ValueError(f'GF histórica sem referência de dezembro {year}')
    s=siga.copy();s['key']=s.CodCEG.map(lambda v:next(iter(keys(v)),None));stock={}
    for k,g in s.dropna(subset=['key']).groupby('key'):
        if len(g)==1:stock[k]=g.iloc[0]
        elif g[['SigTipoGeracao','DscFaseUsina','DatEntradaOperacao']].drop_duplicates().shape[0]==1:stock[k]=g.iloc[0]
    acts=defaultdict(lambda:defaultdict(float))
    for sh in list(w)[1:]:
        if tuple(next(sh.values))[:3]!=('CEG','Nome','Garantia Física (MWmed)'):raise ValueError('Layout EPE GF')
        for r in list(sh.values)[1:]:
            k=keys(r[0]);gf=r[2]
            if k and isinstance(gf,(int,float)) and gf>=0 and r[3]:acts[k][str(r[3]).strip()]+=gf
    vals=dict.fromkeys(SOURCES,0.);excluded=0.;not_started=0.
    for k,a in acts.items():
        gf=min(a.values());plants=[stock.get(i) for i in k]
        if any(p is None for p in plants):excluded+=gf;continue
        names={source(p) for p in plants};ds=[]
        for p in plants:
            try:ds.append(date.fromisoformat(str(p.DatEntradaOperacao)[:10]))
            except ValueError:pass
        if len(ds)!=len(plants) or len(names)!=1 or None in names:excluded+=gf;continue
        if any(p.DscFaseUsina!='Operação' for p in plants) or min(ds)<=date(1900,1,3) or max(ds)>date(year,12,31):not_started+=gf;continue
        # Estoque certificado do fim do ano, não média da geração realizada.
        vals[names.pop()]+=gf
    if sum(vals.values())<40000:raise ValueError(f'GF histórica incompleta {year}')
    return {k:round(v,3) for k,v in vals.items()},round(excluded,3),round(not_started,3)
def row(y,load,src,mmgd,typ,**kwargs):
    offer=round(sum(src.values())+mmgd,3) if src is not None and mmgd is not None else None
    return dict(ano=y,carga_mwmed=load,geracao_por_fonte=src,mmgd_mwmed=mmgd,oferta_mwmed=offer,saldo_mwmed=round(load-offer,3) if offer is not None else None,tipo=typ,**kwargs)
def history(ben,ben_link,load_blob,siga_blob,gfs,asof):
    loads=carga(load_blob,asof);siga=csvdata(siga_blob);sigad=str(siga.DatGeracaoConjuntoDados.iloc[0])[:10]
    if date.fromisoformat(sigad)>asof:raise ValueError('SIGA futuro')
    rows=[];sources={}
    for y,load in loads.items():
        if y not in gfs or y not in MMGD:
            rows.append(row(y,load,None,None,'carga histórica'));continue
        src,excl,not_started=historic_gf(gfs[y],siga,y);mmgd=round(annual(MMGD[y],y),3)
        if y==2023:load=round(annual([74590,78286,79394,73993,73018,71368,70344,73066,77195,78453,80991,80402],y),3) # série global reconciliada PLAN, evita quebra de cobertura ONS em abril
        rows.append(row(y,load,src,mmgd,'histórico indicativo',gf_excluida_mwmed=excl,gf_ainda_nao_operacional_mwmed=not_started));sources[str(y)]=EPE_BASE+f'GarantiasFisicas_{y+1}_01.xlsx'
    return dict(schema=1,data_coleta=asof.isoformat(),matriz=matrix(ben),historico=rows,referencia_siga=sigad,fontes={'ben':ben_link,'carga':CARGA_URL,'mmgd':MMGD_URL,'gf_historica':sources,'siga':SIGA_URL})
def combine(hist,proj):
    rows=list(hist['historico']);years={r['ano'] for r in rows};future=proj['linhas'];pyears={r['ano'] for r in future}
    if 2026 not in pyears and min(pyears)>2026 and not any(r['ano']==2026 and r['oferta_mwmed'] is not None for r in rows):
        base=hist.get('estimativa_2026',proj['base_gf_mwmed']);actual=next((r['carga_mwmed'] for r in rows if r['ano']==2026),None)
        rows=[r for r in rows if r['ano']!=2026]
        rows.append(row(2026,actual if actual is not None else 84989,base,8536,'estimativa GF/MMGD' if actual is not None else 'estimativa 2ª RQ',referencia='2026-09-14'))
    for r in future:
        if r['ano'] in years:continue
        rows.append(dict(r,tipo='projeção'))
    rows.sort(key=lambda r:r['ano']);return dict(hist,linhas=rows,projecao={k:v for k,v in proj.items() if k!='linhas'},fontes=dict(hist['fontes'],plan_2026=PLAN_2026_URL))
def dump(path,data):
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8');tmp.replace(path)
def main():
    a=argparse.ArgumentParser();a.add_argument('--root',type=Path,default=ROOT);a.add_argument('--asof',type=date.fromisoformat,default=datetime.now(ZoneInfo('America/Sao_Paulo')).date());a.add_argument('--force',action='store_true');a.add_argument('--local',type=Path);args=a.parse_args();root=args.root
    cache=root/'dados/panorama/matriz_balanco_historico.json';old=json.loads(cache.read_text()) if cache.exists() else None
    if args.local or args.force or old is None or (args.asof-date.fromisoformat(old['data_coleta'])).days>=7:
        try:
            url=ben_url() if not args.local else 'https://www.epe.gov.br/sites-pt/publicacoes-dados-abertos/publicacoes/PublicacoesArquivos/publicacao-145/topico-515/Anexo%20I%20-%20Capacidade%20instalada.xlsx'
            if args.local:
                b=(args.local/'ben_capacidade.xlsx').read_bytes();l=(args.local/'carga.csv').read_bytes();s=(args.local/'siga.csv').read_bytes();g={y:(args.local/f'gf_{y}.xlsx').read_bytes() for y in MMGD}
            else:b=fetch(url);l=fetch(CARGA_URL);s=fetch(SIGA_URL);g={y:fetch(EPE_BASE+f'GarantiasFisicas_{y+1}_01.xlsx') for y in MMGD if y<args.asof.year}
            new=history(b,url,l,s,g,args.asof)
            if old and (new['matriz'][-1]['ano']<old['matriz'][-1]['ano'] or len(new['historico'])<len(old['historico']) or new['referencia_siga']<old['referencia_siga']):raise ValueError('Fonte histórica regrediu')
            if old and old.get('estimativa_2026'):new['estimativa_2026']=old['estimativa_2026']
            dump(cache,new);old=new
        except Exception as e:
            if old is None:raise
            print('Histórico preservado; falha na atualização:',e)
    proj=json.loads((root/'dados/panorama/balanco_estrutural.json').read_text())
    if args.asof.year==2026 and 'estimativa_2026' not in old:
        old['estimativa_2026']=proj['base_gf_mwmed'];dump(cache,old)
    data=combine(old,proj)
    dump(root/'graficos/balanco_estrutural.json',data)
    tpl=(root/'web_ui/balanco_estrutural.html').read_text();payload=json.dumps(data,ensure_ascii=False,allow_nan=False).replace('</','<\\/')
    (root/'graficos/balanco_estrutural.html').write_text(tpl.replace('__DADOS_BALANCO__',payload),encoding='utf-8')
    inject_index(root,[('balanco_estrutural','Balanço Estrutural','balanco_estrutural.html')]);print('Matriz',data['matriz'][0]['ano'],data['matriz'][-1]['ano'],'Balanço',[(r['ano'],r['saldo_mwmed']) for r in data['linhas'] if r['oferta_mwmed'] is not None])
if __name__=='__main__':main()
