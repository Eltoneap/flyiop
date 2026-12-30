import json
import os
from datetime import date

from supabase_client import config_int

# Mesmas faixas usadas em docs/js/buying-window.js — pesquisa consolidada em jul/2026
# (Viaje na Viagem, Melhores Destinos, Exame). Mantenha os dois arquivos em sincronia.
DOMESTIC_WINDOW_DAYS = (30, 60)
INTERNATIONAL_WINDOW_DAYS = (60, 120)

_AIRPORTS_PATH = os.path.join(os.path.dirname(__file__), "..", "docs", "data", "airports.json")
_airports_by_iata: dict | None = None


def _load_airports() -> dict:
    global _airports_by_iata
    if _airports_by_iata is None:
        with open(_AIRPORTS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        _airports_by_iata = {a["iata"]: a for a in data}
    return _airports_by_iata


def is_domestic(origin: str, destination: str) -> bool:
    airports = _load_airports()
    o = airports.get(origin)
    d = airports.get(destination)
    return bool(o and d and o["country"] == "Brazil" and d["country"] == "Brazil")


def buying_window_days(origin: str, destination: str) -> tuple[int, int]:
    return DOMESTIC_WINDOW_DAYS if is_domestic(origin, destination) else INTERNATIONAL_WINDOW_DAYS


# Janela de compra das pernas de fim de semana (30/12/2026), em system_config.

def days_left(travel_date: str, today: str) -> int:
    return (date.fromisoformat(travel_date) - date.fromisoformat(today)).days


def window_label(travel_date: str, today: str, system_config: dict) -> str:
    """'faltam 184 dias · antes da janela de compra (160 a 60 dias antes do voo)'"""
    days = days_left(travel_date, today)
    start = config_int(system_config, "buying_window_start_days")
    end = config_int(system_config, "buying_window_end_days")
    left = "o voo é hoje" if days == 0 else "falta 1 dia" if days == 1 else f"faltam {days} dias"
    position = "antes" if days > start else "dentro" if days >= end else "depois"
    return f"{left} · {position} da janela de compra ({start} a {end} dias antes do voo)"
