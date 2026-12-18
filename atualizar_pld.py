from __future__ import annotations

import argparse
import json
import re
import unicodedata
import warnings
from datetime import datetime, timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from html.parser import HTMLParser
from urllib.parse import urljoin
import os
from pathlib import Path
from zoneinfo import ZoneInfo
from xml.etree import ElementTree as ET

import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs_version

RAIZ = Path(__file__).resolve().parent
DADOS = RAIZ / 'dados'
GRAFICOS = RAIZ / 'graficos'
PAGINA_PLD = GRAFICOS / 'pld.html'
LONGO = DADOS / 'pld_historico_long.csv'
BRUTO = DADOS / 'pld_historico_bruto.csv'
CANDIDATOS_BRUTO = [
    BRUTO,
    RAIZ / 'csv_historico_pld.csv',
    RAIZ / 'csv_historico_pld(1).csv',
    Path('/mnt/data/csv_historico_pld.csv'),
    Path('/mnt/data/csv_historico_pld(1).csv'),
]
FONTE = 'Century Gothic, CenturyGothic, Arial, sans-serif'
COR_VALE = '#007E80'
CORES = {'SE/CO': '#2F66E0', 'SUL': '#D97706', 'NE': '#DC2626', 'N': '#7EC0EE'}
ORDEM = ['SE/CO', 'SUL', 'NE', 'N']
CORES_ANOS = {2020: '#8B98A7', 2021: '#D62828', 2022: '#7D8B4E', 2023: '#77C9F5', 2024: '#9B88A3', 2025: '#D97706', 2026: '#2563EB'}
ESTILOS_SUB = {'SE/CO': 'solid', 'SUL': 'dash', 'NE': 'dot', 'N': 'dashdot'}

URL_DATASET = 'https://dadosabertos.ccee.org.br/dataset/pld_horario'
URL_API = 'https://dadosabertos.ccee.org.br/api/3/action/package_show'
URL_API_REGISTROS = 'https://dadosabertos.ccee.org.br/api/3/action/datastore_search'
# Identificadores dos recursos anuais confirmados no catálogo público da CCEE.
# Identificadores de anos futuros são descobertos quando publicados.
IDS_ANUAIS_CONHECIDOS = {
    2025: '2a180a6b-f092-43eb-9f82-a48798b803dc',
    2026: '3f279d6b-1069-42f7-9b0a-217b084729c4',
}
URL_DUMP = 'https://dadosabertos.ccee.org.br/datastore/dump/{id}?bom=True'
# Links CSV oficiais PUBLICADOS na página PLD_HORARIO do portal Dados Abertos.
# São links de download da CCEE em domínio próprio, distintos da API/Datastore
# e do formulário histórico (descontinuado em 2025).
# Para anos futuros, descobre a URL do novo recurso no catálogo, quando acessível.
DOWNLOADS_OFICIAIS_CONHECIDOS = {
    2025: 'https://pda-download.ccee.org.br/korJMXwpSLGyVlpRMQWduA/content',
    2026: 'https://pda-download.ccee.org.br/6A5wq97KTCWv_bvs3CqsQQ/content',
}


# Configuração de integração identificável, conforme orientações da CCEE.
# Não se disfarça o coletor como navegador e não se inventam cookies.
def criar_sessao_ccee():
    import requests
    sessao = requests.Session()
    sessao.headers.update({
        'User-Agent': os.getenv('CCEE_USER_AGENT', 'Painel-Vale-PLD/1.1 (integracao-dados-abertos)'),
        'Accept': 'application/json, text/csv, text/plain, */*',
        'Accept-Language': 'pt-BR,pt;q=0.9',
    })
    return sessao


def diagnosticar_resposta_ccee(resposta, contexto: str):
    """Metadados úteis ao suporte, sem expor cookies, tokens ou corpo da resposta."""
    if resposta.status_code < 400:
        return
    identificadores = ('x-request-id', 'x-correlation-id', 'cf-ray', 'retry-after')
    extras = ', '.join(f'{chave}={resposta.headers[chave][:120]}'
                       for chave in identificadores if chave in resposta.headers)
    momento = datetime.now(ZoneInfo('UTC')).strftime('%Y-%m-%dT%H:%M:%SZ')
    print(f'PLD CCEE diagnóstico: {contexto}; UTC={momento}; '
          f'HTTP={resposta.status_code}; host={resposta.url.split("/")[2]}; {extras}')
    if resposta.status_code in (401, 403, 429):
        print('PLD CCEE: acesso não autorizado ou limitado; nenhuma tentativa de contornar a proteção.')


def diagnostico_api_ccee() -> bool:
    """Teste de uma única chamada pública com os mesmos cabeçalhos do coletor.

    Não grava o CSV, não percorre meses, não tenta disfarçar a requisição.
    Código HTTP e identificadores ficam nos logs para encaminhar à CCEE.
    """
    import requests
    import ssl
    import urllib3
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo'))
    ano = hoje.year
    rid = os.getenv(f'CCEE_PLD_RECURSO_{ano}', '').strip() or IDS_ANUAIS_CONHECIDOS.get(ano)
    if not rid:
        print(f'PLD diagnóstico: sem ID de recurso cadastrado para {ano}.')
        return False
    mes = hoje.strftime('%Y%m')
    print(f'PLD diagnóstico API: UTC={datetime.now(ZoneInfo("UTC")):%Y-%m-%dT%H:%M:%SZ}; '
          f'recurso={ano}; mês={mes}; endpoint=datastore_search; limit=1')
    print(f'PLD diagnóstico ambiente: requests={requests.__version__}; '
          f'urllib3={urllib3.__version__}; OpenSSL={ssl.OPENSSL_VERSION}')
    with criar_sessao_ccee() as sessao:
        print('PLD diagnóstico cabeçalhos: '
              f'User-Agent={sessao.headers.get("User-Agent")}; '
              f'Accept-Language={sessao.headers.get("Accept-Language")}; '
              f'Accept={sessao.headers.get("Accept")}')
        try:
            r = sessao.get(URL_API_REGISTROS, params={
                'resource_id': rid,
                'filters': json.dumps({'MES_REFERENCIA': mes}, separators=(',', ':')),
                'limit': 1,
                'offset': 0,
            }, timeout=(15, 40), allow_redirects=True)
            print(f'PLD diagnóstico API: HTTP={r.status_code}; '
                  f'URL final host={r.url.split("/")[2]}; '
                  f'content-type={r.headers.get("content-type", "não informado")}')
            diagnosticar_resposta_ccee(r, 'teste de uma requisição à API')
            if r.status_code == 200:
                try:
                    data = r.json()
                    ok = isinstance(data, dict) and data.get('success') is True
                    print(f'PLD diagnóstico API: JSON válido; success={ok}; '
                          f'registros devolvidos={len((data.get("result") or {}).get("records") or []) if ok else 0}.')
                    return ok
                except ValueError:
                    print('PLD diagnóstico API: resposta HTTP 200, mas não contém JSON válido.')
            else:
                print('PLD diagnóstico API: acesso não confirmado. Encaminhar este log à CCEE.')
        except requests.RequestException as exc:
            print(f'PLD diagnóstico API: falha de rede {type(exc).__name__}: {exc}')
    return False


def url_dump(recurso_id: str) -> str:
    if not re.fullmatch(r'[0-9a-fA-F-]{36}', recurso_id):
        raise ValueError('Identificador anual CCEE inválido')
    return URL_DUMP.format(id=recurso_id)
MESES_PT = {1:'jan',2:'fev',3:'mar',4:'abr',5:'mai',6:'jun',7:'jul',8:'ago',9:'set',10:'out',11:'nov',12:'dez'}


def _sem_acento(s: str) -> str:
    s = unicodedata.normalize('NFKD', str(s))
    return ''.join(c for c in s if not unicodedata.combining(c)).strip().lower()


def _padronizar_submercado(s: str) -> str:
    x = _sem_acento(s)
    mapa = {
        'sudeste': 'SE/CO', 'sudeste/centro-oeste': 'SE/CO', 'sudeste-centro-oeste': 'SE/CO',
        'sudeste centro-oeste': 'SE/CO', 'sudeste/centrooeste': 'SE/CO', 'sudestecentrooeste': 'SE/CO',
        'se/co': 'SE/CO', 'se': 'SE/CO', 'centro-oeste': 'SE/CO', 'centrooeste': 'SE/CO',
        'sul': 'SUL', 's': 'SUL', 'nordeste': 'NE', 'ne': 'NE', 'norte': 'N', 'n': 'N'
    }
    return mapa.get(x, str(s).upper())


def _eh_coluna_data(col: str) -> bool:
    txt = str(col).strip()
    return bool(re.fullmatch(r'\d{1,2}/\d{1,2}/\d{4}', txt))


def _to_num(x):
    if pd.isna(x):
        return pd.NA
    if isinstance(x, (int, float)):
        return x
    s = str(x).strip()
    if s == '':
        return pd.NA
    if ',' in s:
        s = s.replace('.', '').replace(',', '.')
    try:
        return float(s)
    except Exception:
        return pd.NA


def ler_xml_excel(caminho: Path) -> pd.DataFrame:
    root = ET.fromstring(caminho.read_bytes())
    ns = {'ss': 'urn:schemas-microsoft-com:office:spreadsheet'}
    rows = root.findall('.//ss:Worksheet/ss:Table/ss:Row', ns)
    if not rows:
        raise ValueError('XML sem tabela SpreadsheetML reconhecível')
    tabela = []
    for row in rows:
        linha = []
        for cell in row.findall('ss:Cell', ns):
            idx = cell.get('{urn:schemas-microsoft-com:office:spreadsheet}Index')
            if idx:
                while len(linha) < int(idx) - 1:
                    linha.append('')
            data = cell.find('ss:Data', ns)
            linha.append(data.text if data is not None else '')
        tabela.append(linha)
    cab = tabela[0]
    largura = max(len(r) for r in tabela)
    cab = cab + [f'col_{i}' for i in range(len(cab), largura)]
    norm = [r + [''] * (largura - len(r)) for r in tabela[1:]]
    return pd.DataFrame(norm, columns=cab)


def ler_bruto(caminho: Path) -> pd.DataFrame:
    ext = caminho.suffix.lower()
    if ext == '.xml':
        try:
            return ler_xml_excel(caminho)
        except Exception:
            return pd.read_xml(caminho)
    try:
        return pd.read_csv(caminho, sep=None, engine='python')
    except Exception:
        return pd.read_csv(caminho, sep=';', decimal=',')


def normalizar_bruto(df: pd.DataFrame) -> pd.DataFrame:
    cols_norm = {_sem_acento(c): c for c in df.columns}
    if 'hora' in cols_norm and 'submercado' in cols_norm:
        col_hora = cols_norm['hora']
        col_sub = cols_norm['submercado']
        datas = [c for c in df.columns if _eh_coluna_data(c)]
        if datas:
            base = df[[col_hora, col_sub] + datas].copy()
            longo = base.melt(id_vars=[col_hora, col_sub], value_vars=datas,
                              var_name='data', value_name='pld')
            longo = longo.rename(columns={col_hora: 'hora', col_sub: 'submercado'})
            longo['data'] = pd.to_datetime(longo['data'], dayfirst=True, errors='coerce')
            longo['hora'] = pd.to_numeric(longo['hora'], errors='coerce').astype('Int64')
            longo['submercado'] = longo['submercado'].map(_padronizar_submercado)
            longo['pld'] = longo['pld'].map(_to_num)
            longo = longo.dropna(subset=['data', 'hora', 'submercado', 'pld']).copy()
            longo['hora'] = longo['hora'].astype(int)
            return longo[['data', 'hora', 'submercado', 'pld']].sort_values(['data', 'hora', 'submercado'])

    rev = {_sem_acento(k): k for k in df.columns}
    poss_data = next((rev[k] for k in rev if k in {'data', 'dt', 'date', 'dia'}), None)
    poss_hora = next((rev[k] for k in rev if k in {'hora', 'hour'}), None)
    poss_sub = next((rev[k] for k in rev if k in {'submercado', 'submercado de preco', 'subsistema'}), None)
    poss_valor = next((rev[k] for k in rev if k in {'pld', 'valor', 'preco', 'preco medio', 'preco horario'}), None)
    if poss_data and poss_hora and poss_sub and poss_valor:
        out = df[[poss_data, poss_hora, poss_sub, poss_valor]].copy()
        out.columns = ['data', 'hora', 'submercado', 'pld']
        out['data'] = pd.to_datetime(out['data'], dayfirst=True, errors='coerce')
        out['hora'] = pd.to_numeric(out['hora'], errors='coerce').astype('Int64')
        out['submercado'] = out['submercado'].map(_padronizar_submercado)
        out['pld'] = out['pld'].map(_to_num)
        out = out.dropna(subset=['data', 'hora', 'submercado', 'pld']).copy()
        out['hora'] = out['hora'].astype(int)
        return out[['data', 'hora', 'submercado', 'pld']].sort_values(['data', 'hora', 'submercado'])
    raise ValueError('Formato do histórico PLD não reconhecido')


def carregar_historico_base(caminho: Path | None = None) -> pd.DataFrame:
    candidatos = [caminho] if caminho else []
    candidatos += CANDIDATOS_BRUTO
    for cand in candidatos:
        if cand and Path(cand).exists():
            hist = normalizar_bruto(ler_bruto(Path(cand)))
            if not hist.empty:
                return hist
    raise FileNotFoundError('Não encontrei o histórico-base do PLD')


def carregar_base_consolidada(caminho: Path = LONGO) -> pd.DataFrame:
    if caminho.exists():
        df = pd.read_csv(caminho, sep=';', decimal=',', encoding='utf-8-sig')
        df['data'] = pd.to_datetime(df['data'], errors='coerce')
        df['hora'] = pd.to_numeric(df['hora'], errors='coerce').astype('Int64')
        df['pld'] = pd.to_numeric(df['pld'], errors='coerce')
        df['submercado'] = df['submercado'].map(_padronizar_submercado)
        df = df.dropna(subset=['data', 'hora', 'pld', 'submercado']).copy()
        df['hora'] = df['hora'].astype(int)
        return df.sort_values(['data', 'hora', 'submercado']).drop_duplicates(['data', 'hora', 'submercado'], keep='last')
    return carregar_historico_base()


def normalizar_csv_ccee(df: pd.DataFrame, ano: int) -> pd.DataFrame:
    """Reconhece a data completa ou DIA numérico com MES_REFERENCIA (AAAAMM)."""
    norm = {_sem_acento(c).replace(' ', '_'): c for c in df.columns}
    def pick(opcoes):
        return next((norm[k] for k in opcoes if k in norm), None)

    c_data = pick(['dia', 'data', 'dt_referencia', 'data_referencia'])
    c_mes = pick(['mes_referencia', 'mes_ref'])
    c_hora = pick(['hora', 'hora_do_dia', 'hora_referencia'])
    c_sub = pick(['submercado', 'sub_mercado', 'subsistema'])
    c_val = pick(['pld_hora', 'pld', 'preco', 'valor', 'preco_hora'])
    if not all([c_data, c_hora, c_sub, c_val]):
        raise ValueError(f'Colunas do CSV CCEE não reconhecidas: {list(df.columns)}')

    out = df[[c_data, c_hora, c_sub, c_val]].copy()
    out.columns = ['dia_original', 'hora', 'submercado', 'pld']
    raw_dia = out['dia_original'].astype('string').str.strip()
    # Formato com dia do mês ("30") ou dia/mês/ano ("30/10/2026").
    data = pd.to_datetime(raw_dia, format='%d/%m/%Y', errors='coerce')
    sem_data = data.isna()
    if sem_data.any():
        data.loc[sem_data] = pd.to_datetime(raw_dia.loc[sem_data], format='%Y-%m-%d', errors='coerce')
    sem_data = data.isna()
    if sem_data.any() and c_mes:
        mes = df.loc[sem_data, c_mes].astype('string').str.replace(r'\D', '', regex=True).str.zfill(6)
        dia = pd.to_numeric(raw_dia.loc[sem_data], errors='coerce').astype('Int64').astype('string').str.zfill(2)
        data.loc[sem_data] = pd.to_datetime(mes + dia, format='%Y%m%d', errors='coerce')
    out['data'] = data
    out['hora'] = pd.to_numeric(out['hora'], errors='coerce')
    out['submercado'] = out['submercado'].map(_padronizar_submercado)
    out['pld'] = out['pld'].map(_to_num)
    out = out.dropna(subset=['data', 'hora', 'submercado', 'pld']).copy()
    out = out[out['submercado'].isin(ORDEM) & (out['data'].dt.year == ano)].copy()
    if out.empty:
        raise ValueError(f'CSV {ano} sem registros reconhecidos; verifique formato DIA/MES_REFERENCIA')
    out['hora'] = out['hora'].astype(int)
    if out['hora'].min() == 1 and out['hora'].max() == 24:
        out['hora'] = out['hora'] - 1
    if not out['hora'].between(0, 23).all():
        raise ValueError('Horas fora do intervalo 0–23')
    out['pld'] = out['pld'].astype(float)
    out = out[['data', 'hora', 'submercado', 'pld']]
    if out.duplicated(['data', 'hora', 'submercado']).any():
        raise ValueError('CSV CCEE contém horários duplicados')
    return out.sort_values(['data', 'hora', 'submercado']).reset_index(drop=True)


