"""Avisos da janela de compra (30/12/2026). 100% simulado, sem rede.

Uso: python -m pytest tests/test_window_notice.py"""
import contextlib
import io
import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import buying_window  # noqa: E402
import main  # noqa: E402
import supabase_client  # noqa: E402
import telegram_notifier  # noqa: E402
import window_notice  # noqa: E402

CONFIG = {}  # vazio: valem os padrões 160, 90 e 60
SETTINGS = {"a": {"display_name": "Elton"}, "b": {"display_name": "Gustavo"}}
FRIDAY = date(2027, 7, 2)
SEEN = "2027-01-23T10:23:00+00:00"


def leg(direction="outbound", friday=FRIDAY, ceilings=None):
    return {"id": f"{direction}-{friday}", "direction": direction, "outbound_date": friday.isoformat(),
            "return_sunday": (friday + timedelta(days=2)).isoformat(),
            "return_monday": (friday + timedelta(days=3)).isoformat(),
            "ceilings_by_user": {"a": 300.0} if ceilings is None else ceilings}


def row(origin, destination, day, price):
    return {"origin": origin, "destination": destination, "flight_date": str(day), "price": price, "swept_at": SEEN}


GRID = [row("GIG", "BSB", FRIDAY, 361), row("BSB", "GIG", FRIDAY + timedelta(days=2), 420),
        row("BSB", "SDU", FRIDAY + timedelta(days=3), 390)]  # segunda: nunca vale


def before(days, flight=FRIDAY):
    return (flight - timedelta(days=days)).isoformat()


def items(legs, today, sent=(), grid=GRID, lowest=289.9):
    with patch("window_notice.get_window_notices", return_value=list(sent)) as read, \
         patch("window_notice.get_lowest_serpapi_price", return_value=lowest), \
         contextlib.redirect_stdout(io.StringIO()):
        result = window_notice.window_notice_items(legs, grid, CONFIG, SETTINGS, today)
    items.read = read
    return result


def notice(leg_id, user_id, kind):
    return {"leg_id": leg_id, "user_id": user_id, "kind": kind}


class WhenTest(unittest.TestCase):
    def test_entry_at_160_and_last_at_90(self):
        cases = {184: None, 161: None, 160: "entry", 91: "entry", 90: "last", 60: "last", 10: "last", 0: "last"}
        for days, expected in cases.items():
            with self.subTest(days):
                found = items([leg()], before(days))
                self.assertEqual([i["kind"] for i in found], [expected] if expected else [])

    def test_nothing_is_read_when_no_leg_is_due(self):
        items([leg()], before(184))
        items.read.assert_not_called()

    def test_once_per_leg_and_user(self):
        both = leg(ceilings={"a": 300.0, "b": None})
        sent = [notice(both["id"], "a", "entry")]
        self.assertEqual([[u["user_id"] for u in i["users"]] for i in items([both], before(150), sent)], [["b"]])
        # O último sai para quem já recebeu a entrada, e só uma vez.
        self.assertEqual(len(items([leg()], before(90), sent)), 1)
        self.assertEqual(items([leg()], before(80), sent + [notice(leg()["id"], "a", "last")]), [])

    def test_entry_never_comes_after_the_last(self):
        # O último já saiu e os dias da janela mudaram: não volta a dizer "entrou".
        back = leg("return")
        today = before(91, FRIDAY + timedelta(days=2))
        self.assertEqual(items([back], today)[0]["kind"], "entry")
        self.assertEqual(items([back], today, [notice(back["id"], "a", "last")]), [])

    def test_no_price_waits(self):
        self.assertEqual(items([leg()], before(150), grid=[]), [])

    def test_bought_or_dismissed_leg_gets_nothing(self):
        # get_active_legs tira do dicionário quem comprou ou dispensou.
        self.assertEqual(items([leg(ceilings={})], before(150)), [])

    def test_quiet_hours_in_brasilia(self):
        quiet = {hour for hour in range(24)
                 if window_notice.is_quiet_hour(datetime(2027, 1, 23, hour, 30, tzinfo=timezone.utc) + timedelta(hours=3))}
        self.assertEqual(quiet, {22, 23, 0, 1, 2, 3, 4, 5})


