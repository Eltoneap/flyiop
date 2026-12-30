"""Lote de consulta ao vivo (Google Flights) — fonte primária das pernas de
fim de semana desde a Parte 3 (23/07/2026), depois do veredito da Parte 2: o
cache Travelpayouts é estruturalmente insuficiente pra esse caso de uso (2 de
132 pernas bateram). O Travelpayouts (weekends.py) continua rodando em
paralelo como conferidor secundário, barato e sem risco — nunca mais decide
o preço corrente de uma perna de fim de semana.

Migrado de `fast_flights` pra `fli` em 24/07/2026 (Parte 7): o `fast_flights`
lê um payload SSR do Google (`ds:1`) que provou divergir do preço real da UI
(caso real: perna gravou R$561, preço de verdade R$286) — bug estrutural de
parsing de HTML, não de configuração. `fli` chama o endpoint interno
`GetShoppingResults` do Google diretamente, sem parsing de HTML, e devolveu
o preço correto na mesma consulta que expôs o bug. Detalhe completo da
investigação e da migração: seção "Problema conhecido" e "Parte 7" do plano
de fins de semana.

Regras não-negociáveis (Parte 1 do PLAN-VALIDACAO-CRUZADA.md + decisões de
23/07/2026):
- Janela deslizante de 6 meses: só pernas com outbound_date dentro da janela
  entram no lote — as demais ficam dormentes (nenhuma consulta).
- 1 consulta por perna (GIG); só tenta SDU se GIG vier vazio, nunca se o
  Google recusou a consulta (30/12/2026) (limitação
  conhecida e aceita: um SDU mais barato pode passar despercebido quando GIG
  já tem preço — troca deliberada de volume por cobertura, revisitar depois).
- Sequencial, espaçado (~2,5s), sem paralelismo, sem evasão de IP.
- Detector de bloqueio: ≥5 falhas seguidas OU taxa de sucesso <50% (com
  amostra mínima de 8) para o lote na hora e avisa no Telegram — nunca
  contorna tecnicamente, só recua.
- Kill-switch manual (system_config.fast_flights_enabled, lido do
  `system_config` que main.py passa direto) sempre vale por cima.

Reusa a avaliação de teto/oportunidade/suspeita/cooldown de weekends.py — o
live-check só descobre o preço; quem decide o que fazer com ele é a mesma
função usada pelo caminho cache (evaluate_and_record_leg_price).
"""
import time
import traceback
from datetime import date, datetime, timedelta, timezone

from fli.models import Airport, FlightSearchFilters, FlightSegment, PassengerInfo, SeatType, TripType
from fli.search.flights import SearchFlights

from google_query import QueryRefused, single_access
from supabase_client import (
    DEFAULT_SETTINGS,
    LIVE_QUERY_BUDGET_KEY,
    config_int,
    fli_is_on,
    get_json_state,
    get_last_successful_live_check,
    get_weekend_block_streak,
    insert_weekend_leg_run_log,
    set_json_state,
    set_weekend_batch_blocked_at,
    set_weekend_block_streak,
    update_weekend_leg,
)
from scrape_schedule import current_brt_date
from telegram_notifier import build_block_alert_message, build_block_recovered_message, send_message
from weekends import (
    BSB,
    GIG,
    SDU,
    evaluate_and_record_leg_price,
    get_active_legs,
    pending_legs,
    resolve_buying_cutoff,
)

LIVE_CHECK_WINDOW_DAYS = 183  # ~6 meses — pernas mais distantes ficam dormentes
LIVE_CHECK_DELAY_SECONDS = 2.5
BLOCK_STREAK_THRESHOLD = 5
BLOCK_RATE_THRESHOLD = 0.5
MIN_SAMPLE_FOR_RATE_CHECK = 8
WEEKEND_CONFIG_URL = "https://eltoneap.github.io/flyiop/config.html"

