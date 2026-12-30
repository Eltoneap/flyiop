"""Avisos da janela de compra (30/12/2026): ENTRADA a 160 dias do voo e ÚLTIMO
AVISO a 90, uma vez por perna e usuário, mesmo acima do teto. Os dias ficam em
`system_config`; o que já saiu, em `weekend_window_notice`
(sql/site_preco_novo_e_janela.sql).

Usa os preços que a SerpApi já gravou: nenhuma consulta nova. Perna sem preço
de voo direto nas últimas 24h espera a próxima rodada. Perna comprada ou
dispensada já não chega aqui: `ceilings_by_user` só tem quem ainda a quer.
"""
import traceback
from datetime import datetime, timedelta, timezone

from buying_window import days_left, window_label
from radar_check import _grid_index_with_swept_at
from serpapi_check import cheapest_direct
from supabase_client import (
    config_int,
    delete_window_notices,
    get_lowest_serpapi_price,
    get_window_notices,
    insert_window_notices,
)
from telegram_notifier import build_window_notice_message, send_message, user_label
from weekends import date_candidates

ENTRY = "entry"
LAST = "last"
QUIET_FROM_HOUR = 22  # Brasília: nada entre 22h e 6h
QUIET_UNTIL_HOUR = 6
ITEMS_PER_MESSAGE = 8  # o Telegram recusa mensagem acima de 4.096 caracteres


def is_quiet_hour(now: datetime | None = None) -> bool:
    hour = ((now or datetime.now(timezone.utc)) - timedelta(hours=3)).hour
    return hour >= QUIET_FROM_HOUR or hour < QUIET_UNTIL_HOUR


def notice_kind(days: int, system_config: dict) -> str | None:
    """Já a 90 dias ou menos, só o último: a entrada não sai atrasada."""
    if days > config_int(system_config, "buying_window_start_days"):
        return None
    return ENTRY if days > config_int(system_config, "buying_window_last_notice_days") else LAST


def window_notice_items(legs: list[dict], grid: list[dict], system_config: dict,
                        settings_by_user: dict[str, dict], today: str) -> list[dict]:
    """Pernas a avisar agora. `grid`: preços da SerpApi de menos de 24h."""
    grid_by_key = _grid_index_with_swept_at(grid)
    due = []
    for leg in legs:
        best = cheapest_direct(leg, grid_by_key, today)
        if best is None:
            first_day = date_candidates(leg)[0][1]
            if notice_kind(days_left(first_day, today), system_config):
                print(f"[janela] perna de {first_day} sem preço de menos de 24h — aviso, se faltar, espera")
            continue
        kind = notice_kind(days_left(best["date"], today), system_config)
        if kind:
            due.append((leg, best, kind))
    if not due:
        return []

    sent = {(row["leg_id"], row["user_id"], row["kind"]) for row in get_window_notices()}
    items = []
    for leg, best, kind in due:
        # Quem já recebeu o último não recebe a entrada: perto dos 90 dias, o dia
        # mais barato da volta pode mudar de domingo para segunda.
        users = [
            {"user_id": user_id, "ceiling": ceiling, "who": user_label(user_id, settings_by_user)}
            for user_id, ceiling in sorted((leg.get("ceilings_by_user") or {}).items())
            if (leg["id"], user_id, kind) not in sent and (leg["id"], user_id, LAST) not in sent
        ]
        if not users:
            continue
        lowest = get_lowest_serpapi_price([d for _, d in date_candidates(leg)], leg["direction"])
        items.append({
            **best, "kind": kind, "users": users,
            "lowest": best["price"] if lowest is None else min(lowest, best["price"]),
            "window": window_label(best["date"], today, system_config),
        })
    return items


def send_window_notices(items: list[dict]) -> bool:
    """Devolve True se algo falhou. Cada mensagem é registrada ANTES de sair:
    sem registro não há envio, para nunca repetir a cada rodada. Se o Telegram
    falhar, o registro é desfeito e a próxima rodada tenta de novo."""
    for start in range(0, len(items), ITEMS_PER_MESSAGE):
        chunk = items[start:start + ITEMS_PER_MESSAGE]
        rows = [{"leg_id": item["leg_id"], "user_id": user["user_id"], "kind": item["kind"], "price": item["price"]}
                for item in chunk for user in item["users"]]
        try:
            insert_window_notices(rows)
        except Exception:
            print(f"[janela] FALHA ao registrar — nada enviado:\n{traceback.format_exc()}")
            return True
        try:
            send_message(build_window_notice_message(chunk))
        except Exception as error:
            # Só o tipo: a mensagem do erro traz a URL com o token do bot.
            print(f"[janela] FALHA no Telegram ({type(error).__name__}) — a próxima rodada tenta de novo")
            try:
                delete_window_notices(rows)
            except Exception:
                print(f"[janela] FALHA ao desfazer o registro — {len(rows)} aviso(s) não sairão de novo:\n"
                      f"{traceback.format_exc()}")
            return True
        print(f"[janela] {len(chunk)} perna(s) avisada(s)")
    return False
