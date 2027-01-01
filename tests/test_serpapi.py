"""SerpApi como fonte principal (30/12/2026): consulta, limites, gravação,
alerta de voo direto, `fli` em reserva e sigilo da chave.

100% simulado: a camada de rede da `requests` é trocada por uma falsa. Nada sai
para a rede. Uso: python -m pytest tests/test_serpapi.py
"""
import contextlib
import copy
import io
import json
import os
import re
import sys
import traceback
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import live_check  # noqa: E402
import main  # noqa: E402
import radar_check  # noqa: E402
import serpapi_check  # noqa: E402
import serpapi_client  # noqa: E402
import supabase_client  # noqa: E402
import telegram_notifier  # noqa: E402
import window_notice  # noqa: E402

FAKE_KEY = "chave-falsa+de/teste"  # com símbolos, para testar a forma codificada
NOW = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)  # 12h em Brasília
CONFIG = {"price_source": "serpapi", "radar_enabled": True, "fast_flights_enabled": True,
          "weekend_buying_cutoff_date": "2027-01-29", "suspicious_below_avg_pct": 50}


def weekend_legs(first_friday: date, last_friday: date) -> list[dict]:
    legs = []
    friday = first_friday
    while friday <= last_friday:
        for direction in ("outbound", "return"):
            legs.append({
                "id": f"{direction}-{friday}", "direction": direction, "outbound_date": friday.isoformat(),
                "return_sunday": (friday + timedelta(days=2)).isoformat(),
                "return_monday": (friday + timedelta(days=3)).isoformat(),
                "ceilings_by_user": {"user-a": 300.0},
            })
        friday += timedelta(days=7)
    return legs


JULY_ON = weekend_legs(date(2027, 7, 2), date(2027, 11, 26))
OUT, BACK = JULY_ON[0], JULY_ON[1]  # ida sexta 02/07; volta domingo 04/07


class FakeClock(datetime):
    current = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.current


def response(body, status=200) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    return r


class FakeNetwork:
    """No lugar do envio da `requests`: guarda cada acesso e responde o que o
    teste mandar (uma resposta, um erro, ou uma função do endereço)."""

    def __init__(self, answer):
        self.answer = answer
        self.queries = []

    def send(self, request, **_kwargs):
        self.queries.append({k: v[0] for k, v in parse_qs(urlparse(request.url).query).items()})
        answer = self.answer
        if isinstance(answer, type):  # classe de erro
            raise answer(f"Max retries exceeded with url: {request.url}", request=request)
        return answer(self.queries[-1]) if callable(answer) else answer

    def patched(self):
        return patch("requests.adapters.HTTPAdapter.send", side_effect=self.send)


def every_day(query, price=250):
    day, end = date.fromisoformat(query["date_range_start"]), date.fromisoformat(query["date_range_end"])
    prices = []
    while day <= end:
        prices.append({"outbound_date": day.isoformat(), "price": price})
        day += timedelta(days=1)
    return response({"search_parameters": {"type": "2", "stops": "1", "currency": "BRL"}, "prices": prices})


def fetch(answer):
    network = FakeNetwork(answer)
    with network.patched():
        result = serpapi_client.fetch_calendar("GIG", "BSB", date(2027, 7, 2), date(2027, 7, 5), FAKE_KEY)
    return result, network


class ClientTest(unittest.TestCase):
    def test_exact_parameters(self):
        _, network = fetch(every_day)
        self.assertEqual(network.queries, [{
            "engine": "google_flights_calendar", "departure_id": "GIG", "arrival_id": "BSB", "type": "2",
            "date_range_start": "2027-07-02", "date_range_end": "2027-07-05", "stops": "1",
            "currency": "BRL", "gl": "br", "hl": "pt-br", "adults": "1", "travel_class": "1",
            "api_key": FAKE_KEY,
        }])

    def test_departure_hours_are_sent_and_must_come_back_equal(self):
        def answer(echo):
            return response({"search_parameters": echo, "prices": [{"outbound_date": "2027-07-02", "price": 290}]})

        def ask(echo):
            network = FakeNetwork(answer(echo))
            with network.patched():
                prices = serpapi_client.fetch_calendar("GIG", "BSB", date(2027, 7, 2), date(2027, 7, 5), FAKE_KEY,
                                                       outbound_times="15,23")
            return prices, network.queries[0]["outbound_times"]

        self.assertEqual(ask({"outbound_times": "15,23"}), ({"2027-07-02": 290.0}, "15,23"))
        self.assertEqual(ask({})[0], {"2027-07-02": 290.0})
        for other in ("0,23", "15,22", "", None):
            with self.subTest(other), self.assertRaises(serpapi_client.SerpApiError) as caught:
                ask({"outbound_times": other})
            self.assertEqual(caught.exception.detail, "outbound_times")

    def test_bad_items_are_ignored(self):
        prices, _ = fetch(response({"prices": [
            {"outbound_date": "2027-07-02", "price": 290}, {"outbound_date": "2027-07-03"},
            {"outbound_date": "2027-07-04", "price": 0}, {"outbound_date": "2027-07-05", "price": True},
            {"outbound_date": "2028-01-01", "price": 100}, {"price": 100},
        ]}))
        self.assertEqual(prices, {"2027-07-02": 290.0})

    def test_every_failure_is_one_access_and_a_serpapi_error(self):
        cases = {
            "rede": requests.ConnectionError, "demora": requests.ReadTimeout,
            "500": response({}, 500), "redirecionamento": response("", 302), "não é JSON": response("<html>"),
            "lista": response([]), "erro com 200": response({"error": "Google hasn't returned any results"}),
            "sem preço": response({"prices": []}),
            "com escala": response({"search_parameters": {"stops": "0"}, "prices": [
                {"outbound_date": "2027-07-02", "price": 100}]}),
            "em dólar": response({"search_parameters": {"currency": "USD"}, "prices": [
                {"outbound_date": "2027-07-02", "price": 100}]}),
        }
        for name, answer in cases.items():
            with self.subTest(name):
                network = FakeNetwork(answer)
                with network.patched(), self.assertRaises(serpapi_client.SerpApiError) as caught:
                    serpapi_client.fetch_calendar("GIG", "BSB", date(2027, 7, 2), date(2027, 7, 5), FAKE_KEY)
                self.assertEqual(len(network.queries), 1)
                self.assertFalse(caught.exception.stop)

    def test_account_errors_stop_the_sweep(self):
        for status in (401, 403, 429):
            with self.subTest(status), self.assertRaises(serpapi_client.SerpApiError) as caught:
                fetch(response({"error": "x"}, status))
            self.assertTrue(caught.exception.stop)