class MessageTest(unittest.TestCase):
    def test_everything_in_one_message_even_above_the_ceiling(self):
        found = items([leg(ceilings={"a": 300.0, "b": None}), leg("return")], before(160))
        text = telegram_notifier.build_window_notice_message(found)
        for part in ("ENTROU NA JANELA", "Ida sexta 02/07/2027 · GIG→BSB: R$ 361,00", "visto em 23/01 às 07:23",
                     "menor já visto: R$ 289,90", "Elton: teto R$ 300 · Gustavo: sem teto",
                     "faltam 160 dias · dentro da janela de compra (160 a 60 dias antes do voo)",
                     "https://www.google.com/travel/flights/search?tfs="):
            self.assertIn(part, text)
        self.assertEqual(len(found), 1)  # a volta só chega a 160 dias depois
        both = items([leg(), leg("return")], before(150))
        text = telegram_notifier.build_window_notice_message(both)
        self.assertIn("Volta domingo 04/07/2027 · BSB→GIG: R$ 420,00", text)
        self.assertNotIn("390", text)
        self.assertEqual(text.count("Ida saindo a partir das 15h"), 1)  # só na ida
        self.assertIn("ÚLTIMO AVISO", telegram_notifier.build_window_notice_message(items([leg()], before(90))))

    def test_lowest_never_above_the_current_price(self):
        self.assertEqual(items([leg()], before(150), lowest=None)[0]["lowest"], 361)
        self.assertEqual(items([leg()], before(150), lowest=400)[0]["lowest"], 361)

    def test_full_message_fits_telegram(self):
        found = items([leg(ceilings={"a": 300.0, "b": 300.0})], before(150)) * window_notice.ITEMS_PER_MESSAGE
        self.assertLess(len(telegram_notifier.build_window_notice_message(found)), 4096)

    def test_window_label(self):
        labels = {161: "antes", 160: "dentro", 60: "dentro", 59: "depois"}
        for days, position in labels.items():
            text = buying_window.window_label(FRIDAY.isoformat(), before(days), CONFIG)
            self.assertTrue(text.startswith(f"faltam {days} dias · {position} da janela"), text)
        self.assertIn("120 a 30", buying_window.window_label(
            FRIDAY.isoformat(), before(100), {"buying_window_start_days": 120, "buying_window_end_days": 30}))
        self.assertTrue(buying_window.window_label("2027-07-02", "2027-07-01", CONFIG).startswith("falta 1 dia ·"))

    def test_travelpayouts_nonstop_alert_says_it_too(self):
        report = {"direction": "outbound", "outbound_date": "2027-07-02", "date": "2027-07-02", "price": 250.0,
                  "transfers": 0, "window": "faltam 100 dias · dentro"}
        text = telegram_notifier.build_weekend_alert_message(report, {"ceiling": 300, "is_ceiling_hit": True}, "Elton")
        self.assertIn("⏳ faltam 100 dias · dentro", text)


class SendTest(unittest.TestCase):
    def send(self, count=1, insert_error=None, send_error=None):
        found = items([leg()], before(150)) * count
        self.calls = []
        out = io.StringIO()

        def step(name, error):
            def run(_arg):
                self.calls.append(name)
                if error:
                    raise error
            return run

        with patch("window_notice.insert_window_notices", side_effect=step("registra", insert_error)), \
             patch("window_notice.send_message", side_effect=step("envia", send_error)), \
             patch("window_notice.delete_window_notices", side_effect=step("desfaz", None)), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            failed = window_notice.send_window_notices(found)
        self.log = out.getvalue()
        return failed

    def test_recorded_before_sending(self):
        self.assertFalse(self.send())
        self.assertEqual(self.calls, ["registra", "envia"])

    def test_one_message_for_many_legs(self):
        self.send(count=8)
        self.assertEqual(self.calls.count("envia"), 1)
        self.send(count=9)
        self.assertEqual(self.calls.count("envia"), 2)

    def test_not_recorded_means_not_sent(self):
        self.assertTrue(self.send(insert_error=RuntimeError("409")))
        self.assertEqual(self.calls, ["registra"])

    def test_telegram_failure_is_undone_without_leaking_the_token(self):
        error = requests.HTTPError("400 for url: https://api.telegram.org/botSEGREDO/sendMessage")
        self.assertTrue(self.send(send_error=error))
        self.assertEqual(self.calls, ["registra", "envia", "desfaz"])
        self.assertNotIn("SEGREDO", self.log)


