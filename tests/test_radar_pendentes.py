"""Fase 1 do radar só nas pernas pendentes (30/12/2026): blocos, rodadas,
recusa do Google, confirmação, alerta NÃO CONFIRMADO e tetos diários.

100% simulado. Os testes de recusa usam a `fli` de verdade com a sessão HTTP
trocada por uma falsa: nada sai para a rede.
Uso: python -m pytest tests/test_radar_pendentes.py
"""
import json
import os
import re
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import google_query  # noqa: E402
import live_check  # noqa: E402
import main  # noqa: E402
import radar_check  # noqa: E402
import supabase_client  # noqa: E402
import telegram_notifier  # noqa: E402
import weekends  # noqa: E402

TODAY = date(2026, 12, 30)
NOW = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)  # 12h em Brasília
CUTOFF = "2027-01-29"
CONFIG = {"price_source": "fli", "radar_enabled": True, "weekend_buying_cutoff_date": CUTOFF, "suspicious_below_avg_pct": 50}


def weekend_legs(first_friday: date, last_friday: date) -> list[dict]:
    """Ida e volta de cada fim de semana, sexta a sexta."""
    legs = []
    friday = first_friday
    while friday <= last_friday:
        for direction in ("outbound", "return"):
            legs.append({
                "id": f"{direction}-{friday}", "direction": direction, "outbound_date": friday.isoformat(),
                "return_sunday": (friday + timedelta(days=2)).isoformat(),
                "return_monday": (friday + timedelta(days=3)).isoformat(),
                "ceilings_by_user": {"user-a": 300.0}, "lowest_seen": None,
            })
        friday += timedelta(days=7)
    return legs


JULY_ON = weekend_legs(date(2027, 7, 2), date(2027, 11, 26))
JANUARY = weekend_legs(date(2027, 1, 1), date(2027, 1, 22))


def google_body(data=None, error=None) -> str:
    """Resposta no formato do Google: prefixo, tamanho e a linha wrb.fr."""
    row = ["wrb.fr", None, json.dumps(data) if data is not None else None, None, None,
           [error] if error else None, "generic"]
    chunk = json.dumps([row, ["di", 12]])
    return f")]}}'\n\n{len(chunk) + 2}\n{chunk}\n"


class FakeSession:
    """Sessão HTTP falsa: conta acessos e devolve o texto ou lança o erro."""

    def __init__(self, text="", error=None):
        self.text, self.error, self.calls = text, error, 0

    def post(self, _url, **_kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text, raise_for_status=lambda: None)

    def patched(self):
        return patch("fli.search.client.Client._session", return_value=self)