class SweepCase(unittest.TestCase):
    """Varredura com o banco em memória."""

    def setUp(self):
        self.state, self.saved_states = {}, []
        self.grid, self.readings, self.sent = [], [], []

    def sweep(self, answer=every_day, now=NOW, key=FAKE_KEY, legs=JULY_ON, config=CONFIG, save_error=None,
              grid_error=None):
        network = self.network = FakeNetwork(answer)
        FakeClock.current = now
        brt = (now - timedelta(hours=3)).date().isoformat()
        output = io.StringIO()

        def save(_key, value):
            if save_error:
                raise save_error
            self.state = copy.deepcopy(value)
            self.saved_states.append((len(network.queries), self.state))

        def save_grid(rows):
            if grid_error:
                raise grid_error
            self.grid += rows

        with network.patched(), \
             patch.dict(os.environ, {"SERPAPI_API_KEY": key}), \
             patch("serpapi_check.datetime", FakeClock), \
             patch("serpapi_check.current_brt_date", return_value=brt), \
             patch("serpapi_check.get_active_legs", return_value=legs), \
             patch("serpapi_check.get_json_state", side_effect=lambda _k: copy.deepcopy(self.state)), \
             patch("serpapi_check.set_json_state", side_effect=save), \
             patch("serpapi_check.send_message", side_effect=self.sent.append), \
             patch("radar_check.upsert_weekend_radar_grid", side_effect=save_grid), \
             patch("radar_check.insert_weekend_radar_readings", side_effect=self.readings.extend), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                self.result = serpapi_check.run_sweep(config)
            finally:
                self.output = output.getvalue()
        return network.queries


class SweepTest(SweepCase):
    def test_four_queries_from_first_to_last_pending_date_within_reach(self):
        queries = self.sweep()
        self.assertEqual([(q["departure_id"], q["arrival_id"]) for q in queries],
                         [("GIG", "BSB"), ("SDU", "BSB"), ("BSB", "GIG"), ("BSB", "SDU")])
        # Alcance em 30/12/2026: 31/10/2027. Última sexta 29/10; domingo 31/10.
        self.assertEqual({(q["date_range_start"], q["date_range_end"]) for q in queries},
                         {("2027-07-02", "2027-10-29"), ("2027-07-04", "2027-10-31")})

    def test_only_the_way_out_asks_for_departures_from_15h(self):
        queries = self.sweep()
        self.assertEqual([(q["departure_id"], q["arrival_id"], q.get("outbound_times")) for q in queries],
                         [("GIG", "BSB", "15,23"), ("SDU", "BSB", "15,23"), ("BSB", "GIG", None), ("BSB", "SDU", None)])
        # Da primeira à última volta de domingo: a segunda não estica a consulta.
        self.assertEqual(queries[2]["date_range_start"], "2027-07-04")
        self.assertEqual(date.fromisoformat(queries[2]["date_range_end"]).weekday(), 6)

    def test_range_never_passes_200_days(self):
        legs = weekend_legs(date(2027, 2, 5), date(2027, 10, 29))
        for query in self.sweep(legs=legs):
            days = date.fromisoformat(query["date_range_end"]) - date.fromisoformat(query["date_range_start"])
            self.assertEqual(days.days + 1, 200)

    def test_direction_without_pending_leg_is_not_queried(self):
        self.assertEqual([q["arrival_id"] for q in self.sweep(legs=[OUT])], ["BSB", "BSB"])
        self.state = {}
        self.assertEqual(self.sweep(legs=[]), [])

    def test_grid_gets_every_day_and_history_only_pending_dates(self):
        self.sweep()
        self.assertEqual(len(self.grid), 4 * 120)
        pending = {leg["outbound_date"] for leg in JULY_ON} | {leg["return_sunday"] for leg in JULY_ON}
        self.assertTrue(self.readings)
        self.assertLessEqual({r["flight_date"] for r in self.readings}, pending)
        self.assertEqual({(r["source"], r["swept_at"], r["currency"]) for r in self.grid + self.readings},
                         {("serpapi", NOW.isoformat(), "BRL")})

    def test_each_query_is_counted_before_it_goes_out(self):
        self.sweep()
        counted_first = [(done, s["queries"]) for done, s in self.saved_states[:4]]
        self.assertEqual(counted_first, [(0, 1), (1, 2), (2, 3), (3, 4)])

    def test_uncountable_query_never_goes_out(self):
        with self.assertRaises(RuntimeError):
            self.sweep(save_error=RuntimeError("banco fora"))
        self.assertEqual(self.network.queries, [])

    def rounds(self, first_utc, days, delays=(0,)):
        """Rodadas reais do daily.yml (a cada 4h), com atraso em minutos."""
        made = []
        for i in range(days * 6):
            now = first_utc + timedelta(hours=4 * i, minutes=delays[i % len(delays)])
            if self.sweep(now=now):
                made.append(now - timedelta(hours=3))  # Brasília
        return made

    def test_on_time_rounds_sweep_at_7h23_and_19h23(self):
        made = self.rounds(datetime(2027, 1, 4, 6, 23, tzinfo=timezone.utc), days=5)  # 3h23 em Brasília
        self.assertEqual([at.strftime("%H:%M") for at in made], ["07:23", "19:23"] * 5)

    def test_late_rounds_keep_the_limits(self):
        made = self.rounds(datetime(2027, 1, 4, 6, 23, tzinfo=timezone.utc), days=20, delays=(0, 200, 35, 90, 10))
        self.assertTrue(made)
        self.assertTrue(all(b - a >= timedelta(hours=10) for a, b in zip(made, made[1:])))
        self.assertTrue(all(at.hour >= 6 for at in made))
        days = [at.date() for at in made]
        self.assertLessEqual(max(days.count(d) for d in days), 2)

    def test_nothing_before_six_in_brasilia(self):
        self.assertEqual(self.sweep(now=datetime(2027, 1, 4, 8, 59, tzinfo=timezone.utc)), [])
        self.assertEqual(self.result["reason"], "too_early")
        self.assertEqual(len(self.sweep(now=datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc))), 4)

    def test_interval_is_ten_hours(self):
        self.state = {"last_sweep_at": (NOW - timedelta(hours=9, minutes=59)).isoformat()}
        self.assertEqual(self.sweep(), [])
        self.state = {"last_sweep_at": (NOW - timedelta(hours=10)).isoformat()}
        self.assertEqual(len(self.sweep()), 4)

    def test_failed_sweep_is_not_retried_in_the_next_round(self):
        self.assertEqual(len(self.sweep(requests.ConnectionError)), 4)
        self.assertEqual(self.sweep(now=NOW + timedelta(hours=4)), [])

    def test_month_of_31_days_fits_exactly(self):
        made = self.rounds(datetime(2027, 1, 1, 6, 23, tzinfo=timezone.utc), days=31)
        self.assertEqual(len(made), 62)
        self.assertEqual(self.state["queries"], 248)
        self.assertEqual(self.sent, [])

    def test_monthly_limit_is_hard_and_resets_next_month(self):
        self.state = {"month": "2027-01", "queries": 248}
        self.assertEqual(self.sweep(now=datetime(2027, 1, 31, 12, 0, tzinfo=timezone.utc)), [])
        self.assertEqual(len([m for m in self.sent if "248" in m]), 1)
        self.assertEqual(len(self.sweep(now=datetime(2027, 2, 1, 12, 0, tzinfo=timezone.utc))), 4)
        self.assertEqual(self.state["queries"], 4)

    def test_no_partial_sweep_at_the_end_of_the_quota(self):
        self.state = {"month": "2026-12", "queries": 245}
        self.assertEqual(self.sweep(), [])

    def test_off_makes_zero_queries(self):
        for source in ("fli", "none", None):
            self.assertEqual(self.sweep(config={**CONFIG, "price_source": source}), [])


