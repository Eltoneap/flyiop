"""Radar de calendário — grade de preços via `fli.search.dates.SearchDates`
(endpoint interno `GetCalendarGraph` do Google Flights), validada em produção
real na Etapa 0 (24/08/2026, ver `HISTORICO.md` item 24): devolve o MESMO
preço que `SearchFlights` (0,0% de diferença em 6 comparações), e 1 bloco de
<=61 dias custa 1 requisição HTTP real. Descobre preço em lote, ~305 dias a
partir de "hoje" (teto real da lib, degrada pra vazio sem erro além disso —
não é buraco de cobertura corrigível), fatiado manualmente em blocos <=61
dias e chamado em SEQUÊNCIA, espaçado ~2,5s (mesmo padrão de
`live_check.py`) — `SearchDates.search` só aciona `ThreadPoolExecutor`
quando o INTERVALO PEDIDO numa única chamada passa do teto; fatiar na mão
nunca aciona esse caminho.

Nível RADAR, não PRECISÃO: este módulo só descobre e grava preço em
`weekend_radar_grid` — nunca decide alerta, nunca chama `SearchFlights`,
nunca manda mensagem de perna no Telegram (só o alerta de anomalia, que é
sobre o radar em si, não sobre preço de perna). A seleção de candidatas pra
precisão (`select_precision_candidates`/`load_radar_candidates`, abaixo) é
lógica pura de leitura — quem chama e processa é `main.py`, que segue sendo
o ÚNICO dono do laço de envio de alerta de perna (fan-out por usuário,
cooldown, `degraded_alert`, `insert_weekend_alert_log`). Duplicar esse laço
aqui recriaria exatamente o risco que a Fatia D4 já resolveu.

Kill-switch PRÓPRIO (`system_config.radar_enabled`), separado de
`fast_flights_enabled` — desligar um nunca desliga o outro. Nasce `false`.

Regras não-negociáveis, as mesmas de sempre (`CLAUDE.md`): sequencial,
espaçado, sem proxy, sem evasão. Se a fonte bloquear (ou o volume de dados
cair a zero em blocos seguidos), o radar recua e avisa — nunca contorna.

Desde 30/12/2026 consulta só blocos com perna pendente de compra, em rodadas
pequenas que continuam de onde a anterior parou (`run_sweep`).

RESERVA desde 30/12/2026: a fonte principal é a SerpApi (`serpapi_check.py`).
Este radar só roda com `system_config.price_source = 'fli'`, trocado à mão.
"""
import sys
import time
import traceback
from datetime import date, datetime, timedelta, timezone

from fli.models import Airport, DateSearchFilters, FlightSegment, PassengerInfo, SeatType, TripType
from fli.search.dates import SearchDates

from google_query import QueryRefused, single_access
from live_check import leg_travel_date
from scrape_schedule import current_brt_date
from supabase_client import (
    DEFAULT_SYSTEM_CONFIG,
    RADAR_ROUND_STATE_KEY,
    SOURCE_FLI,
    config_int,
    fli_is_on,
    get_json_state,
    get_recent_radar_confirmations,
    get_system_config,
    get_weekend_radar_grid_for_dates,
    insert_weekend_radar_readings,
    set_json_state,
    upsert_weekend_radar_grid,
)
from telegram_notifier import build_radar_anomaly_message, send_message
from weekends import BSB, GIG, SDU, date_candidates, get_active_legs, pending_legs, resolve_buying_cutoff

RADAR_WINDOW_DAYS = 305  # teto real da SearchDates (Etapa 0) — além disso degrada pra vazio, não é buraco corrigível
RADAR_BLOCK_DAYS = SearchDates.MAX_DAYS_PER_SEARCH  # 61 — nunca pedir intervalo maior que isso numa chamada só
RADAR_DELAY_SECONDS = 2.5  # mesmo espaçamento de live_check.py
RADAR_GRID_MAX_AGE_HOURS = 24  # grade mais velha que isso é tratada como morta pelo gatilho de precisão
RECONFIRM_HOURS = 24  # não reconfirma preço que o radar não viu cair
PRECISION_DIVERGENCE_PCT = 5.0  # tolerância de log entre preço do radar e da precisão
RADAR_MIN_BLOCK_DAYS = 7  # bloco cortado pelo alcance com menos dias que isto espera
RADAR_MIN_RETRY_HOURS = 2  # bloco tentado há menos que isto fica fora da rodada
RADAR_MAX_CONSECUTIVE_EMPTY = 3  # vazios seguidos que param a rodada
RADAR_DIRECTIONS = ((GIG, BSB), (SDU, BSB), (BSB, GIG), (BSB, SDU))
RADAR_CONFIG_URL = "https://eltoneap.github.io/flyiop/config.html"