# Radar de calendário (radar_check.py) — teto real da SearchDates (Etapa 0,
# HISTORICO.md item 24). Duplicado aqui de propósito, não importado de
# radar_check.py: radar_check.py já importa `leg_travel_date` DESTE módulo,
# e um import de volta criaria ciclo. Os dois valores DEVEM ficar em sincronia.
RADAR_COVERAGE_WINDOW_DAYS = 305
# Perna já coberta pelo radar volta ao lote só pra refresh de metadado
# (companhia/horário) quando a última consulta SearchFlights estiver mais
# velha que isto — nunca força preço novo nem avaliação de teto (decisão 1,
# ver suppress_alert em weekends.evaluate_and_record_leg_price).
RADAR_METADATA_REFRESH_DAYS = 7
# Com radar ligado: perna sem preço do radar nem ao vivo há mais que isto volta
# a ser avaliada contra o teto pelo lote (30/12/2026).
FRESH_PRICE_HOURS = 24
LIVE_BATCH_MAX_QUERIES_PER_DAY = 12  # parte do lote dentro de live_daily_query_budget


class LiveQueryBudget:
    """Teto diário (data de Brasília) das consultas de preço por voo: a
    confirmação do radar e o lote dividem o mesmo total, e o lote usa no máximo
    LIVE_BATCH_MAX_QUERIES_PER_DAY.

    `take` grava ANTES da consulta: se a execução cair no meio, o que já saiu
    continua contado, e se o estado não puder ser gravado a consulta não sai."""

    def __init__(self, limit: int, today: str, state: dict | None = None):
        same_day = bool(state) and state.get("date") == today
        self.limit = limit
        self.today = today
        self.total = int(state["total"]) if same_day else 0
        self.batch = int(state["batch"]) if same_day else 0

    @classmethod
    def load(cls, system_config: dict) -> "LiveQueryBudget":
        return cls(config_int(system_config, "live_daily_query_budget"), current_brt_date(),
                   get_json_state(LIVE_QUERY_BUDGET_KEY))

    def remaining(self, for_batch: bool = False) -> int:
        left = self.limit - self.total
        if for_batch:
            left = min(left, LIVE_BATCH_MAX_QUERIES_PER_DAY - self.batch)
        return max(left, 0)

    def take(self, for_batch: bool = False) -> None:
        self.total += 1
        self.batch += int(for_batch)
        set_json_state(LIVE_QUERY_BUDGET_KEY, {"date": self.today, "total": self.total, "batch": self.batch})


def check_live_price(origin: str, destination: str, travel_date: str) -> dict | None:
    """1 consulta one-way via fli (endpoint interno GetShoppingResults do
    Google, sem parsing de HTML). Best-effort: qualquer falha (sem resultado,
    exceção, timeout) vira None — nunca propaga, nunca derruba o lote
    (Parte 1 do PLAN-VALIDACAO-CRUZADA.md).

    Única exceção que sai daqui: `QueryRefused` (30/12/2026), quando o Google
    recusou a consulta. None quer dizer "sem voo" ou falha de rede."""
    client = None
    try:
        segment = FlightSegment(
            departure_airport=[[getattr(Airport, origin), 0]],
            arrival_airport=[[getattr(Airport, destination), 0]],
            travel_date=travel_date,
        )
        filters = FlightSearchFilters(
            trip_type=TripType.ONE_WAY,
            passenger_info=PassengerInfo(adults=1),
            flight_segments=[segment],
            seat_type=SeatType.ECONOMY,
        )
        search = SearchFlights()
        client = single_access(search)
        results = search.search(filters, currency="BRL", language="pt-BR", country="BR")
    except Exception:
        if client is not None and client.refusal is not None:
            raise QueryRefused(client.refusal) from None
        print(f"[live-check] EXCEÇÃO em {origin}→{destination} {travel_date}:\n{traceback.format_exc()}")
        return None

    if not results:
        if client.refusal is not None:
            raise QueryRefused(client.refusal)
        return None

    priced = [r for r in results if r.price is not None]
    if not priced:
        return None

    best = min(priced, key=lambda r: r.price)
    departure_time = best.legs[0].departure_datetime.isoformat() if best.legs else None
    return {
        "price": float(best.price),
        "transfers": best.stops,
        "airline": best.primary_airline_name,
        "departure_time": departure_time,
    }


def leg_travel_date(leg: dict) -> str:
    """Data usada tanto pro filtro de janela quanto pro desempate de
    prioridade — a data da perna em si (ida: sexta; volta: variante
    conhecida, ou domingo por default)."""
    if leg["direction"] == "outbound":
        return leg["outbound_date"]
    variant = leg.get("current_variant") or "sunday"
    return leg["return_sunday"] if variant == "sunday" else leg["return_monday"]