class RefusalTest(unittest.TestCase):
    """Ajuste (a): recusa é diferente de "sem voo"."""

    FUTURE = (date.today() + timedelta(days=60)).isoformat()

    def test_reads_error_code(self):
        self.assertEqual(google_query.refusal_code(google_body(error=13)), 13)

    def test_data_or_garbage_is_not_a_refusal(self):
        self.assertIsNone(google_query.refusal_code(google_body(data=[1])))
        self.assertIsNone(google_query.refusal_code(google_body()))
        self.assertIsNone(google_query.refusal_code(""))
        self.assertIsNone(google_query.refusal_code("<html>[x</html>"))

    def test_error_13_raises_refused_with_one_access(self):
        session = FakeSession(google_body(error=13))
        with session.patched(), self.assertRaises(google_query.QueryRefused) as caught:
            live_check.check_live_price("GIG", "BSB", self.FUTURE)
        self.assertEqual(caught.exception.code, 13)
        self.assertEqual(session.calls, 1)

    def test_answer_without_flights_and_without_error_is_empty(self):
        with FakeSession(google_body()).patched():
            self.assertIsNone(live_check.check_live_price("GIG", "BSB", self.FUTURE))

    def test_http_429_is_refused_and_never_retried(self):
        from curl_cffi.requests import exceptions as curl_exc
        error = curl_exc.HTTPError("429", 0, SimpleNamespace(status_code=429))
        session = FakeSession(error=error)
        with session.patched(), self.assertRaises(google_query.QueryRefused) as caught:
            live_check.check_live_price("GIG", "BSB", self.FUTURE)
        self.assertEqual(caught.exception.code, "HTTP 429")
        self.assertEqual(session.calls, 1)

    def test_network_failure_is_empty_and_never_retried(self):
        session = FakeSession(error=ConnectionError("sem rede"))
        with session.patched():
            self.assertIsNone(live_check.check_live_price("GIG", "BSB", self.FUTURE))
        self.assertEqual(session.calls, 1)

    def test_calendar_refusal_is_logged(self):
        start = date.today() + timedelta(days=60)
        with FakeSession(google_body(error=13)).patched(), patch("builtins.print") as mock_print:
            self.assertFalse(radar_check.search_dates_block("GIG", "BSB", start, start + timedelta(days=60)))
        logged = " ".join(str(c.args[0]) for c in mock_print.call_args_list)
        self.assertIn("RECUSADA", logged)
        self.assertIn("13", logged)

    def test_refusal_does_not_try_the_other_airport_and_is_logged_as_refused(self):
        leg = JULY_ON[0]
        with patch("live_check.check_live_price", side_effect=google_query.QueryRefused(13)) as mock_check, \
             patch("live_check.update_weekend_leg"), \
             patch("live_check.insert_weekend_leg_run_log") as mock_log:
            report, ok = live_check.check_and_evaluate_leg(leg, CONFIG, {})
        self.assertFalse(ok)
        self.assertEqual(mock_check.call_count, 1)
        self.assertIn("13", report["refused"])
        self.assertIn("13", mock_log.call_args.kwargs["detail"])

    def test_precision_log_separates_refused_from_no_data(self):
        candidate = {"leg": JULY_ON[0], "travel_date": "2027-07-02", "radar_price": 200.0,
                     "radar_origin": "GIG", "radar_destination": "BSB"}
        refused = radar_check.build_precision_comparison_row(candidate, {"status": "no_data", "refused": "x"}, "t")
        empty = radar_check.build_precision_comparison_row(candidate, {"status": "no_data"}, "t")
        self.assertEqual((refused["precision_status"], empty["precision_status"]), ("refused", "no_data"))


class PendingBlocksTest(unittest.TestCase):
    END = TODAY + timedelta(days=305)

    def blocks_on(self, today: date, legs=JULY_ON) -> list:
        end = today + timedelta(days=305)
        by_direction = radar_check.pending_dates_by_direction(legs, today, end)
        return [b for dates in by_direction.values() for b in radar_check.pending_blocks(dates, end)]

    def test_eight_blocks_today_none_longer_than_61_days(self):
        blocks = self.blocks_on(TODAY)
        self.assertEqual(len(blocks), 8)
        self.assertTrue(all((to - start).days + 1 <= 61 for start, to in blocks))

    def test_every_pending_date_is_covered_except_the_short_tail(self):
        for today in (TODAY + timedelta(days=n) for n in range(0, 40)):
            end = today + timedelta(days=305)
            for dates in radar_check.pending_dates_by_direction(JULY_ON, today, end).values():
                blocks = radar_check.pending_blocks(dates, end)
                for day in dates:
                    covered = any(a <= day <= b for a, b in blocks)
                    self.assertTrue(covered or (end - day).days < 6, (today, day))

    def test_block_waits_until_it_has_seven_days(self):
        """Ajuste (d)."""
        day = self.END - timedelta(days=5)  # 6 dias até o alcance
        self.assertEqual(radar_check.pending_blocks([day], self.END), [])
        day = self.END - timedelta(days=6)  # 7 dias
        self.assertEqual(radar_check.pending_blocks([day], self.END), [(day, self.END)])

    def test_january_is_not_pending(self):
        """Ajuste (e): as de antes do corte ficam fora."""
        self.assertEqual(weekends.pending_legs(JANUARY + JULY_ON, CUTOFF), JULY_ON)

    def test_bought_legs_in_the_middle_skip_ahead(self):
        legs = weekend_legs(date(2027, 2, 5), date(2027, 2, 5)) + weekend_legs(date(2027, 7, 2), date(2027, 7, 2))
        starts = {b[0] for b in self.blocks_on(TODAY, [x for x in legs if x["direction"] == "outbound"])}
        self.assertEqual(starts, {date(2027, 2, 5), date(2027, 7, 2)})


