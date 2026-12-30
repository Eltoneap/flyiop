import sys
import time
import traceback
from datetime import date, datetime, timezone

from buying_window import window_label
from rules import (
    cooldown_blocks_alert,
    detect_trend,
    evaluate_good_price,
    is_suspicious_price,
    should_suppress_alert,
    staleness,
)
from supabase_client import (
    DEFAULT_SETTINGS,
    DEFAULT_SYSTEM_CONFIG,
    SOURCE_SERPAPI,
    WEEKLY_SUMMARY_STATE_KEY,
    config_int,
    fli_is_on,
    get_all_settings,
    get_json_state,
    get_last_alert,
    get_price_history,
    get_recent_run_outcomes,
    get_routes,
    get_settings,
    get_system_config,
    get_weekend_leg_counts,
    get_weekend_scrape_state,
    insert_alert_log,
    insert_price,
    insert_radar_precision_comparison,
    insert_run_log,
    insert_weekend_alert_log,
    set_json_state,
    set_weekend_scrape_state,
    update_weekend_leg,
)
from telegram_notifier import (
    build_alert_message,
    build_buying_cutoff_fallback_message,
    build_direct_alert_messages,
    build_no_effective_ceiling_message,
    build_route_block,
    build_stage_change_message,
    build_summary_message,
    build_unconfirmed_alert_messages,
    build_weekend_alert_message,
    build_weekly_weekend_summary,
    send_message,
    user_label,
)
from live_check import (
    LIVE_CHECK_DELAY_SECONDS,
    LiveQueryBudget,
    build_package_comparison,
    check_and_evaluate_leg,
    run_daily_batch,
)
from radar_check import (
    _grid_index_with_swept_at,
    build_precision_comparison_row,
    load_radar_candidates,
    load_radar_grid_for_legs,
    log_precision_divergence,
    resolve_radar_leg_prices,
)
from scrape_schedule import (
    apply_block_reversion,
    current_brt_date,
    evaluate_stage_transition,
    is_last_expected_batch,
    is_primary_run,
    record_batch_run,
    record_primary_run,
    should_run_live_batch,
)
from serpapi_check import cheapest_direct, direct_alert_items, latest_sweep_only, load_direct_grid
from travelpayouts_client import get_prices_for_dates
from window_notice import is_quiet_hour, send_window_notices, window_notice_items
from weekends import (
    LEG_LOAD_DIAGNOSTICS,
    evaluate_unconfirmed_alert,
    get_active_legs,
    is_catchable,
    pending_legs,
    process_all_weekend_legs,
    resolve_buying_cutoff,
)

MONTHS_AHEAD = 6  # varre de "em cima da hora" até ~6 meses à frente; o histórico aprende sozinho qual faixa é mais barata
REQUEST_DELAY_SECONDS = 0.3  # precaução contra possível limite de requisições da Travelpayouts
NO_COVERAGE_SUGGESTION_EVERY = 7  # sugere arquivar a cada N dias consecutivos sem cobertura


def _target_months(count: int = MONTHS_AHEAD) -> list[str]:
    today = date.today()
    months = []
    year, month = today.year, today.month
    for _ in range(count):
        months.append(date(year, month, 1).isoformat())
        month += 1
        if month > 12:
            month = 1
            year += 1
    return months


def _to_float(value) -> float | None:
    return float(value) if value is not None else None


def entry_price(entry: dict) -> float:
    # month-matrix (v2) devolve o preço em "value"; prices/cheap (v1) em "price"
    value = entry.get("value", entry.get("price"))
    if value is None:
        raise KeyError(f"entrada sem preço reconhecível: {entry}")
    return float(value)


def cheapest_entry(month_matrix: list[dict]) -> dict | None:
    if not month_matrix:
        return None
    return min(month_matrix, key=entry_price)


def _days_ahead(depart_date: str | None) -> int | None:
    if not depart_date:
        return None
    try:
        return (date.fromisoformat(depart_date) - date.today()).days
    except ValueError:
        return None


def _no_coverage_streak(route_id: str) -> int:
    """Dias consecutivos (mais recentes) em que a rota ficou sem dados na fonte."""
    outcomes = get_recent_run_outcomes(route_id)
    streak = 0
    for outcome in outcomes:
        if outcome != "no_data":
            break
        streak += 1
    return streak