def has_fresh_price(leg: dict) -> bool:
    """A perna tem preço do radar ou da consulta ao vivo de menos de
    FRESH_PRICE_HOURS? Preço da Travelpayouts não conta: não vem do Google."""
    seen = [leg.get("radar_price_at")]
    if leg.get("current_source") == "live":
        seen.append(leg.get("current_price_at"))
    limit = datetime.now(timezone.utc) - timedelta(hours=FRESH_PRICE_HOURS)
    return any(datetime.fromisoformat(at.replace("Z", "+00:00")) > limit for at in seen if at)


def batch_regime(leg: dict, today: date, radar_on: bool) -> str | None:
    """'price' (o lote descobre o preço e avalia o teto; com radar ligado, só
    para perna sem preço recente, 30/12/2026) | 'metadata' (o radar já
    descobre o preço desta perna; o lote só atualiza companhia/horário) |
    None (não entra no lote hoje — ou porque o radar já cobriu a perna há
    pouco, ou porque a data está além do alcance da fonte). Pura — decisão 1
    do radar de calendário.

    Sem radar (`radar_on=False`), toda perna é 'price' — comportamento
    idêntico ao de antes desta fatia, sempre, mesmo com a coluna
    `radar_enabled` inexistente/ausente em `system_settings`."""
    if not radar_on:
        return "price"
    try:
        travel_date = date.fromisoformat(leg_travel_date(leg))
    except ValueError:
        return "price"
    if travel_date > today + timedelta(days=RADAR_COVERAGE_WINDOW_DAYS):
        # Fora do alcance REAL DA FONTE, não só do radar: SearchDates e
        # SearchFlights batem no MESMO endpoint e têm o MESMO teto de ~305
        # dias (Etapa 0, HISTORICO.md item 24) — além disso a resposta degrada
        # pra VAZIA, sem erro. Até 01/09/2026 este ramo devolvia 'price' e
        # mandava justamente essas pernas pro lote fli: elas ordenavam
        # primeiro (regime_rank=0 em sort_key), enchiam o batch inteiro, e as
        # 5 primeiras respostas vazias disparavam BLOCK_STREAK_THRESHOLD —
        # falso bloqueio diário com a fonte sadia. Nenhuma consulta ao vivo
        # até a data entrar no alcance (Opção A, 01/09/2026).
        return None

    if not has_fresh_price(leg):
        return "price"

    last_check = leg.get("last_live_check_at")
    if not last_check:
        return "metadata"
    try:
        last_check_dt = datetime.fromisoformat(last_check.replace("Z", "+00:00"))
    except ValueError:
        return "metadata"
    age_days = (datetime.now(timezone.utc) - last_check_dt).days
    return "metadata" if age_days >= RADAR_METADATA_REFRESH_DAYS else None