def pending_dates_by_direction(legs: list[dict], start: date, end: date) -> dict[tuple[str, str], list[date]]:
    """{(origem, destino): datas de voo pendentes em [start, end]}, em ordem.
    Volta conta domingo e segunda. GIG e SDU têm sempre as mesmas datas."""
    by_direction: dict[tuple[str, str], set[date]] = {pair: set() for pair in RADAR_DIRECTIONS}
    for leg in legs:
        days = {date.fromisoformat(d) for _, d in date_candidates(leg)}
        for pair in _radar_airports(leg["direction"]):
            by_direction[pair] |= {d for d in days if start <= d <= end}
    return {pair: sorted(days) for pair, days in by_direction.items()}


def pending_blocks(dates: list[date], end: date) -> list[tuple[date, date]]:
    """Blocos que cobrem todas as datas pendentes: cada um começa na primeira
    data ainda descoberta e cobre até RADAR_BLOCK_DAYS dias (nunca mais, para a
    lib não particionar em paralelo), sem passar de `end`, o alcance da fonte.

    Bloco cortado pelo alcance com menos de RADAR_MIN_BLOCK_DAYS fica fora até
    completar: tão curto, costuma voltar vazio e contaria como falha."""
    blocks = []
    covered_until = None
    for day in dates:
        if covered_until is not None and day <= covered_until:
            continue
        covered_until = min(day + timedelta(days=RADAR_BLOCK_DAYS - 1), end)
        if (covered_until - day).days + 1 >= RADAR_MIN_BLOCK_DAYS:
            blocks.append((day, covered_until))
    return blocks


def search_dates_block(origin: str, destination: str, from_d: date, to_d: date) -> list | None:
    """1 chamada SearchDates pra um bloco <=61 dias. Best-effort: qualquer
    falha (sem resultado, exceção, timeout) vira None — mesmo contrato de
    check_live_price (live_check.py) — nunca derruba a varredura inteira."""
    client = None
    try:
        segment = FlightSegment(
            departure_airport=[[getattr(Airport, origin), 0]],
            arrival_airport=[[getattr(Airport, destination), 0]],
            travel_date=from_d.isoformat(),
        )
        filters = DateSearchFilters(
            trip_type=TripType.ONE_WAY,
            passenger_info=PassengerInfo(adults=1),
            flight_segments=[segment],
            seat_type=SeatType.ECONOMY,
            from_date=from_d.isoformat(),
            to_date=to_d.isoformat(),
        )
        search = SearchDates()
        client = single_access(search)
        results = search.search(filters, currency="BRL", language="pt-BR", country="BR")
        if not results and client.refusal is not None:
            print(f"[radar] RECUSADA {origin}→{destination} {from_d}..{to_d}: {QueryRefused(client.refusal)}")
        return results
    except Exception:
        print(f"[radar] EXCEÇÃO em {origin}→{destination} {from_d}..{to_d}:\n{traceback.format_exc()}")
        return None


def _grid_rows(origin: str, destination: str, results: list | None, swept_at: str) -> list[dict]:
    rows = []
    for entry in results or []:
        flight_date = entry.date[0].date().isoformat()
        rows.append({
            "origin": origin, "destination": destination, "flight_date": flight_date,
            "price": float(entry.price), "currency": entry.currency or "BRL", "swept_at": swept_at,
            "source": SOURCE_FLI,
        })
    return rows


