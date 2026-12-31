"""Barreira de integridade entre a base PLD, o artefato e o GitHub Pages."""
import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

COLS = ["data", "hora", "submercado", "pld"]
SUBS = {"N", "NE", "SE/CO", "SUL"}
EXPECTED = {(h, s) for h in range(24) for s in SUBS}
STATUS = "status-publicacao.json"
EXTRA_FILES = ("modulacao.html","modulacao.json","modulacao.csv","panorama.html","panorama.json","balanco_estrutural.html","balanco_estrutural.json")
def extra_key(name):
    return name.replace(".", "_") + "_sha256"



def ler_csv(path):
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        if reader.fieldnames != COLS:
            raise ValueError(f"{path}: cabeçalho inválido")
        for n, row in enumerate(reader, 2):
            try:
                d = date.fromisoformat(row["data"])
                if d.isoformat() != row["data"] or not re.fullmatch(r"0|[1-9]|1[0-9]|2[0-3]", row["hora"]):
                    raise ValueError("data ou hora inválida")
                h, s = int(row["hora"]), row["submercado"]
                raw = row["pld"]
                if not re.fullmatch(r"[0-9]+(?:,[0-9]+)?", raw):
                    raise ValueError("preço inválido")
                value = Decimal(raw.replace(",", "."))
                if s not in SUBS or not value.is_finite() or None in row:
                    raise ValueError("submercado, preço ou coluna inválida")
                k = (d, h, s)
                if k in rows:
                    raise ValueError(f"chave duplicada {k}")
                rows[k] = value
            except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                raise ValueError(f"{path}:{n}: {exc}") from exc
    if not rows:
        raise ValueError(f"{path}: CSV vazio")
    dias = Counter(k[0] for k in rows)
    incompletos = [str(d) for d, n in sorted(dias.items()) if n != len(EXPECTED)]
    if incompletos:
        raise ValueError(f"{path}: dias sem 96 combinações únicas: {', '.join(incompletos[:12])}")
    return rows


def validar_base(root):
    data_dir = root / "dados"
    base = ler_csv(data_dir / "pld_historico_long.csv")
    dias = {k[0] for k in base}
    primeiro, ultimo = min(dias), max(dias)
    inicio = date(2020, 1, 1)
    if primeiro > inicio or any(inicio + timedelta(days=i) not in dias
                                 for i in range((ultimo - inicio).days + 1)):
        raise ValueError("Base consolidada apresenta lacunas desde 2020-01-01")
    limite = datetime.now(ZoneInfo("America/Sao_Paulo")).date() + timedelta(days=1)
    if ultimo > limite:
        raise ValueError(f"Base contém dia além de D+1: {ultimo}")
    num_arquivos = 0
    for path in sorted((data_dir / "pld_agente").glob("*.csv")):
        num_arquivos += 1
        fonte = ler_csv(path)
        # Detecta arquivos fora da base e divergências, inclusive dias já completos.
        # Nunca sobrescreve preços: interrompe a publicação para diagnóstico.
        for k, value in fonte.items():
            if k[0] > limite:
                raise ValueError(f"{path}: dia além de D+1: {k[0]}")
            if k not in base:
                raise ValueError(f"{path}: PLD do agente não incorporado: {k}")
            if base[k] != value:
                raise ValueError(f"{path}: divergência em {k}: base={base[k]}, agente={value}")
    print(f"PLD validado: {len(base)} registros, {len(dias)} dias, {num_arquivos} CSVs do agente; último dia {ultimo}")
    return ultimo