def process_route(route: dict, settings: dict) -> dict:
    """Busca, grava e avalia uma rota. Retorna um report para a camada de notificação.

    Fonte: v3 prices_for_dates (corte da Etapa 6, 21/07/2026 — 5 dias de
    comparação paralela com 100% de paridade de preço com o v2).
    Nota: o v3 não tem filtro de duração da estadia; trip_duration_weeks da
    rota deixou de ter efeito na busca (a UI de Configurações avisa)."""
    origin, destination, currency = route["origin"], route["destination"], route["currency"]
    route_label = f"{origin} → {destination}"

    matrix = []
    for i, month in enumerate(_target_months()):
        if i > 0:
            time.sleep(REQUEST_DELAY_SECONDS)
        month_entries = get_prices_for_dates(origin, destination, currency, departure_at=month[:7], one_way=False)
        print(f"[{route_label}] mês {month[:7]}: {len(month_entries)} entradas")
        matrix.extend(month_entries)

    cheapest = cheapest_entry(matrix)
    if cheapest is None:
        print(f"[{route_label}] sem dados de ida e volta retornados em nenhum dos {MONTHS_AHEAD} meses varridos")
        insert_run_log(route["id"], "no_data", detail="fonte: v3")
        return {"route": route, "status": "no_data", "streak": _no_coverage_streak(route["id"])}

    price = entry_price(cheapest)
    depart_date = (cheapest.get("departure_at") or "")[:10] or None
    return_date = (cheapest.get("return_at") or "")[:10] or None
    stops = cheapest.get("transfers")
    found_at = cheapest.get("found_at") or None
    days_ahead = _days_ahead(depart_date)

    insert_price(
        route["id"], depart_date or "", price, currency,
        return_date=return_date, found_at=found_at, stops=stops, days_ahead=days_ahead,
    )

    freshness_limit = float(settings.get("freshness_hours") or DEFAULT_SETTINGS["freshness_hours"])
    is_stale, age_hours = staleness(found_at, freshness_limit)
    cache_48h = is_stale and age_hours is None  # ausência esperada na fonte v3
    if age_hours is None:
        freshness_note = "frescor: n/d (cache ≤48h)"
    else:
        freshness_note = f"frescor: {age_hours:.0f}h"
        if is_stale:
            freshness_note += " (velho)"

    history_30d = get_price_history(route["id"], days=30)
    history_prices = [float(h["price"]) for h in history_30d]
    avg_30d = sum(history_prices) / len(history_prices) if history_prices else None

    suspicious_threshold = float(
        settings.get("suspicious_below_avg_pct") or DEFAULT_SETTINGS["suspicious_below_avg_pct"]
    )
    suspicious = is_suspicious_price(price, history_prices, suspicious_threshold)
    if suspicious and avg_30d:
        pct_below_avg = (1 - price / avg_30d) * 100
        freshness_note += f" | suspeito: {pct_below_avg:.0f}% abaixo da média 30d"
        print(f"[{route_label}] preço suspeito: {pct_below_avg:.0f}% abaixo da média 30d — alerta não dispara hoje")

    target_price = _to_float(route.get("target_price"))
    target_percent = _to_float(route.get("target_percent_below_avg"))
    good, good_reason, ceiling_hit, opportunity_hit = evaluate_good_price(
        price, history_prices, target_price, target_percent
    )

    history_7d = get_price_history(route["id"], days=7)
    recent = [(h["checked_at"], float(h["price"])) for h in history_7d]
    trending, trend_reason = detect_trend(
        recent, float(settings["window_3d_pct"]), float(settings["window_7d_pct"])
    )

    would_alert = (good or trending) and not suspicious
    stale_suppressed = would_alert and should_suppress_alert(is_stale, age_hours, settings)
    if stale_suppressed:
        freshness_note += " — alerta segurado"
        print(f"[{route_label}] alerta segurado: dado velho e política 'suppress'")
    elif would_alert and cache_48h and settings.get("stale_alert_policy") == "suppress":
        freshness_note += " — política suppress não aplicada (idade desconhecida, fonte v3)"

    cooldown_suppressed = False
    if would_alert and not stale_suppressed:
        last_alert = get_last_alert(route["id"])
        cooldown_suppressed = cooldown_blocks_alert(last_alert, price, settings)
        if cooldown_suppressed:
            freshness_note += " — alerta segurado (cooldown)"
            print(f"[{route_label}] alerta segurado: cooldown ativo (sem queda nem tempo suficiente)")

    insert_run_log(route["id"], "ok", price=price, detail=f"fonte: v3 | {freshness_note}")

    print(f"[{route_label}] R$ {price:.2f} ida {depart_date} volta {return_date} ({stops} escalas)")

    return {
        "route": route,
        "status": "ok",
        "origin": origin,
        "destination": destination,
        "currency": currency,
        "price": price,
        "depart_date": depart_date,
        "return_date": return_date,
        "stops": stops,
        "found_at": found_at,
        "days_ahead": days_ahead,
        "target_price": target_price,
        "avg_30d": avg_30d,
        "is_stale": is_stale,
        "age_hours": age_hours,
        "cache_48h": cache_48h,
        "suspicious": suspicious,
        "should_alert": would_alert and not stale_suppressed and not cooldown_suppressed,
        "reason": good_reason if good else (trend_reason if trending else None),
        # Fatia D2 (13/08/2026): false/false quando o alerta saiu só por
        # tendência (detect_trend) — órfã LEGÍTIMA na classificação
        # teto/oportunidade, o cooldown de rota não usa essas colunas ainda
        # (fora de escopo da D2, get_last_alert continua só por route_id).
        "is_ceiling_alert": ceiling_hit,
        "is_opportunity_alert": opportunity_hit,
    }


def _weekend_report_priority(r: dict) -> int:
    """Prioridade pra dedupe_weekend_reports: 'ok' live alertável > 'ok'
    cache > 'ok' live SUPRIMIDO (radar, regime 'metadata') > 'no_data' >
    'error'. Live é a fonte primária desde a Parte 3.

    Radar de calendário (decisão 1): uma perna pode cair no mesmo run como
    refresh de metadado do lote (`suppress_alert=True`, nunca avalia teto) E
    como candidata de precisão do radar (avalia teto de verdade) — as duas
    batem `source == 'live'`. Sem separar as duas, a prioridade antiga (as
    duas valendo 3, a primeira processada vencendo) podia deixar o report
    SUPRIMIDO esconder um alerta real do mesmo run. `alert_suppressed` (só
    existe em reports com `status == 'ok'`, ver weekends.py) resolve isso."""
    if r.get("status") == "ok" and r.get("source") == "live" and not r.get("alert_suppressed"):
        return 4
    if r.get("status") == "ok" and r.get("source") == "cache":
        return 3
    if r.get("status") == "ok":  # live, suprimido (refresh de metadado do radar)
        return 2
    if r.get("status") == "no_data":
        return 1
    return 0