def _plan_round(legs: list[dict], attempts: dict, now: datetime, limit: int) -> tuple[list[dict], int]:
    """(blocos desta rodada, total de blocos pendentes). Ordem: o tentado há
    mais tempo primeiro (nunca tentado antes de todos), depois a data mais
    próxima. É o que faz uma rodada continuar de onde a anterior parou.

    A tentativa é lembrada POR DATA pendente, não por bloco: comprar uma perna
    muda o início dos blocos, e a memória por bloco se perderia."""
    today = date.fromisoformat(current_brt_date())
    # A `fli` recusa data anterior a "hoje" em UTC, que vira às 21h de Brasília.
    start = max(today, now.date())
    end = today + timedelta(days=RADAR_WINDOW_DAYS)
    too_recent = (now - timedelta(hours=RADAR_MIN_RETRY_HOURS)).isoformat()

    blocks = []
    total = 0
    for (origin, destination), dates in pending_dates_by_direction(legs, start, end).items():
        tried = attempts.get(f"{origin}-{destination}", {})
        for from_d, to_d in pending_blocks(dates, end):
            total += 1
            days = [d.isoformat() for d in dates if from_d <= d <= to_d]
            last_try = min(tried.get(d, "") for d in days)
            if last_try <= too_recent:
                blocks.append({"origin": origin, "destination": destination, "from": from_d, "to": to_d,
                               "dates": days, "last_try": last_try})
    blocks.sort(key=lambda b: (b["last_try"], b["from"]))
    return blocks[:limit], total


def save_prices(rows: list[dict], pending_dates: list[str]) -> tuple[int, list[str]]:
    """Grava a grade e o histórico das datas pendentes: (linhas gravadas, o que
    falhou). As duas gravações são independentes: falhar uma não perde a outra
    nem as próximas."""
    readings = [r for r in rows if r["flight_date"] in pending_dates]
    written, failed = 0, []
    for name, save, data in (("grade", upsert_weekend_radar_grid, rows),
                             ("histórico", insert_weekend_radar_readings, readings)):
        try:
            save(data)
            written = max(written, len(data))
        except Exception:
            failed.append(name)
            print(f"[radar] FALHA ao gravar bloco ({name}):\n{traceback.format_exc()}")
    return written, failed


def run_sweep(system_config: dict) -> dict:
    """Uma rodada do radar (30/12/2026): só blocos com perna pendente de
    compra, até `radar_blocks_per_round` por rodada e
    `radar_daily_block_budget` por dia de Brasília, sequencial e espaçada.

    O estado (contador do dia e hora da tentativa por data) é gravado ANTES de
    cada consulta: rodada interrompida continua do bloco seguinte, e consulta
    que não pôde ser contada não sai.

    RADAR_MAX_CONSECUTIVE_EMPTY blocos vazios seguidos param a rodada, com
    aviso no Telegram no máximo 1x por dia. Todo bloco com alguma data é
    gravado, mesmo incompleto; vazio nunca apaga preço bom."""
    if not fli_is_on(system_config):
        print("[radar] fli em reserva (price_source) — varredura não roda")
        return {"ran": False, "reason": "fli_off"}
    if not system_config.get("radar_enabled", False):
        print("[radar] kill-switch desligado (radar_enabled=false) — varredura não roda hoje")
        return {"ran": False, "reason": "kill_switch_off"}

    today_str = current_brt_date()
    state = get_json_state(RADAR_ROUND_STATE_KEY)
    if state.get("date") != today_str:
        state = {**state, "date": today_str, "queries": 0}
    daily_budget = config_int(system_config, "radar_daily_block_budget")
    left = daily_budget - state["queries"]
    if left <= 0:
        print(f"[radar] teto de {daily_budget} consultas do dia já atingido ({today_str}) — pulado")
        return {"ran": False, "reason": "quota_reached"}

    buying_cutoff, _ = resolve_buying_cutoff(system_config)
    legs = pending_legs(get_active_legs(), buying_cutoff)
    limit = min(config_int(system_config, "radar_blocks_per_round"), left)
    blocks, total = _plan_round(legs, state.get("attempts", {}), datetime.now(timezone.utc), limit)
    if not blocks:
        print(f"[radar] nenhum bloco a consultar agora ({total} pendente(s) ao alcance)")
        return {"ran": False, "reason": "nothing_pending"}

    # Só as datas ainda pendentes seguem na memória: o estado não cresce.
    wanted = {d for leg in legs for _, d in date_candidates(leg)}
    attempts = {
        direction: {d: at for d, at in days.items() if d in wanted}
        for direction, days in state.get("attempts", {}).items()
    }
    state["attempts"] = attempts

    checked = rows_written = consecutive_empty = 0
    blocked = False
    for block in blocks:
        if checked > 0:
            time.sleep(RADAR_DELAY_SECONDS)
        swept_at = datetime.now(timezone.utc).isoformat()
        attempts.setdefault(f"{block['origin']}-{block['destination']}", {}).update(
            dict.fromkeys(block["dates"], swept_at)
        )
        state["queries"] += 1
        set_json_state(RADAR_ROUND_STATE_KEY, state)

        results = search_dates_block(block["origin"], block["destination"], block["from"], block["to"]) or []
        checked += 1
        print(f"[radar] {block['origin']}→{block['destination']} {block['from']}..{block['to']}: "
              f"{len(results)} datas com preço")
        if results:
            consecutive_empty = 0
            rows = _grid_rows(block["origin"], block["destination"], results, swept_at)
            rows_written += save_prices(rows, block["dates"])[0]
            continue
        consecutive_empty += 1
        if consecutive_empty >= RADAR_MAX_CONSECUTIVE_EMPTY:
            blocked = True
            print(f"[radar] {consecutive_empty} blocos vazios seguidos — rodada interrompida")
            break

    print(
        f"[radar] rodada concluída: {checked}/{len(blocks)} blocos ({total} pendentes ao alcance), "
        f"{rows_written} linhas gravadas, {state['queries']}/{daily_budget} consultas hoje"
        + (" — PAROU POR VAZIOS" if blocked else "")
    )

    if blocked and state.get("alert_date") != today_str:
        send_message(build_radar_anomaly_message({
            "blocks_checked": checked, "blocks_total": len(blocks),
            "anomalous_blocks": consecutive_empty, "config_url": RADAR_CONFIG_URL,
        }))
        state["alert_date"] = today_str
        set_json_state(RADAR_ROUND_STATE_KEY, state)

    return {"ran": True, "blocked": blocked, "blocks_checked": checked, "rows_written": rows_written}