class WarningTest(SweepCase):
    def test_one_warning_a_day_with_the_last_good_sweep(self):
        self.sweep()
        self.assertEqual(self.sent, [])
        self.sweep(response({"error": "x"}, 429), now=NOW + timedelta(hours=20))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("cota", self.sent[0])
        self.assertIn("30/12 às 12:00", self.sent[0])
        self.sweep(response({"error": "x"}, 429), now=NOW + timedelta(hours=32))
        self.assertEqual(len(self.network.queries), 1)
        self.assertEqual(len(self.sent), 1)
        self.sweep(response({"error": "x"}, 429), now=NOW + timedelta(hours=44))
        self.assertEqual(len(self.sent), 2)

    def test_account_error_stops_at_the_first_query(self):
        self.assertEqual(len(self.sweep(response({"error": "x"}, 401))), 1)

    def test_one_bad_direction_does_not_lose_the_others(self):
        queries = self.sweep(lambda q: response({}, 500) if q["departure_id"] == "SDU" else every_day(q))
        self.assertEqual(len(queries), 4)
        self.assertEqual({r["origin"] for r in self.grid}, {"GIG", "BSB"})
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("last_success_at", self.state)

    def test_missing_key_warns_once_without_query_or_count(self):
        for hours in (0, 4):
            self.assertEqual(self.sweep(key="", now=NOW + timedelta(hours=hours)), [])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("nenhum ainda", self.sent[0])
        self.assertEqual(self.state["queries"], 0)

    def test_database_failure_is_warned(self):
        self.sweep(grid_error=RuntimeError("500"))
        self.assertIn("gravar", self.sent[0])
        self.assertNotIn("last_success_at", self.state)


class KeySecrecyTest(SweepCase):
    FORMS = (FAKE_KEY, requests.utils.quote(FAKE_KEY, safe=""))

    def assertNoKey(self, text):
        for form in self.FORMS:
            self.assertNotIn(form, text)

    def test_key_never_reaches_log_telegram_or_database(self):
        echo = {"error": f"Invalid key {self.FORMS[0]} at https://serpapi.com/search?api_key={self.FORMS[1]}"}
        answers = [every_day, requests.ConnectionError, requests.ReadTimeout, requests.TooManyRedirects,
                   response(echo, 401), response(echo, 429), response(echo, 500), response(echo),
                   response(self.FORMS[0])]
        for answer in answers:
            with self.subTest(str(answer)):
                self.setUp()
                self.assertTrue(self.sweep(answer))
                self.assertNoKey(self.output)
                self.assertNoKey(json.dumps([self.state, self.sent, self.grid, self.readings], ensure_ascii=False))

    def test_the_fake_network_really_puts_the_key_in_the_error(self):
        """Sem isto, o teste acima passaria mesmo sem proteção."""
        with FakeNetwork(requests.ConnectionError).patched(), self.assertRaises(requests.ConnectionError) as caught:
            requests.get(serpapi_client.SERPAPI_URL, params={"api_key": FAKE_KEY}, timeout=1)
        self.assertIn(self.FORMS[1], str(caught.exception))

    def test_error_carries_no_original_exception(self):
        try:
            fetch(requests.ConnectionError)
        except serpapi_client.SerpApiError as error:
            self.assertIsNone(error.__cause__)
            self.assertIsNone(error.__context__)
            self.assertNoKey(traceback.format_exc() + repr(error) + error.detail)
        else:
            self.fail("deveria falhar")

    def test_workflow_gives_the_key_to_one_step_only(self):
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            text = path.read_text()
            if path.name != "daily.yml":
                self.assertNotIn("SERPAPI", text)
        steps = (ROOT / ".github/workflows/daily.yml").read_text().split("\n      - ")
        with_key = [s for s in steps if "secrets.SERPAPI_API_KEY" in s]
        self.assertEqual(len(with_key), 1)
        self.assertIn("run: python src/serpapi_check.py", with_key[0])
        self.assertNotIn("echo", with_key[0])

    def test_no_file_of_the_repository_holds_a_real_key(self):
        """Chave da SerpApi: 64 caracteres hexadecimais."""
        for folder in ("src", "tests", "sql", "docs/js", ".github", "scripts"):
            for path in (ROOT / folder).rglob("*"):
                if path.suffix in (".py", ".yml", ".sql", ".js"):
                    self.assertIsNone(re.search(r"\b[0-9a-f]{64}\b", path.read_text()), path)


