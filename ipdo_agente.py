"""Insumos públicos normalizados pelo agente IPDO (sem arquivos ou credenciais SINtegre).
Um JSON por data de referência. Excel tem preferência em caso de empate de data.
O agente deve verificar equivalência pública antes de publicar; não exportar conteúdo interno.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import re
from pathlib import Path

LOG = logging.getLogger("ipdo.agente")
SUBS = ("SIN", "SE/CO", "SUL", "NE", "N")
DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
SOURCES = ("excel-sintegre", "pdf-ons")
SECTION_KEYS = ("balanco", "reservatorios", "destaques", "restricoes", "ocorrencias",
                "status_destaques", "status_restricoes", "capacidade_55", "termicas_6")
PANEL_URL = "https://www.ons.org.br/Paginas/faq_curtailment.aspx"
EXCEL_URL = "https://sintegre.ons.org.br/sites/7/39/paginas/servicos/historico-de-produtos.aspx?Produto=IPDO%20Edit%C3%A1vel"


def date(value):
    if not isinstance(value, str) or not re.fullmatch(r"20\d\d-\d\d-\d\d", value):
        raise ValueError("data ISO inválida")
    return dt.date.fromisoformat(value)


def hour(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("hora HH:MM inválida")
    return value


def num(value, minimum=0, maximum=200000):
    if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError("valor numérico fora do domínio")
    return value


def url_public(day):
    return "https://www.ons.org.br/AcervoDigitalDocumentosEPublicacoes/IPDO-" + day.strftime("%d-%m-%Y") + ".pdf"


def validate(doc, reference):
    if doc.get("versao") != 1:
        raise ValueError("versão não suportada")
    day = date(doc["data"])
    if day > reference or doc.get("origem") not in SOURCES or doc.get("validacao_publica") is not True:
        raise ValueError("data, origem ou confirmação pública inválida")
    rows = doc.get("demanda")
    if not isinstance(rows, list) or len(rows) != 5 or set(r["subsistema"] for r in rows) != set(SUBS):
        raise ValueError("demanda deve conter SIN e quatro subsistemas, sem duplicatas")
    verified = []
    for sub in SUBS:
        r = next(r for r in rows if r["subsistema"] == sub)
        peak = num(r["verificada_mw"], 1)
        record = num(r["recorde_mw"], 1)
        rec_date = date(r["recorde_data"])
        if peak > record or rec_date > day:
            raise ValueError("recorde incompatível com pico ou data de referência")
        rec_hour = hour(r["recorde_hora"])
        peak_hour = hour(r["hora"])
        if rec_date == day and (peak != record or peak_hour != rec_hour):
            raise ValueError("recorde do próprio dia inconsistente")
        verified.append(dict(subsistema=sub, verificada_mw=peak, hora=peak_hour,
                             recorde_mw=record, recorde_data=rec_date.isoformat(),
                             recorde_hora=rec_hour, recorde_dia_semana=DIAS[rec_date.weekday()]))
    normalized = dict(data=day.isoformat(), origem=doc["origem"], demanda=verified,
                      url_publica=url_public(day), url_edicao=(EXCEL_URL if doc["origem"] == "excel-sintegre" else url_public(day)))
    # Seções facultativas no mesmo formato das extrações públicas existentes.
    # Apenas blocos explicitamente confirmados contra publicação pública da MESMA data.
    sections = doc.get("secoes", {})
    if not isinstance(sections, dict) or set(sections) - set(SECTION_KEYS):
        raise ValueError("seções fora do contrato")
    for key, value in sections.items():
        expected = dict if key in ("capacidade_55", "termicas_6") else str if key.startswith("status_") else list
        if not isinstance(value, expected):
            raise ValueError(f"formato inválido: {key}")
    for k in ("destaques",):
        if k in sections and not all(isinstance(x,str) for x in sections[k]):
            raise ValueError(f"lista inválida: {k}")
    # Validar os campos usados nos gráficos e nas tabelas antes de aplicar o bloco.
    for k, required in (("balanco", ("fonte","programado","verificado")),
                        ("reservatorios", ("subsistema","ear")),
                        ("restricoes", ("subsistema",))):
        for row in sections.get(k, []):
            if not isinstance(row,dict) or any(field not in row for field in required):
                raise ValueError(f"linha inválida: {k}")
            if k == "balanco":
                num(row["programado"],-200000); num(row["verificado"],-200000)
            if k == "reservatorios":
                num(row["ear"],0,100)
    for k in ("capacidade_55","termicas_6"):
        if k in sections:
            block=sections[k]
            if not isinstance(block.get("top3",[]),list) or any(not isinstance(r,dict) for r in block.get("top3",[])):
                raise ValueError(f"ranking inválido: {k}")
    normalized["secoes"] = sections
    panel = doc.get("curtailment")
    if panel is not None:
        panel_day = date(panel["data"])
        if panel_day > reference or panel.get("criterio") != "GNRa":
            raise ValueError("filtro do painel inválido")
        panel_rows = []
        for name in ("Total", "Eólica", "Solar"):
            r = panel["fontes"][name]
            cut, gen, potential = (num(r[k]) for k in ("corte_mwmed", "geracao_mwmed", "potencial_mwmed"))
            pct = num(r["pct"], 0, 100)
            # Tolerância para arredondamento no painel oficial.
            if abs(cut + gen - potential) > 2 or not potential or abs(100*cut/potential-pct) > .15:
                raise ValueError("corte/geração/potencial inconsistentes")
            causes = {k: num(r["motivos"][k]) for k in ("energetico", "confiabilidade", "indisponibilidade_externa")}
            if abs(sum(causes.values()) - cut) > 2:
                raise ValueError("motivos incompatíveis com o total")
            panel_rows.append(dict(fonte=name, corte_mwmed=cut, geracao_mwmed=gen,
                                   potencial_mwmed=potential, pct=pct, motivos=causes))
        for metric in ("corte_mwmed", "geracao_mwmed", "potencial_mwmed"):
            if abs(panel_rows[0][metric] - sum(r[metric] for r in panel_rows[1:])) > 2:
                raise ValueError("total do curtailment incompatível com fontes")
        normalized["curtailment"] = dict(data=panel_day.isoformat(), criterio="GNRa",
                                         url=PANEL_URL, fontes=panel_rows)
    return normalized


def load_publications(raw: Path, reference: dt.date):
    valid = []
    for path in sorted((raw / "agente").glob("*.json")):
        try:
            doc = validate(json.loads(path.read_text(encoding="utf-8")), reference)
            if path.stem != doc["data"]:
                raise ValueError("nome de arquivo diverge da referência")
            valid.append(doc)
        except (OSError, TypeError, ValueError, KeyError, AttributeError) as exc:
            LOG.warning("Publicação IPDO rejeitada: %s (%s)", path.name, exc)
    return sorted(valid, key=lambda r: (r["data"], r["origem"] == "excel-sintegre"))


def merge_sections(history, publications):
    """Substitui apenas seções da mesma edição; dados faltantes nunca mudam de data.
    Uma edição integral nova pode ser construída sem PDF; edição parcial fica no
    destaque de demanda, sem rotular dados de outra data como se fossem atuais.
    """
    bydate = {r["data"]: r.copy() for r in history}
    for publication in publications:
        day, sections = publication["data"], publication["secoes"]
        entry = bydate.get(day)
        if entry is None and not set(SECTION_KEYS).issubset(sections):
            continue
        entry = entry or dict(data=day, origem=publication["origem"], url=publication["url_publica"])
        if sections:
            entry.update(sections)
            entry["fontes_secoes"] = {**entry.get("fontes_secoes", {}),
                                      **{k: publication["origem"] for k in sections}}
            if "destaques" in sections or "restricoes" in sections:
                entry.pop("diagnostico_texto", None)
        sin = publication["demanda"][0]
        entry["demanda_7"] = dict(verificada_mw=sin["verificada_mw"], hora=sin["hora"],
                                  recorde_mw=sin["recorde_mw"], recorde_data=sin["recorde_data"],
                                  recorde_hora=sin["recorde_hora"], novo_recorde=None)
        entry["fontes_secoes"] = {**entry.get("fontes_secoes", {}), "demanda_7": publication["origem"]}
        bydate[day] = entry
    return sorted(bydate.values(), key=lambda r: r["data"])[-365:]


def select_narratives(publications, latest):
    """Exibe exclusivamente a seção 4 da edição de operação mais recente.

    Excel tem prioridade apenas quando é da mesma data da edição mais recente.
    Não recuperar destaques de dia anterior quando faltar texto do dia atual.
    """
    def block(day, origin, sections):
        return {"data":day,"origem":origin, **{k:sections[k] for k in
                ("destaques","restricoes","ocorrencias","status_destaques","status_restricoes") if k in sections}}
    dates = [p["data"] for p in publications]
    if latest:
        dates.append(latest["data"])
    if not dates:
        return []
    day = max(dates)
    current = [p for p in publications if p["data"] == day]
    valid = [p for p in current if {"destaques","restricoes"}.issubset(p["secoes"])]
    if valid:
        selected=max(valid,key=lambda p:p["origem"]=="excel-sintegre")
        return [block(day,selected["origem"],selected["secoes"])]
    if latest and latest["data"] == day:
        return [block(day,latest.get("fontes_secoes",{}).get("destaques",latest.get("origem")),latest)]
    # Uma edição nova já foi identificada, mas ainda não tem a seção 4 validada.
    selected=max(current,key=lambda p:p["origem"]=="excel-sintegre")
    return [block(day,selected["origem"],{
        "destaques":[],"restricoes":[],"ocorrencias":[],
        "status_destaques":"Destaques da edição mais recente aguardando validação.",
        "status_restricoes":"Restrições da edição mais recente aguardando validação."
    })]
