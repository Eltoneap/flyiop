"""Regra do preço atual do site (docs/js/leg-price.js), sem rede e sem navegador.
Usa o motor de JavaScript do macOS, ou o Node; sem nenhum dos dois, é pulado."""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")


class LegPriceTest(unittest.TestCase):
    def test_rules(self):
        if JSC.exists():
            command = [str(JSC), "-m"]
        elif shutil.which("node"):
            command = ["node"]
        else:
            self.skipTest("sem motor de JavaScript")
        result = subprocess.run([*command, str(ROOT / "tests" / "leg_price.test.mjs")],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["OK"], result.stdout + result.stderr)

    def test_pages_read_the_price_only_from_the_shared_rule(self):
        for page in ("compras.js", "dashboard.js"):
            source = (ROOT / "docs" / "js" / page).read_text(encoding="utf-8")
            for old in ("leg.current_price ", "leg.current_price)", "radar_price", "não confirmado", "current_source"):
                self.assertNotIn(old, source, page)


if __name__ == "__main__":
    unittest.main()