class RunSweepTest(unittest.TestCase):
    """Uma rodada com o estado em memória no lugar do bot_state."""

    def setUp(self):
        self.state = {}
        self.searched = []
        self.answers = {}
        self.now = NOW

    def search(self, origin, destination, start, end):
        self.searched.append((origin, destination, start, end))
        prices = self.answers.get((origin, destination, start), self.default)
        return [SimpleNamespace(date=(datetime.combine(d, datetime.min.time()),), price=p, currency="BRL")
                for d, p in prices]

    def sweep(self, config=CONFIG, legs=JULY_ON, default=((date(2027, 7, 2), 200.0),), **patches):
        self.default = default
        outer = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return outer.now

        brt = (self.now - timedelta(hours=3)).date().isoformat()
        with patch("radar_check.datetime", Clock), \
             patch("radar_check.current_brt_date", return_value=brt), \
             patch("radar_check.get_json_state", side_effect=lambda _k: json.loads(json.dumps(self.state))), \
             patch("radar_check.set_json_state",
                   side_effect=lambda _k, v: setattr(self, "state", json.loads(json.dumps(v)))), \
             patch("radar_check.get_active_legs", return_value=legs), \
             patch("radar_check.search_dates_block", side_effect=self.search), \
             patch("radar_check.upsert_weekend_radar_grid", side_effect=patches.get("upsert")) as self.grid, \
             patch("radar_check.insert_weekend_radar_readings", side_effect=patches.get("readings")) as self.readings, \
             patch("radar_check.send_message") as self.sent, \
             patch("radar_check.time.sleep") as self.sleep:
            return radar_check.run_sweep(config)

    def test_kill_switch_makes_zero_calls(self):
        self.assertEqual(self.sweep({**CONFIG, "radar_enabled": False})["reason"], "kill_switch_off")
        self.assertEqual(self.searched, [])

    def test_full_round_is_eight_spaced_queries(self):
        result = self.sweep()
        self.assertEqual((result["blocks_checked"], len(self.searched)), (8, 8))
        self.assertEqual(self.sleep.call_count, 7)
        self.assertEqual(self.state["queries"], 8)

    def test_three_empties_stop_the_round_and_the_next_one_continues(self):
        result = self.sweep(default=())
        self.assertTrue(result["blocked"])
        self.assertEqual(len(self.searched), 3)
        first = set(self.searched)
        self.now += timedelta(hours=1)  # os 3 tentados ainda descansam
        self.sweep()
        self.assertEqual(len(self.searched), 8)
        self.assertFalse(first & set(self.searched[3:]))

    def test_empties_must_be_consecutive(self):
        self.default = ()
        self.sweep()
        order = self.searched
        self.state, self.searched = {}, []
        self.answers = {order[2][:3]: [(date(2027, 7, 2), 200.0)]}
        self.sweep(default=())
        self.assertEqual(len(self.searched), 6)  # vazio, vazio, preço, vazio, vazio, vazio

    def test_anomaly_message_at_most_once_a_day(self):
        self.sweep(default=())
        self.sent.assert_called_once()
        self.now += timedelta(hours=4)
        self.sweep(default=())
        self.sent.assert_not_called()
        self.now += timedelta(days=1)
        self.sweep(default=())
        self.sent.assert_called_once()

    def test_low_volume_block_is_written_and_empty_never_is(self):
        self.sweep(default=((date(2027, 7, 2), 200.0),))
        self.assertEqual(self.grid.call_count, 8)
        self.state = {}
        self.sweep(default=())
        self.grid.assert_not_called()

    def test_daily_cap_resets_on_brt_day(self):
        self.sweep({**CONFIG, "radar_daily_block_budget": 10})
        self.now += timedelta(hours=4)
        self.sweep({**CONFIG, "radar_daily_block_budget": 10})
        self.assertEqual(len(self.searched), 10)
        self.now += timedelta(hours=2)
        self.assertEqual(self.sweep({**CONFIG, "radar_daily_block_budget": 10})["reason"], "quota_reached")
        self.now += timedelta(days=1)
        self.sweep({**CONFIG, "radar_daily_block_budget": 10})
        self.assertEqual(len(self.searched), 18)

    def test_six_rounds_a_day_never_pass_48(self):
        start = NOW.replace(hour=3)  # 0h em Brasília
        for n in range(9):
            self.now = start + timedelta(hours=2.5 * n)
            self.sweep()
        self.assertEqual(len(self.searched), 48)

    def test_attempt_is_saved_before_the_query(self):
        with self.assertRaises(RuntimeError):
            with patch.object(self, "search", side_effect=RuntimeError("caiu no meio")):
                self.sweep()
        self.assertEqual(self.state["queries"], 1)

    def test_one_write_failure_does_not_lose_the_others(self):
        result = self.sweep(upsert=[RuntimeError("500")] + [None] * 7)
        self.assertEqual(result["blocks_checked"], 8)
        self.assertEqual(self.readings.call_count, 8)

    def test_history_only_keeps_pending_dates(self):
        self.sweep(default=((date(2027, 7, 2), 200.0), (date(2027, 7, 7), 150.0)))
        dates = {r["flight_date"] for c in self.readings.call_args_list for r in c.args[0]}
        self.assertEqual(dates, {"2027-07-02"})

    def test_never_asks_a_date_before_utc_today(self):
        """Das 21h à 0h de Brasília a `fli` recusa a data de hoje."""
        self.now = datetime(2027, 7, 3, 0, 30, tzinfo=timezone.utc)  # 21h30 de sexta 02/07
        self.sweep()
        self.assertTrue(all(start >= date(2027, 7, 3) for _, _, start, _ in self.searched))

    def test_state_forgets_dates_no_longer_pending(self):
        self.sweep()
        self.now += timedelta(hours=4)
        self.sweep(legs=JULY_ON[2:])
        self.assertNotIn("2027-07-02", self.state["attempts"]["GIG-BSB"])

    def test_nothing_pending_makes_zero_calls(self):
        self.assertEqual(self.sweep(legs=JANUARY)["reason"], "nothing_pending")
        self.assertEqual(self.searched, [])


