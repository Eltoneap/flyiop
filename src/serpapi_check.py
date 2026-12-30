"""Varredura da SerpApi (fonte principal desde 30/12/2026) e leitura do que
ela trouxe para o alerta de voo direto.

Roda como passo próprio do daily.yml, antes de main.py: consulta, grava em
`weekend_radar_grid`/`weekend_radar_reading` com `source = 'serpapi'` e para
por aí. Quem envia alerta de preço continua sendo só main.py.

Limites: 4 consultas por varredura, 2 varreduras por dia de Brasília, nenhuma
antes das 6h e com pelo menos 10h entre elas (alvo: rodadas das 7h23 e 19h23),
248 consultas por mês. Cada consulta é contada no banco
ANTES de sair; se não der para contar, ela não sai. Nada é tentado de novo.
"""
import os
import sys
from datetime import date, datetime, timedelta, timezone

from buying_window import window_label
from radar_check import (
    RADAR_WINDOW_DAYS,
    _grid_index_with_swept_at,
    _leg_airport,
    _priced_leg_with_swept_at,
    pending_dates_by_direction,
    save_prices,
)
from rules import cooldown_blocks_alert, is_suspicious_price
from scrape_schedule import current_brt_date
from serpapi_client import DEPART_FROM_15H, SERPAPI_MAX_RANGE_DAYS, SerpApiError, fetch_calendar
from supabase_client import (
    DEFAULT_SETTINGS,
    DEFAULT_SYSTEM_CONFIG,
    SERPAPI_STATE_KEY,
    SOURCE_SERPAPI,
    get_json_state,
    get_last_weekend_leg_alert,
    get_system_config,
    get_weekend_leg_price_history,
    get_weekend_radar_grid_for_dates,
    set_json_state,
)
from telegram_notifier import build_serpapi_failure_message, send_message
from weekends import BSB, date_candidates, future_date_candidates, get_active_legs, pending_legs, resolve_buying_cutoff

SERPAPI_MONTHLY_LIMIT = 248  # teto rígido, por mês de Brasília: 31 dias x 8
SWEEPS_PER_DAY = 2
SWEEP_INTERVAL_HOURS = 10
FIRST_SWEEP_HOUR = 6  # hora de Brasília: nada de alerta de madrugada


def _parse(iso_datetime: str) -> datetime:
    return datetime.fromisoformat(iso_datetime.replace("Z", "+00:00"))


def plan_queries(legs: list[dict], now: datetime) -> list[dict]:
    """1 consulta por direção com perna pendente: da primeira à última data
    pendente, dentro do alcance e do máximo de dias da engine."""
    today = date.fromisoformat(current_brt_date())
    start = max(today, now.date())  # às 21h de Brasília o UTC já virou o dia
    reach = today + timedelta(days=RADAR_WINDOW_DAYS)
    queries = []
    for (origin, destination), dates in pending_dates_by_direction(legs, start, reach).items():
        if not dates:
            continue
        end = min(dates[-1], dates[0] + timedelta(days=SERPAPI_MAX_RANGE_DAYS - 1))
        if end < dates[-1]:
            print(f"[serpapi] {origin}→{destination}: datas depois de {end} ficam fora (máximo de "
                  f"{SERPAPI_MAX_RANGE_DAYS} dias por consulta)")
        queries.append({"origin": origin, "destination": destination, "from": dates[0], "to": end,
                        "dates": [d.isoformat() for d in dates if d <= end]})
    return queries


def _warn(state: dict, today: str, reason: str) -> None:
    """No máximo 1 aviso por dia de Brasília; o log registra todos."""
    print(f"[serpapi] FALHA: {reason}")
    if state.get("alert_day") == today:
        return
    send_message(build_serpapi_failure_message(reason, state.get("last_success_at")))
    state["alert_day"] = today
    set_json_state(SERPAPI_STATE_KEY, state)