# ----------------------------------------------------------------------------
# Seleção de candidatas pra PRECISÃO — só leitura, sem efeito colateral.
# Chamada por main.py, que processa as candidatas pelo laço de alerta que já
# existe (check_and_evaluate_leg, o mesmo do lote fli).
# ----------------------------------------------------------------------------

def _radar_airports(direction: str) -> tuple[tuple[str, str], tuple[str, str]]:
    """(origin, destination) pros dois aeroportos do Rio, na direção certa —
    mesma troca consciente de GIG/SDU já usada em live_check.py."""
    if direction == "outbound":
        return (GIG, BSB), (SDU, BSB)
    return (BSB, GIG), (BSB, SDU)


def _grid_index_with_swept_at(grid: list[dict]) -> dict[tuple[str, str, str], tuple[float, str | None]]:
    """{(origin, destination, flight_date): (menor preço, swept_at da linha)}.
    O `swept_at` é a idade REAL do preço, não o horário do run que lê a grade:
    carimbar "agora" fazia um radar_price velho ganhar de um confirmado mais
    novo na tela (correção de 04/09/2026)."""
    grid_by_key: dict[tuple[str, str, str], tuple[float, str | None]] = {}
    for row in grid:
        key = (row["origin"], row["destination"], row["flight_date"])
        price = float(row["price"])
        if key not in grid_by_key or price < grid_by_key[key][0]:
            grid_by_key[key] = (price, row.get("swept_at"))
    return grid_by_key


def _priced_leg_with_swept_at(leg: dict, grid_by_key: dict[tuple[str, str, str], tuple[float, str | None]],
                              travel_date_str: str) -> tuple[str, str, float, str | None] | None:
    """(origem, destino, preço, swept_at) do menor preço entre os dois
    aeroportos do Rio na direção certa, naquela data exata. None se a grade não
    tem nenhum dos dois."""
    airport_pairs = _radar_airports(leg["direction"])
    priced_pairs = [
        (origin, destination, *grid_by_key[(origin, destination, travel_date_str)])
        for origin, destination in airport_pairs
        if (origin, destination, travel_date_str) in grid_by_key
    ]
    if not priced_pairs:
        return None
    return min(priced_pairs, key=lambda p: p[2])