def select_batch(system_settings: dict) -> list[dict]:
    """Só pernas pendentes de compra, a partir do corte da janela
    (`pending_legs`, 30/12/2026).

    Pernas elegíveis pro lote de hoje, 'monitoring'. Sem radar
    (`radar_enabled=false`): dentro da janela de 6 meses, como sempre — o
    resto fica dormente. Com radar ligado: SEM esse teto de 6 meses — o
    universo inteiro de pernas ativas passa por `batch_regime`, que decide
    por perna se ela entra só como refresh de metadado ('metadata') ou nem
    entra hoje (`None`: já checada há pouco, ou além do alcance da fonte) —
    é assim que a cobertura real de descoberta de preço sobe de ~6 para ~10
    meses (a extensão que motivou esta fatia), com o RADAR descobrindo o
    preço dentro dos ~305 dias e o lote só completando companhia/horário.

    Ordenadas por regime (preço antes de metadado), depois
    last_live_check_at (nunca checada primeiro) — garante rotação; desempate
    por (dias até a data, distância até o teto) — prioriza as mais urgentes e
    mais perto de bater meta. `batch_size` (inalterado por este filtro)
    continua sendo o teto real de quantas consultas o lote faz por dia.

    Perna com data de viagem ANTERIOR a hoje (BRT) nunca entra, com radar
    ligado ou desligado (19/11/2026): a margem D+1 de `get_active_legs` mantém
    a perna de ontem na lista ativa de propósito, mas consultar data que já
    passou é inútil e a resposta vazia ainda contaria pro detector de
    bloqueio. A perna de HOJE continua elegível. "Hoje" é sempre a data de
    Brasília — o runner do GitHub está em UTC, e às 21h30 BRT o UTC já virou.

    Só configuração de SISTEMA entra aqui (`batch_size`, `radar_enabled`): a
    seleção do lote é sobre quanto o robô consulta, não sobre a decisão de
    quem alerta — por isso `settings_by_user` não passa por esta função
    (Fatia D4)."""
    today = date.fromisoformat(current_brt_date())
    radar_on = bool(system_settings.get("radar_enabled", False))
    # Sem radar: cutoff de 183 dias aplicado ANTES de tudo — idêntico ao
    # comportamento de sempre, pernas além disso ficam dormentes.
    # Com radar: SEM cutoff antecipado aqui. `get_active_legs()` já é o
    # universo inteiro de pernas ativas (sem teto artificial na ponta
    # distante) — é essa a "fonte de MAX(data) real" reusada, sem precisar
    # de query nova: `batch_regime` decide 'metadata'/None por perna, e é
    # ELE quem sabe que além de RADAR_COVERAGE_WINDOW_DAYS a fonte não tem
    # o dado e nenhuma consulta ao vivo deve sair (Opção A, 01/09/2026 —
    # antes disso essas pernas viravam regime 'price' e causavam falso
    # bloqueio diário; ver o comentário em batch_regime).
    cutoff = None if radar_on else (today + timedelta(days=LIVE_CHECK_WINDOW_DAYS)).isoformat()

    source_horizon = today + timedelta(days=RADAR_COVERAGE_WINDOW_DAYS)

    today_iso = today.isoformat()

    legs = []
    regime_counts = {"price": 0, "metadata": 0, "none": 0}
    beyond_horizon = 0
    past = 0
    buying_cutoff, _ = resolve_buying_cutoff(system_settings)
    for leg in pending_legs(get_active_legs(), buying_cutoff):
        if leg_travel_date(leg) < today_iso:
            # Data de viagem já passou (a perna só segue na lista ativa pela
            # margem D+1). Nunca vira consulta ao vivo — vale com e sem radar,
            # por isso vem antes de batch_regime.
            past += 1
            continue
        if cutoff is not None and leg_travel_date(leg) > cutoff:
            continue
        if leg_travel_date(leg) > source_horizon.isoformat():
            beyond_horizon += 1
        regime = batch_regime(leg, today, radar_on)
        regime_counts[regime or "none"] += 1
        if regime is None:
            continue
        legs.append({**leg, "_batch_regime": regime})

    # Observabilidade do regime (decisão 4 do radar — sem coluna nova): só
    # imprime com o radar ligado, senão toda perna é 'price' e a linha não
    # diria nada de novo. `beyond_horizon` é contado à parte porque
    # batch_regime devolve o MESMO None pra dois motivos muito diferentes
    # ("radar já cobriu há pouco" e "fonte não tem esse dado") — sem separar,
    # a linha esconderia justamente o sintoma que causou o falso bloqueio.
    if past:
        print(f"[live-check] {past} perna(s) com data de viagem já passada (antes de {today_iso}, BRT) — fora do lote")
    if radar_on:
        in_horizon = sum(regime_counts.values()) - beyond_horizon
        print(
            f"[radar] regime: {in_horizon} perna(s) dentro do alcance da fonte "
            f"(hoje..hoje+{RADAR_COVERAGE_WINDOW_DAYS}d), das quais "
            f"{regime_counts['price']} sem preço recente (avaliam o teto) e "
            f"{regime_counts['metadata']} elegível(is) a refresh de metadado hoje; "
            f"{beyond_horizon} além do alcance — sem consulta ao vivo até entrarem na janela"
        )

    def sort_key(leg: dict) -> tuple:
        regime_rank = 0 if leg["_batch_regime"] == "price" else 1
        last_check = leg.get("last_live_check_at") or ""  # vazio ordena primeiro (nunca checada)
        days_until = (date.fromisoformat(leg_travel_date(leg)) - today).days
        current_price = leg.get("current_price")
        # `queue_ceiling` é HEURÍSTICA DE PRIORIDADE DE FILA, não decisão de
        # alerta (Fatia D4): é o menor teto entre os usuários que monitoram a
        # perna, e serve só pra puxar pra cima o que está mais perto de bater
        # meta pra alguém. Quem decide alerta é a avaliação por usuário em
        # evaluate_and_record_leg_price, que lê `ceilings_by_user`. None
        # (ninguém monitorando, ou ninguém com teto) desempata por último, como
        # perna sem preço: sem teto não há "perto de bater meta" pra medir.
        ceiling = leg.get("queue_ceiling")
        price_gap = (
            abs(float(current_price) - float(ceiling))
            if current_price is not None and ceiling is not None
            else float("inf")
        )
        return (regime_rank, last_check, days_until, price_gap)

    legs.sort(key=sort_key)
    batch_size = int(
        system_settings.get("fast_flights_daily_batch_size") or DEFAULT_SETTINGS["fast_flights_daily_batch_size"]
    )
    return legs[:batch_size]


