# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Free models from xKiro: refused unless the live list shows them free, a token cap per job, the Kimi config."""
import contextlib
import io
import json
import time
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import delegate as D
import xkiro as X
from tests.helpers import temporary_directory

FAKE_KEY = "xk-test-not-a-real-key"


def model_list(**prices):
    """A public model list in xKiro's shape: every free model at the given per-million prices (0 by default)."""
    data = []
    for m in X.MODELS.values():
        p = dict(currency="USD", input=0, output=0, unit="per_1m_tokens")
        p.update(prices.get(m["id"], {}))
        data.append(dict(id=m["id"], pricing=p, access_tier="free"))
    return {"data": data}


class XkiroModelTests(unittest.TestCase):
    def test_prices_are_read_per_token(self):
        got = X.XKIRO.live_prices({"deepseek/deepseek-v4.1-flash-free"},
                                  fetch=lambda: model_list(**{"deepseek/deepseek-v4.1-flash-free":
                                                              dict(input=2, output=10, cache_read=0.1)}))
        for have, want in zip(got["deepseek/deepseek-v4.1-flash-free"], (2e-6, 1e-7, 1e-5)):
            self.assertAlmostEqual(have, want, places=15)

    def test_free_only_while_the_list_says_so(self):
        alias = "xkiro/glm-5.3-flash-free"
        self.assertTrue(X.XKIRO.free_now(alias, fetch=model_list))
        self.assertFalse(X.XKIRO.free_now(alias, fetch=lambda: model_list(**{"z-ai/glm-5.3-flash-free": dict(input=1)})))
        self.assertFalse(X.XKIRO.free_now(alias, fetch=lambda: {"data": []}))       # gone from the list
        self.assertFalse(X.XKIRO.free_now(alias, fetch=lambda: 1 / 0))              # list unreadable

    def test_kimi_config_names_xkiro_and_every_model(self):
        cfg = tomllib.loads(X.XKIRO.config_toml("guard"))
        self.assertEqual(cfg["providers"]["xkiro"]["base_url"], "https://api.xkiro.com/v1")
        self.assertEqual(cfg["providers"]["xkiro"]["api_key_env"], "XKIRO_API_KEY")
        self.assertEqual({m["model"] for m in cfg["models"].values()}, {m["id"] for m in X.MODELS.values()})
        self.assertEqual(cfg["hooks"][0]["command"], "guard")
        self.assertNotIn(FAKE_KEY, X.XKIRO.config_toml())

    def test_every_xkiro_profile_has_a_model_and_a_supported_effort(self):
        names = [n for n, p in D.PROFILES.items() if p.get("provider") == "xkiro"]
        self.assertEqual(len(names), 4)
        for name in names:
            prof = D.PROFILES[name]
            model = X.MODELS[prof["model"]]
            self.assertTrue(model["free"])
            self.assertTrue(prof["effort"] == "default" or prof["effort"] in model["efforts"], prof)


class XkiroRunTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        (self.td / "key.txt").write_text(FAKE_KEY, encoding="utf-8")
        self.spawned = []
        self.listing = model_list
        for p in (patch.multiple(D, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents", DELEGATE_ROOT=self.td,
                                 spawn_runner=lambda jd, meta: self.spawned.append(jd), wait_for=lambda jd, w: None),
                  patch.dict(D.CONFIG, xkiro_api_key_file=str(self.td / "key.txt"), xkiro_max_tokens_per_job=3000000),
                  patch.object(X.XKIRO, "lookup", lambda ids, fetch=None: X.XKIRO.live_prices(ids, self.listing))):
            p.start()
            self.addCleanup(p.stop)
        (self.td / "brief.md").write_text("Do the thing.", encoding="utf-8")

    def run_job(self, **kw):
        args = dict(profile="xkiro-deepseek-flash", prompt_file=str(self.td / "brief.md"), cwd=str(self.td), mode="read",
                    preamble=[], effort=None, add_dir=[], resume=None, wait=0, max_minutes=30, approved=None,
                    max_usd=None, max_tokens=None, name="Triage", after=None, after_ok=False)
        args.update(kw)
        with contextlib.redirect_stdout(io.StringIO()):
            D.cmd_run(SimpleNamespace(**args))
        jd = self.spawned[-1]
        return jd, json.loads((jd / "meta.json").read_text(encoding="utf-8"))

    def refused(self, **kw):
        with self.assertRaises(SystemExit) as caught:
            self.run_job(**kw)
        return str(caught.exception.code)

    def test_meta_has_its_kimi_home_and_token_cap(self):
        jd, meta = self.run_job()
        self.assertEqual(meta["provider"], "xkiro")
        self.assertEqual(Path(meta["kimi_home"]), jd / "kimi-home")
        self.assertEqual(meta["max_tokens"], 3000000)
        self.assertEqual(meta["prices"], [0.0, 0.0, 0.0])
        self.assertNotIn("max_usd", meta)
        self.assertNotIn(FAKE_KEY, json.dumps(meta) + (jd / "prompt.md").read_text(encoding="utf-8"))
        time.sleep(1.1)
        self.assertEqual(self.run_job(max_tokens=500000)[1]["max_tokens"], 500000)

    def test_refusals(self):
        self.listing = lambda: model_list(**{"deepseek/deepseek-v4.1-flash-free": dict(output=0.6)})
        self.assertIn("not show deepseek/deepseek-v4.1-flash-free as free", self.refused())
        self.listing = model_list
        self.assertIn("do not apply to xKiro", self.refused(max_usd=1.0))
        self.assertIn("only to xKiro profiles", self.refused(profile="nous-glm53", max_tokens=100))
        self.assertIn("must be positive", self.refused(max_tokens=0))
        with patch.dict(D.CONFIG, xkiro_api_key_file=str(self.td / "missing.txt")):
            self.assertIn("xKiro key file missing", self.refused())
        self.assertEqual(self.spawned, [])

    def test_report_ledger_and_board_count_tokens(self):
        jd, meta = self.run_job()
        status = dict(state="done", started=time.time() - 60, finished=time.time(),
                      usage=dict(input_tokens=1000, cached_input_tokens=50000, output_tokens=200, calls=3),
                      total_cost_usd=0.0)
        (jd / "status.json").write_text(json.dumps(status), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.report(jd)
        self.assertIn("XKIRO TOKENS: 51,200 (cap 3,000,000), free model (no money)", out.getvalue())
        X.XKIRO.append_ledger(self.td, jd, meta, status)
        self.assertEqual(X.XKIRO.month_tokens(self.td), 51200)
        self.assertIn("XKIRO: 0.1M tokens this month", D.xkiro_line())
        self.assertEqual(D.nous.month_spend(self.td), 0)                     # kept apart from Nous spend


if __name__ == "__main__":
    unittest.main()