def recursos_ccee() -> dict[int, dict]:
    import requests
    s = criar_sessao_ccee()
    r = s.get(URL_API, params={'id': 'pld_horario'}, timeout=(15, 60))
    diagnosticar_resposta_ccee(r, 'package_show')
    r.raise_for_status()
    meta = r.json()
    if not meta.get('success'):
        raise RuntimeError('API da CCEE retornou success=false')
    out = {}
    for rec in meta['result'].get('resources', []):
        nome = rec.get('name', '')
        m = re.fullmatch(r'pld_horario_(\d{4})', nome.strip().lower())
        if m:
            out[int(m.group(1))] = rec
    return out


class ExtratorLinksCCEE(HTMLParser):
    """Localiza IDs CKAN em links de recursos anuais na página do catálogo."""
    def __init__(self):
        super().__init__()
        self.ano_atual = None
        self.recursos = {}
        self.links = []
        self._href = None
        self._texto = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self._href = dict(attrs).get('href', '')
            self._texto = []

    def handle_data(self, data):
        if self._href is not None:
            self._texto.append(data)
        m = re.search(r'pld_horario_(\d{4})', data.strip(), re.I)
        if m:
            self.ano_atual = int(m.group(1))

    def handle_endtag(self, tag):
        if tag != 'a' or self._href is None:
            return
        href = urljoin(URL_DATASET, self._href)
        txt = ''.join(self._texto)
        ano_m = re.search(r'pld_horario_(\d{4})', txt, re.I)
        recurso_m = re.search(r'/resource/([a-fA-F0-9-]{36})', href)
        if ano_m and recurso_m:
            ano = int(ano_m.group(1))
            self.recursos[ano] = {'name': f'pld_horario_{ano}', 'id': recurso_m.group(1)}
        elif recurso_m:
            self.links.append(recurso_m.group(1))
        self._href = None
        self._texto = []


def extrair_recursos_html(html: str) -> dict[int, dict]:
    parser = ExtratorLinksCCEE()
    parser.feed(html)
    return parser.recursos


def recursos_ccee_html() -> dict[int, dict]:
    import requests
    with criar_sessao_ccee() as sessao:
        r = sessao.get(URL_DATASET, timeout=(15, 60))
    diagnosticar_resposta_ccee(r, 'catálogo HTML')
    r.raise_for_status()
    rec = extrair_recursos_html(r.text)
    if not rec:
        raise RuntimeError('Não foi possível identificar os IDs anuais no catálogo público')
    return rec


def baixar_csv_ano(recurso: dict, ano: int) -> pd.DataFrame:
    import requests
    s = criar_sessao_ccee()
    url = recurso.get('url') or recurso.get('download_url')
    if not url and recurso.get('id'):
        url = url_dump(recurso['id'])
    if not url:
        raise ValueError('Recurso CCEE sem URL de download')
    r = s.get(url, timeout=(15, 120))
    diagnosticar_resposta_ccee(r, f'download anual {ano}')
    r.raise_for_status()
    raw = r.content
    if not raw or len(raw) < 1000:
        raise ValueError('Download do CSV anual parece vazio ou truncado')
    head = raw[:12000].decode('utf-8-sig', errors='replace')
    primeira = head.splitlines()[0] if head.splitlines() else ''
    sep = ';' if primeira.count(';') >= primeira.count(',') else ','
    try:
        df = pd.read_csv(BytesIO(raw), sep=sep, dtype=str, encoding='utf-8-sig', low_memory=False)
    except UnicodeDecodeError:
        df = pd.read_csv(BytesIO(raw), sep=sep, dtype=str, encoding='latin1', low_memory=False)
    return normalizar_csv_ccee(df, ano)


def _descobrir_downloads_oficiais_catalogo(anos: list[int]) -> dict[int, str]:
    """Encontra links do domínio oficial pda-download no catálogo CKAN.

    Falhas de acesso (403 etc.) NÃO interrompem a publicação do histórico.
    Links configurados por variável de ambiente dispensam essa consulta.
    """
    import requests
    from html.parser import HTMLParser

    class Catalogo(HTMLParser):
        def __init__(self):
            super().__init__()
            self.ultimo_ano = None
            self.links = {}
            self._href = None
            self._texto = []

        def handle_starttag(self, tag, attrs):
            if tag.lower() == 'a':
                self._href = dict(attrs).get('href', '')
                self._texto = []

        def handle_data(self, data):
            m = re.search(r'pld_horario_(20\d{2})', data, flags=re.I)
            if m:
                self.ultimo_ano = int(m.group(1))
            if self._href is not None:
                self._texto.append(data)

        def handle_endtag(self, tag):
            if tag.lower() != 'a' or self._href is None:
                return
            href = urljoin(URL_DATASET, self._href)
            # O link de download aparece depois do título do recurso do ano.
            if (self.ultimo_ano in anos and
                    href.startswith('https://pda-download.ccee.org.br/') and
                    href.endswith('/content')):
                self.links[self.ultimo_ano] = href
            self._href = None
            self._texto = []

    with criar_sessao_ccee() as sessao:
        r = sessao.get(URL_DATASET, timeout=(15, 25))
    diagnosticar_resposta_ccee(r, 'catálogo download')
    r.raise_for_status()
    parser = Catalogo()
    parser.feed(r.text)
    return parser.links


def _buscar_download_oficial(anos: list[int]) -> list[pd.DataFrame]:
    """Primeira prioridade: CSV oficial de Dados Abertos (pda-download.ccee.org.br).

    Não contorna políticas de acesso da CCEE. Um HTTP 403 é comunicado
    explicitamente; não se inventam preços nem se modifica o histórico.
    """
    urls = {ano: url for ano, url in DOWNLOADS_OFICIAIS_CONHECIDOS.items() if ano in anos}
    for ano in anos:
        configurada = os.getenv(f'CCEE_PLD_DOWNLOAD_{ano}', '').strip()
        if configurada:
            if not configurada.startswith('https://pda-download.ccee.org.br/'):
                print(f'::warning title=PLD URL {ano} inválida::Use URL HTTPS do download oficial CCEE.')
            else:
                urls[ano] = configurada
    faltando = [ano for ano in anos if ano not in urls]
    if faltando:
        try:
            urls.update(_descobrir_downloads_oficiais_catalogo(faltando))
        except Exception as exc:
            print(f'::warning title=PLD catálogo de downloads::Não foi possível descobrir ' 
                  f'os links anuais ({type(exc).__name__}: {exc}).')
    partes = []
    for ano in anos:
        url = urls.get(ano)
        if not url:
            print(f'::warning title=PLD sem link {ano}::Arquivo oficial anual ainda não identificado. ' 
                  f'Informe CCEE_PLD_DOWNLOAD_{ano} quando publicado.')
            continue
        try:
            print(f'PLD download oficial {ano}: tentando {url}')
            base = baixar_csv_ano({'url': url}, ano)
            partes.append(base)
            print(f'PLD download oficial {ano}: {len(base):,} registros; ' 
                  f'último dia {base.data.max():%d/%m/%Y}.')
        except Exception as exc:
            status = getattr(getattr(exc, 'response', None), 'status_code', None)
            if status == 403:
                print(f'::warning title=PLD acesso negado pela CCEE {ano}::'
                      'O domínio de download oficial retornou HTTP 403. '
                      'Verificar requisitos de integração e diagnóstico registrado.')
            else:
                print(f'::warning title=PLD download oficial {ano}::'
                      f'{type(exc).__name__}: {exc}')
    return partes


def carregar_importacoes_manuais() -> list[pd.DataFrame]:
    """Contingência: lê exclusivamente `dados/preco_horario.csv`.

    Formato exportado da CCEE: Hora;Submercado;1/11/2026;2/11/2026;...
    Cada coluna de data contém os preços em R$/MWh, com vírgula decimal.
    O arquivo pode conter vários dias; somente dias completos (24h x 4
    submercados) entram no histórico. Uma segunda execução não duplica dados.
    """
    principal = DADOS / 'preco_horario.csv'
    alternativo = RAIZ / 'preco_horario.csv'
    if principal.exists():
        arquivo = principal
        if alternativo.exists():
            print('::warning title=PLD manual::Encontrado preco_horario.csv também na raiz. '
                  'Será utilizado apenas dados/preco_horario.csv.')
    elif alternativo.exists():
        arquivo = alternativo
        print('PLD manual: arquivo na raiz detectado. Recomenda-se movê-lo para dados/preco_horario.csv.')
    else:
        print('PLD manual: dados/preco_horario.csv não encontrado; '
              'nenhuma importação manual disponível.')
        return []

    try:
        raw = arquivo.read_bytes()
        if not raw:
            raise ValueError('arquivo vazio')
        try:
            primeira = raw[:4096].decode('utf-8-sig').splitlines()[0]
            encoding = 'utf-8-sig'
        except UnicodeDecodeError:
            primeira = raw[:4096].decode('latin1').splitlines()[0]
            encoding = 'latin1'
        sep = ';' if primeira.count(';') > primeira.count(',') else ','
        bruto = pd.read_csv(BytesIO(raw), sep=sep, encoding=encoding, dtype=str)
        bruto.columns = [str(c).lstrip('\ufeff').strip() for c in bruto.columns]
        normalizadas = {_sem_acento(c): c for c in bruto.columns}
        datas = [c for c in bruto.columns if _eh_coluna_data(c)]
        if 'hora' not in normalizadas or 'submercado' not in normalizadas or not datas:
            raise ValueError('Formato não reconhecido: esperado Hora;Submercado;1/11/2026;2/11/2026;...')

        # `normalizar_bruto` converte as colunas de datas em registros horários,
        # padroniza SUDESTE/SUL/NORDESTE/NORTE e interpreta a vírgula decimal.
        dados = normalizar_bruto(bruto)
        partes = []
        for dia, bloco in dados.groupby('data', sort=True):
            bloco = bloco.copy()
            chaves = bloco[['hora', 'submercado']].apply(tuple, axis=1)
            completo = (len(bloco) == 24 * len(ORDEM)
                        and not chaves.duplicated().any()
                        and set(bloco['hora']) == set(range(24))
                        and set(bloco['submercado']) == set(ORDEM)
                        and pd.to_numeric(bloco['pld'], errors='coerce').ge(0).all())
            if not completo:
                print(f'::warning title=PLD manual dia incompleto::{dia:%d/%m/%Y} '
                      'não foi importado (esperadas 24 horas para os 4 submercados, '
                      'sem preços inválidos).')
                continue
            partes.append(bloco[['data', 'hora', 'submercado', 'pld']])
        if not partes:
            raise ValueError('nenhum dia completo e válido no arquivo')
        combinado = pd.concat(partes, ignore_index=True)
        print(f'PLD manual: {arquivo.name} — {len(partes)} dia(s), '
              f'{len(combinado):,} preços; último dia {combinado.data.max():%d/%m/%Y}.')
        return [combinado]
    except Exception as exc:
        print(f'::warning title=PLD preco_horario.csv inválido::{arquivo} '
              f'({type(exc).__name__}: {exc}). Histórico anterior preservado.')
        return []


def _ler_download_formulario(arquivo: Path) -> pd.DataFrame:
    """Converte XML SpreadsheetML, CSV, XLSX ou HTML baixado do painel CCEE.

    Não aceita arquivos vazios nem preços agregados sem colunas dia/hora/submercado.
    """
    extensao = arquivo.suffix.lower()
    cabecalho = arquivo.read_bytes()[:160].lstrip()
    if extensao in {'.xlsx', '.xls'} and cabecalho.startswith(b'<?xml'):
        bruto = ler_xml_excel(arquivo)
    elif extensao in {'.xlsx', '.xls'}:
        bruto = pd.read_excel(arquivo, dtype=str)
    elif extensao in {'.htm', '.html'}:
        tabelas = pd.read_html(arquivo)
        if not tabelas:
            raise ValueError('HTML da CCEE sem tabela de preços')
        bruto = tabelas[0]
    else:
        bruto = ler_bruto(arquivo)
    try:
        dados = normalizar_bruto(bruto)
    except ValueError:
        # Aceita também layout longo anual com MES_REFERENCIA.
        anos = set()
        poss = {_sem_acento(c).replace(' ', '_') for c in bruto.columns}
        if 'mes_referencia' in poss:
            coluna = next(c for c in bruto.columns if _sem_acento(c).replace(' ', '_') == 'mes_referencia')
            anos = set(pd.to_numeric(bruto[coluna].astype(str).str[:4], errors='coerce').dropna().astype(int))
        if not anos:
            raise
        partes = []
        for ano in sorted(anos):
            partes.append(normalizar_csv_ccee(bruto, int(ano)))
        dados = pd.concat(partes, ignore_index=True)
    if dados.empty or not dados['submercado'].isin(ORDEM).any():
        raise ValueError('Download gerado não contém valores horários de PLD válidos')
    if dados['hora'].min() == 1 and dados['hora'].max() == 24:
        dados['hora'] = dados['hora'] - 1
    dados = dados[dados['hora'].between(0, 23) & dados['submercado'].isin(ORDEM)].copy()
    return dados.sort_values(['data', 'hora', 'submercado']).drop_duplicates(['data', 'hora', 'submercado'], keep='last')


# O site CCEE usa o identificador abaixo no controle de consulta/geração.
# Procurar pelo ID é mais robusto do que depender apenas do texto do botão.
SELETORES_GERAR_CCEE = (
    '#filtrarHistoricoPreco',  # XPath fornecido: //*[@id="filtrarHistoricoPreco"]
    '[id="filtrarHistoricoPreco"]',
    '#gerarArquivo',
    '#gerarHistoricoPreco',
)
# Rotas oficiais alternativas; a publicação do portal e os redirects Liferay variam.
URLS_PAINEL_CCEE = (
    'https://www.ccee.org.br/precos/painel-precos',
    'https://www.ccee.org.br/web/guest/precos/painel-precos',
    'https://www.ccee.org.br/pt/web/guest/precos/painel-precos',
)
URL_PAINEL_CCEE = URLS_PAINEL_CCEE[0]


def _botao_formulario_ccee(frame):
    """Encontra o controle que dispara a busca, seja botão, input ou link."""
    for css in SELETORES_GERAR_CCEE:
        try:
            loc = frame.locator(css)
            for i in range(min(loc.count(), 4)):
                candidato = loc.nth(i)
                if candidato.is_visible():
                    return candidato
        except Exception:
            continue
    for loc in (
        frame.get_by_role('button', name=re.compile(r'Gerar\s+Arquivo|Filtrar\s+Hist[oó]rico', re.I)),
        frame.locator('input[type="submit"][value*="Gerar"], button:has-text("Gerar Arquivo")'),
        frame.get_by_text('Gerar Arquivo', exact=True),
    ):
        try:
            for i in range(min(loc.count(), 4)):
                if loc.nth(i).is_visible():
                    return loc.nth(i)
        except Exception:
            pass
    return None


def _verificar_frames_formulario(page):
    """Busca no documento principal e nos frames, inclusive carregados depois."""
    for frame in list(page.frames):
        try:
            botao = _botao_formulario_ccee(frame)
            if botao is not None:
                print(f'PLD navegador: formulário encontrado no frame: {frame.url[:160]}')
                return frame
        except Exception:
            continue
    return None


def _estimular_carregamento_formulario(page):
    """Dispara lazy loading por rolagem, sem alterar controles de segurança.

    O formulário pode não existir no DOM enquanto sua seção estiver fora da tela.
    """
    try:
        page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
    except Exception:
        pass
    # Se a seção for um accordion recolhido, expande apenas o título da seção.
    try:
        secao = page.get_by_text(re.compile('Planilhas para download dos dados hist[oó]ricos', re.I)).first
        if secao.count():
            secao.scroll_into_view_if_needed(timeout=2000)
            try:
                botao = secao.locator('xpath=ancestor-or-self::*[@aria-expanded][1]')
                if botao.count() and botao.first.get_attribute('aria-expanded') == 'false':
                    botao.first.click(timeout=2000)
            except Exception:
                pass
    except Exception:
        pass
    # Avisos de cookies podem esconder os controles ou impedir scripts da página.
    # Só aceitamos um consentimento explicitamente rotulado; não removemos bloqueios.
    for termo in [r'^(Aceitar todos|Aceito|Concordo|Accept all)$']:
        try:
            b = page.get_by_role('button', name=re.compile(termo, re.I)).first
            if b.count() and b.is_visible():
                b.click(timeout=2000)
                print('PLD navegador: banner de cookies confirmado.')
                break
        except Exception:
            pass


def _locate_form_frame(page, timeout_ms=24000):
    """Procura o controle de consulta em documento, iframe e DOM tardio.

    O site pode renderizar o formulário via JavaScript e iframe lazy-loaded.
    Uma só frame em todo o período indica que o formulário NÃO foi renderizado,
    e não simplesmente que o XPath esteja incorreto.
    """
    from time import monotonic
    fim = monotonic() + timeout_ms / 1000
    proximo_estimulo = 0.0
    while monotonic() < fim:
        encontrado = _verificar_frames_formulario(page)
        if encontrado is not None:
            return encontrado
        agora = monotonic()
        if agora >= proximo_estimulo:
            _estimular_carregamento_formulario(page)
            proximo_estimulo = agora + 5.0
        page.wait_for_timeout(700)
    frames = ', '.join((f.url or '[sem URL]')[:160] for f in page.frames)
    raise RuntimeError(f'Formulário CCEE não renderizado após {timeout_ms//1000}s; '
                       f'frames={len(page.frames)}; URLs={frames[:600]}')