def dedupe_weekend_reports(reports: list[dict]) -> list[dict]:
    """Uma perna pode aparecer em cache_reports E live_reports no mesmo run
    (cache achou hoje e a perna também caiu no lote fast-flights). Sem isso,
    o alerta sairia duplicado — o insert em alert_log só acontece depois
    deste ponto (no laço de envio), então o cooldown não veria a duplicata
    a tempo. Fica só 1 report por perna, o de maior prioridade."""
    by_leg_id: dict[str, dict] = {}
    order: list[str] = []
    for r in reports:
        leg = r.get("leg")
        if leg is None:
            continue
        leg_id = leg["id"]
        if leg_id not in by_leg_id:
            order.append(leg_id)
            by_leg_id[leg_id] = r
        elif _weekend_report_priority(r) > _weekend_report_priority(by_leg_id[leg_id]):
            by_leg_id[leg_id] = r
    return [by_leg_id[lid] for lid in order]


def build_notes(reports: list[dict]) -> list[str]:
    """Notas extras: rotas sem cobertura persistente (sugestão de arquivar) e erros."""
    notes = []
    for r in reports:
        label = f"{r['route']['origin']} → {r['route']['destination']}"
        if r["status"] == "no_data":
            streak = r.get("streak", 0)
            if streak >= NO_COVERAGE_SUGGESTION_EVERY and streak % NO_COVERAGE_SUGGESTION_EVERY == 0:
                notes.append(
                    f"⚠️ {label}: {streak} dias seguidos sem cobertura de dados na fonte. "
                    f"Considere arquivar a rota nas Configurações (o histórico é preservado)."
                )
        elif r["status"] == "error":
            notes.append(f"❌ {label}: erro na busca de hoje — será tentada de novo amanhã.")
        elif r["status"] == "ok" and r.get("suspicious"):
            notes.append(
                f"🔍 {label}: preço de hoje (R$ {r['price']:.2f}) muito abaixo da média — marcado como "
                f"suspeito, alerta não disparado. Será reavaliado amanhã (se persistir 2 dias, deixa de ser suspeito)."
            )
    return notes


CONFIRMATION_MAX_CONSECUTIVE_EMPTY = 3


def confirm_radar_candidates(candidates: list[dict], system_config: dict, settings_by_user: dict[str, dict],
                             budget: LiveQueryBudget) -> tuple[list[dict], list[dict], bool]:
    """Confirma as candidatas do radar, uma por vez, só no aeroporto em que o
    radar viu o preço (30/12/2026). Devolve (reports com preço, candidatas não
    confirmadas, recusada).

    Para na 1ª recusa do Google ou em CONFIRMATION_MAX_CONSECUTIVE_EMPTY vazias
    seguidas; nesses dois casos as que não chegaram a ser tentadas também saem
    como não confirmadas. Parar pelo limite por rodada ou pelo teto diário é
    planejado, não é falha: as que sobram ficam para a próxima rodada, sem
    alerta.

    Uma exceção no meio encerra o laço sem perder o que já foi confirmado."""
    reports: list[dict] = []
    unconfirmed: list[dict] = []
    max_per_run = config_int(system_config, "radar_precision_max_per_run")
    consecutive_empty = 0

    for i, candidate in enumerate(candidates):
        if i >= max_per_run or budget.remaining() < 1:
            print(f"[radar] limite de confirmações atingido — {len(candidates) - i} candidata(s) para a próxima rodada")
            break
        if i > 0:
            time.sleep(LIVE_CHECK_DELAY_SECONDS)
        try:
            report, _ok = check_and_evaluate_leg(
                candidate["leg"], system_config, settings_by_user,
                airport=candidate["radar_airport"], budget=budget,
            )
        except Exception:
            print(f"[radar] ERRO na confirmação — interrompida:\n{traceback.format_exc()}")
            break
        log_precision_divergence(candidate, report)
        try:
            insert_radar_precision_comparison(
                build_precision_comparison_row(candidate, report, datetime.now(timezone.utc).isoformat())
            )
        except Exception:
            print(
                f"[radar] FALHA ao gravar comparação radar×precisão "
                f"(perna {candidate['leg']['id']}):\n{traceback.format_exc()}"
            )

        if report["status"] != "no_data":
            reports.append(report)
            consecutive_empty = 0
            continue

        unconfirmed.append(candidate)
        rest = candidates[i + 1:]
        if report.get("refused"):
            print(f"[radar] confirmações interrompidas por recusa — {len(rest)} candidata(s) não tentada(s)")
            return reports, unconfirmed + rest, True
        consecutive_empty += 1
        if consecutive_empty >= CONFIRMATION_MAX_CONSECUTIVE_EMPTY:
            print(
                f"[radar] confirmações interrompidas por {consecutive_empty} vazias seguidas — "
                f"{len(rest)} candidata(s) não tentada(s)"
            )
            return reports, unconfirmed + rest, False

    return reports, unconfirmed, False