class DatabaseTest(unittest.TestCase):
    ENV = {"SUPABASE_URL": "https://x.test", "SUPABASE_SERVICE_ROLE_KEY": "k"}

    def test_lowest_price_filters(self):
        with patch.dict(os.environ, self.ENV), patch("supabase_client.requests.get") as get:
            get.return_value.json.return_value = [{"price": "289.90"}]
            self.assertEqual(supabase_client.get_lowest_serpapi_price(["2027-07-04", "2027-07-05"], "return"), 289.9)
            params = get.call_args.kwargs["params"]
            self.assertEqual((params["source"], params["origin"], params["order"], params["limit"]),
                             ("eq.serpapi", "eq.BSB", "price.asc", 1))
            self.assertNotIn("destination", params)

    def test_config_asks_for_the_window(self):
        with patch.dict(os.environ, self.ENV), patch("supabase_client.requests.get") as get:
            supabase_client.get_system_config()
        for column in ("buying_window_start_days", "buying_window_last_notice_days", "buying_window_end_days"):
            self.assertIn(column, get.call_args.args[0])


class MainTest(unittest.TestCase):
    """Rodada extra do dia, sem rota flexível: o aviso sai mesmo assim."""

    def run_main(self, quiet=False, source="serpapi"):
        state = {"stage": 0, "clean_days": 0, "blocked_today": False, "last_change_at": None,
                 "last_change_reason": None, "last_primary_run_date": before(150),
                 "last_batch_run_date": None, "batches_run_today": 0}
        with patch("main.get_routes", return_value=[]), \
             patch("main.get_all_settings", return_value=[{"user_id": "a", "display_name": "Elton"}]), \
             patch("main.get_system_config", return_value={"price_source": source, "weekend_buying_cutoff_date": "2027-01-29"}), \
             patch("main.current_brt_date", return_value=before(150)), \
             patch("serpapi_check.current_brt_date", return_value=before(150)), \
             patch("main.get_weekend_scrape_state", return_value=state), \
             patch("main.get_active_legs", return_value=[leg()]), \
             patch("main.load_direct_grid", return_value=GRID) as self.grid, \
             patch("main.update_weekend_leg"), \
             patch("main.is_quiet_hour", return_value=quiet), \
             patch("main.LEG_LOAD_DIAGNOSTICS", {"degraded_no_settings": False}), \
             patch("window_notice.get_window_notices", return_value=[]), \
             patch("window_notice.get_lowest_serpapi_price", return_value=300.0), \
             patch("window_notice.insert_window_notices") as self.insert, \
             patch("serpapi_client.fetch_calendar") as self.serpapi, \
             patch("main.send_message") as other, \
             patch("window_notice.send_message") as sent, \
             contextlib.redirect_stdout(io.StringIO()):
            main.main()
        self.serpapi.assert_not_called()
        other.assert_not_called()  # R$ 361 está acima do teto: nenhum alerta de preço
        return sent

    def test_sends_above_the_ceiling(self):
        self.assertEqual(self.run_main().call_count, 1)
        self.assertEqual(self.insert.call_args.args[0][0]["kind"], "entry")

    def test_silent_in_quiet_hours_and_with_the_source_off(self):
        self.run_main(quiet=True).assert_not_called()
        self.run_main(source="none").assert_not_called()


if __name__ == "__main__":
    unittest.main()