def _leg_airport(leg: dict, radar_origin: str, radar_destination: str) -> str:
    """Qual dos dois aeroportos do Rio (GIG/SDU) deu o menor preço — origem
    pra ida (aeroporto→BSB), destino pra volta (BSB→aeroporto). Mesma
    convenção usada nos campos radar_origin/radar_destination de
    select_precision_candidates, só nomeada pro caso de uso de
    resolve_radar_leg_prices/build_precision_comparison_row, que gravam um
    único aeroporto, não o par (origem, destino)."""
    return radar_origin if leg["direction"] == "outbound" else radar_destination


def select_precision_candidates(legs: list[dict], grid: list[dict], today: date) -> list[dict]:
    """Pura, sem I/O. Regras (decisão 2 do prompt, fechadas na revisão desta
    sessão):

    - perna elegível se leg_travel_date(leg) cai em [hoje, hoje+305];
    - preço do radar = o MENOR entre GIG e SDU disponíveis na grade, na
      direção certa, naquela data exata;
    - `max_ceiling` = MAIOR teto entre os usuários que monitoram a perna
      (leg['ceilings_by_user'], resolvido de weekend_leg_effective) — NUNCA
      queue_ceiling (que é MIN e faria a precisão nunca disparar, em
      silêncio, pro usuário de teto mais alto);
    - candidata se radar <= max_ceiling OU radar < lowest_seen histórico da
      perna (sem margem percentual — decisão fechada, teto real já disparou
      quase sempre com margem);
    - ordem: (radar_price - max_ceiling) crescente — MAIOR FOLGA primeiro,
      não abs(). Sem teto (max_ceiling None, só gatilho por lowest_seen):
      gap = +inf, desempata por último — mesmo padrão de price_gap em
      live_check.py:select_batch;
    - sem corte: o limite por rodada é de quem confirma, que precisa das que
      sobraram para o alerta não confirmado (30/12/2026).

    Perna de volta é avaliada só na data de leg_travel_date (variante
    corrente, ou domingo por default) — domingo E segunda não é escopo desta
    fatia, embora a grade já tenha os dois preços gravados (achado da Etapa
    0), disponíveis pra uso futuro sem trabalho extra de coleta."""
    window_end = today + timedelta(days=RADAR_WINDOW_DAYS)
    grid_by_key = _grid_index_with_swept_at(grid)

    candidates = []
    for leg in legs:
        travel_date_str = leg_travel_date(leg)
        try:
            travel_date = date.fromisoformat(travel_date_str)
        except ValueError:
            continue
        if not (today <= travel_date <= window_end):
            continue

        priced = _priced_leg_with_swept_at(leg, grid_by_key, travel_date_str)
        if priced is None:
            continue
        radar_origin, radar_destination, radar_price, radar_seen_at = priced

        ceilings = [c for c in (leg.get("ceilings_by_user") or {}).values() if c is not None]
        max_ceiling = max(float(c) for c in ceilings) if ceilings else None

        lowest_seen = leg.get("lowest_seen")
        lowest_seen = float(lowest_seen) if lowest_seen is not None else None

        under_ceiling = max_ceiling is not None and radar_price <= max_ceiling
        new_low = lowest_seen is not None and radar_price < lowest_seen
        if not (under_ceiling or new_low):
            continue

        gap = (radar_price - max_ceiling) if max_ceiling is not None else float("inf")
        candidates.append({
            "leg": leg,
            "travel_date": travel_date_str,
            "radar_price": radar_price,
            "radar_origin": radar_origin,
            "radar_destination": radar_destination,
            "radar_airport": _leg_airport(leg, radar_origin, radar_destination),
            "radar_seen_at": radar_seen_at,
            "max_ceiling": max_ceiling,
            "gap": gap,
        })

    candidates.sort(key=lambda c: c["gap"])
    return candidates


def load_radar_grid_for_legs(legs: list[dict]) -> tuple[date, list[dict]]:
    """Lê weekend_radar_grid (só linhas dentro de RADAR_GRID_MAX_AGE_HOURS —
    grade mais velha é tratada como morta) pras datas das pernas dadas.
    Devolve (today, grid): main.py usa a MESMA leitura pra gravar radar_price
    em toda perna dentro do alcance e pra selecionar as candidatas à
    confirmação (Fatia 2, 04/09/2026)."""
    today = date.fromisoformat(current_brt_date())
    dates = [leg_travel_date(leg) for leg in legs]
    since_iso = (datetime.now(timezone.utc) - timedelta(hours=RADAR_GRID_MAX_AGE_HOURS)).isoformat()
    grid = get_weekend_radar_grid_for_dates(dates, since_iso, SOURCE_FLI)
    return today, grid