def run_sweep(system_config: dict) -> dict:
    if system_config.get("price_source") != SOURCE_SERPAPI:
        print("[serpapi] desligada (price_source) — nada a consultar")
        return {"ran": False, "reason": "off"}

    now = datetime.now(timezone.utc)
    today = current_brt_date()
    state = get_json_state(SERPAPI_STATE_KEY)
    if state.get("month") != today[:7]:
        state = {**state, "month": today[:7], "queries": 0}
    if state.get("day") != today:
        state = {**state, "day": today, "sweeps": 0}

    if (now - timedelta(hours=3)).hour < FIRST_SWEEP_HOUR:
        print(f"[serpapi] antes das {FIRST_SWEEP_HOUR}h de Brasília — nenhuma varredura")
        return {"ran": False, "reason": "too_early"}
    last = state.get("last_sweep_at")
    if state["sweeps"] >= SWEEPS_PER_DAY:
        print(f"[serpapi] as {SWEEPS_PER_DAY} varreduras de hoje já foram feitas")
        return {"ran": False, "reason": "done_today"}
    if last and now - _parse(last) < timedelta(hours=SWEEP_INTERVAL_HOURS):
        print(f"[serpapi] última varredura há menos de {SWEEP_INTERVAL_HOURS}h")
        return {"ran": False, "reason": "too_soon"}

    buying_cutoff, _ = resolve_buying_cutoff(system_config)
    queries = plan_queries(pending_legs(get_active_legs(), buying_cutoff), now)
    if not queries:
        print("[serpapi] nenhuma perna pendente ao alcance")
        return {"ran": False, "reason": "nothing_pending"}

    api_key = (os.environ.get("SERPAPI_API_KEY") or "").strip()
    if not api_key:
        _warn(state, today, "a chave SERPAPI_API_KEY não está cadastrada no GitHub")
        return {"ran": False, "reason": "no_key"}
    if state["queries"] + len(queries) > SERPAPI_MONTHLY_LIMIT:
        _warn(state, today, f"o limite de {SERPAPI_MONTHLY_LIMIT} consultas do mês foi atingido")
        return {"ran": False, "reason": "monthly_limit"}

    # Mesmo horário para a varredura inteira: é o "visto às" do alerta.
    swept_at = now.isoformat()
    state["sweeps"] += 1
    state["last_sweep_at"] = swept_at
    problems = []
    rows_written = 0
    for query in queries:
        label = f"{query['origin']}→{query['destination']} {query['from']}..{query['to']}"
        state["queries"] += 1
        set_json_state(SERPAPI_STATE_KEY, state)
        try:
            prices = fetch_calendar(query["origin"], query["destination"], query["from"], query["to"], api_key,
                                    outbound_times=DEPART_FROM_15H if query["destination"] == BSB else None)
        except SerpApiError as error:
            print(f"[serpapi] {label}: {error.reason} ({error.detail or 'sem detalhe'})")
            problems.append(error.reason)
            if error.stop:
                break
            continue
        rows = [{"origin": query["origin"], "destination": query["destination"], "flight_date": day,
                 "price": price, "currency": "BRL", "swept_at": swept_at, "source": SOURCE_SERPAPI}
                for day, price in sorted(prices.items())]
        written, failed = save_prices(rows, query["dates"])
        rows_written += written
        if failed:
            problems.append("não foi possível gravar os preços no banco")
        with_price = sum(d in prices for d in query["dates"])
        print(f"[serpapi] {label}: {len(prices)} datas com voo direto, "
              f"{with_price}/{len(query['dates'])} pendentes com preço")

    print(f"[serpapi] varredura {state['sweeps']}/{SWEEPS_PER_DAY} do dia: {rows_written} linhas gravadas, "
          f"{state['queries']}/{SERPAPI_MONTHLY_LIMIT} consultas no mês")
    if problems:
        _warn(state, today, "; ".join(dict.fromkeys(problems)))
    else:
        state["last_success_at"] = swept_at
        set_json_state(SERPAPI_STATE_KEY, state)
    return {"ran": True, "ok": not problems, "rows_written": rows_written}


# ----------------------------------------------------------------------------
# Leitura para main.py. Nada aqui consulta a SerpApi.
# ----------------------------------------------------------------------------

