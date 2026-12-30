"""Acesso às consultas do `fli` com 1 acesso por consulta e leitura da recusa
do Google (30/12/2026).

Dois problemas da biblioteca que este módulo resolve por fora, sem alterá-la:

- RECUSA LIDA COMO "SEM VOO": quando recusa a consulta, o Google responde HTTP
  200 com um código de erro (visto na prática: 13) e sem dados. A versão atual
  do `fli` lê isso como "nenhum voo". Confirmado no teste de 30/12/2026 (run
  52759141986, PLANO-ATIVO.md).
- NOVAS TENTATIVAS ESCONDIDAS: o cliente do `fli` repete sozinho até 3 vezes
  em erro de rede ou HTTP. O teto diário conta consultas; repetição escondida
  o furaria, e insistir depois de um 429 é o contrário de recuar.
"""
import json

HTTP_REFUSALS = (403, 429)


class QueryRefused(Exception):
    """O Google recusou a consulta. Não quer dizer que não há voo."""

    def __init__(self, code):
        self.code = code
        super().__init__(f"recusada pelo Google (erro {code})")


def refusal_code(text: str):
    """Código de erro de uma resposta `wrb.fr` recusada; None se ela trouxe
    dados ou não é uma recusa. Formato da recusa:
    `["wrb.fr", null, null, null, null, [13, ...]]`."""
    decoder = json.JSONDecoder()
    code = None
    position = text.find("[")
    while position != -1:
        try:
            block, end = decoder.raw_decode(text, position)
        except ValueError:
            position = text.find("\n[", position + 1)
            position = position + 1 if position != -1 else -1
            continue
        for row in block:
            if not isinstance(row, list) or not row or row[0] != "wrb.fr":
                continue
            if len(row) > 2 and isinstance(row[2], str) and row[2]:
                return None  # veio dado: não é recusa
            if len(row) > 5 and isinstance(row[5], list) and row[5] and code is None:
                code = row[5][0]
        position = text.find("[", end)
    return code


class SingleAccessClient:
    """Embrulha o cliente do `fli`: 1 acesso por chamada e guarda em `refusal`
    o código de erro, se o Google recusou."""

    def __init__(self, client):
        self._client = client
        self.refusal = None

    def post(self, url: str, **kwargs):
        # `__wrapped__` é o `post` original, sem o `@retry` que o envolve.
        original = getattr(type(self._client).post, "__wrapped__", None)
        try:
            response = original(self._client, url, **kwargs) if original else self._client.post(url, **kwargs)
        except Exception as error:
            status = getattr(error, "status_code", None)
            if status in HTTP_REFUSALS:
                self.refusal = f"HTTP {status}"
            raise
        self.refusal = refusal_code(response.text)
        return response


def single_access(search) -> SingleAccessClient:
    """Troca o cliente de um `SearchFlights`/`SearchDates` já criado."""
    search.client = SingleAccessClient(search.client)
    return search.client
