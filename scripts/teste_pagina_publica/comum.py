"""Peças comuns do teste da página pública do Google Flights (30/12/2026).

Plano e autorização: PLANO-ATIVO.md, "Teste da página pública do Google
Flights". Este módulo não importa o `fli`: vale igual para as duas versões.

A peça central é o `ClienteContado`, que substitui o cliente HTTP da
biblioteca nas DUAS partes do teste. Ele faz 1 acesso por chamada, conta
ANTES de sair para a rede, nunca tenta de novo e nunca segue
redirecionamento. É ele que garante o limite de consultas autorizado, não as
configurações internas do `fli`.
"""
import html
import importlib.metadata
import json
import os
import re
from urllib.parse import urlsplit

TEMPO_LIMITE_SEGUNDOS = 60
TITULO_MAX = 120

# Só para dar nome ao que aconteceu numa página que JÁ veio sem resultados.
# Nunca decide sozinho que uma página boa está bloqueada: a página normal
# também pode citar "recaptcha" num script.
MARCADORES_DE_BLOQUEIO = {
    "verifying": "verificacao",
    "/sgsync": "verificacao",
    "captcha": "captcha",
    "unusual traffic": "trafego_incomum",
    "tráfego incomum": "trafego_incomum",
    "consent.google.com": "consentimento",
    "/travel/flights/unsupported": "navegador_nao_suportado",
}


class ParadaDoTeste(Exception):
    """Uma regra de parada disparou. `regra` é o nome dela; `diagnostico` é o
    que dá para saber da resposta sem fazer outra consulta."""

    def __init__(self, regra: str, diagnostico: dict | None = None):
        self.regra = regra
        self.diagnostico = diagnostico or {}
        super().__init__(regra)


def endereco_sem_parametros(url: str | None) -> str | None:
    """Só esquema, servidor e caminho. A parte depois de `?` e `#` sai sempre:
    nas telas de bloqueio do Google ela carrega identificadores da sessão."""
    if not url:
        return None
    try:
        partes = urlsplit(str(url))
    except ValueError:
        return "(endereço ilegível)"
    servidor = partes.hostname or ""
    if not servidor:
        return partes.path or None
    return f"{partes.scheme}://{servidor}{partes.path}"


def titulo_da_pagina(texto: str) -> str | None:
    achado = re.search(r"<title[^>]*>(.*?)</title>", texto or "", re.S | re.I)
    if not achado:
        return None
    return " ".join(html.unescape(achado.group(1)).split())[:TITULO_MAX] or None


def diagnostico(resposta) -> dict:
    """O suficiente para entender uma resposta sem repetir a consulta: endereço
    final sem parâmetros, título, tamanho e marcas conhecidas de bloqueio.
    Nunca inclui cookies, cabeçalhos completos nem o HTML."""
    texto = getattr(resposta, "text", "") or ""
    cabecalhos = getattr(resposta, "headers", None) or {}
    minusculo = texto.lower()
    return {
        "http": resposta.status_code,
        "endereco_final": endereco_sem_parametros(getattr(resposta, "url", None)),
        "redireciona_para": endereco_sem_parametros(cabecalhos.get("location")),
        "titulo": titulo_da_pagina(texto),
        "tamanho_bytes": len(resposta.content),
        "tipo": cabecalhos.get("content-type"),
        "marcas": sorted({nome for trecho, nome in MARCADORES_DE_BLOQUEIO.items() if trecho in minusculo}),
        "blocos_ds": sorted(set(re.findall(r"key:\s*'(ds:\d+)'", texto))),
    }


class ClienteContado:
    """Cliente HTTP com 1 acesso por chamada e limite rígido.

    Tem a mesma interface (`get`/`post`) que o `fli` usa. Regras:
    - o contador sobe antes do acesso; estourar o limite nunca chega à rede;
    - qualquer coisa diferente de HTTP 200, redirecionamento incluído, vira
      `ParadaDoTeste`;
    - depois de uma parada, nenhum acesso novo sai, mesmo que a biblioteca
      engula a exceção e tente de novo."""

    def __init__(self, limite: int, sessao):
        self.limite = limite
        self.acessos = 0
        self.ultima = None
        self.parada: ParadaDoTeste | None = None
        self._sessao = sessao

    def get(self, url: str, **kwargs):
        return self._acessar("GET", url, **kwargs)

    def post(self, url: str, **kwargs):
        return self._acessar("POST", url, **kwargs)

    def parar(self, regra: str, diag: dict | None = None) -> ParadaDoTeste:
        self.parada = ParadaDoTeste(regra, diag)
        return self.parada

    def _acessar(self, metodo: str, url: str, **kwargs):
        if self.parada is not None:
            raise self.parada
        if self.acessos >= self.limite:
            raise self.parar("limite_de_consultas", {"limite": self.limite})
        self.acessos += 1
        self.ultima = None
        kwargs["allow_redirects"] = False
        kwargs.setdefault("timeout", TEMPO_LIMITE_SEGUNDOS)
        try:
            resposta = self._sessao.request(metodo, url, **kwargs)
        except Exception as erro:
            # Só o tipo: a mensagem do curl pode trazer o endereço completo.
            raise self.parar("erro_de_rede", {
                "erro": type(erro).__name__, "endereco_final": endereco_sem_parametros(url),
            }) from None
        self.ultima = resposta
        if 300 <= resposta.status_code < 400:
            raise self.parar("redirecionamento", diagnostico(resposta))
        if resposta.status_code != 200:
            raise self.parar(f"http_{resposta.status_code}", diagnostico(resposta))
        return resposta


def nova_sessao():
    """Sessão igual à que o `fli` abre, sem o cookie de consentimento que a
    v0.11.0 acrescenta por conta própria."""
    from curl_cffi import requests
    from fli.search.client import Client

    sessao = requests.Session()
    sessao.headers.update(Client.DEFAULT_HEADERS)
    return sessao


def conferir_versao(commit_esperado: str) -> str:
    """Aborta antes de qualquer consulta se o `fli` instalado não for o commit
    combinado. É o que impede rodar por engano com a v0.11.1."""
    pacote = importlib.metadata.distribution("flights")
    origem = json.loads(pacote.read_text("direct_url.json") or "{}")
    commit = origem.get("vcs_info", {}).get("commit_id")
    if commit != commit_esperado:
        raise SystemExit(f"[teste] versão errada do fli: esperado {commit_esperado}, instalado {commit}")
    return f"fli {pacote.version} ({commit[:7]}), curl_cffi {importlib.metadata.version('curl_cffi')}"


def registrar(etiqueta: str, dados: dict) -> None:
    """Uma linha no log do Actions e a mesma linha no resumo do run."""
    linha = f"[teste] {etiqueta}: {json.dumps(dados, ensure_ascii=False)}"
    print(linha, flush=True)
    resumo = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumo:
        with open(resumo, "a", encoding="utf-8") as arquivo:
            arquivo.write(f"```\n{linha}\n```\n")


def registrar_parada(parada: ParadaDoTeste, cliente: ClienteContado) -> None:
    registrar("PAROU", {"regra": parada.regra, "consultas_feitas": cliente.acessos, **parada.diagnostico})