def grid_row(origin, destination, day, price, seen=NOW):
    return {"origin": origin, "destination": destination, "flight_date": day, "price": price,
            "swept_at": seen.isoformat()}


class DirectAlertTest(unittest.TestCase):
    def items(self, legs, grid, last=None, history=(), settings=None):
        self.asked = []

        def last_alert(leg_id, kind, user_id, source=None):
            self.asked.append((leg_id, kind, user_id, source))
            return last

        with patch("serpapi_check.current_brt_date", return_value="2026-12-30"), \
             patch("serpapi_check.get_last_weekend_leg_alert", side_effect=last_alert), \
             patch("serpapi_check.get_weekend_leg_price_history", return_value=[{"price": p} for p in history]):
            return serpapi_check.direct_alert_items(legs, grid, CONFIG, settings or {})

    def test_return_is_only_sunday(self):
        monday = grid_row("BSB", "SDU", "2027-07-05", 240)  # a grade guarda todos os dias
        item, = self.items([BACK], [grid_row("BSB", "GIG", "2027-07-04", 280), monday])
        self.assertEqual((item["date"], item["airport"], item["price"]), ("2027-07-04", "GIG", 280))
        self.assertEqual(self.items([BACK], [monday]), [])

    def test_only_the_way_out_says_from_15h(self):
        texts = []
        for one, row in ((OUT, grid_row("GIG", "BSB", "2027-07-02", 240)), (BACK, grid_row("BSB", "GIG", "2027-07-04", 240))):
            item, = self.items([one], [row])
            item["users"][0]["who"] = "Elton"
            texts += telegram_notifier.build_direct_alert_messages([item])
        self.assertIn("Ida saindo a partir das 15h", texts[0])
        self.assertNotIn("15h", texts[1])

    def test_equal_to_ceiling_alerts_and_above_does_not(self):
        self.assertEqual(len(self.items([OUT], [grid_row("GIG", "BSB", "2027-07-02", 300)])), 1)
        self.assertEqual(self.items([OUT], [grid_row("GIG", "BSB", "2027-07-02", 300.01)]), [])

    def test_each_user_has_their_own_ceiling(self):
        leg = {**OUT, "ceilings_by_user": {"user-a": 300.0, "user-b": 200.0, "user-c": None}}
        item, = self.items([leg], [grid_row("GIG", "BSB", "2027-07-02", 250)])
        self.assertEqual([u["user_id"] for u in item["users"]], ["user-a"])

    def test_repeat_rules(self):
        now = datetime.now(timezone.utc)
        grid = [grid_row("GIG", "BSB", "2027-07-02", 250, seen=now)]
        yesterday = (now - timedelta(days=1)).isoformat()
        self.assertEqual(self.items([OUT], grid, {"sent_at": yesterday, "price": 250}), [])
        self.assertEqual(len(self.items([OUT], grid, {"sent_at": yesterday, "price": 270})), 1)  # caiu mais de 5%
        old = (now - timedelta(days=4)).isoformat()
        self.assertEqual(len(self.items([OUT], grid, {"sent_at": old, "price": 250})), 1)
        # Só alertas da SerpApi seguram: o da Travelpayouts pode ter escala.
        self.assertEqual(self.asked, [(OUT["id"], "ceiling", "user-a", "serpapi")])

    def test_same_reading_never_alerts_twice(self):
        """Vale até para quem usa resumo diário, que não tem intervalo."""
        now = datetime.now(timezone.utc)
        grid = [grid_row("GIG", "BSB", "2027-07-02", 250, seen=now - timedelta(hours=4))]
        last = {"sent_at": (now - timedelta(hours=3)).isoformat(), "price": 250}
        self.assertEqual(self.items([OUT], grid, last, settings={"user-a": {"notification_mode": "daily_summary"}}), [])

    def test_suspicious_price_alerts_with_a_warning(self):
        grid = [grid_row("GIG", "BSB", "2027-07-02", 100)]
        item, = self.items([OUT], grid, history=[500] * 5)
        self.assertTrue(item["suspicious"])
        item["users"][0]["who"] = "Elton"
        self.assertIn("pode ser erro", telegram_notifier.build_direct_alert_messages([item])[0])

    def test_message_has_everything(self):
        now = datetime.now(timezone.utc)
        item, = self.items([BACK], [grid_row("BSB", "SDU", "2027-07-04", 240, seen=now)])
        item["users"][0]["who"] = "Elton"
        message, = telegram_notifier.build_direct_alert_messages([item])
        time_brt = (now - timedelta(hours=3)).strftime("%H:%M")
        for expected in (f"Voo direto, visto às {time_brt}. Confira no site antes de comprar",
                         "Volta domingo 04/07/2027", "SDU", "R$ 240,00", "teto R$ 300", "antes da janela de compra (160 a 60", "google.com/travel/flights/search?tfs="):
            self.assertIn(expected, message)

    def test_message_from_yesterday_says_the_day(self):
        seen = datetime.now(timezone.utc) - timedelta(days=1)
        item, = self.items([OUT], [grid_row("GIG", "BSB", "2027-07-02", 240, seen=seen)])
        item["users"][0]["who"] = "Elton"
        self.assertIn((seen - timedelta(hours=3)).strftime("visto às %H:%M de %d/%m"),
                      telegram_notifier.build_direct_alert_messages([item])[0])

    def test_grid_is_read_by_source_only_for_sunday(self):
        with patch("serpapi_check.get_weekend_radar_grid_for_dates", return_value=[]) as mock_get:
            serpapi_check.load_direct_grid([BACK])
        dates, since, source = mock_get.call_args.args
        self.assertEqual((dates, source), (["2027-07-04"], "serpapi"))
        age = datetime.now(timezone.utc) - datetime.fromisoformat(since)
        self.assertAlmostEqual(age.total_seconds(), 24 * 3600, delta=5)