def _diagnosticar_pagina_ccee(page, respostas, erros, tentativa):
    """Salva evidências de carregamento falho (não contém credenciais da sessão)."""
    DADOS.mkdir(parents=True, exist_ok=True)
    frames_info = []
    for frame in list(page.frames):
        item = {'url': frame.url[:400]}
        try:
            item['title'] = frame.evaluate('document.title')
            item['body'] = frame.locator('body').inner_text(timeout=2500)[:1500]
            item['buttons'] = frame.locator('button, input[type=submit], input[type=button]').count()
            item['iframe_count'] = frame.locator('iframe').count()
        except Exception as exc:
            item['erro'] = str(exc)[:180]
        frames_info.append(item)
    info = {
        'tentativa': tentativa, 'url_final': page.url, 'frames': frames_info,
        'falhas_http': respostas[-25:], 'erros_navegador': erros[-20:],
    }
    destino = DADOS / 'diagnostico_formulario_ccee.json'
    destino.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
    try:
        page.screenshot(path=str(DADOS / 'diagnostico_formulario_ccee.png'),
                        full_page=True, timeout=10000)
    except Exception as exc:
        print(f'PLD diagnóstico: screenshot indisponível: {str(exc)[:100]}')
    # O log permite analisar mesmo se o usuário não baixar o artefato.
    for item in frames_info:
        print(f'PLD diagnóstico: frame URL={item.get("url", "")[:130]}; '
              f'título={item.get("title", "")[:80]}; botões={item.get("buttons", "?")}; '
              f'iframes internos={item.get("iframe_count", "?")}')
        print(f'PLD diagnóstico: texto da página: {item.get("body", "")[:420]!r}')
    print('PLD diagnóstico: respostas HTTP 4xx/5xx:', respostas[-12:])
    print('PLD diagnóstico: erros de navegador:', erros[-8:])
    print('PLD diagnóstico: arquivos em dados/diagnostico_formulario_ccee.*')