FRESH_HOURS = 24  # mesmo prazo do site (docs/js/leg-price.js)


def load_direct_grid(legs: list[dict]) -> list[dict]:
    """Preços da SerpApi de menos de 24h: ida desde as 15h, volta de domingo."""
    since = datetime.now(timezone.utc) - timedelta(hours=FRESH_HOURS)
    dates = [d for leg in legs for _, d in date_candidates(leg)]
    return get_weekend_radar_grid_for_dates(dates, since.isoformat(), SOURCE_SERPAPI)


def latest_sweep_only(grid: list[dict]) -> list[dict]:
    """De cada trecho, só a busca mais recente: data que sumiu nela não alerta
    com o preço da anterior. Por trecho, e não por horário, porque a busca das
    23h23 só é avisada depois das 6h, e o atraso do GitHub não tem limite fixo;
    se a busca da manhã falhar num trecho, vale nele a da noite."""
    newest: dict[tuple[str, str], str] = {}
    for row in grid:
        route = (row["origin"], row["destination"])
        if route not in newest or _parse(row["swept_at"]) > _parse(newest[route]):
            newest[route] = row["swept_at"]
    return [row for row in grid if row["swept_at"] == newest[row["origin"], row["destination"]]]


def cheapest_direct(leg: dict, grid_by_key: dict, today: str) -> dict | None:
    """O mais barato da perna entre GIG e SDU. Empate: GIG primeiro."""
    options = []
    for _, day in future_date_candidates(leg, today):
        priced = _priced_leg_with_swept_at(leg, grid_by_key, day)
        if priced:
            options.append((day, *priced))
    if not options:
        return None
    day, origin, destination, price, seen_at = min(options, key=lambda o: o[3])
    return {"leg_id": leg["id"], "direction": leg["direction"], "date": day, "price": price, "seen_at": seen_at,
            "origin": origin, "destination": destination, "airport": _leg_airport(leg, origin, destination)}


def direct_alert_items(legs: list[dict], grid: list[dict], system_config: dict,
                       settings_by_user: dict[str, dict]) -> list[dict]:
    """Pernas com voo direto abaixo ou igual ao teto, com quem avisar. Vale o
    intervalo de repetição de sempre (dias e queda mínima de cada usuário), só
    entre alertas da SerpApi: um alerta da Travelpayouts, que pode ser de voo
    com escala, não segura o de voo direto. A mesma leitura nunca avisa duas
    vezes. Preço suspeito sai com aviso, nunca some."""
    today = current_brt_date()
    grid_by_key = _grid_index_with_swept_at(grid)
    threshold = float(system_config.get("suspicious_below_avg_pct") or DEFAULT_SETTINGS["suspicious_below_avg_pct"])
    items = []
    for leg in legs:
        best = cheapest_direct(leg, grid_by_key, today)
        if best is None:
            continue
        users = []
        for user_id, ceiling in sorted((leg.get("ceilings_by_user") or {}).items()):
            if ceiling is None or best["price"] > float(ceiling):
                continue
            last = get_last_weekend_leg_alert(leg["id"], "ceiling", user_id, source=SOURCE_SERPAPI)
            if last and _parse(last["sent_at"]) >= _parse(best["seen_at"]):
                continue
            if cooldown_blocks_alert(last, best["price"], settings_by_user.get(user_id) or DEFAULT_SETTINGS):
                print(f"[serpapi] {best['origin']}→{best['destination']} {best['date']} R$ {best['price']:.2f}: "
                      "já avisado, sem repetir")
                continue
            users.append({"user_id": user_id, "ceiling": float(ceiling)})
        if users:
            history = [float(h["price"]) for h in get_weekend_leg_price_history(leg["id"], days=90)]
            items.append({**best, "users": users, "window": window_label(best["date"], today, system_config),
                          "suspicious": is_suspicious_price(best["price"], history, threshold)})
    return items


def main() -> int:
    run_sweep({**DEFAULT_SYSTEM_CONFIG, **(get_system_config() or {})})
    return 0


if __name__ == "__main__":
    sys.exit(main())