def prioritize_candidates(candidates: list[dict], recent: list[dict]) -> list[dict]:
    """Ordem de confirmação, dado o que já foi tentado nas últimas
    RECONFIRM_HOURS (`weekend_radar_precision_log`). Pura:

    - já confirmada com preço, no mesmo aeroporto e data, e o radar não caiu
      desde então: sai da lista, a resposta já é conhecida;
    - já tentada sem resposta: vai para o fim, para as que ainda não tiveram
      vez não ficarem sempre atrás das mesmas.

    Mantém a ordem recebida (maior folga primeiro) dentro de cada grupo."""
    confirmed: dict[tuple, float] = {}
    tried = set()
    for row in recent:
        key = (row["leg_id"], row["travel_date"], row["radar_airport"])
        if row["precision_status"] == "ok":
            confirmed[key] = min(float(row["radar_price"]), confirmed.get(key, float("inf")))
        else:
            tried.add(key)

    def key_of(candidate: dict) -> tuple:
        return candidate["leg"]["id"], candidate["travel_date"], candidate["radar_airport"]

    pending = [c for c in candidates if c["radar_price"] < confirmed.get(key_of(c), float("inf"))]
    return sorted(pending, key=lambda c: key_of(c) in tried)


def load_radar_candidates(legs: list[dict], today: date, grid: list[dict]) -> list[dict]:
    """Todas as candidatas à confirmação, em ordem. Sem corte: quem confirma
    (main.confirm_radar_candidates) aplica os limites e precisa saber quais
    sobraram."""
    candidates = select_precision_candidates(legs, grid, today)
    if not candidates:
        return []
    since = (datetime.now(timezone.utc) - timedelta(hours=RECONFIRM_HOURS)).isoformat()
    return prioritize_candidates(candidates, get_recent_radar_confirmations(since))


def resolve_radar_leg_prices(legs: list[dict], grid: list[dict], today: date) -> list[dict]:
    """Preço do radar por perna — TODA perna dentro do alcance da fonte, não
    só as 7-10 candidatas de precisão (Fatia 2, 04/09/2026, fecha o gargalo
    registrado em PLANO-ATIVO.md/HISTORICO.md item 25: "o radar descobre
    preço em lote mas não escreve em weekend_legs"). Pura, sem I/O — mesma
    regra de casamento perna×grade de select_precision_candidates (menor
    preço entre GIG/SDU, mesma janela RADAR_WINDOW_DAYS), mas SEM filtro de
    teto/lowest_seen: aqui é descoberta pra tela, não seleção pra precisão.

    Devolve [{leg_id, radar_price, radar_airport, radar_price_at}] — só as
    pernas pra que a grade já tem preço na data exata. `radar_price_at` é o
    `swept_at` DA LINHA da grade que deu o preço (revisão de 04/09/2026:
    veio de `datetime.now()` — o horário do run que lê a grade, não o da
    varredura que descobriu o preço — na primeira versão desta função; a
    grade pode ter até `RADAR_GRID_MAX_AGE_HOURS` de idade, então isso
    carimbava preço velho como "agora" e o fazia ganhar de um confirmado
    genuinamente mais novo no MAIS RECENTE que o frontend usa pra escolher
    o número principal). Quem escreve é main.py (update_weekend_leg em
    radar_price/radar_price_at/radar_airport) — NUNCA em
    current_price/current_price_at/lowest_seen/weekend_leg_price_history,
    que continuam exclusivos do caminho confirmado (SearchFlights via
    live_check.py, Travelpayouts via weekends.py) — é essa separação que
    mantém o disparo de alerta (decisão 2) intocado."""
    window_end = today + timedelta(days=RADAR_WINDOW_DAYS)
    grid_by_key = _grid_index_with_swept_at(grid)

    rows = []
    for leg in legs:
        travel_date_str = leg_travel_date(leg)
        try:
            travel_date = date.fromisoformat(travel_date_str)
        except ValueError:
            continue
        if not (today <= travel_date <= window_end):
            continue

        priced = _priced_leg_with_swept_at(leg, grid_by_key, travel_date_str)
        if priced is None:
            continue
        radar_origin, radar_destination, radar_price, radar_swept_at = priced
        rows.append({
            "leg_id": leg["id"],
            "radar_price": radar_price,
            "radar_airport": _leg_airport(leg, radar_origin, radar_destination),
            "radar_price_at": radar_swept_at,
        })
    return rows