def send_unconfirmed_alerts(candidates: list[dict], system_config: dict,
                            settings_by_user: dict[str, dict]) -> bool:
    """Avisa os preços do radar que não deu para confirmar, todos numa mensagem
    só, e grava cada um em alert_log com is_unconfirmed. Roda DEPOIS dos
    alertas confirmados, para enxergar os que acabaram de sair. Devolve True se
    algo falhou: uma perna com erro não cancela as outras."""
    failed = False
    items = []
    for candidate in candidates:
        try:
            item = evaluate_unconfirmed_alert(candidate, system_config, settings_by_user)
        except Exception:
            failed = True
            print(f"[não confirmado] ERRO (perna {candidate['leg']['id']}):\n{traceback.format_exc()}")
            continue
        if item is not None:
            for user in item["users"]:
                user["who"] = user_label(user["user_id"], settings_by_user)
            items.append(item)

    for message in build_unconfirmed_alert_messages(items):
        send_message(message)
    for item in items:
        for user in item["users"]:
            try:
                insert_weekend_alert_log(
                    item["leg_id"], item["price"],
                    f"NÃO CONFIRMADO: radar viu R$ {item['price']:.2f}, teto R$ {user['ceiling']:.2f}",
                    is_ceiling_alert=True, is_opportunity_alert=False,
                    user_id=user["user_id"], is_unconfirmed=True,
                )
            except Exception:
                failed = True
                print(
                    f"[alert_log] FALHA AO GRAVAR não confirmado (perna {item['leg_id']}, "
                    f"usuário {user['user_id']}) — mensagem já enviada:\n{traceback.format_exc()}"
                )
    return failed


def write_radar_prices(rows: list[dict]) -> None:
    """Preço de tela (radar_price) de cada perna. Falhar uma não derruba as
    outras. radar_price_at é o horário da varredura, não "agora" (correção de
    04/09/2026): preço velho ganharia de um confirmado mais novo na tela."""
    for row in rows:
        try:
            update_weekend_leg(
                row["leg_id"], radar_price=row["radar_price"],
                radar_price_at=row["radar_price_at"], radar_airport=row["radar_airport"],
            )
        except Exception:
            print(f"[radar] FALHA ao gravar radar_price da perna {row['leg_id']}:\n{traceback.format_exc()}")
    print(f"[radar] preço de tela: {len(rows)} perna(s) atualizada(s) com radar_price")


def send_direct_alerts(items: list[dict], settings_by_user: dict[str, dict]) -> tuple[set[tuple[str, str]], bool]:
    """Envia os alertas de voo direto e grava cada um em alert_log. Devolve
    ({(perna, usuário) avisados}, algo falhou)."""
    for item in items:
        for user in item["users"]:
            user["who"] = user_label(user["user_id"], settings_by_user)
    for message in build_direct_alert_messages(items):
        send_message(message)

    alerted = set()
    failed = False
    for item in items:
        for user in item["users"]:
            alerted.add((item["leg_id"], user["user_id"]))
            try:
                insert_weekend_alert_log(
                    item["leg_id"], item["price"],
                    f"SerpApi: voo direto em {item['date']} a R$ {item['price']:.2f}, teto R$ {user['ceiling']:.2f}",
                    is_ceiling_alert=True, is_opportunity_alert=False,
                    user_id=user["user_id"], source=SOURCE_SERPAPI,
                )
            except Exception:
                failed = True
                print(
                    f"[alert_log] FALHA AO GRAVAR voo direto (perna {item['leg_id']}, "
                    f"usuário {user['user_id']}) — mensagem já enviada:\n{traceback.format_exc()}"
                )
    return alerted, failed


def travelpayouts_may_alert(report: dict, fresh_direct_leg_ids: set[str]) -> bool:
    """Travelpayouts só alerta voo direto que dá para pegar (ida: partida
    conhecida, a partir das 15h), e nunca passa na frente de preço da SerpApi
    com menos de 24h (30/12/2026). Escala não informada conta como escala. As
    outras fontes não passam por esta regra."""
    if report.get("source") != "cache":
        return True
    return (report.get("transfers") == 0
            and is_catchable(report["leg"]["direction"], report.get("departure_time"))
            and report["leg"]["id"] not in fresh_direct_leg_ids)


def load_fresh_direct_leg_ids(legs: list[dict], today: str) -> set[str]:
    grid_by_key = _grid_index_with_swept_at(load_direct_grid(legs))
    return {leg["id"] for leg in legs if cheapest_direct(leg, grid_by_key, today)}


def weekly_summary_is_due(today: str, quiet: bool) -> bool:
    """Segunda-feira em Brasília, fora do silêncio das 22h às 6h. Não depende da
    rodada primária, que costuma ser de madrugada (30/12/2026)."""
    return date.fromisoformat(today).weekday() == 0 and not quiet


def send_weekly_summary(today: str, settings_by_user: dict[str, dict], buying_cutoff: str) -> bool:
    """Resumo de segunda, uma vez só por segunda. Devolve False se algo falhou.
    O envio é registrado ANTES de sair: sem registro não há envio, para nunca
    repetir a cada rodada. Se o Telegram falhar, o registro é desfeito e a
    próxima rodada de segunda tenta de novo."""
    try:
        previous = get_json_state(WEEKLY_SUMMARY_STATE_KEY)
        if previous.get("sent_day") == today:
            print("[resumo] o de hoje já saiu")
            return True
        # E7-7 (05/09/2026): contagem POR USUÁRIO — uma linha de progresso por
        # pessoa, porque cada um compra a própria passagem (motivo completo em
        # get_weekend_leg_counts, que faz UMA leitura e agrupa em memória).
        per_user_counts = [
            {"label": user_label(user_id, settings_by_user), "total": total, "purchased": purchased}
            for user_id, (total, purchased) in get_weekend_leg_counts(buying_cutoff).items()
        ]
    except Exception:
        print(f"[resumo] ERRO ao preparar — a próxima rodada de hoje tenta de novo:\n{traceback.format_exc()}")
        return False

    # O mesmo preço do site (30/12/2026): o que a SerpApi já gravou, sem
    # consulta nova. Falha na leitura não derruba o resumo.
    ok = True
    try:
        legs = pending_legs(get_active_legs(), buying_cutoff)
        grid_by_key = _grid_index_with_swept_at(load_direct_grid(legs))
        found = [cheapest_direct(leg, grid_by_key, today) for leg in legs]
        prices = [price for price in found if price]
    except Exception:
        ok, prices = False, None
        print(f"[resumo] ERRO ao ler os preços:\n{traceback.format_exc()}")
    text = build_weekly_weekend_summary(prices, per_user_counts, buying_cutoff)

    try:
        set_json_state(WEEKLY_SUMMARY_STATE_KEY, {"sent_day": today})
    except Exception:
        print(f"[resumo] FALHA ao registrar — nada enviado:\n{traceback.format_exc()}")
        return False
    try:
        send_message(text)
    except Exception as error:
        # Só o tipo: a mensagem do erro traz a URL com o token do bot.
        print(f"[resumo] FALHA no Telegram ({type(error).__name__}) — a próxima rodada de hoje tenta de novo")
        try:
            set_json_state(WEEKLY_SUMMARY_STATE_KEY, previous)
        except Exception:
            print(f"[resumo] FALHA ao desfazer o registro — o de hoje não sairá de novo:\n{traceback.format_exc()}")
        return False
    print("[resumo] enviado")
    return ok


