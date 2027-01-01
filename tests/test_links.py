"""Links do Google Flights, sem rede. Os mesmos três exemplos estão em
tests/leg_price.test.mjs, para o site e o robô abrirem a mesma busca."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import telegram_notifier  # noqa: E402
from links import google_flights_direct_link  # noqa: E402

EXAMPLES = {
    ("GIG", "BSB", "2027-07-02"):
        "CBwQAhooEgoyMDI3LTA3LTAyKABAD0gXUABYF2oHCAESA0dJR3IHCAESA0JTQkABSAFwAYIBCwj___________8BmAEC",
    ("SDU", "BSB", "2027-07-02"):
        "CBwQAhooEgoyMDI3LTA3LTAyKABAD0gXUABYF2oHCAESA1NEVXIHCAESA0JTQkABSAFwAYIBCwj___________8BmAEC",
    ("BSB", "GIG", "2027-07-04"):
        "CBwQAhogEgoyMDI3LTA3LTA0KABqBwgBEgNCU0JyBwgBEgNHSUdAAUgBcAGCAQsI____________AZgBAg",
}


def link(tfs):
    return f"https://www.google.com/travel/flights/search?tfs={tfs}&hl=pt-BR&gl=BR&curr=BRL"


class DirectLinkTest(unittest.TestCase):
    def test_exact_examples(self):
        for route, tfs in EXAMPLES.items():
            with self.subTest(route):
                self.assertEqual(google_flights_direct_link(*route), link(tfs))

    def test_travelpayouts_alert_is_filtered_only_when_the_flight_shows_up_there(self):
        def message(direction, transfers, departure):
            return telegram_notifier.build_weekend_alert_message({
                "direction": direction, "outbound_date": "2027-07-02", "price": 250.0, "airport": "GIG",
                "date": "2027-07-02" if direction == "outbound" else "2027-07-04",
                "transfers": transfers, "departure_time": departure,
            }, {"ceiling": 300, "is_ceiling_hit": True}, "Elton")

        out, _, back = EXAMPLES.values()
        self.assertIn(link(out), message("outbound", 0, "2027-07-02T15:00:00"))
        self.assertIn(link(back), message("return", 0, None))
        for case in (("outbound", 1, "2027-07-02T19:00:00"), ("outbound", 0, "2027-07-02T08:00:00"),
                     ("outbound", 0, None), ("return", 1, None), ("return", None, None)):
            with self.subTest(case):
                text = message(*case)
                self.assertIn("/travel/flights?q=", text)
                self.assertNotIn("tfs=", text)

    def test_unconfirmed_alert_keeps_the_old_link(self):
        text, = telegram_notifier.build_unconfirmed_alert_messages([{
            "direction": "outbound", "origin": "GIG", "destination": "BSB", "date": "2027-07-02", "price": 250.0,
            "seen_at": "2026-12-30T17:05:00+00:00", "users": [{"who": "Elton", "ceiling": 300}]}])
        self.assertIn("/travel/flights?q=", text)


if __name__ == "__main__":
    unittest.main()
