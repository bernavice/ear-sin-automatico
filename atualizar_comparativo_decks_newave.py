#!/usr/bin/env python3
"""Comparativo dos decks NEWAVE: SISTEMA (mercado) e C_ADIC (ANDE/MMGD).

Arquivos de referência MMYYYY em dados/sistema_newave. O bloco POS não é
uma série mensal datada; nunca o utiliza como extrapolação de um ano.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NOME = "comparativo_decks_newave"
SUBS = ("SE/CO", "Sul", "Nordeste", "Norte")
ORDEM = ("SIN", *SUBS)
ARQUIVO = re.compile(r"^(SISTEMA|C[_ ]?ADIC)[ _-]*(0[1-9]|1[0-2])(\d{4})\.DAT$", re.I)
ANO = re.compile(r"^\d{4}(?=\s|$)")
NUMERO = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
CADIC_BLOCOS = {
    (1, "SUDESTE", "ANDE"): "ANDE",
    (1, "SUDESTE", "MMGD SE"): "SE/CO",
    (2, "SUL", "MMGD S"): "Sul",
    (3, "NORDESTE", "MMGD NE"): "Nordeste",
    (4, "NORTE", "MMGD N"): "Norte",
}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identificar_arquivos(pasta):
    """Últimas duas referências de cada tipo, independentemente do upload."""
    por_tipo = {"SISTEMA": {}, "C_ADIC": {}}
    for path in sorted(pasta.iterdir()):
        if not path.is_file():
            continue
        m = ARQUIVO.fullmatch(path.name)
        if not m:
            continue
        tipo = "SISTEMA" if m[1].upper() == "SISTEMA" else "C_ADIC"
        ref = f"{m[3]}-{m[2]}"
        if ref in por_tipo[tipo]:
            raise ValueError(f"{tipo}: dois arquivos para {ref}; escolha uma única versão")
        por_tipo[tipo][ref] = path
    pares = {}
    for tipo, refs in por_tipo.items():
        if len(refs) < 2:
            raise ValueError(f"{tipo}: são necessárias duas referências distintas")
        pares[tipo] = [(ref, refs[ref]) for ref in sorted(refs, reverse=True)[:2]]
    return pares


def ler_texto(path):
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def linha_mensal(linha):
    """Ano nas 4 primeiras colunas; 12 campos de largura 8 a partir da 7ª.

    Espaços significam mês ausente (não zero), inclusive no primeiro ano
    de um deck de dezembro. POS e demais cabeçalhos não são linhas anuais.
    """
    if not ANO.match(linha):
        return None
    ano = int(linha[:4])
    if not 1900 <= ano <= 2200 or linha[4:6].strip() or linha[102:].strip():
        raise ValueError(f"Linha mensal fora do formato: {linha!r}")
    linha = linha.ljust(102)
    out = {}
    for m in range(1, 13):
        campo = linha[6+(m-1)*8:6+m*8].strip()
        if not campo:
            continue
        if not NUMERO.fullmatch(campo):
            raise ValueError(f"Campo mensal inválido em {ano}-{m:02}: {campo!r}")
        v = float(campo)
        if not math.isfinite(v):
            raise ValueError(f"Valor não finito em {ano}-{m:02}")
        out[f"{ano}-{m:02}"] = v
    return out


def incluir_meses(serie, valores, bloco):
    if serie.keys() & valores.keys():
        raise ValueError(f"{bloco}: mês duplicado")
    serie.update(valores)


def ler_sistema(texto):
    linhas = texto.splitlines()
    pontos = [i for i, linha in enumerate(linhas) if linha.strip() == "MERCADO DE ENERGIA TOTAL"]
    if len(pontos) != 1:
        raise ValueError("SISTEMA: esperado um único bloco MERCADO DE ENERGIA TOTAL")
    blocos, ativo, fim = {}, None, False
    for linha in linhas[pontos[0]+1:]:
        nome = linha.strip()
        if nome == "999":
            fim = True
            break
        if re.fullmatch(r"[1-4]", nome):
            ativo = SUBS[int(nome)-1]
            if ativo in blocos:
                raise ValueError(f"SISTEMA: bloco duplicado {ativo}")
            blocos[ativo] = {}
            continue
        meses = linha_mensal(linha)
        if meses is not None:
            if ativo is None:
                raise ValueError("SISTEMA: linha anual antes do subsistema")
            incluir_meses(blocos[ativo], meses, ativo)
    if not fim or set(blocos) != set(SUBS):
        raise ValueError("SISTEMA: bloco de mercado incompleto")
    return blocos


def ler_cadic(texto):
    blocos, ativo, fim = {}, None, False
    for linha in texto.splitlines():
        nome = linha.strip()
        if nome == "999":
            fim = True
            break
        cab = re.fullmatch(r"(\d{1,3})\s+(\S+)\s+(.+)", nome, re.I)
        if cab:
            chave = (int(cab[1]), cab[2].upper(), " ".join(cab[3].upper().split()))
            ativo = CADIC_BLOCOS.get(chave)
            if ativo:
                if ativo in blocos:
                    raise ValueError(f"C_ADIC: bloco duplicado {ativo}")
                blocos[ativo] = {}
            continue
        if ativo and (meses := linha_mensal(linha)) is not None:
            incluir_meses(blocos[ativo], meses, ativo)
    if not fim or set(blocos) != {"ANDE", *SUBS}:
        raise ValueError("C_ADIC: blocos ANDE/MMGD incompletos")
    return blocos


def meses_seguidos(inicio, fim):
    y, m = map(int, inicio.split("-"))
    out = []
    while f"{y:04}-{m:02}" <= fim:
        out.append(f"{y:04}-{m:02}")
        y, m = y + (m == 12), m % 12 + 1
    return out


def ler_deck(tipo, ref, path):
    blocos = (ler_sistema if tipo == "SISTEMA" else ler_cadic)(ler_texto(path))
    blocos = {k: {m: v for m,v in s.items() if m >= ref} for k,s in blocos.items()}
    for k, s in blocos.items():
        if not s or sorted(s) != meses_seguidos(ref, max(s)):
            raise ValueError(f"{path.name}: lacunas mensais no bloco {k} desde {ref}")
    meses = sorted(blocos[SUBS[0]])
    if any(sorted(s) != meses for s in blocos.values()):
        raise ValueError(f"{path.name}: horizontes diferentes entre blocos")
    blocos["SIN"] = {m: sum(blocos[s][m] for s in SUBS) for m in meses}
    return {"referencia": ref, "arquivo": path.name, "sha256": sha256(path),
            "meses": meses, "series": blocos}


def media_ponderada(serie, meses):
    if not meses:
        return None
    pesos = [calendar.monthrange(*map(int, m.split("-")))[1]*24 for m in meses]
    return round(sum(serie[m]*p for m,p in zip(meses,pesos))/sum(pesos), 3)


def criar_grupo(tipo, atual, anterior, nomes, unidade, cards):
    meses = atual["meses"]
    a, p = atual["series"], anterior["series"]
    comuns = [m for m in meses if m in anterior["meses"]]
    graficos = []
    for nome in nomes:
        v1 = [a[nome][m] for m in meses]
        v0 = [p[nome].get(m) for m in meses]
        graficos.append({"nome": nome, "atual": v1, "anterior": v0,
                         "delta": [round(x-y, 6) if y is not None else None for x,y in zip(v1,v0)]})
    anual = []
    if cards:
        for ano in sorted({m[:4] for m in meses}):
            ms = [m for m in meses if m.startswith(ano)]
            prev = [m for m in comuns if m.startswith(ano)]
            linhas = []
            for nome in nomes:
                v1, v0 = media_ponderada(a[nome], ms), media_ponderada(p[nome], prev)
                delta = round(v1-v0, 3) if v0 is not None and ms == prev else None
                linhas.append({"nome": nome, "atual": v1, "anterior": v0, "delta": delta})
            anual.append({"ano": int(ano), "meses_atual": len(ms), "meses_anterior": len(prev), "linhas": linhas})
    return {"tipo": tipo, "unidade": unidade, "meses": meses,
            "meses_comuns": len(comuns), "series": graficos, "anual": anual,
            "atual": {k: atual[k] for k in ("referencia","arquivo","sha256")},
            "anterior": {k: anterior[k] for k in ("referencia","arquivo","sha256")}}


def consolidar(pasta):
    pares = identificar_arquivos(pasta)
    s1,s0 = [ler_deck("SISTEMA", ref,path) for ref,path in pares["SISTEMA"]]
    c1,c0 = [ler_deck("C_ADIC", ref,path) for ref,path in pares["C_ADIC"]]
    return {"schema": 1, "grupos": [
        criar_grupo("mercado", s1,s0,ORDEM,"MWm",True),
        criar_grupo("ande", c1,c0,("ANDE",),"MW",False),
        criar_grupo("mmgd", c1,c0,ORDEM,"MWm",True)]}


def dados_json(dados):
    return json.dumps(dados, ensure_ascii=False, separators=(",",":"), allow_nan=False)


def integrar_index(html):
    if f'id="botao-{NOME}"' not in html:
        botao = (f'<button role="tab" id="botao-{NOME}" aria-selected="false" '
                 f'aria-controls="aba-{NOME}" onclick="selecionar(\'{NOME}\')">Comparativo Decks Newave</button>')
        html, n = re.subn(r'(<button\b[^>]*id="botao-newave"[^>]*>.*?</button>)',
                          lambda m:m.group(1)+"\n"+botao, html, count=1, flags=re.S)
        if n != 1:
            raise ValueError("Aba Newave não encontrada no menu")
    if f'id="aba-{NOME}"' not in html:
        secao = (f'<section class="aba" id="aba-{NOME}" role="tabpanel" aria-labelledby="botao-{NOME}">'
                 f'<div class="molde"><iframe id="quadro-{NOME}" title="Comparativo Decks Newave" '
                 f'src="{NOME}.html" loading="lazy" style="height:5000px"></iframe></div></section>')
        html, n = re.subn(r'(<section\b[^>]*id="aba-newave"[^>]*>.*?</section>)',
                          lambda m:m.group(1)+"\n"+secao, html, count=1, flags=re.S)
        if n != 1:
            raise ValueError("Painel Newave não encontrado no index")
    return html


def gerar(root):
    from plotly.offline import get_plotlyjs
    dados = consolidar(root/"dados"/"sistema_newave")
    template = (root/"web_ui"/f"{NOME}.html").read_text(encoding="utf-8")
    html = template.replace("__PLOTLY__",get_plotlyjs()).replace("__DECK_DADOS__",dados_json(dados).replace("</","<\\/"))
    index = root/"graficos"/"index.html"
    novo_index = integrar_index(index.read_text(encoding="utf-8"))
    (root/"graficos"/f"{NOME}.html").write_text(html,encoding="utf-8")
    (root/"dados"/f"{NOME}.json").write_text(dados_json(dados)+"\n",encoding="utf-8")
    index.write_text(novo_index,encoding="utf-8")
    validar(root)


def validar(root):
    dados = consolidar(root/"dados"/"sistema_newave")
    arquivo = root/"dados"/f"{NOME}.json"
    if json.loads(arquivo.read_text(encoding="utf-8")) != dados:
        raise ValueError("Comparativo desatualizado: os decks de origem foram alterados")
    html = (root/"graficos"/f"{NOME}.html").read_text(encoding="utf-8")
    m = re.search(r'<script id="deck-data" type="application/json">(.*?)</script>',html,re.S)
    if not m or json.loads(m.group(1)) != dados:
        raise ValueError("HTML do comparativo não corresponde aos decks")
    index = (root/"graficos"/"index.html").read_text(encoding="utf-8")
    if any(index.count(f'id="{prefix}-{NOME}"') != 1 for prefix in ("botao","aba","quadro")):
        raise ValueError("Integração da aba comparativo inválida")
    for g in dados["grupos"]:
        print(f"Comparativo {g['tipo']}: {g['atual']['referencia']} x {g['anterior']['referencia']}; "
              f"{len(g['meses'])} meses atuais, {g['meses_comuns']} comuns, {len(g['series'])} gráficos")
    return sha256(arquivo)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=ROOT)
    p.add_argument("--validar",action="store_true")
    args = p.parse_args()
    if args.validar:
        validar(args.root)
    else:
        gerar(args.root)