class BatchTest(unittest.TestCase):
    def regime(self, **fields):
        leg = {**JULY_ON[0], "outbound_date": (date.today() + timedelta(days=100)).isoformat(),
               "last_live_check_at": datetime.now(timezone.utc).isoformat(), **fields}
        return live_check.batch_regime(leg, date.today(), radar_on=True)

    def ago(self, hours):
        return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()

    def test_without_recent_price_evaluates_the_ceiling(self):
        self.assertEqual(self.regime(), "price")
        self.assertEqual(self.regime(radar_price_at=self.ago(25)), "price")
        # Travelpayouts não vale como preço recente
        self.assertEqual(self.regime(current_source="cache", current_price_at=self.ago(1)), "price")

    def test_with_recent_price_it_is_not_repeated(self):
        self.assertIsNone(self.regime(radar_price_at=self.ago(23)))
        self.assertIsNone(self.regime(current_source="live", current_price_at=self.ago(1)))

    def test_january_never_enters_with_or_without_radar(self):
        """Ajuste (e)."""
        near = date.today() + timedelta(days=20)
        leg = {**JULY_ON[0], "outbound_date": near.isoformat()}
        for radar_on in (True, False):
            config = {"price_source": "fli", "radar_enabled": radar_on,
                      "weekend_buying_cutoff_date": (near + timedelta(days=1)).isoformat()}
            with patch("live_check.get_active_legs", return_value=[leg]):
                self.assertEqual(live_check.select_batch(config), [])