class DatabaseFiltersTest(unittest.TestCase):
    def test_grid_and_cooldown_filter_by_source(self):
        env = {"SUPABASE_URL": "https://x.test", "SUPABASE_SERVICE_ROLE_KEY": "k"}
        with patch.dict(os.environ, env), patch("supabase_client.requests.get", return_value=response([])) as get:
            supabase_client.get_weekend_radar_grid_for_dates(["2027-07-02"], "t", "serpapi")
            self.assertEqual(get.call_args.kwargs["params"]["source"], "eq.serpapi")
            supabase_client.get_last_weekend_leg_alert("l", "ceiling", "u", source="serpapi")
            self.assertEqual(get.call_args.kwargs["params"]["source"], "eq.serpapi")
            supabase_client.get_last_weekend_leg_alert("l", "ceiling", "u")
            self.assertNotIn("source", get.call_args.kwargs["params"])


class FliReserveTest(unittest.TestCase):
    def test_radar_and_batch_do_nothing_unless_fli_is_chosen(self):
        for source in ("serpapi", "none", None):
            config = {**CONFIG, "price_source": source}
            with patch("radar_check.search_dates_block") as search, patch("live_check.check_live_price") as check, \
                 patch("live_check.get_active_legs") as legs:
                self.assertFalse(radar_check.run_sweep(config)["ran"])
                self.assertEqual(live_check.run_daily_batch(config, {}), ([], False))
            search.assert_not_called()
            check.assert_not_called()
            legs.assert_not_called()

    def test_default_without_config_never_turns_fli_on(self):
        self.assertFalse(supabase_client.fli_is_on({}))
        self.assertFalse(supabase_client.fli_is_on(supabase_client.DEFAULT_SYSTEM_CONFIG))


class MainFlowTest(unittest.TestCase):
    STATE = {"stage": 0, "clean_days": 0, "blocked_today": False, "last_change_at": None,
             "last_change_reason": None, "last_primary_run_date": None,
             "last_batch_run_date": None, "batches_run_today": 0}

    def run_main(self, cache_reports=(), grid_error=None, real_fresh=False):
        now = datetime.now(timezone.utc)
        grid = [grid_row("GIG", "BSB", "2027-07-02", 250, seen=now), grid_row("BSB", "GIG", "2027-07-05", 100, seen=now),
                grid_row("BSB", "GIG", "2027-07-04", 240, seen=now)]
        with patch("main.get_routes", return_value=[]), \
             patch("main.get_all_settings", return_value=[{"user_id": "user-a", "display_name": "Elton"}]), \
             patch("main.get_system_config", return_value=dict(CONFIG)), \
             patch("main.current_brt_date", return_value="2026-12-30"), \
             patch("serpapi_check.current_brt_date", return_value="2026-12-30"), \
             patch("main.is_quiet_hour", return_value=False), \
             patch("main.get_weekend_scrape_state", return_value=dict(self.STATE)), \
             patch("main.set_weekend_scrape_state"), \
             patch("main.LEG_LOAD_DIAGNOSTICS", {"degraded_no_settings": False}), \
             patch("main.process_all_weekend_legs", return_value=list(cache_reports)), \
             patch("main.get_active_legs", return_value=[OUT, BACK]), \
             patch("main.load_direct_grid", side_effect=serpapi_check.load_direct_grid if real_fresh else grid_error,
                   return_value=grid), \
             patch("serpapi_check.get_last_weekend_leg_alert", return_value=None), \
             patch("serpapi_check.get_weekend_leg_price_history", return_value=[]), \
             patch("main.update_weekend_leg") as self.update, \
             patch("main.insert_weekend_alert_log") as self.log, \
             patch("main.LiveQueryBudget.load") as self.budget, \
             patch("main.load_radar_grid_for_legs") as self.fli_grid, \
             patch("main.confirm_radar_candidates") as self.confirm, \
             patch("main.run_daily_batch") as self.batch, \
             patch("main.send_message") as self.send:
            main.main()

    def test_alerts_directly_without_touching_fli(self):
        self.run_main()
        for unused in (self.budget, self.fli_grid, self.confirm, self.batch):
            unused.assert_not_called()
        self.send.assert_called_once()  # as duas pernas numa mensagem só
        self.assertIn("Volta domingo 04/07/2027", self.send.call_args.args[0])
        self.assertEqual([(c.args[0], c.kwargs["source"], c.kwargs["is_ceiling_alert"]) for c in self.log.call_args_list],
                         [(OUT["id"], "serpapi", True), (BACK["id"], "serpapi", True)])

    def test_screen_price_matches_the_day_the_site_shows(self):
        self.run_main()
        prices = {c.args[0]: c.kwargs["radar_price"] for c in self.update.call_args_list}
        self.assertEqual(prices, {OUT["id"]: 250.0, BACK["id"]: 240.0})
        for call in self.update.call_args_list:
            self.assertEqual(set(call.kwargs), {"radar_price", "radar_price_at", "radar_airport"})

    def travelpayouts(self, fresh=(), transfers=0, fresh_error=None, departure="2027-07-02T15:00:00"):
        """Só a Travelpayouts tem alerta; `fresh` é a grade da SerpApi de 24h."""
        report = {"leg": OUT, "status": "ok", "source": "cache", "should_alert": True, "price": 260.0,
                  "transfers": transfers, "departure_time": departure, "degraded_alert": None, "direction": "outbound",
                  "outbound_date": OUT["outbound_date"], "date": OUT["outbound_date"], "airport": "GIG",
                  "per_user": [{"user_id": "user-a", "should_alert": True, "ceiling": 300.0, "reason": "",
                                "is_ceiling_hit": True, "is_opportunity_hit": False}]}
        with patch("main.direct_alert_items", return_value=[]), \
             patch("serpapi_check.get_weekend_radar_grid_for_dates", side_effect=fresh_error,
                   return_value=list(fresh)) as read:
            self.run_main([report], real_fresh=True)
        return read

    def test_travelpayouts_alerts_only_nonstop(self):
        self.travelpayouts(transfers=0)
        self.send.assert_called_once()
        for transfers in (1, 2, None):
            with self.subTest(transfers):
                self.travelpayouts(transfers=transfers)
                self.send.assert_not_called()
                self.log.assert_not_called()

    def test_travelpayouts_way_out_alerts_only_from_15h(self):
        for departure, sent in (("2027-07-02T15:00:00", 1), ("2027-07-02T23:50:00", 1), ("2027-07-02T14:59:00", 0),
                                ("2027-07-02T00:10:00", 0), (None, 0)):
            with self.subTest(departure):
                self.travelpayouts(departure=departure)
                self.assertEqual(self.send.call_count, sent)
                self.assertEqual(self.log.call_count, sent)
        self.assertTrue(main.travelpayouts_may_alert(
            {"source": "cache", "transfers": 0, "leg": BACK, "departure_time": None}, set()))

    def test_travelpayouts_never_passes_a_serpapi_price_under_24h(self):
        # Mesmo com a SerpApi acima do teto: o preço dela é o que vale.
        read = self.travelpayouts(fresh=[grid_row("SDU", "BSB", "2027-07-02", 900)])
        self.send.assert_not_called()
        since = datetime.fromisoformat(read.call_args.args[1])
        self.assertAlmostEqual((datetime.now(timezone.utc) - since).total_seconds(), 24 * 3600, delta=60)

    def test_travelpayouts_is_held_when_the_serpapi_price_cannot_be_read(self):
        with self.assertRaises(SystemExit), patch("builtins.print"):
            self.travelpayouts(fresh_error=RuntimeError("500"))
        self.send.assert_not_called()

    def test_failure_is_visible_and_sends_nothing(self):
        with self.assertRaises(SystemExit), patch("builtins.print"):
            self.run_main(grid_error=RuntimeError("500"))
        self.send.assert_not_called()


