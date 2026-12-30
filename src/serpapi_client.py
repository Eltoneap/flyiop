"""Consulta à SerpApi, engine `google_flights_calendar` (fonte principal desde
30/12/2026): 1 acesso por chamada, sem nova tentativa, só voo direto.

A CHAVE NUNCA SAI DAQUI. A SerpApi exige a chave na URL, e os erros da
`requests` trazem a URL inteira no texto. Por isso nenhum erro original sai
deste módulo: vira `SerpApiError`, com texto escrito aqui, sem a exceção de
origem encadeada. O detalhe que a SerpApi devolve só sai com a chave apagada.

Documentação: https://serpapi.com/google-flights-calendar-api
"""
from datetime import date
from urllib.parse import quote

import requests

SERPAPI_URL = "https://serpapi.com/search.json"
SERPAPI_TIMEOUT_SECONDS = (10, 90)
SERPAPI_MAX_RANGE_DAYS = 200  # limite da engine, contando as duas pontas
# Hora de partida, começo e fim (30/12/2026). Pela documentação, cada número é o
# começo de uma hora e o fim entra inteiro: 15,23 vai das 15h à meia-noite.
DEPART_FROM_15H = "15,23"
NONSTOP_ONLY = "1"  # 0 = qualquer, 1 = só direto, 2 = até 1 parada, 3 = até 2

# Erros da conta: as próximas consultas falhariam do mesmo jeito.
ACCOUNT_ERRORS = {
    401: "chave recusada pela SerpApi",
    403: "a conta da SerpApi não tem permissão para esta consulta",
    429: "cota ou limite de uso da SerpApi esgotado",
}


class SerpApiError(Exception):
    """`reason` é texto fixo nosso, pode ir ao Telegram. `detail` é o que a
    SerpApi disse, sem a chave: só para o log. `stop` = não adianta seguir."""

    def __init__(self, reason: str, detail: str = "", stop: bool = False):
        self.reason = reason
        self.detail = detail
        self.stop = stop
        super().__init__(reason)


def _without_key(text, api_key: str) -> str:
    text = str(text or "")
    for form in (api_key, quote(api_key, safe="")):
        text = text.replace(form, "***")
    return text[:200]


def fetch_calendar(origin: str, destination: str, start: date, end: date, api_key: str,
                   outbound_times: str | None = None) -> dict[str, float]:
    """{data ISO: menor preço em reais de voo direto, só ida}. Data sem voo
    direto (no horário pedido em `outbound_times`, se houver) não aparece.
    Qualquer problema vira `SerpApiError`."""
    params = {
        "engine": "google_flights_calendar",
        "departure_id": origin,
        "arrival_id": destination,
        "type": "2",  # só ida
        "date_range_start": start.isoformat(),
        "date_range_end": end.isoformat(),
        "stops": NONSTOP_ONLY,
        "currency": "BRL",
        "gl": "br",
        "hl": "pt-br",
        "adults": "1",
        "travel_class": "1",  # econômica
        "api_key": api_key,
    }
    if outbound_times:
        params["outbound_times"] = outbound_times
    failure = None
    response = None
    try:
        # Sem redirecionamento: a chave não segue para outro endereço.
        response = requests.get(SERPAPI_URL, params=params, timeout=SERPAPI_TIMEOUT_SECONDS, allow_redirects=False)
    except requests.RequestException as error:
        failure = type(error).__name__
    # Fora do `except`, para o erro original (com a URL) não ir junto.
    if failure:
        raise SerpApiError("sem resposta da SerpApi", failure)

    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        body = {}
    detail = _without_key(body.get("error"), api_key)

    if response.status_code != 200:
        status = response.status_code
        raise SerpApiError(ACCOUNT_ERRORS.get(status, f"a SerpApi respondeu com erro HTTP {status}"),
                           detail, stop=status in ACCOUNT_ERRORS)
    if body.get("error"):
        raise SerpApiError("a SerpApi não trouxe resultado", detail)

    # Se a SerpApi disser que usou outro filtro, o preço não serve.
    used = body.get("search_parameters") or {}
    for name in ("stops", "currency", "type", "outbound_times"):
        if name in params and name in used and str(used[name]) != params[name]:
            raise SerpApiError("a SerpApi ignorou um filtro da consulta", name)

    prices = {}
    for item in body.get("prices") or []:
        day, price = item.get("outbound_date"), item.get("price")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0:
            continue
        if isinstance(day, str) and start.isoformat() <= day <= end.isoformat():
            prices[day] = float(price)
    if not prices:
        raise SerpApiError("a SerpApi não trouxe nenhum preço")
    return prices