class LiveQueryBudgetTest(unittest.TestCase):
    def setUp(self):
        patcher = patch("live_check.set_json_state")
        self.saved = patcher.start()
        self.addCleanup(patcher.stop)

    def test_batch_share_and_total(self):
        budget = live_check.LiveQueryBudget(24, "2026-12-30")
        for _ in range(12):
            budget.take(for_batch=True)
        self.assertEqual((budget.remaining(for_batch=True), budget.remaining()), (0, 12))
        self.assertEqual(self.saved.call_args.args[1], {"date": "2026-12-30", "total": 12, "batch": 12})

    def test_yesterday_does_not_count(self):
        state = {"date": "2026-12-29", "total": 24, "batch": 12}
        self.assertEqual(live_check.LiveQueryBudget(24, "2026-12-30", state).remaining(), 24)
        self.assertEqual(live_check.LiveQueryBudget(24, "2026-12-29", state).remaining(), 0)

    def test_no_query_when_the_count_cannot_be_saved(self):
        self.saved.side_effect = RuntimeError("500")
        with patch("live_check.check_live_price") as mock_check, self.assertRaises(RuntimeError):
            live_check.check_and_evaluate_leg(JULY_ON[0], CONFIG, {},
                                              budget=live_check.LiveQueryBudget(24, "2026-12-30"))
        mock_check.assert_not_called()

    def test_second_airport_needs_balance(self):
        with patch("live_check.check_live_price", return_value=None) as mock_check, \
             patch("live_check.update_weekend_leg"), patch("live_check.insert_weekend_leg_run_log"):
            live_check.check_and_evaluate_leg(JULY_ON[0], CONFIG, {},
                                              budget=live_check.LiveQueryBudget(1, "2026-12-30"))
        self.assertEqual(mock_check.call_count, 1)

    def test_batch_stops_at_its_share(self):
        budget = live_check.LiveQueryBudget(24, "2026-12-30")
        price = {"price": 500.0, "transfers": 0, "airline": None, "departure_time": None}
        with patch("live_check.select_batch", return_value=JULY_ON[:20]), \
             patch("live_check.check_live_price", return_value=price) as mock_check, \
             patch("live_check.evaluate_and_record_leg_price", return_value={"status": "ok"}), \
             patch("live_check.update_weekend_leg"), patch("live_check.time.sleep"), \
             patch("live_check.get_weekend_block_streak", return_value=(0, None)):
            live_check.run_daily_batch(CONFIG, {}, budget=budget)
        self.assertEqual(mock_check.call_count, 12)