def validar_html(path, ultimo):
    html = path.read_text(encoding="utf-8")
    datas = re.findall(r"Dados disponíveis até:\s*(\d{2}/\d{2}/\d{4})", html)
    esperado = ultimo.strftime("%d/%m/%Y")
    if not datas or any(d != esperado for d in datas):
        raise ValueError(f"Página PLD não corresponde à base ({esperado}): {datas}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def preparar(root, site):
    ultimo = validar_base(root)
    digest = validar_html(site / "pld.html", ultimo)
    from atualizar_comparativo_decks_newave import validar as validar_decks
    deck_data = validar_decks(root)
    deck_html = hashlib.sha256((site / "comparativo_decks_newave.html").read_bytes()).hexdigest()
    ipdo_html = hashlib.sha256((site / "ipdo.html").read_bytes()).hexdigest()
    ipdo_json = hashlib.sha256((site / "ipdo.json").read_bytes()).hexdigest()
    commit_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    publication_id = f"{os.environ['GITHUB_RUN_ID']}.{os.environ['GITHUB_RUN_ATTEMPT']}"
    status = {"publication_id": publication_id, "commit_sha": commit_sha,
              "pld_ultima_data": ultimo.isoformat(), "pld_html_sha256": digest,
              "comparativo_html_sha256": deck_html, "comparativo_dados_sha256": deck_data,
              "ipdo_html_sha256": ipdo_html, "ipdo_json_sha256": ipdo_json,
              "gerado_em_utc": datetime.now(ZoneInfo("UTC")).isoformat()}
    status.update({extra_key(name): hashlib.sha256((site / name).read_bytes()).hexdigest() for name in EXTRA_FILES})
    # O infográfico deve publicar exatamente os mesmos valores mensais da nova aba.
    mod = json.loads((site / "modulacao.json").read_text(encoding="utf-8"))
    pano = json.loads((site / "panorama.json").read_text(encoding="utf-8"))
    rows = {(r["mes"],r["fonte"],r["submercado"]):r for r in mod["linhas"]}
    if len(rows) != len(mod["meses"])*12 or mod["meses"][0] != "2021-01" or len(pano["modulacao"]) != 3:
        raise ValueError("Histórico de modulação incompleto")
    if any(rows.get((r["mes"],r["fonte"],r["submercado"])) != r for r in pano["modulacao"]):
        raise ValueError("Panorama difere da base de modulação")
    if pano["pld_diario"] != mod["pld_diario"] or pano["pld_mtd"] != mod["pld_mtd"]:
        raise ValueError("Panorama difere das estatísticas do PLD")
    (site / STATUS).write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        for key, value in status.items():
            if key != "gerado_em_utc":
                f.write(f"{key}={value}\n")
    print("Artefato validado e identificado:", status)


def obter(url, token):
    query = urlencode({"ver": token, "ts": time.time_ns()})
    req = Request(url + ("&" if "?" in url else "?") + query,
                  headers={"Cache-Control": "no-cache", "Accept-Encoding": "identity",
                           "User-Agent": "Painel-Energia-Verificacao-Pages/1.0"})
    with urlopen(req, timeout=25) as response:
        return response.read()


def verificar_publico(url, publication_id, pld_ultima_data, pld_html_sha256, commit_sha,
                     comparativo_html_sha256, comparativo_dados_sha256, ipdo_html_sha256=None, ipdo_json_sha256=None, extra_hashes=None):
    if not publication_id or not re.fullmatch(r"\d+\.\d+", publication_id):
        raise ValueError("Identificador de publicação ausente ou inválido")
    if not re.fullmatch(r"[a-f0-9]{64}", pld_html_sha256) or not re.fullmatch(r"[a-f0-9]{40}", commit_sha):
        raise ValueError("Hashes esperados ausentes/inválidos")
    if not all(re.fullmatch(r"[a-f0-9]{64}", value) for value in (comparativo_html_sha256, comparativo_dados_sha256)):
        raise ValueError("Hashes do comparativo de decks ausentes/inválidos")
    date.fromisoformat(pld_ultima_data)
    url = url.rstrip("/") + "/"
    esperado = {"publication_id": publication_id, "pld_ultima_data": pld_ultima_data,
                "pld_html_sha256": pld_html_sha256, "commit_sha": commit_sha,
                "comparativo_html_sha256": comparativo_html_sha256,
                "comparativo_dados_sha256": comparativo_dados_sha256}
    if ipdo_html_sha256 or ipdo_json_sha256:
        if not all(isinstance(v,str) and re.fullmatch(r"[a-f0-9]{64}",v) for v in (ipdo_html_sha256,ipdo_json_sha256)):
            raise ValueError("Hashes esperados do IPDO inválidos")
        esperado.update(ipdo_html_sha256=ipdo_html_sha256,ipdo_json_sha256=ipdo_json_sha256)
    if extra_hashes:
        if set(extra_hashes) != set(EXTRA_FILES) or any(not isinstance(v,str) or not re.fullmatch(r"[a-f0-9]{64}",v) for v in extra_hashes.values()):
            raise ValueError("Hashes esperados de Modulação/Panorama inválidos")
        esperado.update({extra_key(name): v for name,v in extra_hashes.items()})
    erro = None
    for i in range(8):
        try:
            status = json.loads(obter(urljoin(url, STATUS), publication_id))
            if any(status.get(k) != v for k, v in esperado.items()):
                raise ValueError(f"Marcador público ainda diferente do artefato: {status}")
            digest = hashlib.sha256(obter(urljoin(url, "pld.html"), publication_id)).hexdigest()
            if digest != pld_html_sha256:
                raise ValueError("HTML público não corresponde ao artefato validado")
            deck_digest = hashlib.sha256(obter(urljoin(url, "comparativo_decks_newave.html"), publication_id)).hexdigest()
            if deck_digest != comparativo_html_sha256:
                raise ValueError("Comparativo dos decks público difere do artefato")
            if ipdo_html_sha256:
                for name, expected in (("ipdo.html",ipdo_html_sha256),("ipdo.json",ipdo_json_sha256)):
                    if hashlib.sha256(obter(urljoin(url,name),publication_id)).hexdigest()!=expected:
                        raise ValueError(f"IPDO público difere do artefato: {name}")
                print("IPDO público: hashes do HTML e JSON validados.")
            if extra_hashes:
                for name, expected in extra_hashes.items():
                    if hashlib.sha256(obter(urljoin(url,name),publication_id)).hexdigest()!=expected:
                        raise ValueError(f"Página/dados públicos diferem do artefato: {name}")
                print("Modulação e Panorama públicos: HTML, JSON e CSV validados.")
            print("Comparativo dos decks Newave público: hash validado.")
            print(f"Publicação efetivamente confirmada: {publication_id}; PLD até {pld_ultima_data}; commit {commit_sha}")
            return
        except (OSError, ValueError, TypeError) as exc:
            erro = exc
            print(f"Tentativa de verificação pública {i + 1}/8: {exc}", flush=True)
            if i < 7:
                time.sleep(15)
    raise RuntimeError(f"Publicação pública não confirmada: {erro}")



def data_exigida(agora):
    """Antes das 20h: D. A partir das 20h de Brasília: D+1."""
    local = agora.astimezone(ZoneInfo("America/Sao_Paulo"))
    return local.date() + timedelta(days=int(local.hour >= 20))


def auditar_prazo(root, url, agora=None):
    agora = agora or datetime.now(ZoneInfo("America/Sao_Paulo"))
    exigida = data_exigida(agora)
    ultimo = validar_base(root)
    url = url.rstrip("/") + "/"
    status = json.loads(obter(urljoin(url, STATUS), "prazo"))
    publicado = date.fromisoformat(status["pld_ultima_data"])
    if not re.fullmatch(r"\d+\.\d+", status["publication_id"]):
        raise ValueError("Identificador da publicação inválido")
    if not re.fullmatch(r"[a-f0-9]{40}", status["commit_sha"]):
        raise ValueError("Commit público inválido")
    html = obter(urljoin(url, "pld.html"), status["publication_id"])
    if hashlib.sha256(html).hexdigest() != status["pld_html_sha256"]:
        raise ValueError("Hash público não corresponde ao marcador de publicação")
    datas = re.findall(r"Dados disponíveis até:\s*(\d{2}/\d{2}/\d{4})", html.decode("utf-8"))
    if not datas or any(d != publicado.strftime("%d/%m/%Y") for d in datas):
        raise ValueError(f"Data do HTML público difere do marcador: {datas}")
    if (root / "dados" / "comparativo_decks_newave.json").is_file():
        from atualizar_comparativo_decks_newave import validar as validar_decks
        deck_data = validar_decks(root)
        if status.get("comparativo_dados_sha256") != deck_data:
            raise ValueError("Comparativo público não corresponde aos decks mais recentes")
        deck_html = obter(urljoin(url, "comparativo_decks_newave.html"), status["publication_id"])
        if hashlib.sha256(deck_html).hexdigest() != status.get("comparativo_html_sha256"):
            raise ValueError("Hash público do comparativo difere do marcador")
    if publicado != ultimo:
        raise ValueError(f"PENDENTE: base GitHub até {ultimo}, painel público até {publicado}")
    if ultimo < exigida:
        raise ValueError(f"PRAZO PENDENTE: exigido PLD de {exigida}; base e painel até {ultimo}. "
                         "Verificar publicação oficial CCEE e ingestão.")
    print(f"PRAZO VALIDADO: exigido {exigida}; base e painel até {ultimo}; "
          f"publicação {status['publication_id']}; verificação {agora.isoformat()}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["base", "prepare", "public", "prazo"])
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--site", type=Path, default=Path("site"))
    p.add_argument("--url")
    args = p.parse_args()
    if args.mode == "base":
        ultimo = validar_base(args.root)
        validar_html(args.root / "graficos" / "pld.html", ultimo)
    elif args.mode == "prepare":
        preparar(args.root, args.site)
    elif args.mode == "prazo":
        auditar_prazo(args.root, args.url)
    else:
        verificar_publico(args.url, os.environ["EXPECTED_PUBLICATION_ID"],
                         os.environ["EXPECTED_PLD_DATE"], os.environ["EXPECTED_PLD_HASH"],
                         os.environ["EXPECTED_COMMIT_SHA"],
                         os.environ["EXPECTED_COMPARATIVO_HASH"],
                         os.environ["EXPECTED_COMPARATIVO_DATA_HASH"],
                         os.environ.get("EXPECTED_IPDO_HTML_HASH"),os.environ.get("EXPECTED_IPDO_JSON_HASH"),
                         {name:os.environ.get("EXPECTED_"+name.replace(".","_").upper()+"_HASH") for name in EXTRA_FILES}
                         if os.environ.get("EXPECTED_MODULACAO_HTML_HASH") else None)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"::error title=Publicação não validada::{exc}", file=sys.stderr)
        sys.exit(1)