def _selecionar_preco_horario(frame):
    """Usa select nativo ou combobox customizado conforme o portal."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    for select in frame.locator('select').all():
        try:
            textos = select.locator('option').all_text_contents()
            for i, txt in enumerate(textos):
                if 'hor' in _sem_acento(txt) and 'seman' not in _sem_acento(txt):
                    options = select.locator('option')
                    val = options.nth(i).get_attribute('value')
                    if val:
                        select.select_option(value=val)
                    else:
                        select.select_option(index=i)
                    return
        except Exception:
            pass
    candidatos = [
        frame.get_by_role('combobox', name=re.compile('tipo', re.I)),
        frame.get_by_text(re.compile('selecione o tipo de preço', re.I)),
        frame.get_by_role('combobox'),
    ]
    for candidato in candidatos:
        try:
            if candidato.count() == 0:
                continue
            candidato.first.click(timeout=3000)
            for opcao in [
                frame.get_by_role('option', name=re.compile('horário', re.I)),
                frame.get_by_text(re.compile('^(preço médio )?horário$', re.I)),
                frame.get_by_text(re.compile('preço horário', re.I)),
            ]:
                if opcao.count():
                    opcao.first.click(timeout=3000)
                    return
        except (PlaywrightTimeoutError, Exception):
            continue
    raise RuntimeError('Não foi possível selecionar Preço Horário; formulário pode ter mudado')


def _preencher_data_ccee(frame, inicio, fim):
    """Preenche 'De/Até' NO formulário do PLD, evitando filtros do cabeçalho.

    Aceita input date, text com máscara e componentes controlados por eventos.
    """
    botao = _botao_formulario_ccee(frame)
    escopo = frame
    if botao is not None:
        form = botao.locator('xpath=ancestor::form[1]')
        if form.count():
            escopo = form

    # Campo data dedicado CCEE, quando disponível.
    pares_css = (
        ('#dataInicialHistoricoPreco', '#dataFinalHistoricoPreco'),
        ('#dataInicioHistoricoPreco', '#dataFimHistoricoPreco'),
        ('input[name*="dataInicio"]', 'input[name*="dataFim"]'),
        ('input[id*="dataInicial"]', 'input[id*="dataFinal"]'),
    )
    candidatos = []
    for ini_css, fim_css in pares_css:
        try:
            a, b = frame.locator(ini_css), frame.locator(fim_css)
            if a.count() and b.count() and a.first.is_visible() and b.first.is_visible():
                candidatos = [a.first, b.first]
                break
        except Exception:
            pass

    if not candidatos:
        for seletor in (
            'input[placeholder*="dd/mm"], input[type="date"]',
            'input[placeholder*="aaaa"], input[aria-label*="data"], input[id*="Data"]',
        ):
            campos = [i for i in escopo.locator(seletor).all() if i.is_visible()]
            if len(campos) >= 2:
                candidatos = campos[-2:]
                break

    if not candidatos:
        campos = []
        for label in ('De', 'Até'):
            try:
                elemento = escopo.get_by_label(label, exact=True)
                if elemento.count() == 1 and elemento.first.is_visible():
                    campos.append(elemento.first)
            except Exception:
                pass
        if len(campos) == 2:
            candidatos = campos

    if len(candidatos) != 2:
        raise RuntimeError('Campos De/Até do formulário histórico CCEE não encontrados')

    for loc, data in zip(candidatos, [inicio, fim]):
        iso = data.strftime('%Y-%m-%d')
        brasileiro = data.strftime('%d/%m/%Y')
        valor = iso if loc.get_attribute('type') == 'date' else brasileiro
        try:
            loc.fill(valor, timeout=5000)
            loc.press('Tab', timeout=2000)
        except Exception:
            # Fallback para datepickers/inputs controlados por JavaScript.
            loc.evaluate("""(el, valor) => {
                const proto = Object.getPrototypeOf(el);
                const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                if (setter) setter.call(el, valor); else el.value = valor;
                el.dispatchEvent(new Event('input', {bubbles:true}));
                el.dispatchEvent(new Event('change', {bubbles:true}));
                el.blur();
            }""", valor)
        print(f'PLD formulário: campo {"De" if loc == candidatos[0] else "Até"} = {valor}')


def _links_download_ccee(frame):
    """Links associados ao resultado da exportação histórica, não à navegação."""
    seletores = (
        'a[download]',
        'a[href$=".xml"], a[href*=".xml?"], a[href$=".xlsx"], a[href$=".csv"]',
        'a:has-text("Preço Médio Horário")',
        'a:has-text("Histórico.xml")',
        'a:has-text("Nome do arquivo")',
    )
    links = []
    for seletor in seletores:
        try:
            for loc in frame.locator(seletor).all():
                if loc.is_visible():
                    # Usar o elemento como referência para evitar cliques repetidos.
                    links.append(loc)
        except Exception:
            pass
    return links


def _download_por_formulario(page, frame, destino: Path) -> Path:
    """Consulta usando o ID encontrado pelo usuário e salva o arquivo gerado.

    Alguns fluxos iniciam o download diretamente; outros exibem um link na seção
    'Download do histórico'. Suporta ambos sem depender só do nome do botão.
    """
    from time import monotonic
    downloads = []
    janelas = []
    page.on('download', lambda download: downloads.append(download))
    page.context.on('page', lambda nova: janelas.append(nova))
    botao = _botao_formulario_ccee(frame)
    if botao is None:
        raise RuntimeError('Controle #filtrarHistoricoPreco/Gerar Arquivo ausente')
    print(f'PLD formulário: acionando {botao.get_attribute("id") or botao.inner_text()[:60] or "controle"}')
    botao.click(timeout=15000)
    # Permitir que uma requisição de geração atualize o link da página.
    page.wait_for_timeout(1800)

    # A CCEE pode primeiro gerar o resultado e só então criar o link.
    # Dar tempo à geração, mas não clicar em outros botões da página.
    prazo = monotonic() + 65
    ultimo_link = None
    clicou_link = False
    while monotonic() < prazo and not downloads:
        if not clicou_link:
            for link in reversed(_links_download_ccee(frame)):
                try:
                    href = link.get_attribute('href') or ''
                    texto = link.inner_text(timeout=1200)
                    if not href or href.strip() == '#' or href.lower().startswith('javascript:'):
                        # Um link com handler JS ainda pode iniciar o download.
                        if not (link.get_attribute('onclick') or link.get_attribute('download')):
                            continue
                    ident = (href, texto[:100])
                    if ident == ultimo_link:
                        continue
                    ultimo_link = ident
                    link.click(timeout=8000)
                    clicou_link = True
                    print(f'PLD formulário: link de resultado acionado: {texto[:80] or href[:80]}')
                    break
                except Exception:
                    continue
        if downloads:
            break
        page.wait_for_timeout(1000)

    if not downloads:
        # Algumas implementações abrem o XML em nova aba, sem evento download.
        for nova in janelas:
            try:
                if nova.url.lower().split('?')[0].endswith(('.xml', '.csv', '.xlsx')):
                    resposta = nova.request.get(nova.url, timeout=30000)
                    if resposta.ok:
                        ext = Path(nova.url.split('?', 1)[0]).suffix.lower()
                        final = destino.with_suffix(ext)
                        final.write_bytes(resposta.body())
                        return final
            except Exception:
                pass
        raise RuntimeError('CCEE não iniciou o download após consultar #filtrarHistoricoPreco; '
                           'verificar screenshot em dados/diagnostico_formulario_ccee.png')

    download = downloads[-1]
    falha = download.failure()
    if falha:
        raise RuntimeError(f'Download CCEE falhou: {falha}')
    extensao = Path(download.suggested_filename or 'pld_horario.xml').suffix.lower()
    if extensao not in {'.xml', '.csv', '.xls', '.xlsx', '.html', '.htm'}:
        extensao = '.xml'
    final = destino.with_suffix(extensao)
    download.save_as(str(final))
    print(f'PLD formulário: arquivo recebido: {download.suggested_filename}, '
          f'{final.stat().st_size:,} bytes')
    if final.stat().st_size < 50:
        raise ValueError('Download CCEE muito pequeno para conter PLD horário')
    return final


def buscar_pld_formulario(ultima_data, data_final) -> pd.DataFrame | None:
    """Coleta prioritária CCEE pelo navegador, com rotas e diagnóstico.

    Usa a página pública oficial. Não ignora CAPTCHA, autenticação ou 403.
    Enquanto o formulário não renderizar, testa rotas oficiais alternativas;
    nunca tenta coletar preços via clique num botão inexistente.
    """
    from playwright.sync_api import sync_playwright
    inicio = pd.Timestamp(ultima_data).normalize() + pd.Timedelta(days=1)
    fim = pd.Timestamp(data_final).normalize()
    if inicio > fim:
        print('PLD formulário: histórico já cobre até a data atual, sem intervalo pendente.')
        return None
    partes = []
    with TemporaryDirectory(prefix='ccee_pld_') as temp_dir:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
            try:
                contexto = browser.new_context(
                    accept_downloads=True, locale='pt-BR',
                    timezone_id='America/Sao_Paulo', viewport={'width': 1440, 'height': 900},
                )
                while inicio <= fim:
                    fim_bloco = min(inicio + pd.DateOffset(months=5) - pd.Timedelta(days=1), fim)
                    erros = []
                    respostas = []
                    page = contexto.new_page()
                    page.on('pageerror', lambda erro: erros.append(str(erro)[:250]))
                    page.on('console', lambda msg: erros.append('console: '+msg.text[:250]) if msg.type == 'error' else None)
                    page.on('requestfailed', lambda req: erros.append('req: '+req.url[:140]+' '+str(req.failure)[:140]))
                    page.on('response', lambda resp: respostas.append(f'{resp.status} {resp.url[:180]}') if resp.status >= 400 else None)
                    try:
                        frame = None
                        falhas_rotas = []
                        for tentativa, rota in enumerate(URLS_PAINEL_CCEE, 1):
                            print(f'PLD navegador: rota {tentativa}/{len(URLS_PAINEL_CCEE)}: {rota}')
                            try:
                                resposta = page.goto(rota, wait_until='domcontentloaded', timeout=35000)
                                status = resposta.status if resposta is not None else 'sem resposta'
                                print(f'PLD navegador: HTTP={status}; URL final={page.url[:220]}')
                                if isinstance(status, int) and status >= 400:
                                    falhas_rotas.append(f'{rota}: HTTP {status}')
                                    _diagnosticar_pagina_ccee(page, respostas, erros, tentativa)
                                    continue
                                try:
                                    page.wait_for_load_state('load', timeout=8000)
                                except Exception:
                                    pass
                                frame = _locate_form_frame(page, timeout_ms=22000)
                                break
                            except Exception as exc:
                                falhas_rotas.append(f'{rota}: {type(exc).__name__}: {str(exc)[:200]}')
                                _diagnosticar_pagina_ccee(page, respostas, erros, tentativa)
                                continue
                        if frame is None:
                            raise RuntimeError('CCEE não disponibilizou o formulário no navegador. '
                                               'Rotas: ' + ' | '.join(falhas_rotas))
                        _selecionar_preco_horario(frame)
                        _preencher_data_ccee(frame, inicio, fim_bloco)
                        destino = Path(temp_dir) / f'pld_{inicio:%Y%m%d}_{fim_bloco:%Y%m%d}.xml'
                        arquivo = _download_por_formulario(page, frame, destino)
                        df = _ler_download_formulario(arquivo)
                        df = df[(df['data'] >= inicio) & (df['data'] <= fim_bloco)].copy()
                        if df.empty:
                            raise ValueError('Arquivo retornado não contém preços no intervalo solicitado')
                        partes.append(df)
                        print(f'PLD formulário: {inicio:%d/%m/%Y} a {fim_bloco:%d/%m/%Y}, '
                              f'{len(df):,} preços horários (até {df.data.max():%d/%m/%Y})')
                    except Exception:
                        _diagnosticar_pagina_ccee(page, respostas, erros, 'falha-final')
                        raise
                    finally:
                        page.close()
                    inicio = fim_bloco + pd.Timedelta(days=1)
            finally:
                browser.close()
    if not partes:
        return None
    return pd.concat(partes, ignore_index=True)


def _mesclar_pld(base: pd.DataFrame, bloco: pd.DataFrame, fonte: str) -> pd.DataFrame:
    if bloco is None or bloco.empty:
        return base
    antes = pd.Timestamp(base['data'].max()) if not base.empty else pd.NaT
    saida = pd.concat([base, bloco], ignore_index=True)
    saida = saida.drop_duplicates(['data', 'hora', 'submercado'], keep='last').sort_values(
        ['data', 'hora', 'submercado']).reset_index(drop=True)
    depois = pd.Timestamp(saida['data'].max())
    print(f'PLD {fonte}: última data antes={antes}, depois={depois}; {len(saida):,} registros.')
    return saida


def _anos_consulta(hoje, historico: pd.DataFrame) -> list[int]:
    anos = {hoje.year}
    if hoje.month <= 2:
        anos.add(hoje.year - 1)
    if not historico.empty:
        ano_historico = pd.Timestamp(historico['data'].max()).year
        if ano_historico >= hoje.year - 1:
            anos.add(ano_historico)
    return sorted(anos)


def _meses_api_incremental(ultimo_dia, hoje, ano: int) -> list[str]:
    """Meses desde uma pequena janela de revisão até a data atual.

    Mantém a consulta leve: não baixa todo o CSV anual em cada execução.
    """
    inicio = (pd.Timestamp(ultimo_dia).normalize() - pd.Timedelta(days=7)).replace(day=1)
    final = pd.Timestamp(hoje).normalize().replace(day=1)
    if inicio > final:
        inicio = final
    meses = pd.period_range(inicio.to_period('M'), final.to_period('M'), freq='M')
    return [str(m.year) + f'{m.month:02d}' for m in meses if m.year == ano]


def _consultar_mes_api(session, recurso_id: str, ano: int, mes: str) -> pd.DataFrame:
    """Consulta o DataStore CKAN, não a API de metadados package_show.

    A paginação usa offset e o filtro exato MES_REFERENCIA = AAAAMM.
    Os registros só são retornados após todas as páginas do mês serem lidas.
    """
    pagina = 2000
    limite_paginas = 50
    registros = []
    offset = 0
    for indice in range(limite_paginas):
        resp = session.get(
            URL_API_REGISTROS,
            params={
                'resource_id': recurso_id,
                'filters': json.dumps({'MES_REFERENCIA': mes}, separators=(',', ':')),
                'limit': pagina,
                'offset': offset,
            },
            timeout=45,
        )
        diagnosticar_resposta_ccee(resp, f'datastore_search {mes} página {indice+1}')
        resp.raise_for_status()
        try:
            payload = resp.json()
        except ValueError as exc:
            raise ValueError('API CCEE não retornou JSON; verificar resposta HTTP') from exc
        if not isinstance(payload, dict) or not payload.get('success'):
            raise ValueError(f'API CCEE retornou success=false para {mes}')
        result = payload.get('result') or {}
        bloco = result.get('records') or []
        if not isinstance(bloco, list):
            raise ValueError('API CCEE retornou records em formato inesperado')
        if not bloco:
            break
        registros.extend(bloco)
        offset += len(bloco)
        total = result.get('total')
        if len(bloco) < pagina or (isinstance(total, int) and offset >= total):
            break
    else:
        raise RuntimeError(f'API CCEE excedeu limite seguro de páginas para {mes}')

    if not registros:
        print(f'PLD API de dados {mes}: sem registros disponíveis.')
        return pd.DataFrame(columns=['data', 'hora', 'submercado', 'pld'])
    tabela = pd.DataFrame.from_records(registros)
    base = normalizar_csv_ccee(tabela, ano)
    print(f'PLD API de dados {mes}: {len(base):,} preços horários.')
    return base


def _buscar_pela_api(anos: list[int], ultimo_dia=None) -> list[pd.DataFrame]:
    """Consulta registros horários pela API pública CKAN DataStore.

    Mesmo se package_show estiver bloqueado, os IDs já conhecidos permitem
    testar o endpoint de dados diretamente. HTTP 403 significa acesso negado,
    e não deve ser tratado como ausência de preços.
    """
    import requests
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    if ultimo_dia is None:
        ultimo_dia = pd.Timestamp(hoje) - pd.Timedelta(days=7)
    recursos = dict(IDS_ANUAIS_CONHECIDOS)
    faltantes = [a for a in anos if a not in recursos]
    if faltantes:
        try:
            recursos.update({a: rec['id'] for a, rec in recursos_ccee().items()
                             if a in faltantes and rec.get('id')})
        except Exception as exc:
            print(f'::warning title=PLD descoberta API::{type(exc).__name__}: {exc}')
        if any(a not in recursos for a in faltantes):
            try:
                recursos.update({a: rec['id'] for a, rec in recursos_ccee_html().items()
                                 if a in faltantes and rec.get('id')})
            except Exception as exc:
                print(f'::warning title=PLD catálogo API::{type(exc).__name__}: {exc}')
    partes = []
    bloqueado = False
    with criar_sessao_ccee() as sessao:
        for ano in anos:
            if bloqueado:
                break
            rid = os.getenv(f'CCEE_PLD_RECURSO_{ano}', '').strip() or recursos.get(ano)
            if not rid or not re.fullmatch(r'[a-fA-F0-9-]{36}', rid):
                print(f'::warning title=PLD API {ano}::ID do recurso anual não identificado.')
                continue
            meses = _meses_api_incremental(ultimo_dia, hoje, ano)
            for mes in meses:
                if bloqueado:
                    break
                try:
                    bloco = _consultar_mes_api(sessao, rid, ano, mes)
                    if not bloco.empty:
                        partes.append(bloco)
                except Exception as exc:
                    status = getattr(getattr(exc, 'response', None), 'status_code', None)
                    if status in (401, 403, 429):
                        bloqueado = True
                        print(f'::warning title=PLD API de dados bloqueada {mes}::'
                              f'O endpoint datastore_search respondeu HTTP {status}. '
                              'Consultar os requisitos de integração junto à CCEE.')
                    else:
                        print(f'::warning title=PLD API de dados {mes}::'
                              f'{type(exc).__name__}: {exc}')
    return partes


def _buscar_base_publica(anos: list[int]) -> list[pd.DataFrame]:
    """2º método: download direto do Datastore ou do link publicado no site."""
    recursos = {ano: {'id': rid} for ano, rid in IDS_ANUAIS_CONHECIDOS.items()}
    for ano in anos:
        manual = os.environ.get(f'CCEE_PLD_RECURSO_{ano}', '').strip()
        if manual:
            recursos[ano] = {'id': manual}
    if any(ano not in recursos for ano in anos):
        try:
            recursos.update(recursos_ccee_html())
        except Exception as exc:
            print(f'::warning title=PLD catálogo público::{exc}')
    partes = []
    for ano in anos:
        rec = recursos.get(ano)
        if not rec:
            print(f'PLD público: identificador para {ano} não encontrado; formulário será tentado.')
            continue
        urls = []
        if rec.get('id'):
            urls.append(url_dump(rec['id']))
        if rec.get('download_url') or rec.get('url'):
            urls.append(rec.get('download_url') or rec.get('url'))
        for url in dict.fromkeys(urls):
            try:
                df = baixar_csv_ano({'url': url}, ano)
                partes.append(df)
                print(f'PLD público {ano}: {len(df):,} registros até {df.data.max():%d/%m/%Y}.')
                break
            except Exception as exc:
                print(f'::warning title=PLD público {ano}::{type(exc).__name__}: {exc}')
    return partes


def ultima_data_completa_valida(hist: pd.DataFrame, data_limite) -> pd.Timestamp | None:
    """Última data até o limite com 24 horas e 4 submercados sem duplicações.

    Não altera o CSV original; apenas decide se há lacuna para consulta.
    """
    limite = pd.Timestamp(data_limite).normalize()
    base = hist.loc[(hist['data'] <= limite) & hist['submercado'].isin(ORDEM),
                    ['data', 'hora', 'submercado']].copy()
    if base.empty:
        return None
    base['data'] = pd.to_datetime(base['data']).dt.normalize()
    base['hora'] = pd.to_numeric(base['hora'], errors='coerce')
    base = base.dropna()
    # complete only when all unique pairs are present
    base = base.drop_duplicates()
    qtd = base.groupby('data').size()
    dias = qtd[qtd == 96].index
    return pd.Timestamp(dias.max()) if len(dias) else None


def dias_completos_pld(hist: pd.DataFrame) -> pd.DatetimeIndex:
    """Verifica chaves, horas e preços, sem esconder duplicatas."""
    b = hist.copy()
    b['data'] = pd.to_datetime(b['data'], errors='coerce').dt.normalize()
    h = pd.to_numeric(b['hora'], errors='coerce')
    p = pd.to_numeric(b['pld'], errors='coerce')
    b['_valido'] = (h.isin(range(24)) & b['submercado'].isin(ORDEM)
                    & p.ge(0) & p.lt(float('inf'))
                    & ~b.duplicated(['data', 'hora', 'submercado'], keep=False))
    g = b.groupby('data').agg(qtd=('_valido', 'size'), validos=('_valido', 'sum'))
    return pd.DatetimeIndex(g.index[(g.qtd == 96) & (g.validos == 96)])


def diagnostico_base_agente(hist: pd.DataFrame, ate) -> dict:
    """Lista todos os dias pendentes, inclusive lacunas anteriores ao último dia."""
    limite = pd.Timestamp(ate).normalize()
    primeiro = pd.Timestamp(hist['data'].min()).normalize()
    completos = dias_completos_pld(hist)
    completos = completos[completos <= limite]
    pendentes = pd.date_range(primeiro, limite).difference(completos)
    return {'inicio_historico': str(primeiro.date()),
            'ultima_data_completa': str(completos.max().date()) if len(completos) else None,
            'data_limite': str(limite.date()),
            'dias_pendentes': [str(d.date()) for d in pendentes],
            'registros_esperados_para_dias_pendentes': 96 * len(pendentes),
            'registros_historico': len(hist)}


def importar_agente(hist: pd.DataFrame, ate) -> pd.DataFrame:
    """Fonte adicional: arquivos independentes em dados/pld_agente/*.csv.

    Somente dias completos, não futuros, e ausentes/incompletos na base.
    Preços existentes não são sobrescritos pelo agente; divergências são
    reportadas e o dia rejeitado. Fontes antigas permanecem prioritárias.
    """
    pasta = DADOS / 'pld_agente'
    chaves = ['data', 'hora', 'submercado']
    limite = pd.Timestamp(ate).normalize()
    completos = set(dias_completos_pld(hist))
    blocos = []
    aceitos = {}
    rejeitados = set()
    for arquivo in sorted(pasta.glob('*.csv')):
        try:
            raw = pd.read_csv(arquivo, sep=';', decimal=',', encoding='utf-8-sig')
            if list(raw.columns) != chaves + ['pld'] or raw.empty:
                raise ValueError('Esperado data;hora;submercado;pld, com data ISO e vírgula decimal')
            raw['data'] = pd.to_datetime(raw['data'], format='%Y-%m-%d', errors='raise')
            raw['hora'] = pd.to_numeric(raw['hora'], errors='raise')
            raw['pld'] = pd.to_numeric(raw['pld'], errors='raise')
            if raw['data'].isna().any():
                raise ValueError('Data vazia')
            validos = set(dias_completos_pld(raw))
            for dia, bloco in raw.groupby('data', sort=True):
                if dia not in validos or dia > limite:
                    print(f'::warning title=PLD agente dia rejeitado::{arquivo.name}: {dia:%Y-%m-%d} incompleto, inválido ou futuro.')
                    continue
                if dia in completos or dia in rejeitados:
                    continue
                bloco = bloco.sort_values(chaves).reset_index(drop=True)
                existente = hist.loc[hist['data'] == dia, chaves + ['pld']]
                conf = existente.merge(bloco, on=chaves, how='left', suffixes=('_base', '_agente'))
                if (conf['pld_agente'].isna() | ((conf['pld_base'] - conf['pld_agente']).abs() > 0.00001)).any():
                    print(f'::warning title=PLD agente divergência::{dia:%Y-%m-%d}; base preservada.')
                    rejeitados.add(dia)
                    aceitos.pop(dia, None)
                    continue
                if dia in aceitos and not aceitos[dia]['pld'].equals(bloco['pld']):
                    print(f'::warning title=PLD agente arquivos divergentes::{dia:%Y-%m-%d}; base preservada.')
                    rejeitados.add(dia)
                    aceitos.pop(dia, None)
                    continue
                aceitos[dia] = bloco
        except Exception as exc:
            print(f'::warning title=PLD agente arquivo rejeitado::{arquivo.name}: {type(exc).__name__}: {exc}')
    if aceitos:
        bloco = pd.concat(list(aceitos.values()), ignore_index=True)
        hist = _mesclar_pld(hist, bloco, 'agente CCEE')
        print(f'PLD agente: {len(aceitos)} dias completos incorporados.')
    else:
        print('PLD agente: nenhum novo dia válido a incorporar.')
    return hist


def atualizar_com_online(historico: pd.DataFrame, usar_online: bool) -> pd.DataFrame:
    """Ordem: API de registros → CSV oficial → Datastore → CSV no GitHub.

    O painel antigo, cuja publicação histórica a CCEE descontinuou, só é
    tentado se CCEE_PLD_USAR_PAINEL=1 (diagnóstico opcional).
    """
    historico = historico.copy()
    if historico.empty:
        raise ValueError('Histórico inicial de PLD vazio')
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    data_meta = pd.Timestamp(hoje)
    anos = _anos_consulta(hoje, historico)
    futura = historico[historico['data'] > data_meta]
    if not futura.empty:
        print(f'::warning title=PLD datas futuras no histórico::'
              f'{len(futura):,} registros posteriores a {data_meta:%d/%m/%Y}; '
              'não serão usados para decidir se a atualização deve ser consultada. '
              'Histórico original preservado para conferência.')
    ultima_completa = ultima_data_completa_valida(historico, data_meta)
    print(f'PLD controle: última data completa até hoje = '
          f'{ultima_completa:%d/%m/%Y}' if ultima_completa is not None
          else 'PLD controle: nenhuma data completa até hoje.')
    def atrasado() -> bool:
        ultima = ultima_data_completa_valida(historico, data_meta)
        return ultima is None or ultima < data_meta

    if usar_online and atrasado():
        print('PLD: tentativa 1/4 — API de dados CCEE (datastore_search).')
        try:
            for parte in _buscar_pela_api(anos, ultima_data_completa_valida(historico, data_meta) or (data_meta - pd.Timedelta(days=7))):
                historico = _mesclar_pld(historico, parte, 'API de dados CCEE')
        except Exception as exc:
            print(f'::warning title=PLD API de dados falhou::{type(exc).__name__}: {exc}')

        for ordem, nome, rotina in [
            (2, 'Download CSV oficial CCEE', _buscar_download_oficial),
            (3, 'Datastore CCEE', _buscar_base_publica),
        ]:
            if not atrasado():
                break
            print(f'PLD: tentativa {ordem}/4 — {nome} (contingência).')
            try:
                for parte in rotina(anos):
                    historico = _mesclar_pld(historico, parte, nome)
            except Exception as exc:
                print(f'::warning title=PLD método {ordem} falhou::{nome}: {exc}')

        if atrasado() and os.getenv('CCEE_PLD_USAR_PAINEL', '0') == '1':
            print('PLD: tentativa opcional — formulário antigo CCEE (diagnóstico).')
            try:
                bloco = buscar_pld_formulario(historico['data'].max(), data_meta)
                if bloco is not None:
                    historico = _mesclar_pld(historico, bloco, 'painel CCEE')
            except Exception as exc:
                print(f'::warning title=PLD painel legado::{type(exc).__name__}: {exc}')
    elif not usar_online:
        print('PLD: modo offline; fontes remotas não consultadas.')

    if atrasado() or not usar_online:
        print('PLD: tentativa 4/4 — dados/preco_horario.csv enviado ao GitHub (contingência).')
        for parte in carregar_importacoes_manuais():
            historico = _mesclar_pld(historico, parte, 'CSV importado')

    # O PLD de D+1 pode ser publicado pela CCEE ainda em D.
    # Apenas a fonte do agente aceita D+1; as demais mantêm o limite original.
    limite_agente = data_meta + pd.Timedelta(days=1)
    historico = importar_agente(historico, limite_agente)
    controle = diagnostico_base_agente(historico, limite_agente)
    print('PLD controle incremental: ' + json.dumps(controle, ensure_ascii=False))
    ultimo = pd.Timestamp(historico['data'].max()).strftime('%d/%m/%Y')
    print(f'PLD: data final consolidada {ultimo}.')
    if usar_online and atrasado():
        print('::warning title=PLD incompleto::Todas as fontes foram tentadas; '
              f'última data presente no histórico: {ultimo}.')
    return historico


def inicio_semana_operativa(datas: pd.Series) -> pd.Series:
    data = pd.to_datetime(datas).dt.normalize()
    return data - pd.to_timedelta((data.dt.weekday - 5) % 7, unit='D')


def codigo_semana(ini: pd.Timestamp) -> str:
    ini = pd.Timestamp(ini)
    primeiro_dia = pd.Timestamp(ini.year, 1, 1)
    primeiro_sabado = primeiro_dia + pd.Timedelta(days=(5 - primeiro_dia.weekday()) % 7)
    numero = (ini - primeiro_sabado).days // 7 + 1
    if numero <= 0:
        numero = 1
    return f'S{numero}{ini.year}'


def historico_mensal_pld(hist: pd.DataFrame) -> pd.DataFrame:
    """Planilha mensal prevalece no intervalo fornecido; horas completam meses novos."""
    base = hist.assign(mes_dt=hist['data'].dt.to_period('M').dt.to_timestamp())
    atual = base.groupby(['mes_dt', 'submercado'], as_index=False).agg(
        pld=('pld', 'mean'), peso=('pld', 'count'))
    arquivo = DADOS / 'pld_historico_mensal.csv'
    if not arquivo.exists():
        return atual
    antigo = pd.read_csv(arquivo, sep=';', decimal=',', encoding='utf-8-sig')
    antigo['mes_dt'] = pd.to_datetime(antigo.pop('data'), format='%Y-%m-%d', errors='raise')
    antigo['pld'] = pd.to_numeric(antigo['pld'], errors='raise')
    if antigo.duplicated(['mes_dt', 'submercado']).any() or not antigo['submercado'].isin(ORDEM).all():
        raise ValueError('Histórico mensal PLD com chaves inválidas')
    if not antigo['pld'].map(lambda v: pd.notna(v) and abs(v) != float('inf')).all():
        raise ValueError('Histórico mensal PLD com preços inválidos')
    antigo['peso'] = antigo['mes_dt'].dt.days_in_month * 24
    return pd.concat([atual, antigo], ignore_index=True).drop_duplicates(
        ['mes_dt', 'submercado'], keep='last').sort_values(['mes_dt', 'submercado'])


def agregar_anual(hist: pd.DataFrame) -> pd.DataFrame:
    mensal = historico_mensal_pld(hist)
    mensal['ano'] = mensal['mes_dt'].dt.year
    mensal['ponderado'] = mensal['pld'] * mensal['peso']
    df = mensal.groupby(['ano', 'submercado'], as_index=False).agg(
        soma=('ponderado', 'sum'), peso=('peso', 'sum'))
    df['pld'] = df['soma'] / df['peso']
    return df.pivot(index='ano', columns='submercado', values='pld').reindex(columns=ORDEM).reset_index()


def agregar_mensal(hist: pd.DataFrame) -> pd.DataFrame:
    df = hist.copy()
    df['mes_dt'] = df['data'].values.astype('datetime64[M]')
    agg = df.groupby(['mes_dt', 'submercado'], as_index=False)['pld'].mean()
    piv = agg.pivot(index='mes_dt', columns='submercado', values='pld').reindex(columns=ORDEM).reset_index()
    piv['label'] = piv['mes_dt'].apply(lambda x: f"{MESES_PT[pd.Timestamp(x).month]}/{pd.Timestamp(x).year}")
    return piv


def agregar_semanal(hist: pd.DataFrame) -> pd.DataFrame:
    df = hist.copy()
    df['inicio_semana'] = inicio_semana_operativa(df['data'])
    agg = df.groupby(['inicio_semana', 'submercado'], as_index=False)['pld'].mean()
    piv = agg.pivot(index='inicio_semana', columns='submercado', values='pld').reindex(columns=ORDEM).reset_index()
    piv['label'] = piv['inicio_semana'].map(codigo_semana)
    piv['fim_semana'] = piv['inicio_semana'] + pd.Timedelta(days=6)
    return piv


def agregar_diario(hist: pd.DataFrame) -> pd.DataFrame:
    agg = hist.groupby(['data', 'submercado'], as_index=False)['pld'].mean()
    piv = agg.pivot(index='data', columns='submercado', values='pld').reindex(columns=ORDEM).reset_index()
    piv['label'] = piv['data'].dt.strftime('%d/%m/%Y')
    return piv


def agregar_horario(hist: pd.DataFrame, dia: pd.Timestamp) -> pd.DataFrame:
    df = hist.loc[hist['data'] == dia]
    tabela = df.pivot_table(index='hora', columns='submercado', values='pld', aggfunc='mean')
    return tabela.reindex(index=range(24), columns=ORDEM).reset_index()


def resumo_pld(hist: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    ultima = pd.Timestamp(hist['data'].max()).normalize()
    ini_sem = inicio_semana_operativa(pd.Series([ultima])).iloc[0]
    fim_sem = ini_sem + pd.Timedelta(days=6)
    ini_mes = ultima.replace(day=1)
    ini_ano = ultima.replace(month=1, day=1)

    def media_periodo(mask):
        grp = hist.loc[mask].groupby('submercado')['pld'].mean()
        return [round(float(grp.get(sm, float('nan'))), 2) if pd.notna(grp.get(sm, pd.NA)) else None for sm in ORDEM]

    dados = [
        ['PLD Horário', *media_periodo(hist['data'] == ultima)],
        ['PLD Semana', *media_periodo((hist['data'] >= ini_sem) & (hist['data'] <= ultima))],
        ['PLD Mês', *media_periodo((hist['data'] >= ini_mes) & (hist['data'] <= ultima))],
        ['PLD Ano', *media_periodo((hist['data'] >= ini_ano) & (hist['data'] <= ultima))],
    ]
    tabela = pd.DataFrame(dados, columns=['Indicador'] + ORDEM)
    notas = {
        'hoje': ultima.strftime('%d/%m/%Y'),
        'semana': f'{ini_sem.strftime("%d/%m/%Y")} a {fim_sem.strftime("%d/%m/%Y")} (acumulado até {ultima.strftime("%d/%m/%Y")})',
        'mes': f'{MESES_PT[ultima.month]}/{ultima.year}',
        'ano': str(ultima.year),
    }
    # Máximo e mínimo horários do último dia disponível, por submercado.
    # A média principal do card continua sendo a média horária daquele dia.
    extremos = hist.loc[hist['data'] == ultima].groupby('submercado')['pld'].agg(['min', 'max'])
    notas['extremos_hoje'] = {
        sub: {'min': float(extremos.loc[sub, 'min']), 'max': float(extremos.loc[sub, 'max'])}
        for sub in ORDEM if sub in extremos.index
    }
    return tabela, notas


def configurar_layout(fig: go.Figure, eixo_x: str, y_title: str = 'Preço (R$/MWh)') -> go.Figure:
    fig.update_layout(
        height=500,
        paper_bgcolor='white', plot_bgcolor='white',
        font=dict(family=FONTE, size=13, color='#263142'),
        showlegend=False,
        hovermode='x unified',
        # Margem suficiente para exibir a unidade do eixo Y também no iframe do painel.
        margin=dict(l=170, r=30, t=24, b=86),
        xaxis=dict(
            title=eixo_x, showgrid=False, showline=True,
            linecolor='#50627a', tickcolor='#50627a', ticks='outside',
            ticklen=7, tickwidth=1.2, zeroline=False,
            minor=dict(ticks='outside', ticklen=3, tickcolor='#98a2b3', showgrid=False),
            automargin=True,
        ),
        yaxis=dict(
            title=dict(text=y_title, font=dict(size=15, color='#263142'), standoff=24),
            showgrid=False, showline=True,
            linecolor='#50627a', tickcolor='#50627a', ticks='outside',
            ticklen=7, tickwidth=1.2, zeroline=False, rangemode='tozero',
            minor=dict(ticks='outside', ticklen=3, tickcolor='#98a2b3', showgrid=False),
            automargin=True,
        ),
    )
    return fig


def criar_figura(df: pd.DataFrame, coluna_x: str, eixo_x: str, granularidade: str, y_title: str = 'Preço (R$/MWh)') -> go.Figure:
    fig = go.Figure()
    n = len(df)
    for sm in ORDEM:
        serie = pd.to_numeric(df[sm], errors='coerce')
        fig.add_trace(go.Scatter(
            x=df[coluna_x].tolist(), y=[float(v) if pd.notna(v) else None for v in serie], name=sm, mode='lines+markers',
            line=dict(color=CORES[sm], width=2.6, shape='spline', smoothing=0.4),
            marker=dict(color=CORES[sm], size=6 if n <= 30 else 4),
            hovertemplate='%{y:,.2f} R$/MWh<extra>' + sm + '</extra>',
        ))
    configurar_layout(fig, eixo_x, y_title=y_title)
    if granularidade == 'ano':
        fig.update_xaxes(type='category')
    elif granularidade == 'mes':
        passo = max(1, len(df) // 12)
        vals = [str(df.iloc[i][coluna_x]) for i in range(0, len(df), passo)]
        txt = [str(df.iloc[i][coluna_x]) for i in range(0, len(df), passo)]
        fig.update_xaxes(type='category', tickmode='array', tickvals=vals, ticktext=txt, tickangle=-35)
    elif granularidade == 'semana':
        passo = max(1, len(df) // 14)
        vals = [str(df.iloc[i][coluna_x]) for i in range(0, len(df), passo)]
        txt = [str(df.iloc[i][coluna_x]) for i in range(0, len(df), passo)]
        fig.update_xaxes(type='category', tickmode='array', tickvals=vals, ticktext=txt, tickangle=-40)
    elif granularidade == 'dia':
        passo = max(1, len(df) // 14)
        vals = [str(df.iloc[i][coluna_x]) for i in range(0, len(df), passo)]
        txt = [str(df.iloc[i][coluna_x]) for i in range(0, len(df), passo)]
        fig.update_xaxes(type='category', tickmode='array', tickvals=vals, ticktext=txt, tickangle=-40)
    else:
        for sm in ORDEM:
            vals = pd.to_numeric(df[sm], errors='coerce')
            media = float(vals.mean()) if len(vals) == 24 and vals.notna().all() else None
            fig.add_trace(go.Scatter(x=[24.5], y=[media], name=sm, mode='markers',
                marker=dict(color=CORES[sm], size=12, symbol='diamond', line=dict(color='white', width=1)),
                hovertemplate='Média diária: %{y:.2f} R$/MWh<extra>' + sm + '</extra>'))
        fig.update_xaxes(type='linear', tickmode='array', tickvals=list(range(24))+[24.5],
                         ticktext=[f'{h:02d}' for h in range(24)]+['Dia'], range=[-0.5, 25.2])
    # Todos os gráficos do PLD usam a mesma unidade e o mesmo título visível.
    fig.update_yaxes(title_text=y_title,
                     title_font=dict(size=15, color='#263142'), title_standoff=24,
                     automargin=True)
    return fig


def figura_mensal_anos(hist: pd.DataFrame) -> tuple[go.Figure, list[int], list[str]]:
    """Gráfico mensal único: meses + marcador de consolidado anual (sem linha).

    Cada combinação ano/submercado gera duas traces Plotly:
      1. linha de janeiro a dezembro;
      2. apenas um marcador em x=13.3, representando a média anual dos
         preços horários disponíveis (inclusive ano ainda em andamento).
    Os metadados iguais permitem filtrar ambas pelas legendas de ano/sub.
    """
    dados = historico_mensal_pld(hist)
    dados['ano'] = dados['mes_dt'].dt.year
    dados['mes'] = dados['mes_dt'].dt.month
    medias = dados[['ano', 'mes', 'submercado', 'pld']]
    anuais = agregar_anual(hist).set_index('ano').stack()
    anos = sorted(int(a) for a in medias['ano'].unique())
    meses = list(range(1, 13))
    posicao_anual = 13.3
    nomes_meses = [MESES_PT[m].capitalize() for m in meses]
    tabela = medias.set_index(['ano', 'mes', 'submercado'])['pld']
    fig = go.Figure()
    paleta_extra = ['#1B857B', '#6D5AB6', '#BD5384', '#8B6B35', '#5A8DA8']
    cores_ano = {}
    ano_recente = max(anos)
    anos_iniciais = {ano_recente, ano_recente - 1}

    for i, ano in enumerate(anos):
        cor = CORES_ANOS.get(ano, paleta_extra[i % len(paleta_extra)])
        cores_ano[ano] = cor
        for sub in ORDEM:
            valores = [tabela.get((ano, mes, sub), float('nan')) for mes in meses]
            visivel = sub == 'SE/CO' and ano in anos_iniciais
            meta_base = {'ano': str(ano), 'sub': sub}
            fig.add_trace(go.Scatter(
                x=meses, y=valores, name=str(ano),
                mode='lines+markers', visible=visivel,
                meta={**meta_base, 'parte': 'mensal'}, showlegend=False,
                line={'color': cor, 'width': 3 if ano == ano_recente else 2.25,
                      'dash': ESTILOS_SUB[sub], 'shape': 'spline', 'smoothing': .65},
                marker={'color': cor, 'size': 7 if ano == ano_recente else 5},
                hovertemplate=(f'<b>{ano} · {sub}</b><br>Mês: %{{x}}'
                               '<br>PLD médio mensal: %{y:.2f} R$/MWh<extra></extra>'),
            ))
            media_ano = anuais.get((ano, sub), float('nan'))
            # Esta trace não contém linhas: Dez e Ano permanecem desconectados.
            fig.add_trace(go.Scatter(
                x=[posicao_anual], y=[media_ano], name=str(ano),
                mode='markers', visible=visivel,
                meta={**meta_base, 'parte': 'anual'}, showlegend=False,
                marker={'color': cor, 'size': 12, 'symbol': 'diamond',
                        'line': {'color': 'white', 'width': 1.3}},
                hovertemplate=(f'<b>{ano} · {sub}</b><br>Consolidado anual'
                               '<br>PLD médio: %{y:.2f} R$/MWh<extra></extra>'),
            ))
    configurar_layout(fig, 'Mês / Ano', y_title='Preço (R$/MWh)')
    fig.update_layout(height=520, hovermode='closest',
                      margin={'l': 170, 'r': 34, 't': 18, 'b': 78}, showlegend=False)
    # Reforça o rótulo no mensal, que tem filtros e layout próprios.
    fig.update_yaxes(title_text='Preço (R$/MWh)',
                     title_font=dict(size=15, color='#263142'), title_standoff=24,
                     automargin=True)
    fig.update_xaxes(type='linear', tickmode='array', tickvals=meses + [posicao_anual],
                     ticktext=nomes_meses + ['Ano'], range=[.7, 13.8], tickangle=0)
    return fig, anos, [cores_ano[a] for a in anos]


def painel_mensal_html(hist: pd.DataFrame, ultima_br: str) -> str:
    """Dois controles visuais: submercados por traçado, anos por cor."""
    fig, anos, cores = figura_mensal_anos(hist)
    plot_id = 'plot-pld-mensal'
    grafo = fig.to_html(full_html=False, include_plotlyjs=False, div_id=plot_id,
                        config={'responsive': True, 'displaylogo': False})
    filtro = []
    for sm in ORDEM:
        selecionado = (sm == 'SE/CO')
        estilo = ESTILOS_SUB[sm]
        classe = 'filtro-sub selecionado' if selecionado else 'filtro-sub'
        pressionado = 'true' if selecionado else 'false'
        nome = {'N': 'Norte', 'NE': 'Nordeste'}.get(sm, sm)
        filtro.append(
            f'<button type="button" class="{classe}" '
            f'data-sub="{sm}" aria-pressed="{pressionado}">'
            f'<span class="marcador-sub estilo-{estilo}" aria-hidden="true"></span>'
            f'{nome}</button>'
        )
    ano_mais_recente = max(anos)
    anos_iniciais = {ano_mais_recente, ano_mais_recente - 1}
    legendas = []
    for a, cor in zip(anos, cores):
        inicial_ativo = a in anos_iniciais
        pressionado_ano = 'true' if inicial_ativo else 'false'
        legendas.append(
            f'<button type="button" class="filtro-ano" data-ano="{a}" aria-pressed="{pressionado_ano}">'
            f'<span class="indicador-ano" style="--cor-ano:{cor}" aria-hidden="true"></span>{a}</button>'
        )
    return (
        '<section class="painel">'
        '<div class="barra-titulo">PLD — Mensal</div>'
        f'<div class="subtitulo">PLD médio mensal de janeiro a dezembro; histórico fornecido até nov/2026 e meses posteriores da base horária. '
        f'Todos os anos do histórico, até {ultima_br}.</div>'
        '<div class="filtro-mensal" role="group" aria-label="Selecionar submercados">'
        '<span class="nome-filtro">Submercados:</span>'
        + ''.join(filtro) + '</div>'
        + grafo +
        '<div class="legenda-anos" role="group" aria-label="Selecionar anos">'
        '<span class="nome-filtro">Anos:</span>'
        + ''.join(legendas) + '</div>'
        f'<footer class="fonte-dados">Fonte: CCEE &nbsp;|&nbsp; Dados disponíveis até: {ultima_br}</footer>'
        '</section>'
    )


def legenda_html(plot_id: str) -> str:
    from html import escape
    partes = [f'<div class="legenda-externa" role="group" aria-label="Séries do gráfico {escape(plot_id)}">']
    for i, sub in enumerate(ORDEM):
        partes.append(
            f'<button type="button" class="legenda-item" data-plot="{plot_id}" data-indice="{i}" aria-pressed="true">'
            f'<span class="legenda-linha" style="--cor-serie:{CORES[sub]}"></span>{escape(sub)}</button>'
        )
    partes.append('</div>')
    return ''.join(partes)


def _horarios_por_dia(hist: pd.DataFrame) -> dict[str, list[list[float | None]]]:
    mapa = {}
    for dia, bloco in hist.groupby('data', sort=True):
        tabela = bloco.pivot(index='hora', columns='submercado', values='pld').reindex(index=range(24), columns=ORDEM)
        por_sub = []
        for sm in ORDEM:
            serie = pd.to_numeric(tabela[sm], errors='coerce')
            por_sub.append([None if pd.isna(v) else float(v) for v in serie])
        mapa[pd.Timestamp(dia).strftime('%Y-%m-%d')] = por_sub
    return mapa


def dados_resumo_interativo(hist: pd.DataFrame) -> dict:
    """Agregações verdadeiras por submercado. Sem inferir registros faltantes."""
    from collections import OrderedDict

    def montar(df, eixo, label):
        tabela = df.groupby([eixo, 'submercado'], sort=True)['pld'].mean().unstack('submercado')
        tabela = tabela.reindex(columns=ORDEM).sort_index()
        result = OrderedDict()
        for chave, linha in tabela.iterrows():
            k = pd.Timestamp(chave).strftime('%Y-%m-%d') if eixo in {'data', 'inicio_semana', 'mes_dt'} else str(chave)
            valores = [round(float(v), 4) if pd.notna(v) else None for v in linha]
            result[k] = {'label': label(chave), 'valores': valores}
        return result

    dias = montar(hist, 'data', lambda v: pd.Timestamp(v).strftime('%d/%m/%Y'))
    df_sem = hist.assign(inicio_semana=inicio_semana_operativa(hist['data']))
    semanas = montar(df_sem, 'inicio_semana', lambda v: (
        f'{codigo_semana(pd.Timestamp(v))} · {pd.Timestamp(v).strftime("%d/%m/%Y")} a '
        f'{(pd.Timestamp(v) + pd.Timedelta(days=6)).strftime("%d/%m/%Y")}'))
    df_mes = hist.assign(mes_dt=hist['data'].dt.to_period('M').dt.to_timestamp())
    meses = montar(historico_mensal_pld(hist), 'mes_dt', lambda v: f'{MESES_PT[pd.Timestamp(v).month].upper()}/{pd.Timestamp(v).year}')
    anos = {str(int(r['ano'])): {'label': str(int(r['ano'])),
            'valores': [round(float(r[s]), 4) if pd.notna(r[s]) else None for s in ORDEM]}
            for _, r in agregar_anual(hist).iterrows()}

    extremos = hist.groupby(['data', 'submercado'])['pld'].agg(['max', 'min']).reset_index()
    extremos_map = {}
    for dia, bloco in extremos.groupby('data'):
        mapa = bloco.set_index('submercado')
        extremos_map[pd.Timestamp(dia).strftime('%Y-%m-%d')] = [
            {'max': round(float(mapa.loc[sub, 'max']), 4),
             'min': round(float(mapa.loc[sub, 'min']), 4)} if sub in mapa.index else None
            for sub in ORDEM
        ]
    return {'dia': dias, 'semana': semanas, 'mes': meses, 'ano': anos, 'extremos': extremos_map}


def tabela_resumo_html(hist: pd.DataFrame) -> str:
    """Quatro cards com períodos e comparações independentes; dados embutidos no HTML."""
    import json as _json
    from html import escape
    dados = dados_resumo_interativo(hist)
    metadados = [
        ('dia', 'PLD Horário', 'Dia selecionado', 'Comparar com o dia'),
        ('semana', 'PLD Semana', 'Semana selecionada', 'Comparar com a semana'),
        ('mes', 'PLD Mês', 'Mês selecionado', 'Comparar com o mês'),
        ('ano', 'PLD Ano', 'Ano selecionado', 'Comparar com o ano'),
    ]
    cards = []
    for chave, titulo, texto_atual, texto_ref in metadados:
        lista = list(dados[chave])
        atual = lista[-1]
        anterior = lista[-2] if len(lista) >= 2 else ''
        if chave == 'dia':
            controle_atual = (f'<input type="date" class="pld-periodo" aria-label="Dia selecionado" '
                              f'value="{atual}" min="{lista[0]}" max="{atual}">')
            controle_ref = (f'<input type="date" class="pld-comparacao" aria-label="Dia de comparação" '
                            f'value="{anterior}" min="{lista[0]}" max="{atual}">')
        else:
            opts = ''.join(
                f'<option value="{escape(k)}" {"selected" if k == atual else ""}>'
                f'{escape(dados[chave][k]["label"])}</option>' for k in reversed(lista))
            controle_atual = f'<select class="pld-periodo" aria-label="{texto_atual}">{opts}</select>'
            opts_ref = ''.join(
                f'<option value="{escape(k)}" {"selected" if k == anterior else ""}>'
                f'{escape(dados[chave][k]["label"])}</option>' for k in reversed(lista[:-1]))
            controle_ref = f'<select class="pld-comparacao" aria-label="{texto_ref}">{opts_ref}</select>'
        itens = ''.join(
            f'<div class="pld-sub-item" data-sub="{sub}">'
            f'<div class="pld-sub-nome">{escape(nome)}</div>'
            '<div class="pld-sub-preco" data-campo="preco">—</div>'
            '<div class="pld-sub-extremos" data-campo="extremos"></div>'
            '<div class="pld-sub-referencia" data-campo="referencia">—</div>'
            '<div class="pld-sub-delta" data-campo="delta">Δ —</div>'
            '</div>'
            for sub, nome in zip(ORDEM, ['SE/CO', 'SUL', 'NE', 'Norte']))
        cards.append(
            f'<article class="pld-card-interativo" data-periodo="{chave}">'
            f'<div class="pld-card-titulo">{titulo}</div>'
            '<div class="pld-controles">'
            f'<label>{texto_atual}{controle_atual}</label>'
            f'<label>{texto_ref}{controle_ref}</label>'
            '</div>'
            '<div class="pld-cabecalho-valores">'
            '<span>Preço médio <span class="pld-unidade">(R$/MWh)</span></span>'
            '<span class="pld-base-legenda">Valor principal = média</span>'
            '</div>'
            '<div class="pld-grade-sub">' + itens + '</div>'
            '<div class="pld-card-status" role="status"></div>'
            '</article>'
        )
    # JSON em script não executável para manter o mesmo arquivo HTML autocontido.
    json_data = _json.dumps(dados, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    return (
        '<section class="painel"><div class="barra-titulo">PLD — Resumo</div>'
        '<div class="quadro-resumo">'
        '<div class="cards-resumo">' + ''.join(cards) + '</div>'
        '<p class="pld-nota-media">Valores em preto: <strong>média do período selecionado</strong>. '
        'No PLD Horário, o valor principal é a média diária dos preços horários; '
        'máximo e mínimo são do dia escolhido. Δ = preço selecionado − preço de comparação. '
        'Variação relativa indicada em %.</p>'
        '</div></section>'
        f'<script type="application/json" id="dados-resumo-pld">{json_data}</script>'
    )


CSS_RESUMO_PLD = r'''
/* Cards de comparação PLD */
.cards-resumo{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;align-items:stretch}
.pld-card-interativo{min-width:0;background:#f8fafb;border:1px solid #dce6e9;border-radius:14px;padding:14px;box-shadow:0 1px 4px rgba(17,53,64,.04)}
.pld-card-titulo{font-size:15px;font-weight:700;color:#007E80;margin-bottom:12px}
.pld-controles{display:grid;grid-template-columns:minmax(0,1fr);gap:9px;margin-bottom:15px}
.pld-controles label{min-width:0;display:flex;flex-direction:column;gap:5px;font-size:10.5px;font-weight:700;color:#667085}
.pld-controles input,.pld-controles select{min-width:0;width:100%;border:1px solid #cad7e1;border-radius:7px;background:#fff;color:#263142;font:inherit;font-size:12px;font-weight:500;padding:7px 8px;height:34px;outline-color:#007e80}
.pld-cabecalho-valores{display:flex;gap:7px;align-items:center;flex-wrap:wrap;justify-content:space-between;font-size:11px;font-weight:700;color:#223647;margin:5px 0 9px}
.pld-unidade{color:#65758b;font-weight:400}
.pld-base-legenda{font-size:9px;font-weight:400;color:#667085}
.pld-grade-sub{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.pld-sub-item{min-width:0;background:#fff;border:1px solid #e4eaf0;border-radius:10px;padding:9px 8px;display:flex;flex-direction:column;gap:5px}
.pld-sub-nome{font-size:10.5px;color:#667085;font-weight:700}
.pld-sub-preco{color:#111827;font-size:19px;font-weight:700;white-space:nowrap;font-variant-numeric:tabular-nums}
.pld-sub-extremos{display:grid;gap:2px;color:#667085;font-size:9.5px;font-variant-numeric:tabular-nums}
.pld-sub-referencia{color:#5f6f81;font-size:9.5px;line-height:1.35;font-variant-numeric:tabular-nums}
.pld-sub-delta{font-size:10px;font-weight:700;line-height:1.45;font-variant-numeric:tabular-nums;white-space:normal}
.pld-sub-delta.positivo{color:#008f80}.pld-sub-delta.negativo{color:#d83a45}
.pld-card-status{font-size:10px;color:#697586;padding-top:8px;min-height:17px}
.pld-nota-media{font-size:11px;color:#667085;line-height:1.5;margin:14px 4px 2px}
@media(max-width:1300px){.cards-resumo{grid-template-columns:repeat(2,minmax(0,1fr))}.pld-controles{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:700px){.cards-resumo{grid-template-columns:1fr}.pld-controles{grid-template-columns:1fr}}
'''

JS_RESUMO_PLD = r'''
(function(){
  const dataset = document.getElementById('dados-resumo-pld');
  if (!dataset) return;
  const historicos = JSON.parse(dataset.textContent);
  const nomes = ['SE/CO','SUL','NE','N'];
  const dataBR = value => value ? value.split('-').reverse().join('/') : '—';
  const dinheiro = value => Number.isFinite(value) ? value.toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2}) : '—';
  const sinal = value => value > 0 ? '+' : (value < 0 ? '−' : '');
  const COR_PLD = value => value >= 1611.04 ? '#990D1B' : value > 785.27 ? '#e03131' : Math.abs(value-57.31)<0.005 ? '#3aae78' : '#1b2634';
  const chaves = tipo => Object.keys(historicos[tipo]);
  function controlarComparacoes(card){
    const tipo=card.dataset.periodo;
    const atual=card.querySelector('.pld-periodo').value;
    const comparacao=card.querySelector('.pld-comparacao');
    const validos=chaves(tipo).filter(k=>k<atual);
    if(tipo==='dia'){
      comparacao.max=validos.length ? validos[validos.length-1] : atual;
      // A referência nunca é posterior nem igual à data atual.
      if(!validos.includes(comparacao.value)) comparacao.value=validos.at(-1)||'';
    }else{
      const escolhido=comparacao.value;
      comparacao.replaceChildren();
      validos.reverse().forEach(k=>{
        const option=document.createElement('option'); option.value=k;
        option.textContent=historicos[tipo][k].label;
        comparacao.appendChild(option);
      });
      if(validos.includes(escolhido)) comparacao.value=escolhido;
    }
    comparacao.disabled=validos.length===0;
  }
  function atualizar(card){
    const tipo=card.dataset.periodo;
    const atual=card.querySelector('.pld-periodo').value;
    const ref=card.querySelector('.pld-comparacao').value;
    const dados=historicos[tipo][atual];
    const anterior=historicos[tipo][ref];
    const extras=tipo==='dia' ? historicos.extremos[atual] : null;
    const valido=!!(dados && anterior && ref < atual);
    card.querySelectorAll('.pld-sub-item').forEach((item,i)=>{
      const campo=campo=>item.querySelector('[data-campo="'+campo+'"]');
      const v=dados?.valores?.[i];
      const r=anterior?.valores?.[i];
      const preco=campo('preco');
      preco.textContent=v==null?'—':dinheiro(v);
      campo('referencia').textContent=r==null?'Referência: —':'Referência: '+dinheiro(r)+' R$/MWh';
      const extra=campo('extremos');
      extra.replaceChildren();
      const minmax=extras?.[i];
      if(minmax){
        [['Máx.',minmax.max],['Mín.',minmax.min]].forEach(([nome,valor])=>{
          const el=document.createElement('span');el.style.color=COR_PLD(valor);
          el.textContent=nome+' '+dinheiro(valor);extra.appendChild(el);
        });
      }
      const campoDelta=campo('delta');
      campoDelta.classList.remove('positivo','negativo');
      if(!valido || v==null || r==null){campoDelta.textContent='Δ —';return;}
      const delta=v-r;
      const percentual=r!==0?100*delta/r:null;
      campoDelta.textContent='Δ '+sinal(delta)+dinheiro(Math.abs(delta))+' R$/MWh'+
        (percentual===null?'':' ('+sinal(percentual)+dinheiro(Math.abs(percentual))+' %)');
      campoDelta.classList.add(delta>=0?'positivo':'negativo');
    });
    card.querySelector('.pld-card-status').textContent=tipo==='dia' ?
      ('Dia: '+dataBR(atual)+(valido?' · Comparação: '+dataBR(ref):' · Escolha uma data anterior válida')) :
      ('Período: '+(dados?.label||'—')+(valido?'':' · Sem referência anterior válida'));
  }
  document.querySelectorAll('.pld-card-interativo').forEach(card=>{
    const atual=card.querySelector('.pld-periodo');
    const comparacao=card.querySelector('.pld-comparacao');
    controlarComparacoes(card);
    atualizar(card);
    atual.addEventListener('change',()=>{controlarComparacoes(card);atualizar(card);});
    comparacao.addEventListener('change',()=>atualizar(card));
  });
  // Integração: altura da área PLD quando os filtros mudam no iframe.
  if(window.parent!==window){
    document.querySelectorAll('.pld-controles input,.pld-controles select').forEach(e=>e.addEventListener('change',()=>{
      window.parent.postMessage({tipo:'altura-painel-ons',id:'pld',altura:document.querySelector('main').offsetHeight+12},'*');
    }));
  }
})();
'''

def pagina_pld(hist: pd.DataFrame) -> str:
    from html import escape
    hist = hist[hist['submercado'].isin(ORDEM)].copy()
    if hist.empty:
        raise ValueError('PLD: nenhum registro válido')
    hist['data'] = pd.to_datetime(hist['data'])
    hist = hist.sort_values(['data', 'hora', 'submercado']).drop_duplicates(['data', 'hora', 'submercado'], keep='last')
    ultima = pd.Timestamp(hist['data'].max()).normalize()
    ultima_br = ultima.strftime('%d/%m/%Y')
    primeira = pd.Timestamp(hist['data'].min()).normalize()
    hoje = pd.Timestamp(datetime.now(ZoneInfo('America/Sao_Paulo')).date())
    dias_atraso = int((hoje - ultima).days)
    aviso_defasagem = ''
    if dias_atraso > 2:
        aviso_defasagem = (
            f'<div class="aviso-atraso">Atenção: PLD com última referência em {ultima_br}. '
            f'Última atualização com novos preços ainda não foi confirmada.</div>'
        )

    anual = agregar_anual(hist)
    semanal = agregar_semanal(hist)
    diario = agregar_diario(hist)
    horario = agregar_horario(hist, ultima)
    # Cards PLD usam os dados reais agregados para cada período selecionável

    configs = [
        ('PLD — Anual', f'PLD médio anual ponderado pelas horas dos meses disponíveis (anos inicial e atual parciais) — até {ultima_br}', criar_figura(anual, 'ano', 'Ano', 'ano', y_title='Preço (R$/MWh)')),
        ('PLD — Mensal', '', None),
        ('PLD — Semanal', f'Média semanal da base horária (sábado a sexta); histórico mensal anterior não desagregado — até {ultima_br}', criar_figura(semanal, 'label', 'Semana', 'semana', y_title='Preço (R$/MWh)')),
        ('PLD — Diário', f'Média diária da base horária; histórico mensal anterior não desagregado — até {ultima_br}', criar_figura(diario, 'label', 'Dia', 'dia', y_title='Preço (R$/MWh)')),
        ('PLD — Horário', 'Curva horária por data selecionada', criar_figura(horario, 'hora', 'Hora', 'hora', y_title='Preço (R$/MWh)')),
    ]

    blocos = [tabela_resumo_html(hist)]
    periodos_graficos = {0: [str(a) for a in anual['ano']], 2: semanal['inicio_semana'].dt.strftime('%Y-%m-%d').tolist(), 3: diario['data'].dt.strftime('%Y-%m-%d').tolist()}
    for i, (titulo, subtitulo, figura) in enumerate(configs):
        if titulo == 'PLD — Mensal':
            blocos.append(painel_mensal_html(hist, ultima_br))
            continue
        pid = f'plot-pld-{i}'
        grafico = figura.to_html(full_html=False, include_plotlyjs=False, div_id=pid, config={'responsive': True, 'displaylogo': False})
        controle_data = ''
        if i in periodos_graficos:
            chaves = periodos_graficos[i]
            if i == 0:
                de = ''.join(f'<option value="{k}">{k}</option>' for k in chaves)
                ate = ''.join(f'<option value="{k}" {"selected" if k == chaves[-1] else ""}>{k}</option>' for k in chaves)
                campos = f'<label>De: <select class="periodo-de">{de}</select></label><label>Até: <select class="periodo-ate">{ate}</select></label>'
            else:
                campos = (f'<label>De: <input class="periodo-de" type="date" value="{chaves[0]}" min="{chaves[0]}" max="{chaves[-1]}"></label>'
                          f'<label>Até: <input class="periodo-ate" type="date" value="{chaves[-1]}" min="{chaves[0]}" max="{chaves[-1]}"></label>')
            controle_data = (f'<div class="controle-data filtro-periodo" data-plot="{pid}" '
                             f'data-chaves="{escape(json.dumps(chaves), quote=True)}">{campos}'
                             '<button type="button" class="periodo-reset">Todo o histórico</button><span role="status"></span></div>')
        if titulo == 'PLD — Horário':
            controle_data = (
                '<div class="controle-data">'
                '<label for="data-pld">Data do PLD horário:</label>'
                f'<input type="date" id="data-pld" value="{ultima.strftime("%Y-%m-%d")}" min="{primeira.strftime("%Y-%m-%d")}" max="{ultima.strftime("%Y-%m-%d")}" />'
                f'<span id="status-data-pld" role="status">{ultima_br}</span>'
                '</div>'
            )
        blocos.append(
            f'<section class="painel">'
            f'<div class="barra-titulo">{escape(titulo)}</div>'
            f'<div class="subtitulo">{escape(subtitulo)}</div>'
            f'{controle_data}{grafico}{legenda_html(pid)}'
            f'<footer class="fonte-dados">Fonte: CCEE &nbsp;|&nbsp; Dados disponíveis até: {ultima_br}</footer>'
            f'</section>'
        )

    mensal_spread = historico_mensal_pld(hist).pivot(index='mes_dt', columns='submercado', values='pld').reindex(columns=ORDEM)
    dados_spread = [[d.strftime('%Y-%m'), *[float(v) if pd.notna(v) else None for v in r]] for d, r in mensal_spread.iterrows()]
    dados_spread_js = json.dumps(dados_spread, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    opcoes = ''.join(f'<option value="{i}" {"selected" if i == 0 else ""}>{s}</option>' for i,s in enumerate(ORDEM))
    opcoes2 = ''.join(f'<option value="{i}" {"selected" if i == 3 else ""}>{s}</option>' for i,s in enumerate(ORDEM))
    blocos.append(f'''<section class="painel"><div class="barra-titulo">Descolamento histórico de PLD entre submercados</div>
      <div class="subtitulo">Submercado 1 − Submercado 2, com sinal.</div>
      <div class="controle-data"><label>Submercado 1 <select id="hist-sub1">{opcoes}</select></label> −
      <label>Submercado 2 <select id="hist-sub2">{opcoes2}</select></label>
      <label>De <input id="hist-de" type="month" value="{dados_spread[0][0]}" min="{dados_spread[0][0]}" max="{dados_spread[-1][0]}"></label>
      <label>Até <input id="hist-ate" type="month" value="{dados_spread[-1][0]}" min="{dados_spread[0][0]}" max="{dados_spread[-1][0]}"></label>
      <button type="button" id="hist-export" class="hist-export">↓ Exportar Excel (.xlsx)</button></div>
      <div id="hist-status" class="subtitulo" role="status"></div>
      <div class="hist-heading">Estatísticas do período selecionado — base anual</div><div id="hist-metricas" class="hist-cards"></div>
      <div class="hist-heading">Estatísticas por ano</div><div id="hist-anuais" class="hist-cards"></div>
      <div class="hist-heading">Descolamento mensal — evolução histórica</div><div id="hist-spread-chart"></div>
      <div class="hist-heading">PLD médio e descolamento consolidado por ano</div><div id="hist-precos-anuais"></div>
      <div class="hist-heading">Estatísticas de descolamento por ano</div><div id="hist-risco-anuais"></div>
      <div class="hist-heading">Percentis empíricos do descolamento (R$/MWh)</div>
      <div class="controle-data"><label>Intervalo de percentis <select id="hist-passo"><option value="1">1%</option><option value="5" selected>5%</option><option value="10">10%</option></select></label></div>
      <div class="spread-scroll" id="hist-percentis"></div>
      <footer class="fonte-dados">Período selecionado: estatísticas dos descolamentos consolidados por ano, com o mesmo peso para cada ano (inclusive anos parciais). Cada ano: estatísticas dos descolamentos mensais pareados dentro do intervalo selecionado. Consolidado anual: média simples dos meses selecionados e válidos. CVaR 95%: média dos maiores 5% com ponderação fracionária; EVaR 95%: risco entrópico de cauda superior. Anos com menos de 12 meses são identificados. Fonte: planilha fornecida + base PLD.</footer></section>''')
    dados_horarios_js = json.dumps(_horarios_por_dia(hist), ensure_ascii=False, separators=(',', ':'))
    return f'''<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PLD — Acompanhamento de mercado</title>
<script src="https://cdn.plot.ly/plotly-{get_plotlyjs_version()}.min.js"></script>
<style>
  * {{box-sizing:border-box}}
  body {{margin:0;background:#fff;color:#263142;font-family:{FONTE}}}
  .area {{display:grid;grid-template-columns:minmax(0,1fr);gap:16px;padding:0 12px 20px}}
  .aviso-atraso {{padding:11px 16px;border:1px solid #e9cf95;border-radius:10px;background:#fffaf0;color:#855200;font-size:13px}}
  .painel {{min-width:0;background:#fff;border:1px solid #e1e7ef;border-radius:14px;overflow:hidden;display:flex;flex-direction:column}}
  .barra-titulo {{width:100%;background:{COR_VALE};color:#fff;font-weight:700;text-align:center;padding:12px 16px;font-size:18px;border-radius:14px 14px 0 0}}
  .subtitulo {{padding:12px 18px 0;text-align:center;color:#667085;font-size:12px;line-height:1.6}}
  .quadro-resumo {{padding:22px 22px 18px}}
  .cards-resumo {{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}}
  .grupo-cards-direita {{grid-column:2 / -1;min-width:0;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;align-items:start}}
  .grupo-cards-direita > .nota-semana-larga {{grid-column:1 / 4;grid-row:2;align-self:start}}
  .nota-semana-texto {{white-space:nowrap;font-size:10px}}
  .card-resumo {{min-width:0;background:#f9fbfd;border:1px solid #dde6ee;border-radius:13px;padding:15px;box-shadow:0 1px 2px rgba(16,24,40,.035)}}
  .titulo-card-resumo {{font-size:15px;font-weight:700;color:#163f49;margin-bottom:12px}}
  .grade-resumo {{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}}
  .item-resumo {{min-width:0;display:flex;flex-direction:column;gap:5px;padding:10px 9px;background:#fff;border:1px solid #ebeff3;border-radius:9px}}
  .rotulo-resumo {{font-size:11px;font-weight:700;color:#667085}}
  .valor-resumo {{font-size:18px;font-weight:700;color:#123044;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums}}
  .nota-resumo {{font-size:12px;color:#667085;line-height:1.7;margin-top:16px;text-align:left}}
  @media(max-width:1150px) {{
    .cards-resumo {{grid-template-columns:1fr}}
    .grupo-cards-direita {{grid-column:1 / -1;grid-template-columns:repeat(2,minmax(0,1fr))}}
    .grupo-cards-direita > .nota-semana-larga {{grid-column:1 / -1;grid-row:auto}}
    .nota-semana-texto {{white-space:normal}}
    .grade-nota-referencias {{grid-template-columns:repeat(2,minmax(0,1fr)) !important}}
    .referencias-mes-ano {{grid-column:2 !important;padding-left:10px !important}}
  }}
  @media(max-width:640px) {{
    .quadro-resumo {{padding:14px}}
    .grupo-cards-direita {{grid-template-columns:1fr}}
    .grupo-cards-direita > .nota-semana-larga > div:last-child {{grid-template-columns:1fr !important}}
    .referencias-mes-ano {{grid-column:1 !important;padding-left:0 !important}}
  }}
  .js-plotly-plot {{width:100%!important}}
  .legenda-externa {{display:flex;justify-content:center;align-items:center;flex-wrap:wrap;gap:10px 18px;padding:4px 16px 15px;min-height:40px}}
  .legenda-item {{border:1px solid #e0e6ee;border-radius:8px;background:#fff;color:#263142;font:inherit;font-size:12px;display:inline-flex;align-items:center;justify-content:center;gap:9px;padding:7px 12px;min-width:92px;cursor:pointer;white-space:nowrap}}
  .legenda-item[aria-pressed="false"] {{opacity:.38}}
  .legenda-linha {{height:0;width:28px;border-top:3px solid var(--cor-serie);display:inline-block;position:relative}}
  .legenda-linha:after {{content:"";position:absolute;left:10px;top:-5px;width:7px;height:7px;background:var(--cor-serie);border-radius:50%}}
  .filtro-mensal {{display:flex;align-items:center;justify-content:flex-start;flex-wrap:wrap;gap:9px;padding:17px 20px 0}}
  .nome-filtro {{font-size:12px;font-weight:700;color:#344054;margin-right:4px}}
  .filtro-sub {{display:inline-flex;align-items:center;gap:8px;border:1px solid #d5dde6;background:white;color:#344054;padding:7px 13px;border-radius:999px;cursor:pointer;font:inherit;font-size:12px;font-weight:600;white-space:nowrap;transition:all .18s ease}}
  .filtro-sub:hover {{border-color:#95a9ba}}
  .filtro-sub[aria-pressed="false"] {{opacity:.53;background:#f7f9fb}}
  .filtro-sub[aria-pressed="true"] {{border-color:#92bebc;background:#edf8f7}}
  .marcador-sub {{display:inline-block;width:28px;height:0;flex:0 0 28px;border-top:3px solid #526a80}}
  .marcador-sub.estilo-dash {{border-top-style:dashed}}
  .marcador-sub.estilo-dot {{border-top-style:dotted;border-top-width:4px}}
  .marcador-sub.estilo-dashdot {{height:3px;border:0;background:repeating-linear-gradient(90deg,#526a80 0 11px,transparent 11px 15px,#526a80 15px 18px,transparent 18px 23px)}}
  .legenda-anos {{display:flex;align-items:center;flex-wrap:wrap;gap:8px 10px;padding:8px 18px 2px}}
  .filtro-ano {{border:1px solid #d5dde6;border-radius:999px;background:#fff;color:#263142;font:inherit;font-size:12px;font-weight:600;display:inline-flex;align-items:center;gap:8px;padding:5px 11px;cursor:pointer;white-space:nowrap;transition:all .18s ease}}
  .filtro-ano:hover {{border-color:#aebfd1;box-shadow:0 1px 2px rgba(16,24,40,.06)}}
  .filtro-ano[aria-pressed="false"] {{opacity:.48;background:#f7f9fb}}
  .filtro-ano[aria-pressed="true"] {{border-color:#a9c1d6}}
  .indicador-ano {{display:inline-block;width:25px;height:0;border-top:3px solid var(--cor-ano);border-radius:999px;position:relative;flex:0 0 25px}}
  .indicador-ano:after {{content:"";position:absolute;left:9px;top:-6px;width:8px;height:8px;border-radius:50%;background:var(--cor-ano)}}
  .controle-data {{display:flex;gap:12px;flex-wrap:wrap;align-items:center;justify-content:center;padding:16px 12px 0;font-size:13px}}
  #data-pld {{font:inherit;color:#263142;padding:8px 10px;border:1px solid #c6d0dc;border-radius:8px}}
  #status-data-pld {{color:#667085}}
  .controle-data input,.controle-data select,.controle-data button {{font:inherit;border:1px solid #c6d0dc;border-radius:7px;padding:7px;color:#263142;background:#fff}}
  .hist-heading {{font-size:15px;font-weight:700;color:#163f49;padding:18px 20px 4px;text-align:center}}
  .hist-cards {{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;padding:12px 20px}}
  .hist-stat-card {{border:1px solid #dde6ee;border-radius:12px;padding:12px;background:#f9fbfd;min-width:0}}
  .hist-stat-card h3 {{font-size:17px;color:#176768;margin:0 0 8px}}
  .hist-stat-card table {{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}}
  .hist-stat-card td {{padding:5px 3px;border-bottom:1px solid #e5ebef}}
  .hist-stat-card td:last-child {{text-align:right;font-weight:600}}
  .hist-stat-card small {{display:block;color:#667085;margin-top:8px}}
  #hist-export {{background:#007e80;color:white;border-color:#007e80;font-weight:700;cursor:pointer}}
  #hist-export:disabled {{opacity:.45;cursor:not-allowed}}
  .spread-scroll {{overflow:auto;padding:12px 20px}}
  .spread-scroll table {{border-collapse:collapse;width:100%;font-size:13px;text-align:right;font-variant-numeric:tabular-nums}}
  .spread-scroll th,.spread-scroll td {{padding:8px;border-bottom:1px solid #e1e7ef;white-space:nowrap}}
  .spread-scroll th {{background:#edf5f5;color:#285157}}
  .spread-scroll th:first-child,.spread-scroll td:first-child {{text-align:left}}
  .fonte-dados {{padding:7px 18px 18px;color:#667085;font-size:11px;line-height:1.5;margin-top:auto}}
  @media(max-width:750px) {{.area {{padding:0;gap:10px}} .painel {{border-radius:8px}} .quadro-resumo {{padding:12px 8px 14px}} .legenda-externa {{gap:7px}} .legenda-item {{min-width:76px;padding:7px 8px}} }}
  {CSS_RESUMO_PLD}
</style></head><body>
<main class="area">{aviso_defasagem}{''.join(blocos)}</main>
<script>
(function() {{
  document.querySelectorAll('.legenda-item').forEach(function(b) {{
    b.addEventListener('click', function() {{
      const plot = document.getElementById(b.dataset.plot);
      const idx = Number(b.dataset.indice);
      const ativo = b.getAttribute('aria-pressed') === 'true';
      b.setAttribute('aria-pressed', ativo ? 'false' : 'true');
      Plotly.restyle(plot, {{visible: ativo ? 'legendonly' : true}}, b.dataset.plot === 'plot-pld-4' ? [idx,idx+4] : [idx]);
    }});
  }});
  // Mensal: um gráfico; 4 submercados filtráveis e todas as séries anuais.
  const mensal = document.getElementById('plot-pld-mensal');
  if (mensal) {{
    const subAtivos = {{'SE/CO': true, 'SUL': false, 'NE': false, 'N': false}};
    const anosAtivos = {{}};
    const anoCorrente = {pd.Timestamp(hist['data'].max()).year};
    mensal.data.forEach(t => {{ anosAtivos[t.meta.ano] = [anoCorrente, anoCorrente - 1].includes(Number(t.meta.ano)); }});
    function atualizarFiltrosMensal() {{
      const vis = mensal.data.map(t => Boolean(subAtivos[t.meta.sub] && anosAtivos[t.meta.ano]));
      Plotly.restyle(mensal, {{visible: vis}}, mensal.data.map((_, i) => i));
    }}
    document.querySelectorAll('.filtro-sub').forEach(b => {{
      b.addEventListener('click', () => {{
        const nome = b.dataset.sub;
        const ativo = !subAtivos[nome];
        if (!ativo && Object.values(subAtivos).filter(Boolean).length === 1) return;
        subAtivos[nome] = ativo;
        b.setAttribute('aria-pressed', String(ativo));
        b.classList.toggle('selecionado', ativo);
        atualizarFiltrosMensal();
      }});
    }});
    document.querySelectorAll('.filtro-ano').forEach(b => {{
      b.addEventListener('click', () => {{
        const ano = b.dataset.ano;
        anosAtivos[ano] = !anosAtivos[ano];
        b.setAttribute('aria-pressed', String(anosAtivos[ano]));
        atualizarFiltrosMensal();
      }});
    }});
  }}
  const historicoHorarios = {dados_horarios_js};
  const inputData = document.getElementById('data-pld');
  const status = document.getElementById('status-data-pld');
  const plotHorario = document.getElementById('plot-pld-4');
  function atualizarDia() {{
    const data = historicoHorarios[inputData.value];
    if(!data) {{
      status.textContent = 'Sem valores horários disponíveis nessa data';
      Plotly.restyle(plotHorario, {{y: [...Array.from({{length:4}},()=>Array(24).fill(null)),...Array.from({{length:4}},()=>[null])]}}, [0,1,2,3,4,5,6,7]);
      return;
    }}
    status.textContent = inputData.value.split('-').reverse().join('/');
    const medias = data.map(v=>[v.length===24 && v.every(Number.isFinite) ? v.reduce((a,b)=>a+b,0)/24 : null]);
    Plotly.restyle(plotHorario, {{y: [...data,...medias]}}, [0,1,2,3,4,5,6,7]);
  }}
  if (inputData) inputData.addEventListener('change', atualizarDia);

  document.querySelectorAll('.filtro-periodo').forEach(c=>{{
    const plot=document.getElementById(c.dataset.plot),keys=JSON.parse(c.dataset.chaves);
    const de=c.querySelector('.periodo-de'),ate=c.querySelector('.periodo-ate'),status=c.querySelector('[role=status]');
    const original=plot.data.map(t=>({{x:Array.from(t.x),y:Array.from(t.y)}}));
    function filtrar(){{
      if(!de.value||!ate.value||de.value>ate.value){{status.textContent='Período inválido';return;}}
      const indices=keys.map((k,i)=>k>=de.value&&k<=ate.value?i:-1).filter(i=>i>=0);
      const x=original.map(t=>indices.map(i=>t.x[i])),y=original.map(t=>indices.map(i=>t.y[i]));
      const passo=Math.max(1,Math.ceil(indices.length/14)),ticks=x[0].filter((_,i)=>i%passo===0);
      Plotly.restyle(plot,{{x,y}},[0,1,2,3]).then(()=>Plotly.relayout(plot,{{'xaxis.autorange':true,'yaxis.autorange':true,'xaxis.tickmode':'array','xaxis.tickvals':ticks,'xaxis.ticktext':ticks.map(String)}}));
      status.textContent=indices.length+' períodos';
    }}
    de.addEventListener('change',filtrar);ate.addEventListener('change',filtrar);
    c.querySelector('.periodo-reset').addEventListener('click',()=>{{de.value=keys[0];ate.value=keys.at(-1);filtrar();}});
  }});
  const histMensal={dados_spread_js};
  const hid=id=>document.getElementById(id);
  const fmtHist=v=>Number.isFinite(v)?v.toLocaleString('pt-BR',{{minimumFractionDigits:2,maximumFractionDigits:2}}):'—';
  function evarHist(x){{
    const hi=x.at(-1),lo=x[0],amp=hi-lo;if(!amp||x.filter(v=>v===hi).length/x.length>=.05)return hi;
    const z=x.map(v=>(v-hi)/amp),lim=-Math.log(.05);
    function aval(t){{let sw=0,sz=0;for(const v of z){{const w=Math.exp(t*v);sw+=w;sz+=w*v;}}
      const m=Math.log(sw/x.length);return [t*sz/sw-m-lim,(m+lim)/t];}}
    let a=0,b=1;while(aval(b)[0]<0&&b<1e12)b*=2;
    for(let i=0;i<80;i++){{const t=(a+b)/2;if(aval(t)[0]<0)a=t;else b=t;}}
    return Math.min(hi,hi+amp*aval((a+b)/2)[1]);
  }}

  const histNomes=["SE/CO","SUL","NE","N"];
  const histMetricas=['Média','CVaR 95%','EVaR 95%','Mínimo','Máximo'];
  // Os índices dos submercados são definidos no HTML/Python por ORDEM.
  function histNome(id){{return hid(id).selectedOptions[0].textContent;}}
  function histStats(valores){{
    const x=valores.filter(Number.isFinite).sort((a,b)=>a-b),n=x.length;
    if(!n)return {{n:0,stats:Array(5).fill(null),x}};
    const w=n/20,k=Math.floor(w),tail=(k?x.slice(-k).reduce((a,b)=>a+b,0):0)+(w-k)*(x[n-k-1]||0);
    return {{n,stats:[x.reduce((a,b)=>a+b,0)/n,tail/w,evarHist(x),x[0],x.at(-1)],x}};
  }}
  function histPercentil(x,p){{
    if(!x.length)return null;const h=(x.length-1)*p/100,l=Math.floor(h);
    return x[l]+(h-l)*(x[Math.min(l+1,x.length-1)]-x[l]);
  }}
  function histCor(v,x){{
    if(!Number.isFinite(v)||x[0]===x.at(-1))return '#f8fafc';
    const t=Math.max(0,Math.min(1,(v-x[0])/(x.at(-1)-x[0])));
    const a=t<=.5?[196,232,215]:[248,250,252],b=t<=.5?[248,250,252]:[246,198,198],f=t<=.5?2*t:2*t-1;
    return 'rgb('+a.map((c,i)=>Math.round(c+(b[i]-c)*f)).join(',')+')';
  }}
  function histEstado(){{
    const i=Number(hid('hist-sub1').value)+1,j=Number(hid('hist-sub2').value)+1;
    const de=hid('hist-de').value,ate=hid('hist-ate').value;
    const rows=histMensal.filter(r=>de&&ate&&de<=ate&&r[0]>=de&&r[0]<=ate&&Number.isFinite(r[i])&&Number.isFinite(r[j])).map(r=>({{mes:r[0],p1:r[i],p2:r[j],spread:r[i]-r[j]}}));
    const agrupados=new Map();
    for(const r of rows){{const ano=r.mes.slice(0,4);if(!agrupados.has(ano))agrupados.set(ano,[]);agrupados.get(ano).push(r);}}
    const media=(a,k)=>a.length?a.reduce((s,r)=>s+r[k],0)/a.length:null;
    const anuais=Array.from(agrupados,([ano,ms])=>({{ano,meses:ms,media1:media(ms,'p1'),media2:media(ms,'p2'),...histStats(ms.map(r=>r.spread))}}));
    // O resumo do período usa uma observação por ano, não uma por mês.
    const total={{ano:'Período (anual)',meses:rows,nMeses:rows.length,nParciais:anuais.filter(a=>a.n<12).length,media1:media(anuais,'media1'),media2:media(anuais,'media2'),...histStats(anuais.map(a=>a.stats[0]))}};
    const passo=Number(hid('hist-passo').value)||5;
    const percentis=Array.from({{length:100/passo+1}},(_,k)=>k*passo);
    return {{de,ate,sub1:histNome('hist-sub1'),sub2:histNome('hist-sub2'),rows,anuais,total,percentis}};
  }}
  function histCard(a,periodo){{
    const nota=periodo?a.n+' anos válidos · '+a.nMeses+' meses'+(a.nParciais?' · '+a.nParciais+' ano(s) parcial(is)':''):a.n+' / 12 meses'+(a.n<12?' · parcial':'');
    return '<article class="hist-stat-card"><h3>'+a.ano+'</h3><table><tbody>'+histMetricas.map((m,i)=>'<tr><td>'+m+'</td><td>'+fmtHist(a.stats[i])+'</td></tr>').join('')+'</tbody></table><small>'+nota+' · R$/MWh</small></article>';
  }}
  const histCores=['#007E80','#D97706','#DC2626','#2563EB','#64748B'];
  function histLayout(titulo,legend){{
    return {{height:440,margin:{{l:146,r:30,t:20,b:legend?105:65}},font:{{family:'Century Gothic, Arial'}},xaxis:{{type:'category',title:titulo,nticks:16,automargin:true}},yaxis:{{title:{{text:'Preço (R$/MWh)',standoff:16}},automargin:true,zeroline:true,zerolinecolor:'#94a3b8'}},showlegend:legend,legend:{{orientation:'h',y:-.20}},hovermode:'x unified'}};
  }}
  const histConfig={{responsive:true,displaylogo:false}};
  function histTrace(name,x,y,color,mode='lines+markers'){{
    return {{type:'scatter',mode,name,x,y,line:{{color,width:2.4,shape:'spline',smoothing:.65}},marker:{{color,size:6}},hovertemplate:'%{{y:.2f}} R$/MWh<extra>'+name+'</extra>'}};
  }}
  function renderHist(){{
    const st=histEstado(),n=st.rows.length,anos=st.anuais.map(a=>a.ano),cols=[st.total,...st.anuais];
    hid('hist-status').textContent=n?st.sub1+' − '+st.sub2+' · '+n+' meses válidos · '+anos.length+' anos · '+st.de+' a '+st.ate:'Sem observações válidas para o período';
    hid('hist-export').disabled=!n;
    hid('hist-metricas').innerHTML=histCard(st.total,true);
    hid('hist-anuais').innerHTML=st.anuais.map(a=>histCard(a,false)).join('');
    hid('hist-percentis').innerHTML='<table><thead><tr><th>Percentil</th>'+cols.map(a=>'<th>'+a.ano+'</th>').join('')+'</tr></thead><tbody>'+st.percentis.map(p=>'<tr><th>'+p+'%</th>'+cols.map(a=>{{const v=histPercentil(a.x,p);return '<td style="background:'+histCor(v,a.x)+'">'+fmtHist(v)+'</td>';}}).join('')+'</tr>').join('')+'</tbody></table>';
    Plotly.react('hist-spread-chart',[histTrace('Descolamento',st.rows.map(r=>r.mes),st.rows.map(r=>r.spread),histCores[0])],histLayout('Mês',false),histConfig);
    const px=[histTrace('PLD '+st.sub1,anos,st.anuais.map(a=>a.media1),histCores[3]),histTrace('PLD '+st.sub2,anos,st.anuais.map(a=>a.media2),histCores[1]),{{type:'bar',name:'Descolamento médio',x:anos,y:st.anuais.map(a=>a.stats[0]),marker:{{color:st.anuais.map(a=>a.stats[0]<0?'#DC2626':'#007E80')}},hovertemplate:'%{{y:.2f}} R$/MWh<extra>Descolamento médio</extra>'}}];
    Plotly.react('hist-precos-anuais',px,histLayout('Ano',true),histConfig);
    Plotly.react('hist-risco-anuais',histMetricas.map((m,i)=>histTrace(m,anos,st.anuais.map(a=>a.stats[i]),histCores[i])),histLayout('Ano',true),histConfig);
  }}

  function xmlE(x){{return String(x??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&apos;')}}
function xlCol(i){{let out='';for(let n=i;n>0;n=Math.floor((n-1)/26))out=String.fromCharCode(65+(n-1)%26)+out;return out}}
function xmlStr(r,c,v,style=0){{const ref=xlCol(c)+r;return `<c r="${{ref}}"${{style?` s="${{style}}"`:''}} t="inlineStr"><is><t>${{xmlE(v)}}</t></is></c>`}}
function xmlNum(r,c,v,style=0){{const ref=xlCol(c)+r;return Number.isFinite(v)?`<c r="${{ref}}"${{style?` s="${{style}}"`:''}}><v>${{v}}</v></c>`:''}}
function brazilNumber(value){{const text=String(value??'').trim();if(!text||text==='—')return null;const num=Number(text.replace(/\s/g,'').replace(/%$/,'').replace(/\./g,'').replace(',','.'));return Number.isFinite(num)?num:null}}
function uint16(out,v){{out.push(v&255,(v>>>8)&255)}}
function uint32(out,v){{out.push(v&255,(v>>>8)&255,(v>>>16)&255,(v>>>24)&255)}}
const CRC_XLSX=(()=>{{const t=[];for(let i=0;i<256;i++){{let c=i;for(let j=0;j<8;j++)c=c&1?0xedb88320^(c>>>1):c>>>1;t.push(c>>>0)}}return t}})();
function crcXlsx(bytes){{let c=0xffffffff;for(const b of bytes)c=CRC_XLSX[(c^b)&255]^(c>>>8);return(c^0xffffffff)>>>0}}
function zipXlsx(files){{
 const encoder=new TextEncoder(),local=[],central=[];let offset=0;
 for(const [name,content] of files){{
  const nb=encoder.encode(name),data=encoder.encode(content),crc=crcXlsx(data);
  const lh=[];uint32(lh,0x04034b50);uint16(lh,20);uint16(lh,0x0800);uint16(lh,0);uint16(lh,0);uint16(lh,0);uint32(lh,crc);uint32(lh,data.length);uint32(lh,data.length);uint16(lh,nb.length);uint16(lh,0);
  local.push(new Uint8Array(lh),nb,data);
  const ch=[];uint32(ch,0x02014b50);uint16(ch,20);uint16(ch,20);uint16(ch,0x0800);uint16(ch,0);uint16(ch,0);uint16(ch,0);uint32(ch,crc);uint32(ch,data.length);uint32(ch,data.length);uint16(ch,nb.length);uint16(ch,0);uint16(ch,0);uint16(ch,0);uint16(ch,0);uint32(ch,0);uint32(ch,offset);
  central.push(new Uint8Array(ch),nb);offset+=lh.length+nb.length+data.length;
 }}
 const centralBytes=central.reduce((a,b)=>a+b.length,0),end=[];uint32(end,0x06054b50);uint16(end,0);uint16(end,0);uint16(end,files.length);uint16(end,files.length);uint32(end,centralBytes);uint32(end,offset);uint16(end,0);
 return new Blob([...local,...central,new Uint8Array(end)],{{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}});
}}
  function histWorkbook(sheets){{
    const ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main',rel='http://schemas.openxmlformats.org/officeDocument/2006/relationships',pkg='http://schemas.openxmlformats.org/package/2006/relationships';
    const decl='<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
    const files=[];
    files.push(['[Content_Types].xml',decl+'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'+sheets.map((_,i)=>'<Override PartName="/xl/worksheets/sheet'+(i+1)+'.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>').join('')+'</Types>']);
    files.push(['_rels/.rels',decl+'<Relationships xmlns="'+pkg+'"><Relationship Id="rId1" Type="'+rel+'/officeDocument" Target="xl/workbook.xml"/></Relationships>']);
    files.push(['xl/workbook.xml',decl+'<workbook xmlns="'+ns+'" xmlns:r="'+rel+'"><sheets>'+sheets.map((s,i)=>'<sheet name="'+xmlE(s[0])+'" sheetId="'+(i+1)+'" r:id="rId'+(i+1)+'"/>').join('')+'</sheets></workbook>']);
    files.push(['xl/_rels/workbook.xml.rels',decl+'<Relationships xmlns="'+pkg+'">'+sheets.map((_,i)=>'<Relationship Id="rId'+(i+1)+'" Type="'+rel+'/worksheet" Target="worksheets/sheet'+(i+1)+'.xml"/>').join('')+'<Relationship Id="rId'+(sheets.length+1)+'" Type="'+rel+'/styles" Target="styles.xml"/></Relationships>']);
    files.push(['xl/styles.xml',decl+'<styleSheet xmlns="'+ns+'"><fonts count="2"><font><sz val="11"/><name val="Aptos"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Aptos"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF007E80"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/><xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>']);
    sheets.forEach(([name,rows],i)=>{{
      const width=Math.max(...rows.map(r=>r.length)),last=xlCol(width)+rows.length;
      const body=rows.map((row,j)=>'<row r="'+(j+1)+'">'+row.map((v,k)=>v===null||v===undefined?'':typeof v==='number'?xmlNum(j+1,k+1,v,Number.isInteger(v)?0:2):xmlStr(j+1,k+1,v,j===0?1:0)).join('')+'</row>').join('');
      const cols=Array.from({{length:width}},(_,k)=>'<col min="'+(k+1)+'" max="'+(k+1)+'" width="'+(name==='Parâmetros'&&k===1?95:k===0?24:22)+'" customWidth="1"/>').join('');
      files.push(['xl/worksheets/sheet'+(i+1)+'.xml',decl+'<worksheet xmlns="'+ns+'"><dimension ref="A1:'+last+'"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>'+cols+'</cols><sheetData>'+body+'</sheetData><autoFilter ref="A1:'+last+'"/></worksheet>']);
    }});
    return zipXlsx(files);
  }}
  function exportHist(){{
    const st=histEstado();if(!st.rows.length)return;
    const header=['Período','Meses válidos','PLD '+st.sub1+' (R$/MWh)','PLD '+st.sub2+' (R$/MWh)',...histMetricas.map(m=>m+' (R$/MWh)')];
    const linha=a=>[a.ano,a.n,a.media1,a.media2,...a.stats];
    const cols=[st.total,...st.anuais];
    const sheets=[
      ['Parâmetros',[['Parâmetro','Valor'],['Submercado 1',st.sub1],['Submercado 2',st.sub2],['Início',st.de],['Fim',st.ate],['Unidade','R$/MWh'],['Descolamento','Submercado 1 − Submercado 2 (com sinal)'],['Consolidação anual','Média simples dos meses válidos selecionados; ano parcial quando há menos de 12 meses'],['Resumo período','Estatísticas dos descolamentos consolidados por ano; mesmo peso por ano, inclusive anos parciais'],['CVaR 95%','Média ponderada dos maiores 5% dos descolamentos anuais no resumo do período e mensais em cada ano'],['EVaR 95%','Risco entrópico empírico de cauda superior; mesma base do CVaR'],['Percentis','Interpolação linear; intervalo selecionado: '+(st.percentis[1]||5)+'%'],['Fonte','Planilha histórica fornecida e base PLD']]],
      ['Resumo período',[[header[0],'Anos válidos','Meses válidos','Anos parciais',...header.slice(2)],[st.total.ano,st.total.n,st.total.nMeses,st.total.nParciais,st.total.media1,st.total.media2,...st.total.stats]]],
      ['Consolidado anual',[header,...st.anuais.map(linha)]],
      ['Histórico mensal',[['Mês','PLD '+st.sub1+' (R$/MWh)','PLD '+st.sub2+' (R$/MWh)','Descolamento (R$/MWh)'],...st.rows.map(r=>[r.mes,r.p1,r.p2,r.spread])]],
      ['Percentis',[['Percentil (%)',...cols.map(a=>a.ano)],...st.percentis.map(p=>[p,...cols.map(a=>histPercentil(a.x,p))])]]
    ];
    const blob=histWorkbook(sheets),url=URL.createObjectURL(blob),a=document.createElement('a');
    a.href=url;a.download='PLD_Descolamento_'+st.sub1.replace('/','-')+'_'+st.sub2.replace('/','-')+'_'+st.de+'_'+st.ate+'.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }}
  ['hist-sub1','hist-sub2','hist-de','hist-ate','hist-passo'].forEach(id=>hid(id).addEventListener('change',renderHist));
  hid('hist-export').addEventListener('click',exportHist);
  renderHist();

  function atualizarEixosPLD() {{
    if(!window.Plotly) return;
    document.querySelectorAll('.js-plotly-plot').forEach(g => {{
      if(g.getBoundingClientRect().width>100 && g._fullLayout) {{
        Promise.resolve(Plotly.Plots.resize(g)).catch(()=>{{}});
      }}
    }});
    comunicarAlturaPLD();
  }}
  window.addEventListener('message', e => {{
    if(e.origin===location.origin && e.data?.tipo==='ativar-painel-plotly') atualizarEixosPLD();
  }});
  function comunicarAlturaPLD() {{
    if(window.parent !== window) window.parent.postMessage({{tipo:'altura-painel-ons', id:'pld', altura:document.querySelector('main').offsetHeight+12}}, '*');
  }}
  window.addEventListener('load', comunicarAlturaPLD);
  window.addEventListener('resize', comunicarAlturaPLD);
  if(window.ResizeObserver) new ResizeObserver(comunicarAlturaPLD).observe(document.querySelector('main'));
}})();
</script><script>{JS_RESUMO_PLD}</script></body></html>'''


def salvar(hist: pd.DataFrame) -> None:
    DADOS.mkdir(parents=True, exist_ok=True)
    GRAFICOS.mkdir(parents=True, exist_ok=True)
    hist = hist.sort_values(['data', 'hora', 'submercado']).drop_duplicates(['data', 'hora', 'submercado'], keep='last')
    hist.to_csv(LONGO, sep=';', decimal=',', float_format='%.4f', date_format='%Y-%m-%d', index=False)
    PAGINA_PLD.write_text(pagina_pld(hist), encoding='utf-8')
    ultimo = pd.Timestamp(hist['data'].max())
    data_max = ultimo.strftime('%d/%m/%Y')
    atraso = (datetime.now(ZoneInfo('America/Sao_Paulo')).date() - ultimo.date()).days
    if atraso > 2:
        print(f'::warning title=PLD desatualizado::Último PLD: {data_max} ({atraso} dias atrás). Verifique o bloqueio da CCEE ou envie dados/preco_horario.csv.')
    print(f'Histórico PLD: {len(hist):,} registros horários.')
    print(f'Última data do PLD: {data_max}')
    print(f'Página: {PAGINA_PLD}')


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument('--somente-local', action='store_true')
    p.add_argument('--diagnosticar-ccee', action='store_true', help='Faz uma requisição à API, sem alterar o histórico ou gerar gráficos')
    p.add_argument('--historico-base', type=Path)
    p.add_argument('--diagnosticar-base', action='store_true', help='Lista lacunas sem gravar arquivos nem consultar a CCEE')
    p.add_argument('--ate', help='Data limite ISO para --diagnosticar-base (padrão: hoje em Brasília)')
    args = p.parse_args()
    if args.diagnosticar_ccee:
        diagnostico_api_ccee()
        return
    hist = carregar_historico_base(args.historico_base) if args.historico_base else carregar_base_consolidada()
    if args.diagnosticar_base:
        limite = args.ate or datetime.now(ZoneInfo('America/Sao_Paulo')).date()
        print(json.dumps(diagnostico_base_agente(hist, limite), ensure_ascii=False, indent=2))
        return
    hist = atualizar_com_online(hist, usar_online=not args.somente_local)
    salvar(hist)


if __name__ == '__main__':
    main()