def candidate(leg_id="leg-1", price=200.0, airport="GIG", ceilings=None, hours_ago=1.0) -> dict:
    leg = {**JULY_ON[0], "id": leg_id, "ceilings_by_user": ceilings or {"user-a": 300.0}}
    return {"leg": leg, "travel_date": leg["outbound_date"], "radar_price": price, "radar_origin": airport,
            "radar_destination": "BSB", "radar_airport": airport, "max_ceiling": 300.0, "gap": price - 300.0,
            "radar_seen_at": (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()}


def found(c):
    return {"leg": c["leg"], "status": "ok", "price": 210.0, "airport": "GIG", "transfers": 0}, True


def empty(c):
    return {"leg": c["leg"], "status": "no_data"}, False


def refused(c):
    return {"leg": c["leg"], "status": "no_data", "refused": "recusada (erro 13)"}, False


class ConfirmationTest(unittest.TestCase):
    def confirm(self, candidates, answers, config=CONFIG, limit=24):
        """`answers`: found/empty/refused por candidata, na ordem."""
        budget = live_check.LiveQueryBudget(limit, "2026-12-30")
        queue = iter(zip(candidates, answers))

        def check(_leg, _config, _users, airport=None, budget=None):
            c, answer = next(queue)
            self.airports.append(airport)
            budget.take()
            if isinstance(answer, Exception):
                raise answer
            return answer(c)

        self.airports = []
        with patch("main.check_and_evaluate_leg", side_effect=check), patch("main.time.sleep"), \
             patch("main.insert_radar_precision_comparison"), patch("live_check.set_json_state"):
            reports, unconfirmed, was_refused = main.confirm_radar_candidates(candidates, config, {}, budget)
        return [r["leg"]["id"] for r in reports], [c["leg"]["id"] for c in unconfirmed], was_refused

    def six(self):
        return [candidate(f"p{i}") for i in range(6)]

    def test_refusal_stops_at_once_and_the_rest_go_unconfirmed(self):
        """Ajuste (b)."""
        result = self.confirm(self.six(), [found, refused])
        self.assertEqual(result, (["p0"], ["p1", "p2", "p3", "p4", "p5"], True))
        self.assertEqual(len(self.airports), 2)

    def test_three_empties_stop_and_the_rest_go_unconfirmed(self):
        result = self.confirm(self.six(), [empty, empty, empty])
        self.assertEqual(result, ([], ["p0", "p1", "p2", "p3", "p4", "p5"], False))
        self.assertEqual(len(self.airports), 3)

    def test_price_resets_the_empty_count(self):
        result = self.confirm(self.six(), [empty, empty, found, empty, empty, found])
        self.assertEqual(result, (["p2", "p5"], ["p0", "p1", "p3", "p4"], False))

    def test_leftovers_from_the_limits_do_not_alert(self):
        config = {**CONFIG, "radar_precision_max_per_run": 2}
        self.assertEqual(self.confirm(self.six(), [found, found], config), (["p0", "p1"], [], False))
        self.assertEqual(self.confirm(self.six(), [found], limit=1), (["p0"], [], False))

    def test_error_in_the_middle_keeps_what_was_confirmed(self):
        self.assertEqual(self.confirm(self.six(), [found, RuntimeError("500")]), (["p0"], [], False))

    def test_asks_only_the_radar_airport(self):
        self.confirm([candidate(airport="SDU")], [found])
        self.assertEqual(self.airports, ["SDU"])
        with patch("live_check.check_live_price", return_value=None) as mock_check, \
             patch("live_check.update_weekend_leg"), patch("live_check.insert_weekend_leg_run_log"):
            live_check.check_and_evaluate_leg(JULY_ON[0], CONFIG, {}, airport="SDU")
        mock_check.assert_called_once_with("SDU", "BSB", "2027-07-02")

    def row(self, c, status, price):
        return {"leg_id": c["leg"]["id"], "travel_date": c["travel_date"], "radar_price": price,
                "radar_airport": c["radar_airport"], "precision_status": status}

    def test_order_skips_known_answers_and_sends_failed_to_the_end(self):
        a, b, c = candidate("a"), candidate("b"), candidate("c")
        recent = [self.row(a, "refused", 200.0), self.row(b, "ok", 200.0)]
        self.assertEqual([x["leg"]["id"] for x in radar_check.prioritize_candidates([a, b, c], recent)], ["c", "a"])

    def test_radar_drop_or_other_airport_reopens_confirmation(self):
        b = candidate("b", price=190.0)
        self.assertEqual(radar_check.prioritize_candidates([b], [self.row(b, "ok", 200.0)]), [b])
        sdu = candidate("b", airport="SDU")
        self.assertEqual(radar_check.prioritize_candidates([sdu], [self.row(candidate("b"), "ok", 200.0)]), [sdu])


class UnconfirmedAlertTest(unittest.TestCase):
    USERS = {"user-a": {"display_name": "Elton", "realert_cooldown_days": 3, "realert_drop_pct": 5}}

    def evaluate(self, c, lowest=None, confirmed=None, history=(), config=CONFIG):
        with patch("weekends.get_weekend_leg_price_history", return_value=[{"price": p} for p in history]), \
             patch("weekends.get_lowest_unconfirmed_alert_price", return_value=lowest), \
             patch("weekends.get_last_weekend_leg_alert", return_value=confirmed):
            return weekends.evaluate_unconfirmed_alert(c, config, self.USERS)

    def test_below_ceiling_alerts(self):
        item = self.evaluate(candidate())
        self.assertEqual(item["users"], [{"user_id": "user-a", "ceiling": 300.0}])

    def test_above_ceiling_never_alerts(self):
        self.assertIsNone(self.evaluate(candidate(price=301.0)))

    def test_only_users_whose_ceiling_was_met(self):
        item = self.evaluate(candidate(ceilings={"user-a": 250.0, "user-b": 150.0}))
        self.assertEqual([u["user_id"] for u in item["users"]], ["user-a"])

    def test_radar_older_than_24h_never_alerts(self):
        self.assertIsNone(self.evaluate(candidate(hours_ago=24.1)))

    def test_repeats_only_below_the_lowest_already_warned(self):
        self.assertIsNone(self.evaluate(candidate(price=200.0), lowest=200.0))
        self.assertIsNone(self.evaluate(candidate(price=200.0), lowest=190.0))
        self.assertIsNotNone(self.evaluate(candidate(price=199.0), lowest=200.0))

    def test_recent_confirmed_alert_blocks_it(self):
        confirmed = {"sent_at": datetime.now(timezone.utc).isoformat(), "price": 200.0}
        self.assertIsNone(self.evaluate(candidate(), confirmed=confirmed))

    def test_buying_window_and_suspicious_price(self):
        self.assertIsNone(self.evaluate(candidate(), config={**CONFIG, "weekend_buying_cutoff_date": "2027-08-01"}))
        self.assertIsNone(self.evaluate(candidate(price=100.0), history=[500.0] * 10))

    def test_confirmed_cooldown_ignores_unconfirmed_rows(self):
        with patch("supabase_client.requests.get") as mock_get, \
             patch.dict(os.environ, {"SUPABASE_URL": "https://x.test", "SUPABASE_SERVICE_ROLE_KEY": "k"}):
            mock_get.return_value.json.return_value = []
            supabase_client.get_last_weekend_leg_alert("leg-1", "ceiling", "user-a")
            self.assertEqual(mock_get.call_args.kwargs["params"]["is_unconfirmed"], "is.false")
            supabase_client.get_lowest_unconfirmed_alert_price("leg-1", "user-a")
            self.assertEqual(mock_get.call_args.kwargs["params"]["is_unconfirmed"], "is.true")

    def test_old_unconfirmed_alert_does_not_silence_the_leg_forever(self):
        """Só conta o que foi avisado nos últimos 7 dias. O banco falso aplica
        o filtro que a função pediu, como o PostgREST faria."""
        now = datetime.now(timezone.utc)
        rows = []

        def fake_get(_url, params, **_kwargs):
            operator, since = params["sent_at"].split(".", 1)
            self.assertEqual(operator, "gte")
            prices = sorted(p for sent, p in rows if sent >= datetime.fromisoformat(since))
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: [{"price": p} for p in prices[:1]])

        self.assertEqual(supabase_client.UNCONFIRMED_REPEAT_WINDOW_DAYS, 7)
        with patch("supabase_client.requests.get", side_effect=fake_get), \
             patch("weekends.get_weekend_leg_price_history", return_value=[]), \
             patch("weekends.get_last_weekend_leg_alert", return_value=None), \
             patch.dict(os.environ, {"SUPABASE_URL": "https://x.test", "SUPABASE_SERVICE_ROLE_KEY": "k"}):
            rows.append((now - timedelta(days=7, hours=1), 150.0))
            self.assertIsNotNone(weekends.evaluate_unconfirmed_alert(candidate(price=200.0), CONFIG, self.USERS))
            rows.append((now - timedelta(days=6, hours=23), 180.0))
            self.assertIsNone(weekends.evaluate_unconfirmed_alert(candidate(price=200.0), CONFIG, self.USERS))
            self.assertIsNotNone(weekends.evaluate_unconfirmed_alert(candidate(price=170.0), CONFIG, self.USERS))

    def send(self, candidates, insert_error=None):
        def evaluate(c, _config, _users):
            return {"leg_id": c["leg"]["id"], "direction": "outbound", "date": c["travel_date"],
                    "price": c["radar_price"], "seen_at": "2026-12-30T17:05:00+00:00", "origin": "GIG",
                    "destination": "BSB", "users": [{"user_id": "user-a", "ceiling": 300.0}]}

        with patch("main.evaluate_unconfirmed_alert", side_effect=evaluate), \
             patch("main.send_message") as sent, \
             patch("main.insert_weekend_alert_log", side_effect=insert_error) as inserted:
            failed = main.send_unconfirmed_alerts(candidates, CONFIG, self.USERS)
        return [c.args[0] for c in sent.call_args_list], inserted, failed

    def test_several_go_in_one_message_with_everything_asked(self):
        messages, inserted, failed = self.send([candidate("p1"), candidate("p2", price=180.0)])
        self.assertEqual(len(messages), 1)
        for text in ("NÃO CONFIRMADO: confira no site antes de comprar", "200.00", "180.00", "teto R$ 300",
                     "30/12 às 14:05", "GIG", "Elton", "google.com/travel/flights"):
            self.assertIn(text, messages[0])
        self.assertEqual(inserted.call_count, 2)
        self.assertTrue(all(c.kwargs["is_unconfirmed"] for c in inserted.call_args_list))
        self.assertFalse(failed)

    def test_nothing_to_warn_sends_nothing(self):
        self.assertEqual(self.send([])[0], [])

    def test_write_failure_is_reported(self):
        self.assertTrue(self.send([candidate()], insert_error=RuntimeError("500"))[2])

    def test_message_fits_telegram(self):
        """Todas as pernas de julho a novembro de uma vez, com 2 usuários."""
        item = {"direction": "outbound", "date": "2027-07-02", "price": 1234.56, "origin": "GIG",
                "destination": "BSB", "seen_at": "2026-12-30T17:05:00+00:00",
                "users": [{"who": "Nome Comprido", "ceiling": 300.0}] * 2}
        messages = telegram_notifier.build_unconfirmed_alert_messages([item] * 43)
        self.assertEqual(len(messages), 3)
        # O limite do Telegram vale para o texto visível, sem as marcações.
        self.assertTrue(all(len(re.sub(r"<[^>]+>", "", m)) < 4096 for m in messages))