def log_precision_divergence(candidate: dict, report: dict) -> None:
    """Compara o preço que a precisão (SearchFlights) realmente encontrou
    contra o preço que o radar tinha apontado — sinal de que o radar está
    desalinhado com a realidade. Sinal positivo = precisão mais cara."""
    label = f"{candidate['radar_origin']}→{candidate['radar_destination']} {candidate['travel_date']}"
    radar_price = candidate["radar_price"]

    if report.get("refused"):
        print(f"[radar] CONFIRMAÇÃO RECUSADA {label}  radar R$ {radar_price:.2f} → {report['refused']}")
        return
    if report.get("status") != "ok":
        print(f"[radar] DIVERGÊNCIA VAZIA  {label}  radar R$ {radar_price:.2f} → precisão sem resultado")
        return

    precision_price = float(report["price"])
    diff_pct = (precision_price - radar_price) / radar_price * 100
    via_sdu = f", via {SDU}" if report.get("airport") == SDU else ""
    if abs(diff_pct) <= PRECISION_DIVERGENCE_PCT:
        print(
            f"[radar] precisão ok        {label}  radar R$ {radar_price:.2f} → "
            f"precisão R$ {precision_price:.2f} ({diff_pct:+.1f}%{via_sdu})"
        )
    else:
        print(
            f"[radar] DIVERGÊNCIA        {label}  radar R$ {radar_price:.2f} → "
            f"precisão R$ {precision_price:.2f} ({diff_pct:+.1f}%, tolerância {PRECISION_DIVERGENCE_PCT:.1f}%{via_sdu})"
        )


def build_precision_comparison_row(candidate: dict, report: dict, checked_at: str) -> dict:
    """Linha pra weekend_radar_precision_log (Fatia 2, item 7 da sessão de
    04/09/2026) — persiste a MESMA comparação que log_precision_divergence
    já calcula e só imprime no log do Actions, que expira. Sem ela, o
    checkpoint de reavaliação de 01/12/2026 (PLANO-ATIVO.md, "Checkpoint —
    radar como gatilho de alerta") chegaria sem evidência acumulada.

    `precision_transfers` (revisão de 04/09/2026): número de escalas que a
    PRECISÃO encontrou (`report["transfers"]`, de `SearchFlights` via
    live_check.check_live_price — 0 = direto, >=1 = com conexão). Sem ela,
    o checkpoint de 01/12/2026 não tem como responder "há comparação em
    perna com escala" — `precision_airport` sozinho só diz GIG/SDU, nunca
    número de conexões, e a amostra de hoje é toda voo direto justamente
    por isso ser invisível antes desta coluna.

    Pura — quem grava é main.py, via
    supabase_client.insert_radar_precision_comparison, protegido por
    try/except (falha de persistência não pode derrubar um alerta que já
    saiu, mesmo padrão de insert_alert_log)."""
    leg = candidate["leg"]
    status = report.get("status")
    precision_price = float(report["price"]) if status == "ok" else None
    precision_airport = report.get("airport") if status == "ok" else None
    precision_transfers = report.get("transfers") if status == "ok" else None
    diff_pct = (
        (precision_price - candidate["radar_price"]) / candidate["radar_price"] * 100
        if precision_price is not None else None
    )
    return {
        "leg_id": leg["id"],
        "travel_date": candidate["travel_date"],
        "radar_price": candidate["radar_price"],
        "radar_airport": _leg_airport(leg, candidate["radar_origin"], candidate["radar_destination"]),
        # 'refused' (30/12/2026): o Google recusou, não é "sem voo" ('no_data').
        "precision_status": "refused" if report.get("refused") else status,
        "precision_price": precision_price,
        "precision_airport": precision_airport,
        "precision_transfers": precision_transfers,
        "diff_pct": diff_pct,
        "checked_at": checked_at,
    }


def main() -> int:
    raw_system_config = get_system_config()
    system_config = {**DEFAULT_SYSTEM_CONFIG, **(raw_system_config or {})}
    run_sweep(system_config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
