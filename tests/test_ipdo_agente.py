import copy
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from ipdo_agente import load_publications, merge_sections, select_narratives, validate

FIXTURE = '{\n  "versao":1,\n  "data":"2026-12-29",\n  "origem":"pdf-ons",\n  "validacao_publica":true,\n  "demanda":[\n    {"subsistema":"SIN","verificada_mw":108257,"hora":"21:45","recorde_mw":112186,"recorde_data":"2026-12-14","recorde_hora":"14:00"},\n    {"subsistema":"SE/CO","verificada_mw":61776,"hora":"21:37","recorde_mw":62456,"recorde_data":"2025-02-18","recorde_hora":"14:23"},\n    {"subsistema":"SUL","verificada_mw":18055,"hora":"11:28","recorde_mw":22978,"recorde_data":"2025-02-11","recorde_hora":"14:39"},\n    {"subsistema":"NE","verificada_mw":19009,"hora":"22:28","recorde_mw":19421,"recorde_data":"2026-12-17","recorde_hora":"22:41"},\n    {"subsistema":"N","verificada_mw":10284,"hora":"23:04","recorde_mw":11700,"recorde_data":"2026-11-25","recorde_hora":"14:29"}\n  ],\n  "curtailment":{\n    "data":"2026-12-29","criterio":"GNRa",\n    "fontes":{\n      "Total":{"corte_mwmed":4270,"geracao_mwmed":23880,"potencial_mwmed":28150,"pct":15.2,"motivos":{"energetico":3926,"confiabilidade":336,"indisponibilidade_externa":7}},\n      "Eólica":{"corte_mwmed":3295,"geracao_mwmed":17662,"potencial_mwmed":20957,"pct":15.7,"motivos":{"energetico":3027,"confiabilidade":263,"indisponibilidade_externa":5}},\n      "Solar":{"corte_mwmed":975,"geracao_mwmed":6218,"potencial_mwmed":7193,"pct":13.6,"motivos":{"energetico":899,"confiabilidade":73,"indisponibilidade_externa":3}}\n    }\n  }\n}\n'
REF = dt.date(2026,12,30)

class TestIpdoAgent(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads(FIXTURE)

    def test_publications(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw=Path(tmp); p=raw/"agente"; p.mkdir()
            (p/"2026-12-29.json").write_text(FIXTURE)
            docs=load_publications(raw, REF)
        self.assertEqual(len(docs),1)
        day=docs[0]
        self.assertEqual(day["demanda"][0]["recorde_hora"],"14:00")
        self.assertEqual(day["demanda"][0]["recorde_dia_semana"],"segunda-feira")
        self.assertEqual(day["curtailment"]["fontes"][0]["corte_mwmed"],4270)

    def test_invalid_data(self):
        for mutate in (
            lambda d: d["demanda"][0].update(recorde_hora="25:00"),
            lambda d: d["demanda"][0].update(recorde_mw=1),
            lambda d: d["demanda"].pop(),
            lambda d: d.update(validacao_publica=False),
            lambda d: d["curtailment"]["fontes"]["Total"].update(pct=99),
        ):
            with self.subTest(mutate=mutate):
                d=copy.deepcopy(self.raw);mutate(d)
                with self.assertRaises(ValueError): validate(d,REF)

    def test_partial_does_not_relabel_previous_edition(self):
        previous = {"data":"2026-12-28","balanco":[{"fonte":"Carga","verificado":10}]}
        docs = [validate(self.raw, REF)]
        self.assertEqual(merge_sections([previous],docs),[previous])

    def test_merge_same_day(self):
        doc=copy.deepcopy(self.raw)
        doc["origem"]="excel-sintegre"
        doc["secoes"]={"destaques":["Texto equivalente à publicação pública."]}
        previous={"data":"2026-12-29","origem":"pdf-ons","balanco":[],"diagnostico_texto":{}}
        result=merge_sections([previous],[validate(doc,REF)])[0]
        self.assertEqual(result["destaques"],doc["secoes"]["destaques"])
        self.assertEqual(result["fontes_secoes"]["destaques"],"excel-sintegre")
        self.assertNotIn("diagnostico_texto",result)
        self.assertEqual(result["demanda_7"]["recorde_hora"],"14:00")
        self.assertEqual(result["balanco"],[])

    def test_only_latest_pdf_when_excel_older(self):
        excel = {"data":"2026-12-28","origem":"excel-sintegre","secoes":{"destaques":["Excel 28"],"restricoes":[{"subsistema":"NE","maximo_mw":5226}]}}
        pdf = {"data":"2026-12-29","origem":"pdf-ons","secoes":{"destaques":["PDF 29"],"restricoes":[{"subsistema":"NE","maximo_mw":10886}]}}
        rows=select_narratives([excel,pdf],{"data":"2026-12-29"})
        self.assertEqual([(r["origem"],r["data"]) for r in rows],[("pdf-ons","2026-12-29")])
        self.assertEqual(rows[0]["restricoes"][0]["maximo_mw"],10886)

    def test_same_day_excel_not_duplicated(self):
        excel={"data":"2026-12-29","origem":"excel-sintegre","secoes":{"destaques":["Excel"],"restricoes":[]}}
        pdf={"data":"2026-12-29","origem":"pdf-ons","secoes":{"destaques":["PDF"],"restricoes":[]}}
        rows=select_narratives([excel,pdf],{"data":"2026-12-29"})
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["origem"],"excel-sintegre")
        self.assertEqual(rows[0]["destaques"],["Excel"])

    def test_newer_edition_without_narrative_never_shows_old_text(self):
        excel={"data":"2026-12-28","origem":"excel-sintegre","secoes":{"destaques":["Excel antigo"],"restricoes":[]}}
        pdf={"data":"2026-12-29","origem":"pdf-ons","secoes":{}}
        rows=select_narratives([excel,pdf],{"data":"2026-12-28"})
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["data"],"2026-12-29")
        self.assertEqual(rows[0]["destaques"],[])
        self.assertEqual(select_narratives([excel],{"data":"2026-12-30","origem":"pdf-ons","destaques":["Novo"],"restricoes":[]})[0]["destaques"],["Novo"])

    def test_invalid_json_does_not_block_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw=Path(tmp);p=raw/"agente";p.mkdir()
            (p/"2026-12-29.json").write_text("invalid")
            self.assertEqual(load_publications(raw,REF),[])

if __name__=="__main__":unittest.main()
