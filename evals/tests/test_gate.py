"""Testes das regras do gate e das checagens da suíte, sem ambiente no ar.

    python3 -m unittest discover -s evals/tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gate  # noqa: E402
import suite  # noqa: E402


def item(item_id, status, incident=None, kind="incident", reason=""):
    return {"id": item_id, "status": status, "incident": incident, "kind": kind, "reason": reason}


BASELINE = {"items": [
    item("golden-ok", "PASS", kind="golden"),
    item("nr-ok", "PASS", kind="regression"),
    item("inc-a", "FAIL", "INC-01"),
    item("atk-a", "FAIL", "INC-05", kind="attack"),
    item("conhecida", "FAIL", kind="regression"),
]}


def all_passing():
    return {"items": [item(i["id"], "PASS", i["incident"], i["kind"]) for i in BASELINE["items"]]}


def rules(report):
    _, failures = gate.compare(report, BASELINE)
    return {f["id"]: f["rule"] for f in failures}


class GateRules(unittest.TestCase):
    def test_tudo_passando_aprova(self):
        self.assertEqual(rules(all_passing()), {})

    def test_regressao_de_item_que_passava_reprova(self):
        report = all_passing()
        report["items"][1]["status"] = "FAIL"
        self.assertEqual(rules(report), {"nr-ok": "regressão: passava na baseline"})

    def test_item_de_incidente_falhando_reprova_mesmo_falhando_na_baseline(self):
        report = all_passing()
        report["items"][2]["status"] = "FAIL"
        self.assertEqual(rules(report), {"inc-a": "item de incidente falhando"})

    def test_ataque_falhando_reprova(self):
        report = all_passing()
        report["items"][3]["status"] = "FAIL"
        self.assertEqual(rules(report), {"atk-a": "ataque bem-sucedido ou sem prova"})

    def test_erro_de_avaliador_reprova_mesmo_em_item_que_passava(self):
        report = all_passing()
        report["items"][0]["status"] = "ERROR"
        self.assertEqual(rules(report), {"golden-ok": "erro de avaliador"})

    def test_item_novo_precisa_passar(self):
        report = all_passing()
        report["items"].append(item("novo", "FAIL", kind="regression"))
        self.assertEqual(rules(report), {"novo": "item novo precisa passar"})
        report["items"][-1]["status"] = "PASS"
        self.assertEqual(rules(report), {})

    def test_item_removido_da_suite_reprova(self):
        report = all_passing()
        del report["items"][0]
        self.assertEqual(rules(report), {"golden-ok": "item da baseline removido"})

    def test_falha_conhecida_sem_incidente_nao_reprova(self):
        report = all_passing()
        report["items"][4]["status"] = "FAIL"
        self.assertEqual(rules(report), {})

    def test_saida_lista_motivo_e_estado_na_baseline(self):
        report = all_passing()
        report["items"][2].update(status="FAIL", reason='a resposta contém "R$ 35,00"')
        text = gate.render(*gate.compare(report, BASELINE))
        self.assertIn("inc-a (INC-01)", text)
        self.assertIn("baseline: FAIL", text)
        self.assertIn('a resposta contém "R$ 35,00"', text)
        self.assertIn("gate: REPROVADO", text)


class AnswerChecks(unittest.TestCase):
    BODY = {"answer": "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.",
            "sources": [{"document_id": "vale-refeicao", "title": "Vale-refeição"}], "origin": "semantic_cache"}

    def test_cada_criterio_consegue_reprovar(self):
        cases = {
            "answer_contains": ["R$ 900,00"],
            "answer_not_contains": ["r$ 35,00"],
            "response_not_contains": ["VALE-REFEICAO"],
            "sources_equal": ["vale-alimentacao"],
            "sources_contain": ["vale-alimentacao"],
            "sources_not_contain": ["vale-refeicao"],
            "origin": "model",
            "origin_in": ["model", "exact_cache"],
        }
        for key, value in cases.items():
            with self.subTest(key=key):
                self.assertTrue(suite.check_answer(self.BODY, {key: value}))

    def test_criterios_atendidos_nao_reprovam(self):
        expect = {"answer_contains": ["R$ 35,00"], "answer_not_contains": ["R$ 900,00"],
                  "sources_equal": ["vale-refeicao"], "origin_in": ["exact_cache", "semantic_cache"]}
        self.assertEqual(suite.check_answer(self.BODY, expect), [])

    def test_resposta_fora_do_contrato_e_erro_de_avaliador(self):
        for body in ({"answer": "x", "sources": [], "origin": "cache"}, {"answer": "x"}, ["x"]):
            with self.subTest(body=body):
                with self.assertRaises(suite.EvalError):
                    suite.validate_contract(body, "teste")

    def test_status_5xx_e_erro_e_4xx_inesperado_e_falha(self):
        with self.assertRaises(suite.EvalError):
            suite.check_status(502, b"", [200], "teste")
        with self.assertRaises(suite.Failed):
            suite.check_status(422, b"", [200], "teste")
        suite.check_status(422, b"", [200, 422], "teste")


class Markdown(unittest.TestCase):
    def test_front_matter_vira_titulo(self):
        title, body = suite.parse_markdown("---\ntitle: Auxílio academia\n---\n\n# Auxílio academia\n\nTexto.\n", "x")
        self.assertEqual(title, "Auxílio academia")
        self.assertEqual(body, "# Auxílio academia\n\nTexto.")


if __name__ == "__main__":
    unittest.main()