def main() -> None:
    # Parte 10 (28/07/2026): daily.yml roda até 3x/dia (janelas fixas em
    # cron), mas só a execução primária faz rotas flexíveis + cache
    # Travelpayouts das pernas de fim de semana + notificações de rotas —
    # as execuções extras do estágio de frequência automática só rodam o
    # lote fli. Sem isso, subir o estágio triplicaria consumo da
    # Travelpayouts sem necessidade (ela não tem detector de bloqueio nem
    # é o gargalo que motivou o escalonamento).
    #
    # Correção de 30/07/2026 (bug real em produção — ver scrape_schedule.py):
    # "primária" e "lote fli esperado hoje" não são mais decididos por
    # igualdade exata de hora BRT contra o cron (um atraso de disparo do
    # GitHub Actions bastava pra zerar a execução inteira, silenciosamente).
    # Agora é por estado gravado em bot_state: a primeira execução do dia,
    # não importa a que hora chega, é a primária; o lote fli roda até
    # completar a cota do estágio atual, contada por execuções reais.
    today = current_brt_date()
    scrape_state = get_weekend_scrape_state()
    initial_stage = scrape_state["stage"]  # decide a cota do dia — não muda com bloqueio nesta execução
    primary_run = is_primary_run(scrape_state, today)

    routes = get_routes()
    raw_system_config = get_system_config()  # None = tabela sem linha (kill-switch etc. também degradam aqui)
    # Cópia, não referência: mais abaixo `weekend_buying_cutoff_date` é escrito
    # aqui dentro, e sem a cópia o caso degradado (`raw_system_config is None`)
    # escreveria no DEFAULT_SYSTEM_CONFIG do módulo — estado global mutado em
    # silêncio, que sobrevive entre chamadas dentro do mesmo processo.
    system_config = {**(raw_system_config or DEFAULT_SYSTEM_CONFIG)}

    # `settings` é o registro de usuários (mesma tabela do cross join da view
    # weekend_leg_effective) — carregada inteira, ordenada por user_id. NÃO
    # derivar de `routes`: usuário sem rota flexível continua sendo usuário, e
    # antes da Etapa 4.2 era exatamente esse o furo — a escolha de settings
    # nascia de `routes` e ignorava quem só tem pernas de fim de semana.
    settings_cache: dict[str, dict] = {
        row["user_id"]: {**row, **system_config} for row in get_all_settings()
    }
    for route in routes:  # usuário com rota mas sem linha em settings: cai no default
        user_id = route["user_id"]
        if user_id not in settings_cache:
            settings_cache[user_id] = {**(get_settings(user_id) or DEFAULT_SETTINGS), **system_config}

    reports: list[dict] = []
    had_error = False

    if primary_run:
        for route in routes:
            try:
                reports.append(process_route(route, settings_cache[route["user_id"]]))
            except Exception:
                had_error = True
                label = f"{route['origin']} → {route['destination']}"
                print(f"[{label}] ERRO:\n{traceback.format_exc()}")
                try:
                    insert_run_log(route["id"], "error", detail=traceback.format_exc()[-500:])
                except Exception:
                    print(f"[{label}] falha também ao gravar run_log")
                reports.append({"route": route, "status": "error"})
    else:
        print(f"[main] execução extra do dia ({today}) — pulando rotas flexíveis e cache Travelpayouts")

    # Fatia D4 (15/08/2026): a escolha de UM usuário para ditar os limiares
    # gerais (% oportunidade, cooldown/re-alerta, modo de notificação) foi
    # EXTINTA — era o último resquício provisório da Etapa 4.2. Cada usuário
    # passa a ser avaliado com as configurações dele, e o que segue viajando
    # daqui para as pernas são duas coisas separadas e com papéis distintos:
    # `system_config` (configuração do SISTEMA, igual pra todo mundo) e
    # `settings_cache` (configuração POR USUÁRIO, consultada dentro do laço).
    print(f"[main] {len(settings_cache)} usuário(s) em settings — avaliação por usuário")

    # Janela de compra (Fatia D1, 12/08/2026): resolvida uma única vez por
    # execução, a partir de `raw_system_config` (a resposta CRUA do banco, não
    # o `system_config` já mesclado com DEFAULT_SYSTEM_CONFIG acima) — se
    # calculássemos a partir do dict já mesclado, o caso "system_config sem
    # linha" ficaria indistinguível de um corte real configurado igual ao
    # fallback, e o aviso nunca dispararia. Resultado normalizado de volta em
    # `system_config` — é a mesma cópia que evaluate_and_record_leg_price
    # (weekends.py) vai ler para cada perna, então o valor usado no alerta e
    # o usado no resumo/contagem abaixo são garantidamente o mesmo.
    # Degradação nunca remove o filtro — cai no fallback embutido e avisa.
    buying_cutoff, buying_cutoff_degraded = resolve_buying_cutoff(raw_system_config or {})
    system_config["weekend_buying_cutoff_date"] = buying_cutoff

    if primary_run:
        # Novo dia de contagem começando — sempre reseta (idempotente se já
        # estava False). Persistido na hora: cada execução é um processo
        # novo, não dá pra confiar em estado só em memória entre execuções.
        scrape_state["blocked_today"] = False
        scrape_state = record_primary_run(scrape_state, today)
        set_weekend_scrape_state(blocked_today=False, last_primary_run_date=today)
        # Cache (Travelpayouts) — conferidor secundário desde a Parte 3
        # (23/07/2026: só 2/132 pernas bateram, insuficiente pra decidir sozinho).
        cache_reports = process_all_weekend_legs(system_config, settings_cache)
    else:
        cache_reports = []

    # Teto diário de consultas ao vivo (30/12/2026): a confirmação do radar e o
    # lote dividem o mesmo saldo. Sem conseguir ler o que já foi gasto hoje,
    # nenhuma consulta sai — limite zero, nunca limite desconhecido.
    fli_on = fli_is_on(system_config)
    live_budget = LiveQueryBudget(0, today)
    if fli_on:
        try:
            live_budget = LiveQueryBudget.load(system_config)
        except Exception:
            had_error = True
            print(f"[main] ERRO ao ler o teto diário — nenhuma consulta ao vivo nesta rodada:\n{traceback.format_exc()}")

    # SerpApi, fonte principal (30/12/2026): `serpapi_check.py`, passo anterior
    # do daily.yml, já consultou e gravou a grade. Aqui só se lê: preço de tela
    # da data que o site mostra, e alerta direto, sem confirmação do `fli`.
    direct_items: list[dict] = []
    window_items: list[dict] = []
    quiet = is_quiet_hour()
    summary_due = weekly_summary_is_due(today, quiet)
    if system_config.get("price_source") == SOURCE_SERPAPI:
        try:
            active_legs = get_active_legs()
            direct_grid = latest_sweep_only(load_direct_grid(active_legs))
            write_radar_prices(resolve_radar_leg_prices(active_legs, direct_grid, date.fromisoformat(today)))
            if quiet:
                # Nada é enviado nem gravado em alert_log: a primeira rodada
                # depois das 6h relê estes preços e avisa.
                print("[serpapi] entre 22h e 6h de Brasília — alerta de voo direto fica para a manhã")
            else:
                direct_items = direct_alert_items(
                    pending_legs(active_legs, buying_cutoff), direct_grid, system_config, settings_cache
                )
                print(f"[serpapi] {len(direct_items)} perna(s) com alerta de voo direto")
        except Exception:
            had_error = True
            print(f"[serpapi] ERRO na avaliação dos preços:\n{traceback.format_exc()}")
        # Janela de compra: à parte, para um erro aqui não segurar o alerta de preço.
        if quiet:
            print("[janela] entre 22h e 6h de Brasília — nenhum aviso da janela de compra")
        else:
            try:
                window_legs = pending_legs(get_active_legs(), buying_cutoff)
                window_items = window_notice_items(
                    window_legs, load_direct_grid(window_legs), system_config, settings_cache, today
                )
            except Exception:
                had_error = True
                print(f"[janela] ERRO na avaliação:\n{traceback.format_exc()}")

    # Radar de calendário — CONFIRMAÇÃO, ANTES do lote (30/12/2026): preço que o
    # radar viu abaixo do teto tem prioridade no saldo do dia. `radar_check.py`
    # (step separado do daily.yml) só varre e grava `weekend_radar_grid`; quem
    # alerta é o laço de envio abaixo, fonte única de fan-out e cooldown.
    # Protegido por try/except: falha do radar não derruba o resto.
    #
    # Antes da confirmação, grava radar_price/radar_price_at/radar_airport em
    # TODA perna dentro do alcance (Fatia 2, HISTORICO.md item 25), com a mesma
    # leitura da grade. NUNCA grava em current_price/lowest_seen/
    # weekend_leg_price_history, exclusivas do caminho confirmado. Cada escrita
    # é protegida: falhar 1 perna não derruba as outras.
    radar_reports: list[dict] = []
    unconfirmed: list[dict] = []
    confirmation_refused = False
    if fli_on and system_config.get("radar_enabled", False):
        try:
            active_legs = get_active_legs()
            radar_today, radar_grid = load_radar_grid_for_legs(active_legs)
            radar_prices = resolve_radar_leg_prices(active_legs, radar_grid, radar_today)
            write_radar_prices(radar_prices)

            candidates = load_radar_candidates(pending_legs(active_legs, buying_cutoff), radar_today, radar_grid)
            print(f"[radar] confirmação: {len(candidates)} candidata(s) pela grade")
            radar_reports, unconfirmed, confirmation_refused = confirm_radar_candidates(
                candidates, system_config, settings_cache, live_budget
            )
        except Exception:
            print(f"[radar] ERRO na seleção/confirmação:\n{traceback.format_exc()}")

    live_reports, blocked = [], False
    is_last_batch_of_day = False
    if not fli_on:
        print("[main] fli em reserva (price_source) — nenhuma consulta ao Google")
    elif confirmation_refused:
        # O lote usa a mesma consulta que o Google acabou de recusar. Não conta
        # como lote feito: uma rodada posterior do dia ainda pode rodá-lo.
        print("[main] confirmação recusada pelo Google — lote ao vivo não roda nesta rodada")
    elif should_run_live_batch(initial_stage, scrape_state, today):
        # Calculado ANTES de rodar o lote (usa a contagem pré-execução) —
        # "esse lote, se rodar, completa a cota do dia?".
        last_batch = is_last_expected_batch(initial_stage, scrape_state, today)
        # Protegido (30/12/2026): a confirmação já rodou, e os alertas dela
        # não podem se perder por uma falha aqui.
        try:
            live_reports, blocked = run_daily_batch(system_config, settings_cache, budget=live_budget)
            scrape_state = record_batch_run(scrape_state, today)
            set_weekend_scrape_state(
                last_batch_run_date=today, batches_run_today=scrape_state["batches_run_today"],
            )
            is_last_batch_of_day = last_batch
        except Exception:
            had_error = True
            print(f"[main] ERRO no lote ao vivo:\n{traceback.format_exc()}")
    else:
        print(
            f"[main] Estágio {initial_stage} já rodou os lotes fli esperados hoje ({today}) "
            "— pulado nesta execução"
        )

    if blocked:
        scrape_state = apply_block_reversion(scrape_state)
        set_weekend_scrape_state(
            stage=scrape_state["stage"], clean_days=scrape_state["clean_days"],
            blocked_today=scrape_state["blocked_today"],
        )
        if scrape_state["changed"]:
            send_message(build_stage_change_message(scrape_state["stage"], scrape_state["reason"]))

    # Avaliação de subida só depois do último lote esperado do dia pro
    # estágio do INÍCIO do dia (initial_stage — não o estágio pós-bloqueio) e
    # só se não bloqueou em nenhum momento hoje, inclusive agora mesmo
    # (scrape_state já reflete o apply_block_reversion acima, se aconteceu
    # nesta mesma execução) — sem isso, um bloqueio bem no lote que decidiria
    # a subida subiria e cairia no mesmo ciclo.
    if is_last_batch_of_day and not scrape_state["blocked_today"]:
        scrape_state = evaluate_stage_transition(scrape_state)
        set_weekend_scrape_state(stage=scrape_state["stage"], clean_days=scrape_state["clean_days"])
        if scrape_state["changed"]:
            send_message(build_stage_change_message(scrape_state["stage"], scrape_state["reason"]))

    # Avisos de degradação — no máximo um de cada por execução, mesmo que
    # get_active_legs tenha rodado 2x (cache + lote fli): LEG_LOAD_DIAGNOSTICS
    # é sobrescrito a cada carga, nunca acumulado. Os dois avisos de estado
    # provisório da Etapa 4.2 (MIN de teto entre usuários, limiares gerais de
    # um usuário só) saíram na Fatia D4 junto com as regras que descreviam.
    if LEG_LOAD_DIAGNOSTICS["degraded_no_settings"]:
        send_message(build_no_effective_ceiling_message())
    if buying_cutoff_degraded:
        send_message(build_buying_cutoff_fallback_message(buying_cutoff))

    weekend_reports = dedupe_weekend_reports(cache_reports + live_reports + radar_reports)
    if any(wr["status"] == "error" for wr in weekend_reports):
        had_error = True

    if not routes and not weekend_reports and not unconfirmed and not direct_items \
            and not window_items and not summary_due and not had_error:
        print("Nenhuma rota nem perna de fim de semana cadastrada.")
        return

    notes = build_notes(reports)

    if primary_run:
        if routes:
            # Fatia D4 (D-4b): `notification_mode` passa a sair do DONO REAL da
            # rota, como as outras duas configurações de rota já faziam —
            # `freshness_hours` e `stale_alert_policy` chegam a process_route
            # via `settings_cache[route["user_id"]]`. `notification_mode` era a
            # única das três lendo do "menor user_id", e perdeu a fonte quando a
            # escolha única foi extinta. Com um usuário só, idêntico a hoje.
            # Agrupado por dono, em ordem determinística de user_id: cada um
            # recebe o formato que escolheu, com as notas das rotas dele.
            reports_by_owner: dict[str, list[dict]] = {}
            for r in reports:
                reports_by_owner.setdefault(r["route"]["user_id"], []).append(r)

            for owner, owned in sorted(reports_by_owner.items()):
                owner_notes = build_notes(owned)
                # Índice defensivo, mesmo padrão do resto do arquivo: hoje todo
                # dono de rota está no cache (o laço acima o acrescenta), mas
                # este ponto decide o envio de TODAS as rotas dele — um KeyError
                # aqui derrubaria a execução inteira por uma chave faltando.
                owner_settings = settings_cache.get(owner) or DEFAULT_SETTINGS
                if owner_settings.get("notification_mode") == "daily_summary":
                    blocks = [build_route_block(r) for r in owned if r["status"] == "ok"]
                    for r in owned:
                        if r["status"] == "no_data":
                            blocks.append(
                                f"✈️ <b>{r['route']['origin']} → {r['route']['destination']}</b> — sem dados na fonte hoje"
                            )
                    send_message(build_summary_message(blocks, owner_notes))
                    continue
                for r in owned:
                    if r["status"] == "ok" and r["should_alert"]:
                        send_message(build_alert_message(r))
                        # Fatia D3 (14/08/2026): a gravação do log de alerta é
                        # protegida porque acontece DEPOIS de a mensagem já ter
                        # saído — falhar aqui derrubava a execução inteira com o
                        # usuário já avisado, e (neste laço) cancelava os alertas
                        # das rotas seguintes. Degradação preferível: registra,
                        # marca had_error (exit 1 no fim, visível no Actions) e
                        # segue. Consequência aceita e registrada: sem a linha em
                        # alert_log o cooldown não é alimentado, então o mesmo
                        # alerta pode sair de novo amanhã.
                        try:
                            insert_alert_log(
                                r["route"]["id"], r["price"], r.get("reason"),
                                is_ceiling_alert=r["is_ceiling_alert"],
                                is_opportunity_alert=r["is_opportunity_alert"],
                                user_id=r["route"]["user_id"],
                            )
                        except Exception:
                            had_error = True
                            print(
                                f"[alert_log] FALHA AO GRAVAR (rota {r['route']['id']}) — "
                                f"mensagem já enviada, cooldown não alimentado:\n{traceback.format_exc()}"
                            )
                if owner_notes:
                    send_message("\n".join(owner_notes))
        elif notes:
            send_message("\n".join(notes))

    # Pernas de fim de semana: notificação sempre imediata quando bate teto ou
    # oportunidade, em toda execução (é o próprio ponto de rodar mais vezes
    # por dia) — independe do notification_mode das rotas flexíveis e de
    # primary_run. O resumo semanal tem controle próprio (send_weekly_summary).
    # Voo direto primeiro: quem recebeu este não recebe, na mesma rodada, o
    # alerta da Travelpayouts para a mesma perna.
    direct_alerted, direct_failed = send_direct_alerts(direct_items, settings_cache)
    had_error = had_error or direct_failed
    if send_window_notices(window_items):
        had_error = True

    to_alert = [wr for wr in weekend_reports if wr["status"] == "ok" and wr["should_alert"]]
    cache_legs = [wr["leg"] for wr in to_alert if wr.get("source") == "cache" and wr.get("transfers") == 0]
    if cache_legs:
        try:
            fresh_direct_leg_ids = load_fresh_direct_leg_ids(cache_legs, today)
        except Exception:
            # Sem saber se a SerpApi tem preço novo, a Travelpayouts não alerta.
            had_error = True
            fresh_direct_leg_ids = {leg["id"] for leg in cache_legs}
            print(f"[main] ERRO ao ler preços da SerpApi — alerta da Travelpayouts segurado:\n{traceback.format_exc()}")
    else:
        fresh_direct_leg_ids = set()

    for wr in to_alert:
        if not travelpayouts_may_alert(wr, fresh_direct_leg_ids):
            print(f"[perna {wr['leg']['id']}] alerta da Travelpayouts segurado: "
                  "com escala, ida antes das 15h ou sem horário, ou a SerpApi tem preço de menos de 24h")
            continue
        comparison = build_package_comparison(wr, system_config)
        if wr.get("transfers") == 0:
            wr["window"] = window_label(wr["date"], today, system_config)

        # Perna SEM DONO (modo degradado: nenhum usuário em `settings`) —
        # caminho separado. `degraded_alert` não-None implica `per_user == []`.
        # Já passou pelos mesmos filtros do ramo normal (janela de compra e
        # suspeita), calculados uma vez por perna antes da bifurcação. Manda a
        # mensagem e NÃO grava em alert_log: não há user_id para gravar, e
        # gravar NULL colidiria com a marca d'água da D3. Sem try/except porque
        # não há insert a proteger — é ausência deliberada, não esquecimento.
        degraded = wr.get("degraded_alert")
        if degraded is not None:
            send_message(build_weekend_alert_message(wr, degraded, None, comparison))
            continue

        # Fatia D4 (15/08/2026): O LEQUE ABRE AQUI, E SÓ AQUI. Uma mensagem e
        # uma linha em alert_log por (perna × usuário que disparou) — nenhuma
        # consulta de preço acontece dentro deste laço.
        for u in wr["per_user"]:
            if not u["should_alert"] or (wr["leg"]["id"], u["user_id"]) in direct_alerted:
                continue
            send_message(build_weekend_alert_message(wr, u, user_label(u["user_id"], settings_cache), comparison))
            # Fatia D3 (14/08/2026): mesma proteção do insert de rota acima, e
            # aqui ela pesa mais — este insert está DENTRO do laço de pernas,
            # então uma exceção não tratada cancelava os alertas das pernas
            # seguintes, o resumo semanal de segunda e o exit code correto.
            # Fatia D4: agora por (perna × usuário) — a falha de um usuário não
            # cancela o outro nem as pernas seguintes. Toda linha de perna
            # gravada aqui nasce com user_id preenchido, sem exceção.
            try:
                insert_weekend_alert_log(
                    wr["leg"]["id"], wr["price"], u["reason"],
                    is_ceiling_alert=u["is_ceiling_hit"], is_opportunity_alert=u["is_opportunity_hit"],
                    user_id=u["user_id"],
                )
            except Exception:
                had_error = True
                print(
                    f"[alert_log] FALHA AO GRAVAR (perna {wr['leg']['id']}, "
                    f"usuário {u['user_id']}) — mensagem já enviada, "
                    f"cooldown não alimentado:\n{traceback.format_exc()}"
                )

    if send_unconfirmed_alerts(unconfirmed, system_config, settings_cache):
        had_error = True

    if summary_due and not send_weekly_summary(today, settings_cache, buying_cutoff):
        had_error = True

    if had_error:
        sys.exit(1)


if __name__ == "__main__":
    main()