def check_and_evaluate_leg(leg: dict, system_settings: dict, settings_by_user: dict[str, dict],
                           suppress_alert: bool = False, airport: str | None = None,
                           budget: LiveQueryBudget | None = None, for_batch: bool = False) -> tuple[dict, bool]:
    """Checa 1 perna via consulta ao vivo (GIG, com fallback SDU se GIG vier
    vazio). Com `airport`, consulta só aquele aeroporto: é a confirmação do
    radar, que precisa comparar o mesmo voo (30/12/2026). Recusa do Google não
    tenta o outro aeroporto; o report sai 'no_data' com `refused` preenchido.
    `budget`: cada consulta é contada antes de sair; o SDU só é tentado se
    ainda houver saldo. Retorna (report, teve_sucesso). last_live_check_at avança em
    toda tentativa — sucesso ou falha — pra rotação sempre andar.

    `suppress_alert` (regime 'metadata', radar de calendário): grava
    preço/companhia/horário normalmente, mas evaluate_and_record_leg_price
    pula a avaliação de teto/oportunidade inteira — nunca decide alertar.
    Default `False` mantém a chamada a evaluate_and_record_leg_price
    idêntica à de antes desta fatia."""
    direction = leg["direction"]
    travel_date = leg_travel_date(leg)
    variant = None if direction == "outbound" else (leg.get("current_variant") or "sunday")

    def query_params(airport: str) -> tuple[str, str]:
        return (airport, BSB) if direction == "outbound" else (BSB, airport)

    result, used_airport, refused = None, None, None
    for i, candidate_airport in enumerate((airport,) if airport else (GIG, SDU)):
        if i > 0:
            if budget is not None and budget.remaining(for_batch) < 1:
                break
            time.sleep(LIVE_CHECK_DELAY_SECONDS)
        if budget is not None:
            budget.take(for_batch)
        used_airport = candidate_airport
        origin, destination = query_params(candidate_airport)
        try:
            result = check_live_price(origin, destination, travel_date)
        except QueryRefused as refusal:
            refused = str(refusal)
            print(f"[live-check] RECUSADA {origin}→{destination} {travel_date}: {refused} — não é falta de voo")
            break
        if result is not None:
            break

    now_iso = datetime.now(timezone.utc).isoformat()

    if result is None:
        update_weekend_leg(leg["id"], last_live_check_at=now_iso)
        if refused:
            insert_weekend_leg_run_log(leg["id"], "no_data", source="live", detail=refused)
            return {"leg": leg, "status": "no_data", "refused": refused}, False
        insert_weekend_leg_run_log(leg["id"], "no_data", source="live")
        return {"leg": leg, "status": "no_data"}, False

    extra_kwargs = {"suppress_alert": True} if suppress_alert else {}
    report = evaluate_and_record_leg_price(
        leg, system_settings, settings_by_user, result["price"], used_airport, variant,
        result.get("transfers"), "live", result.get("airline"), result.get("departure_time"),
        **extra_kwargs,
    )
    update_weekend_leg(leg["id"], last_live_check_at=now_iso)
    return report, True


def build_package_comparison(leg_report: dict, system_settings: dict) -> dict | None:
    """Suspensa em 24/07/2026 (Parte 7): não há hoje nenhuma fonte que
    consulte round-trip de verdade de forma sequencial. O fast_flights (que
    fazia isso) provou ser estruturalmente não confiável — ver seção
    "Problema conhecido" do plano. O fli (a substituta) só faz round-trip
    via expansão em threads paralelas, o que viola a regra de sempre do
    projeto (sequencial, sem paralelismo). Comparar um "avulso" correto
    contra um "pacote" sabidamente impreciso seria pior que não comparar —
    a mensagem quase sempre diria "avulso mais barato" independente da
    realidade. Reativar só faz sentido se surgir uma fonte round-trip
    compatível com a regra de sequencial. Mitigação: o link "Ver/comprar"
    por perna no painel permite alternar pra ida-e-volta manualmente."""
    return None