class QuietNightTest(SweepCase):
    """Busca das 23h23: nada à noite, alerta na primeira rodada depois das 6h.
    Roda a varredura e o main.py de verdade, com banco e relógio simulados."""

    NIGHT = datetime(2026, 12, 31, 2, 23, tzinfo=timezone.utc)  # 23h23 de 30/12 em Brasília

    def setUp(self):
        super().setUp()
        self.alerts, self.messages = [], []

    def brt(self, day, hour, minute):
        return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc) + timedelta(hours=3)

    def main_round(self, now, cache_reports=()):
        """main.py às `now`; devolve as mensagens desta rodada."""
        FakeClock.current = now
        today = (now - timedelta(hours=3)).date().isoformat()
        before = len(self.messages)

        def read_grid(dates, since, source):
            latest = {}  # a grade guarda uma linha por trecho e data
            for r in self.grid:
                latest[r["origin"], r["destination"], r["flight_date"]] = r
            return [r for r in latest.values() if r["flight_date"] in dates and r["source"] == source
                    and datetime.fromisoformat(r["swept_at"]) >= datetime.fromisoformat(since)]

        def last_alert(leg_id, _kind, user_id, source=None):
            rows = [a for a in self.alerts if (a["leg_id"], a["user_id"]) == (leg_id, user_id)
                    and source in (None, a["source"])]
            return rows[-1] if rows else None

        def log(leg_id, price, _reason, *, user_id, source=None, **_flags):
            self.alerts.append({"leg_id": leg_id, "price": price, "user_id": user_id, "source": source,
                                "sent_at": now.isoformat()})

        quiet_now = window_notice.is_quiet_hour(now)
        with patch("serpapi_check.datetime", FakeClock), patch("rules.datetime", FakeClock), \
             patch("main.is_quiet_hour", return_value=quiet_now), \
             patch("main.get_routes", return_value=[]), \
             patch("main.get_all_settings", return_value=[{"user_id": "user-a", "display_name": "Elton"}]), \
             patch("main.get_system_config", return_value=dict(CONFIG)), \
             patch("main.current_brt_date", return_value=today), \
             patch("serpapi_check.current_brt_date", return_value=today), \
             patch("main.get_weekend_scrape_state", return_value=dict(MainFlowTest.STATE)), \
             patch("main.set_weekend_scrape_state"), \
             patch("main.LEG_LOAD_DIAGNOSTICS", {"degraded_no_settings": False}), \
             patch("main.process_all_weekend_legs", return_value=list(cache_reports)), \
             patch("main.get_active_legs", return_value=[OUT, BACK]), \
             patch("main.update_weekend_leg"), \
             patch("serpapi_check.get_weekend_radar_grid_for_dates", side_effect=read_grid), \
             patch("serpapi_check.get_last_weekend_leg_alert", side_effect=last_alert), \
             patch("serpapi_check.get_weekend_leg_price_history", return_value=[]), \
             patch("main.insert_weekend_alert_log", side_effect=log), \
             patch("main.send_message", side_effect=self.messages.append), \
             contextlib.redirect_stdout(io.StringIO()):
            main.main()
        return self.messages[before:]

    def night(self):
        self.sweep(now=self.NIGHT, legs=[OUT, BACK])
        self.assertTrue(self.grid)
        self.assertEqual(self.main_round(self.NIGHT + timedelta(minutes=2)), [])
        self.assertEqual(self.alerts, [])

    def test_nothing_at_night_then_alerts_whatever_the_delay(self):
        # 6h05 (rodada das 3h23 atrasada), na hora, e atrasos cada vez maiores.
        # A partir das 9h23 a própria rodada já faz uma busca nova.
        for hour, minute in ((6, 5), (7, 23), (9, 20), (9, 23), (12, 0), (15, 23), (21, 50)):
            with self.subTest(f"{hour}h{minute:02}"):
                self.setUp()
                self.night()
                now = self.brt(31, hour, minute)
                self.sweep(now=now, legs=[OUT, BACK])
                message, = self.main_round(now + timedelta(minutes=2))
                self.assertIn("Ida sexta 02/07/2027", message)
                self.assertIn("Volta domingo 04/07/2027", message)
                self.assertEqual([a["leg_id"] for a in self.alerts], [OUT["id"], BACK["id"]])
                self.assertEqual(self.main_round(now + timedelta(minutes=9)), [])  # uma vez só

    def test_ten_hours_pass_between_the_sweep_step_and_main(self):
        self.night()
        self.assertEqual(self.sweep(now=self.brt(31, 9, 22), legs=[OUT, BACK]), [])  # faltava 1 minuto
        message, = self.main_round(self.brt(31, 9, 25))
        self.assertIn("visto às 23:23", message)

    def test_night_price_still_alerts_when_the_morning_sweep_fails(self):
        self.night()
        self.sweep(answer=response({}, 500), now=self.brt(31, 14, 0), legs=[OUT, BACK])
        self.assertEqual(len(self.main_round(self.brt(31, 14, 2))), 1)
        self.assertEqual(len(self.alerts), 2)

    def test_every_later_round_of_the_night_is_silent(self):
        self.night()
        for now in (self.brt(31, 3, 23), self.brt(31, 5, 59)):
            self.assertEqual(self.main_round(now), [])
        self.assertEqual(self.alerts, [])

    def test_price_gone_or_risen_in_the_morning_sweep_does_not_alert(self):
        self.night()
        morning = self.brt(31, 11, 23)
        self.sweep(answer=lambda q: every_day(q, price=900), now=morning, legs=[OUT, BACK])
        self.assertEqual(self.main_round(morning + timedelta(minutes=2)), [])

    def test_travelpayouts_alert_is_not_silenced(self):
        report = {"leg": OUT, "status": "ok", "source": "cache", "should_alert": True, "price": 260.0,
                  "transfers": 0, "departure_time": "2027-07-02T19:00:00", "degraded_alert": None, "direction": "outbound",
                  "outbound_date": OUT["outbound_date"], "date": OUT["outbound_date"], "airport": "GIG",
                  "per_user": [{"user_id": "user-a", "should_alert": True, "ceiling": 300.0, "reason": "",
                                "is_ceiling_hit": True, "is_opportunity_hit": False}]}
        self.assertEqual(len(self.main_round(self.NIGHT, [report])), 1)


