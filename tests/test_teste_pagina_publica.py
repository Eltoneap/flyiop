"""Teste local de scripts/teste_pagina_publica (Partes A e B).

100% com respostas simuladas: a sessão HTTP é falsa e a de verdade é
bloqueada em `setUpModule`, então nenhum teste consegue chegar ao Google.

O ambiente do projeto só tem a versão atual do `fli`; as classes que precisam
da v0.11.0 são puladas aqui e rodam num ambiente com aquele commit (onde a
Parte A é que é pulada):
    <venv com fli 99693fa>/bin/python -m pytest -q tests/test_teste_pagina_publica.py
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import unittest
from unittest.mock import patch
from urllib.parse import unquote

RAIZ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(RAIZ, "scripts", "teste_pagina_publica"))

import comum  # noqa: E402
import versao_atual  # noqa: E402
import versao_nova  # noqa: E402

TEM_V011 = importlib.util.find_spec("fli.search._tfs") is not None
SEGREDO = "SEGREDO-DA-SESSAO"
URL_PAGINA = "https://www.google.com/travel/flights"

_bloqueio_de_rede = patch("curl_cffi.requests.Session.request", side_effect=AssertionError("rede real no teste"))


def setUpModule():
    _bloqueio_de_rede.start()


def tearDownModule():
    _bloqueio_de_rede.stop()


class Resposta:
    def __init__(self, texto="", status=200, url=f"{URL_PAGINA}?tfs={SEGREDO}", location=None):
        self.text = texto
        self.content = texto.encode("utf-8")
        self.status_code = status
        self.url = url
        self.headers = {"content-type": "text/html", "set-cookie": f"NID={SEGREDO}"}
        self.cookies = {"NID": SEGREDO}
        if location:
            self.headers["location"] = location

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class SessaoFalsa:
    """Devolve as respostas em ordem; a última se repete. Exceção é lançada."""

    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.pedidos = []

    def request(self, metodo, url, **kwargs):
        self.pedidos.append((metodo, url, kwargs))
        item = self.respostas[min(len(self.pedidos), len(self.respostas)) - 1]
        if isinstance(item, Exception):
            raise item
        return item


def wrb(interno, codigo=None):
    linha = ["wrb.fr", None, json.dumps(interno) if interno is not None else None, None, None,
             [codigo] if codigo is not None else None, "generic"]
    corpo = json.dumps([linha])
    rodape = json.dumps([["di", 25], ["af.httprm", 24, "1", 7]])
    # O tamanho declarado inclui as duas quebras de linha em volta do bloco.
    return Resposta(f")]}}'\n\n{len(corpo) + 2}\n{corpo}\n{len(rodape) + 2}\n{rodape}\n")


ERRO_13 = wrb(None, 13)


def trecho(origem, destino, saida, chegada, data=(2027, 7, 30)):
    t = [None] * 32
    t[3], t[6], t[8], t[10], t[11] = origem, destino, list(saida), list(chegada), 110
    t[20], t[21], t[22] = list(data), list(data), ["G3", "1234", None, "Gol"]
    return t


def voo(preco, *trechos, companhia="Gol"):
    detalhe = [None] * 23
    detalhe[0], detalhe[1], detalhe[2], detalhe[9] = "G3", [companhia], list(trechos), 110
    return [detalhe, [[None, preco] if preco is not None else [], ""]]


def pagina(dados, titulo="Google Voos"):
    return Resposta(
        f"<html><head><title>{titulo}</title></head><body>corpo-html-secreto"
        f"<script>AF_initDataCallback({{key: 'ds:0', hash: '1', data:[], sideChannel: {{}}}});</script>"
        f"<script>AF_initDataCallback({{key: 'ds:1', hash: '2', data:{json.dumps(dados)}, sideChannel: {{}}}});</script>"
        "</body></html>"
    )


def pagina_com_voos(*voos):
    return pagina([None, None, [list(voos)], None])


PAGINA_VAZIA = pagina([None, None, [[]], None])
VERIFYING = Resposta("<html><title>Verifying...</title><script src='/sgsync?x=1'></script></html>")


def rodar(modulo, *respostas, limite=None):
    """(código de saída, cliente, sessão, pausas, log) de uma parte do teste."""
    sessao = SessaoFalsa(*respostas)
    cliente = comum.ClienteContado(limite or modulo.LIMITE_DE_CONSULTAS, sessao)
    pausas, saida = [], io.StringIO()
    with contextlib.redirect_stdout(saida), patch.dict(os.environ):
        os.environ.pop("GITHUB_STEP_SUMMARY", None)
        codigo = modulo.executar(cliente, dormir=pausas.append)
    return codigo, cliente, sessao, pausas, saida.getvalue()


def linha_do_log(log, etiqueta):
    """O JSON da primeira linha cuja etiqueta começa com `etiqueta`."""
    for linha in log.splitlines():
        if linha.startswith(f"[teste] {etiqueta}"):
            return json.loads(linha[linha.index(": {") + 2:])
    raise AssertionError(f"sem linha {etiqueta!r} em:\n{log}")


class ClienteContadoTest(unittest.TestCase):
    def test_limite_barra_antes_de_acessar(self):
        sessao = SessaoFalsa(Resposta("ok"))
        cliente = comum.ClienteContado(2, sessao)
        cliente.get("https://x/")
        cliente.post("https://x/")
        for _ in range(3):
            with self.assertRaises(comum.ParadaDoTeste) as contexto:
                cliente.get("https://x/")
            self.assertEqual(contexto.exception.regra, "limite_de_consultas")
        self.assertEqual(len(sessao.pedidos), 2)

    def test_nunca_segue_redirecionamento_mesmo_se_a_biblioteca_pedir(self):
        sessao = SessaoFalsa(Resposta("ok"))
        comum.ClienteContado(1, sessao).get("https://x/", allow_redirects=True, impersonate="chrome")
        self.assertIs(sessao.pedidos[0][2]["allow_redirects"], False)
        self.assertEqual(sessao.pedidos[0][2]["impersonate"], "chrome")

    def test_depois_de_parar_nao_acessa_mais(self):
        for resposta, regra in (
            (Resposta("", 429), "http_429"),
            (Resposta("", 403), "http_403"),
            (Resposta("", 302, location="https://www.google.com/sorry/index?q=abc"), "redirecionamento"),
            (ConnectionError("falhou"), "erro_de_rede"),
        ):
            with self.subTest(regra=regra):
                sessao = SessaoFalsa(resposta, Resposta("ok"))
                cliente = comum.ClienteContado(6, sessao)
                for _ in range(3):
                    with self.assertRaises(comum.ParadaDoTeste) as contexto:
                        cliente.get("https://x/")
                    self.assertEqual(contexto.exception.regra, regra)
                self.assertEqual((cliente.acessos, len(sessao.pedidos)), (1, 1))


class DiagnosticoTest(unittest.TestCase):
    def test_traz_o_necessario_sem_parametros_cookies_nem_html(self):
        resposta = Resposta(
            f"<html><title> Antes de\n continuar &amp; mais </title>corpo-html-secreto {SEGREDO}</html>", 302,
            location=f"https://consent.google.com/m?continue={SEGREDO}#{SEGREDO}",
        )
        diag = comum.diagnostico(resposta)
        self.assertEqual(diag["endereco_final"], URL_PAGINA)
        self.assertEqual(diag["redireciona_para"], "https://consent.google.com/m")
        self.assertEqual(diag["titulo"], "Antes de continuar & mais")
        self.assertEqual(diag["tamanho_bytes"], len(resposta.content))
        texto = json.dumps(diag)
        for proibido in (SEGREDO, "corpo-html-secreto", "cookie", "NID"):
            self.assertNotIn(proibido, texto)

    def test_erro_de_rede_nao_registra_a_mensagem_original(self):
        cliente = comum.ClienteContado(1, SessaoFalsa(ConnectionError(f"https://x/?tfs={SEGREDO}")))
        with self.assertRaises(comum.ParadaDoTeste) as contexto:
            cliente.get(f"https://x/p?tfs={SEGREDO}")
        self.assertEqual(contexto.exception.diagnostico, {"erro": "ConnectionError", "endereco_final": "https://x/p"})

    def test_titulo_ausente_ou_enorme(self):
        self.assertIsNone(comum.titulo_da_pagina("<html></html>"))
        self.assertEqual(len(comum.titulo_da_pagina(f"<title>{'a' * 999}</title>")), comum.TITULO_MAX)


@unittest.skipIf(TEM_V011, "a Parte A só roda com a versão atual do fli")
class ParteATest(unittest.TestCase):
    """Usa o `fli` instalado de verdade; só a rede é falsa."""

    def test_erro_13_e_lido_e_nao_para(self):
        codigo, cliente, sessao, pausas, log = rodar(versao_atual, ERRO_13)
        self.assertEqual(codigo, 0, log)
        self.assertEqual((cliente.acessos, len(sessao.pedidos)), (2, 2))
        self.assertEqual(pausas, [10])
        self.assertIn("GetShoppingResults", sessao.pedidos[0][1])
        self.assertIn("GetCalendarGraph", sessao.pedidos[1][1])
        for etiqueta in ("A | GetShoppingResults", "A | GetCalendarGraph"):
            self.assertEqual(linha_do_log(log, etiqueta), {"http": 200, "codigo_erro": 13, "com_dados": False})
        self.assertIn("sem dados", log)

    def test_resposta_com_dados(self):
        codigo, cliente, _, _, log = rodar(versao_atual, wrb([None, [["2027-07-02", None, [[None, 300], ""], 1]]]))
        self.assertEqual((codigo, cliente.acessos), (0, 2), log)
        self.assertEqual(linha_do_log(log, "A | GetCalendarGraph"),
                         {"http": 200, "codigo_erro": None, "com_dados": True})

    def test_falha_de_rede_e_bloqueio_nao_sao_tentados_de_novo(self):
        for resposta, regra in (
            (ConnectionError("x"), "erro_de_rede"),
            (Resposta("", 429), "http_429"),
            (Resposta("", 503), "http_503"),
            (Resposta("", 302, location="https://www.google.com/sorry/index?q=1"), "redirecionamento"),
            (VERIFYING, "resposta_fora_do_formato"),
        ):
            with self.subTest(regra=regra):
                codigo, cliente, sessao, _, log = rodar(versao_atual, resposta)
                self.assertEqual((codigo, cliente.acessos, len(sessao.pedidos)), (2, 1, 1), log)
                self.assertEqual(linha_do_log(log, "PAROU")["regra"], regra)

    def test_limite_vale_na_parte_a(self):
        codigo, _, sessao, _, log = rodar(versao_atual, ERRO_13, limite=1)
        self.assertEqual((codigo, len(sessao.pedidos)), (2, 1))
        self.assertEqual(linha_do_log(log, "PAROU")["regra"], "limite_de_consultas")

    def test_leitor_de_resposta(self):
        self.assertIsNone(versao_atual.ler_resposta("<html>[nada]</html>"))
        self.assertIsNone(versao_atual.ler_resposta(""))
        self.assertEqual(versao_atual.ler_resposta(ERRO_13.text), {"codigo_erro": 13, "com_dados": False})


@unittest.skipUnless(TEM_V011, "precisa do fli v0.11.0 (ver docstring do arquivo)")
class ParteBTest(unittest.TestCase):
    IDA = pagina_com_voos(
        voo(450, trecho("SDU", "BSB", (8, 0), (9, 50))),
        voo(390, trecho("GIG", "BSB", (21, 5), (22, 55)), companhia="Latam"),
        voo(320, trecho("GIG", "CNF", (6, 0), (7, 0)), trecho("CNF", "BSB", (8, 0), (9, 20))),
        voo(None, trecho("GIG", "BSB", (10, 0), (11, 50))),
    )

    def test_seis_paginas_seis_acessos(self):
        codigo, cliente, sessao, pausas, log = rodar(versao_nova, self.IDA)
        self.assertEqual((codigo, cliente.acessos, len(sessao.pedidos)), (0, 6, 6), log)
        self.assertEqual(pausas, [10] * 5)
        for metodo, url, kwargs in sessao.pedidos:
            self.assertEqual(metodo, "GET")
            self.assertTrue(url.startswith(URL_PAGINA + "?"))
            self.assertIn("curr=BRL", unquote(url))
            self.assertIs(kwargs["allow_redirects"], False)
        self.assertEqual(len({url for _, url, _ in sessao.pedidos}), 6)

    def test_le_o_mais_barato_de_cada_aeroporto(self):
        dados = linha_do_log(rodar(versao_nova, self.IDA)[4], "B | ida 2027-07-30")
        self.assertEqual((dados["voos"], dados["sem_preco"]), (4, 1))
        self.assertEqual(dados["por_aeroporto"], {"GIG": 3, "SDU": 1})
        self.assertEqual(dados["tamanho_bytes"], len(self.IDA.content))
        gig, sdu = dados["mais_baratos"]
        self.assertEqual((gig["aeroporto"], gig["preco"], gig["escalas"], gig["saida"]),
                         ("GIG", 320.0, 1, "2027-07-30T06:00:00"))
        self.assertEqual((sdu["aeroporto"], sdu["preco"], sdu["companhia"], sdu["escalas"]), ("SDU", 450.0, "Gol", 0))
        self.assertTrue(gig["conferir"].startswith("https://"))

    def test_volta_agrupa_pelo_aeroporto_de_chegada(self):
        volta = pagina_com_voos(voo(300, trecho("BSB", "SDU", (8, 0), (9, 50))),
                                voo(280, trecho("BSB", "GIG", (9, 0), (10, 50))))
        dados = linha_do_log(rodar(versao_nova, volta)[4], "B | volta 2027-07-25")
        self.assertEqual(dados["por_aeroporto"], {"GIG": 1, "SDU": 1})

    def test_bloqueio_para_na_primeira_pagina(self):
        for resposta, regra in (
            (VERIFYING, "verificacao"),
            (Resposta("<title>x</title><div class='g-recaptcha'></div>"), "captcha"),
            (Resposta("<html><title>Outra coisa</title></html>"), "pagina_sem_resultados"),
            (pagina([3, None, [["type.googleapis.com/x.ErrorResponse", []]]]), "erro_do_google_no_lugar_dos_voos"),
            (pagina({"formato": "novo"}), "leitura_falhou"),
            (Resposta("", 302, location="https://www.google.com/sgsync?x=1"), "redirecionamento"),
            (Resposta("", 429), "http_429"),
            (ConnectionError("x"), "erro_de_rede"),
        ):
            with self.subTest(regra=regra):
                codigo, cliente, sessao, _, log = rodar(versao_nova, resposta)
                self.assertEqual((codigo, cliente.acessos, len(sessao.pedidos)), (2, 1, 1), log)
                parada = linha_do_log(log, "PAROU")
                self.assertEqual(parada["regra"], regra)
                self.assertEqual(parada["consultas_feitas"], 1)
                if not isinstance(resposta, Exception):
                    self.assertEqual(parada["endereco_final"], URL_PAGINA)
                    self.assertEqual(parada["tamanho_bytes"], len(resposta.content))
                    self.assertIn("titulo", parada)

    def test_pagina_boa_que_cita_captcha_nao_para(self):
        boa = Resposta(self.IDA.text.replace("</body>", "<script src='recaptcha.js'></script></body>"))
        self.assertEqual(rodar(versao_nova, boa)[0], 0)

    def test_duas_vazias_seguidas_param(self):
        codigo, cliente, _, _, log = rodar(versao_nova, PAGINA_VAZIA)
        self.assertEqual((codigo, cliente.acessos), (2, 2), log)
        self.assertEqual(linha_do_log(log, "PAROU")["regra"], "paginas_vazias_seguidas")
        vazia = linha_do_log(log, "B | ida 2027-07-30 | sem voos")
        self.assertEqual((vazia["titulo"], vazia["endereco_final"]), ("Google Voos", URL_PAGINA))
        self.assertEqual(vazia["blocos_ds"], ["ds:0", "ds:1"])

    def test_vazias_alternadas_nao_param(self):
        paginas = [PAGINA_VAZIA, self.IDA] * 3
        self.assertEqual(rodar(versao_nova, *paginas)[:1], (0,))

    def test_log_nunca_traz_cookie_nem_html(self):
        for resposta in (self.IDA, PAGINA_VAZIA, VERIFYING):
            log = rodar(versao_nova, resposta)[4]
            for proibido in (SEGREDO, "corpo-html-secreto", "<html", "NID"):
                self.assertNotIn(proibido, log)

    def test_sessao_sem_cookie_de_consentimento(self):
        self.assertEqual(len(comum.nova_sessao().cookies), 0)


class TravasTest(unittest.TestCase):
    """O que garante o combinado fora do código Python."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(RAIZ, ".github", "workflows", "teste-pagina-publica.yml"), encoding="utf-8") as f:
            cls.workflow = "\n".join(l for l in f.read().splitlines() if not l.lstrip().startswith("#"))

    def test_total_dentro_da_autorizacao(self):
        self.assertLessEqual(versao_atual.LIMITE_DE_CONSULTAS + versao_nova.LIMITE_DE_CONSULTAS, 10)
        self.assertEqual(len(versao_atual.CONSULTAS), versao_atual.LIMITE_DE_CONSULTAS)
        self.assertEqual(len(versao_nova.DATAS), versao_nova.LIMITE_DE_CONSULTAS)

    def test_commits_combinados(self):
        with open(os.path.join(RAIZ, "requirements.txt"), encoding="utf-8") as f:
            self.assertIn(versao_atual.COMMIT, f.read())
        self.assertEqual(re.findall(r"fli\.git@(\w+)", self.workflow), [versao_atual.COMMIT, versao_nova.COMMIT])

    def test_versao_errada_aborta(self):
        with self.assertRaises(SystemExit):
            comum.conferir_versao("0" * 40)

    def test_workflow_manual_unico_e_sem_segredos(self):
        self.assertNotIn("secrets.", self.workflow)
        self.assertNotIn("schedule", self.workflow)
        self.assertNotIn("push:", self.workflow)
        self.assertIn("workflow_dispatch", self.workflow)
        self.assertIn('"$RUN_NUMBER" != "1"', self.workflow)
        self.assertIn('"$RUN_ATTEMPT" != "1"', self.workflow)
        self.assertNotIn("continue-on-error", self.workflow)
        self.assertNotIn("always()", self.workflow)


if __name__ == "__main__":
    unittest.main()