class MainFlowTest(unittest.TestCase):
    """Ordem e ligação das partes no main()."""

    STATE = {"stage": 0, "clean_days": 0, "blocked_today": False, "last_change_at": None,
             "last_change_reason": None, "last_primary_run_date": "2026-12-30",
             "last_batch_run_date": None, "batches_run_today": 0}

    def run_main(self, confirmation, batch=(([], False),), budget_error=None):
        self.order = []

        def confirm(candidates, *_args):
            self.order.append("confirmação")
            self.candidates = candidates
            return confirmation

        def alert_confirmed(*_args, **_kwargs):
            self.order.append("confirmado")

        def alert_unconfirmed(candidates, *_args):
            self.order.append(f"não confirmado:{len(candidates)}")
            return False

        def run_batch(*_args, **_kwargs):
            self.order.append("lote")
            result = batch[0]
            if isinstance(result, Exception):
                raise result
            return result

        with patch("main.get_routes", return_value=[]), patch("main.get_all_settings", return_value=[]), \
             patch("main.get_system_config", return_value=CONFIG), \
             patch("main.current_brt_date", return_value="2026-12-30"), \
             patch("main.get_weekend_scrape_state", return_value=dict(self.STATE)), \
             patch("main.set_weekend_scrape_state") as self.saved, \
             patch("main.LEG_LOAD_DIAGNOSTICS", {"degraded_no_settings": False}), \
             patch("live_check.get_json_state", side_effect=budget_error, return_value={}), \
             patch("main.get_active_legs", return_value=JANUARY + JULY_ON), \
             patch("main.load_radar_grid_for_legs", return_value=(TODAY, [])), \
             patch("main.load_radar_candidates", side_effect=lambda legs, *_a: legs), \
             patch("main.confirm_radar_candidates", side_effect=confirm) as self.confirm_mock, \
             patch("main.run_daily_batch", side_effect=run_batch), \
             patch("main.send_message", side_effect=alert_confirmed), \
             patch("main.build_weekend_alert_message", return_value="msg"), \
             patch("main.insert_weekend_alert_log"), \
             patch("main.send_unconfirmed_alerts", side_effect=alert_unconfirmed):
            main.main()

    def alert(self):
        return {"leg": {"id": "leg-1"}, "status": "ok", "price": 200.0, "should_alert": True,
                "per_user": [{"user_id": "user-a", "should_alert": True, "reason": "x",
                              "is_ceiling_hit": True, "is_opportunity_hit": False}]}

    def test_order_and_only_pending_legs_are_confirmed(self):
        self.run_main(([self.alert()], [candidate()], False))
        self.assertEqual(self.order, ["confirmação", "lote", "confirmado", "não confirmado:1"])
        self.assertEqual(self.candidates, JULY_ON)

    def test_refused_confirmation_skips_the_batch_without_counting_it(self):
        """Ajuste (c)."""
        self.run_main(([], [candidate()], True))
        self.assertEqual(self.order, ["confirmação", "não confirmado:1"])
        self.assertFalse([c for c in self.saved.call_args_list if "batches_run_today" in c.kwargs])

    def test_batch_failure_does_not_lose_the_alerts(self):
        with self.assertRaises(SystemExit):
            self.run_main(([self.alert()], [candidate()], False), batch=(RuntimeError("500"),))
        self.assertEqual(self.order, ["confirmação", "lote", "confirmado", "não confirmado:1"])

    def test_unknown_budget_means_zero_queries(self):
        with self.assertRaises(SystemExit):
            self.run_main(([], [], False), budget_error=RuntimeError("500"))
        self.assertEqual(self.confirm_mock.call_args.args[3].remaining(), 0)


if __name__ == "__main__":
    unittest.main()