class MondaySummaryTest(unittest.TestCase):
    """Resumo de segunda: o preço do site, sem consulta nova."""

    MONDAY = "2027-01-04"

    def setUp(self):
        self.state = {}  # bot_state: sobrevive de uma rodada para a outra
        self.failed = None

    def summary(self, rows, legs, **options):
        text, = self.round(rows, legs, **options)
        self.assertNotIn("111", text)
        self.assertIn("Elton: 43 de 90 pernas compradas", text)
        return text

    def round(self, rows=(), legs=(OUT,), read_error=None, sweep_hours_ago=1, day=MONDAY, quiet=False,
              first_of_day=True, telegram_error=None, save_error=None, state_error=None, counts_error=None):
        """Uma rodada inteira do main.py; devolve as mensagens que saíram."""
        def save(key, value):
            if save_error:
                raise save_error
            self.state[key] = copy.deepcopy(value)

        def load(key):
            if state_error:
                raise state_error
            return copy.deepcopy(self.state.get(key, {}))

        sent = []

        def send(text):
            if telegram_error:
                raise telegram_error
            sent.append(text)

        scrape_state = MainFlowTest.STATE | {"last_primary_run_date": None if first_of_day else day}
        now = datetime.now(timezone.utc)
        seen = now - timedelta(hours=sweep_hours_ago)
        table = [grid_row(*r[:4], seen=seen) | {"source": r[4] if len(r) > 4 else "serpapi"} for r in rows]

        def read_grid(dates, since, source):  # os filtros que o banco aplica
            if read_error:
                raise read_error
            return [r for r in table if r["flight_date"] in dates and r["source"] == source
                    and datetime.fromisoformat(r["swept_at"]) >= datetime.fromisoformat(since)]

        # Preço da Travelpayouts, mais barato e de manhã: não pode aparecer.
        cache = {"leg": OUT, "status": "ok", "source": "cache", "should_alert": False, "price": 111.0,
                 "direction": "outbound", "outbound_date": OUT["outbound_date"], "per_user": []}
        network = FakeNetwork(response({}))
        with network.patched(), \
             patch("main.is_quiet_hour", return_value=quiet), \
             patch("main.get_routes", return_value=[]), \
             patch("main.get_all_settings", return_value=[{"user_id": "user-a", "display_name": "Elton"}]), \
             patch("main.get_system_config", return_value=dict(CONFIG)), \
             patch("main.current_brt_date", return_value=day), \
             patch("main.get_weekend_scrape_state", return_value=scrape_state), \
             patch("main.set_weekend_scrape_state"), \
             patch("main.LEG_LOAD_DIAGNOSTICS", {"degraded_no_settings": False}), \
             patch("main.process_all_weekend_legs", return_value=[cache]), \
             patch("main.get_active_legs", return_value=list(legs)), \
             patch("main.update_weekend_leg"), \
             patch("main.get_weekend_leg_counts", side_effect=counts_error, return_value={"user-a": (90, 43)}), \
             patch.multiple("main", get_json_state=load, set_json_state=save, send_message=send,
                            window_notice_items=lambda *_a, **_k: [],
                            direct_alert_items=lambda *_a, **_k: []), \
             patch("serpapi_check.get_weekend_radar_grid_for_dates", side_effect=read_grid), \
             contextlib.redirect_stdout(io.StringIO()) as log:
            try:
                main.main()
                self.failed = False
            except SystemExit:
                self.failed = True
        self.assertEqual(network.queries, [])
        self.log = log.getvalue()
        return sent

    def test_site_price_only_for_pending_legs(self):
        before_cutoff, = [leg for leg in weekend_legs(date(2027, 1, 22), date(2027, 1, 22)) if leg["direction"] == "outbound"]
        text = self.summary([
            ("GIG", "BSB", "2027-07-02", 361), ("SDU", "BSB", "2027-07-02", 350),
            ("BSB", "GIG", "2027-07-04", 420), ("BSB", "GIG", "2027-07-05", 90),  # segunda
            ("GIG", "BSB", "2027-07-09", 80, "serpapi_sem_horario"), ("GIG", "BSB", "2027-07-16", 70, "fli"),
            ("GIG", "BSB", "2027-07-23", 60),  # comprada: não está nas pernas ativas
            ("GIG", "BSB", "2027-01-22", 50),  # antes do corte
        ], [OUT, BACK, JULY_ON[2], JULY_ON[4], before_cutoff])
        self.assertEqual([line for line in text.splitlines() if line.startswith("·")],
                         ["· 02/07/2027 (ida): R$ 350,00", "· 04/07/2027 (volta): R$ 420,00"] * 2)
        self.assertFalse(self.failed)

    def test_price_with_24h_or_more_is_out(self):
        rows = [("GIG", "BSB", "2027-07-02", 361)]
        self.assertIn("361", self.summary(rows, [OUT], sweep_hours_ago=23.9))
        self.state = {}  # outra segunda
        self.assertIn("Nenhuma perna pendente com preço", self.summary(rows, [OUT], sweep_hours_ago=24.1))

    def test_failed_read_still_sends_the_progress_and_marks_the_run(self):
        self.assertIn("Não foi possível ler os preços", self.summary([], [OUT], read_error=RuntimeError("500")))
        self.assertTrue(self.failed)

    # --- Horário e envio único (30/12/2026) --------------------------------

    def test_due_only_on_monday_between_6h_and_22h_in_brasilia(self):
        for utc, due in (("2027-01-04T02:59", False),   # domingo 23h59
                         ("2027-01-04T03:23", False),   # segunda 0h23
                         ("2027-01-04T08:59", False),   # segunda 5h59
                         ("2027-01-04T09:00", True),    # segunda 6h
                         ("2027-01-05T00:59", True),    # segunda 21h59
                         ("2027-01-05T01:00", False),   # segunda 22h
                         ("2027-01-05T12:00", False)):  # terça 9h
            now = datetime.fromisoformat(utc + "+00:00")
            today = (now - timedelta(hours=3)).date().isoformat()
            with self.subTest(utc):
                self.assertEqual(main.weekly_summary_is_due(today, main.is_quiet_hour(now)), due)

    def test_night_round_sends_nothing_and_the_morning_one_sends_once(self):
        self.assertEqual(self.round(quiet=True), [])
        self.assertEqual(self.state, {})
        self.assertEqual(len(self.round(first_of_day=False)), 1)
        self.assertEqual(self.round(first_of_day=False), [])
        self.assertFalse(self.failed)

    def test_late_first_round_still_sends_and_next_monday_sends_again(self):
        self.assertEqual(len(self.round()), 1)
        self.assertEqual(self.round(day="2027-01-05"), [])
        self.assertEqual(len(self.round(day="2027-01-11")), 1)

    def test_telegram_failure_is_retried_in_the_next_round(self):
        self.state = {"weekly_summary_state": {"sent_day": "2026-12-28"}}
        error = RuntimeError("https://api.telegram.org/botSEGREDO/sendMessage")
        self.assertEqual(self.round(telegram_error=error), [])
        self.assertTrue(self.failed)
        self.assertNotIn("SEGREDO", self.log)
        self.assertEqual(self.state["weekly_summary_state"], {"sent_day": "2026-12-28"})
        self.assertEqual(len(self.round(first_of_day=False)), 1)
        self.assertEqual(self.round(first_of_day=False), [])

    def test_no_record_no_message_and_the_next_round_tries_again(self):
        for failure in ("save_error", "state_error", "counts_error"):
            with self.subTest(failure):
                self.state = {}
                self.assertEqual(self.round(**{failure: RuntimeError("500")}), [])
                self.assertTrue(self.failed)
                self.assertEqual(self.state, {})
                self.assertEqual(len(self.round(first_of_day=False)), 1)


class LatestSweepTest(unittest.TestCase):
    def test_newest_per_route(self):
        old, new = NOW - timedelta(hours=12), NOW
        rows = [grid_row("GIG", "BSB", "2027-07-02", 100, seen=old), grid_row("GIG", "BSB", "2027-07-09", 200, seen=new),
                grid_row("SDU", "BSB", "2027-07-02", 300, seen=old)]
        self.assertEqual([r["price"] for r in serpapi_check.latest_sweep_only(rows)], [200, 300])
        self.assertEqual(serpapi_check.latest_sweep_only([]), [])

    def test_different_times_go_in_different_messages(self):
        item = {"direction": "outbound", "date": "2027-07-02", "price": 250.0, "origin": "GIG", "destination": "BSB",
                "airport": "GIG", "suspicious": False, "window": "", "users": [{"who": "Elton", "ceiling": 300}]}
        texts = telegram_notifier.build_direct_alert_messages([
            {**item, "seen_at": "2026-12-30T15:00:00+00:00"}, {**item, "seen_at": "2026-12-31T02:23:00+00:00"}])
        self.assertEqual(len(texts), 2)
        self.assertIn("23:23", texts[1])


if __name__ == "__main__":
    unittest.main()