def run_daily_batch(system_settings: dict, settings_by_user: dict[str, dict],
                    budget: LiveQueryBudget | None = None) -> tuple[list[dict], bool]:
    """Lote diário de consulta ao vivo. Kill-switch primeiro; depois seleção
    (janela + rotação); depois laço sequencial e espaçado com detector de
    bloqueio — para o lote e avisa no Telegram se disparar. Devolve
    (reports, blocked) — Parte 10 (28/07/2026): o chamador (main.py) usa
    `blocked` pra derrubar o estágio de frequência automática na hora.

    Desta função, só `system_settings` é LIDO (o kill-switch, e o batch_size via
    select_batch). `settings_by_user` é carga opaca: esta função transporta até
    a avaliação e nunca inspeciona — nenhuma decisão de lote depende de quem
    são os usuários."""
    if not fli_is_on(system_settings):
        print("[live-check] fli em reserva (price_source) — lote não roda")
        return [], False
    if not system_settings.get("fast_flights_enabled", True):
        print("[live-check] kill-switch desligado (fast_flights_enabled=false) — lote não roda hoje")
        return [], False

    batch = select_batch(system_settings)
    if not batch:
        # Com radar ligado, lote vazio é estado NORMAL e frequente (toda perna
        # dentro do alcance já checada há menos de RADAR_METADATA_REFRESH_DAYS,
        # e as de fora do alcance nunca entram) — não é sinal de problema.
        print("[live-check] nenhuma perna elegível hoje (nenhuma perna em regime de consulta)")
        return [], False

    reports: list[dict] = []
    consecutive_failures = 0
    checked = 0
    successes = 0
    blocked = False

    for i, leg in enumerate(batch):
        if budget is not None and budget.remaining(for_batch=True) < 1:
            print(f"[live-check] teto diário de consultas do lote atingido após {checked} perna(s)")
            break
        if i > 0:
            time.sleep(LIVE_CHECK_DELAY_SECONDS)

        suppress_alert = leg.get("_batch_regime") == "metadata"
        report, ok = check_and_evaluate_leg(
            leg, system_settings, settings_by_user, suppress_alert, budget=budget, for_batch=True,
        )
        reports.append(report)
        checked += 1

        if ok:
            successes += 1
            consecutive_failures = 0
        else:
            consecutive_failures += 1

        success_rate = successes / checked
        streak_tripped = consecutive_failures >= BLOCK_STREAK_THRESHOLD
        rate_tripped = checked >= MIN_SAMPLE_FOR_RATE_CHECK and success_rate < BLOCK_RATE_THRESHOLD
        if streak_tripped or rate_tripped:
            blocked = True
            reason = "falhas seguidas" if streak_tripped else "taxa de sucesso"
            print(f"[live-check] bloqueio detectado ({reason}) após {checked} consultas — lote interrompido")
            break

    print(f"[live-check] {checked}/{len(batch)} pernas checadas, {successes} com preço" + (" — BLOQUEADO" if blocked else ""))

    if blocked:
        failures = checked - successes
        last_success = get_last_successful_live_check()
        seconds_since_last_success = None
        if last_success:
            last_success_dt = datetime.fromisoformat(last_success.replace("Z", "+00:00"))
            seconds_since_last_success = (datetime.now(timezone.utc) - last_success_dt).total_seconds()

        streak_days, streak_started_at = get_weekend_block_streak()
        streak_days += 1
        if streak_days == 1:
            streak_started_at = current_brt_date()
        set_weekend_block_streak(streak_days, streak_started_at)

        send_message(build_block_alert_message({
            "checked": checked, "failures": failures, "reason": reason,
            "seconds_since_last_success": seconds_since_last_success,
            "streak_days": streak_days, "streak_started_at": streak_started_at,
            "config_url": WEEKEND_CONFIG_URL,
        }))
        set_weekend_batch_blocked_at(datetime.now(timezone.utc).isoformat())
    else:
        streak_days, _ = get_weekend_block_streak()
        if streak_days > 0:
            send_message(build_block_recovered_message(streak_days))
            set_weekend_block_streak(0, None)

    return reports, blocked
