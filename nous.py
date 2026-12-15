# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Models from Nous Portal (an OpenAI-compatible API, billed to Nous credits) run by the Kimi CLI.

The Kimi CLI gets a separate home folder (KIMI_CODE_HOME) whose config.toml names Nous Portal as
an OpenAI-compatible provider that reads its key from the NOUS_API_KEY environment variable. The
runner reads the key from `nous_api_key_file` and gives it to the CLI process only; it is never
written into the CLI's config, the job folder or a log. The user's own Kimi setup is not touched.

Spend is measured, not estimated from output: the Kimi CLI records the token usage of every model
call in its session files (usage.record events). Those counts are priced with the Portal's live
per-token prices, read from its public model list when the job starts.
"""
import json
import math
import os
import time
import urllib.request
from pathlib import Path

BASE_URL = "https://inference-api.nousresearch.com/v1"
KEY_ENV = "NOUS_API_KEY"
LEDGER = "nous-ledger.jsonl"

# Kimi model alias -> Nous model id, reasoning efforts it accepts, and fallback prices in USD per
# token (prompt, cached prompt read, completion) used only if the live price list is unreachable.
# `context` is the model's context window when it is smaller than the usual 1048576 tokens.
# `free` marks a no-cost promotion. Its fallback prices are the paid model's, so that when the live
# list cannot be read its spend is over-counted, never missed, and the spend caps still hold.
MODELS = {
    "nous/deepseek-v4-pro": dict(id="deepseek/deepseek-v4-pro", efforts=["high", "xhigh"],
                                 prices=(0.94e-6, 0.08e-6, 1.89e-6)),
    "nous/deepseek-v4.1-flash": dict(id="deepseek/deepseek-v4.1-flash", efforts=["low", "high", "xhigh", "max"],
                                     prices=(0.106e-6, 0.004e-6, 0.513e-6)),
    "nous/deepseek-v4.1-flash-1214": dict(id="deepseek/deepseek-v4.1-flash-1214", efforts=["low", "high", "xhigh", "max"],
                                          prices=(0.018e-6, 0.003e-6, 0.20e-6)),
    "nous/mimo-v2.6-pro": dict(id="xiaomi/mimo-v2.6-pro", efforts=[],
                               prices=(0.435e-6, 0.0036e-6, 0.87e-6)),
    "nous/mimo-v2.6-flash": dict(id="xiaomi/mimo-v2.6-flash", efforts=[],
                                 prices=(0.14e-6, 0.0028e-6, 0.28e-6)),
    "nous/qwen3.8-flash": dict(id="qwen/qwen3.8-flash", efforts=[], context=1000000,
                               prices=(0.15e-6, 0.016e-6, 0.47e-6)),
    "nous/qwen4-max": dict(id="qwen/qwen4-max", efforts=["low", "high", "xhigh"], context=1000000,
                           prices=(1.425e-6, 0.0713e-6, 4.275e-6)),
    "nous/qwen4-max-free": dict(id="qwen/qwen4-max:free", efforts=["low", "high", "xhigh"], context=1000000,
                                free=True, prices=(1.425e-6, 0.0713e-6, 4.275e-6)),
    "nous/glm-5.4": dict(id="z-ai/glm-5.4", efforts=["low", "high", "max"],
                         prices=(1.40e-6, 0.26e-6, 4.40e-6)),
    "nous/glm-5.3": dict(id="z-ai/glm-5.3", efforts=["low", "high", "max"],
                         prices=(0.91e-6, 0.169e-6, 2.86e-6)),
    "nous/glm-5.3-flash": dict(id="z-ai/glm-5.3-flash", efforts=["low", "high", "max"],
                               prices=(0.12e-6, 0.024e-6, 0.40e-6)),
    "nous/gemini-4-neon": dict(id="google/gemini-4-neon", efforts=["low", "medium", "high", "xhigh"],
                               prices=(3.0e-6, 0.15e-6, 15.0e-6)),
    "nous/gemini-4-hydrogen": dict(id="google/gemini-4-hydrogen", efforts=["low", "medium", "high", "xhigh"],
                                   prices=(1.5e-6, 0.075e-6, 7.5e-6)),
}


def _nous_price(p):
    """(prompt, cache read, completion) USD per token from a Nous Portal pricing entry (strings, per token)."""
    prompt, completion = float(p["prompt"]), float(p["completion"])
    return prompt, float(p.get("input_cache_read", prompt)), completion


class Gateway:
    """An OpenAI-compatible model gateway run through the Kimi CLI: Nous Portal here, xKiro in xkiro.py. Each has
    its own key file and environment variable, its Kimi model aliases, a public model list with prices, and a
    spend ledger."""

    def __init__(self, name, label, base_url, key_env, key_config, ledger, models, parse_price, token_cap_config=None):
        self.name, self.label, self.base_url, self.key_env = name, label, base_url, key_env
        self.key_config, self.ledger, self.models, self.parse_price = key_config, ledger, models, parse_price
        self.token_cap_config = token_cap_config      # config key of a per-job token cap, if the gateway has one
        self.lookup = self.live_prices                # how free_now and prices_for read the live list

    def key_path(self, config):
        return Path(os.path.expandvars(config[self.key_config])).expanduser()

    def read_key(self, config):
        try:
            key = self.key_path(config).read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeError):
            raise RuntimeError(f"{self.label} key file missing or unreadable: put your API key in "
                               f"{self.key_path(config)} (config key {self.key_config})") from None
        if not key or any(c.isspace() for c in key):
            raise RuntimeError(f"{self.label} key file {self.key_path(config)} is empty or holds more than one word")
        return key

    def config_toml(self, hook_command=None):
        """The Kimi config of one of this gateway's jobs. `hook_command` runs before each tool call and may refuse
        it (the bridge's pre-run guard, preguard.py)."""
        lines = [f'# Written by agent-relay-feed ({self.name}) for {self.label} jobs. Rewritten before every job:',
                 f'# edits here are lost. The API key is read from the {self.key_env} environment variable.',
                 f'default_model = "{next(iter(self.models))}"', 'default_permission_mode = "yolo"', '',
                 f'[providers.{self.name}]', 'type = "openai"', f'base_url = "{self.base_url}"',
                 f'api_key_env = "{self.key_env}"', '']
        for alias, m in self.models.items():
            lines += [f'[models."{alias}"]', f'provider = "{self.name}"', f'model = "{m["id"]}"',
                      f'max_context_size = {m.get("context", 1048576)}',
                      'capabilities = [ ' + ", ".join(f'"{c}"' for c in (["thinking", "tool_use"] if m["efforts"] else ["tool_use"])) + ' ]']
            if m["efforts"]:
                lines += ['support_efforts = [ ' + ", ".join(f'"{e}"' for e in m["efforts"]) + ' ]',
                          f'default_effort = "{m["efforts"][min(1, len(m["efforts"]) - 1)]}"']
            lines.append('')
        if hook_command:
            quoted = f"'{hook_command}'" if "'" not in hook_command and "\n" not in hook_command else json.dumps(hook_command)
            lines += ['[[hooks]]', 'event = "PreToolUse"', f'command = {quoted}', 'timeout = 30', '']
        return "\n".join(lines)

    def prepare_home(self, folder, hook_command=None):
        """Create a job's Kimi home and (re)write its config. Each job (and its follow-ups) has its own
        home, so every session recorded there is that job's and its spend can be counted exactly."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.toml").write_text(self.config_toml(hook_command), encoding="utf-8")
        return folder

    def live_prices(self, model_ids, fetch=None, timeout=15):
        """{model id: (prompt, cache read, completion) USD per token} from the gateway's public model list."""
        try:
            if fetch is None:
                with urllib.request.urlopen(self.base_url + "/models", timeout=timeout) as r:
                    data = json.loads(r.read().decode("utf-8"))
            else:
                data = fetch()
        except Exception:
            return {}
        out = {}
        for m in (data.get("data") if isinstance(data, dict) else data) or []:
            if isinstance(m, dict) and m.get("id") in model_ids:
                try:
                    prices = tuple(float(v) for v in self.parse_price(m.get("pricing") or {}))
                except (KeyError, TypeError, ValueError):
                    continue
                if len(prices) == 3 and all(math.isfinite(v) and v >= 0 for v in prices):
                    out[m["id"]] = prices
        return out

    def free_now(self, alias, fetch=None):
        """Whether a model marked free costs nothing right now, by the gateway's live price list.
        Unknown (the list cannot be read, or the model is gone from it) counts as not free."""
        m = self.models.get(alias) or {}
        if not m.get("free"):
            return False
        live = self.lookup({m["id"]}, fetch).get(m["id"])
        return live is not None and not any(live)

    def prices_for(self, alias, fetch=None):
        m = self.models[alias]
        return list(self.lookup({m["id"]}, fetch).get(m["id"]) or m["prices"])

    def append_ledger(self, root, jd, meta, status):
        entry = dict(job_id=jd.name, agent=meta["profile"], model=self.models.get(meta["model"], {}).get("id", meta["model"]),
                     start=status.get("started", meta.get("created")), end=status.get("finished"),
                     total_cost_usd=status.get("total_cost_usd"), tokens=status.get("usage"), status=status.get("state"))
        root.mkdir(parents=True, exist_ok=True)
        with open(root / self.ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def month_spend(self, root, now=None):
        return month_totals(Path(root) / self.ledger, now)["usd"]

    def month_tokens(self, root, now=None):
        return month_totals(Path(root) / self.ledger, now)["tokens"]


NOUS = Gateway("nous", "Nous Portal", BASE_URL, KEY_ENV, "nous_api_key_file", LEDGER, MODELS, _nous_price)

# the Nous names other modules and tests have always used
key_path, read_key, config_toml, prepare_home = NOUS.key_path, NOUS.read_key, NOUS.config_toml, NOUS.prepare_home
live_prices, append_ledger = NOUS.live_prices, NOUS.append_ledger
NOUS.lookup = lambda ids, fetch=None: live_prices(ids, fetch)     # read through the module name, so it can be patched


def free_now(alias, fetch=None):
    return NOUS.free_now(alias, fetch)


def prices_for(alias, fetch=None):
    return NOUS.prices_for(alias, fetch)


def wire_files(kimi_home):
    """Every wire.jsonl in a job's Kimi home: each session's main agent and any sub-agents."""
    return sorted(Path(kimi_home).glob("sessions/*/session_*/agents/*/wire.jsonl"))


def minus(tokens, baseline):
    return {k: max(0, tokens.get(k, 0) - (baseline or {}).get(k, 0)) for k in tokens}


class Meter:
    """Running token usage of a Kimi home, reading only what was added to its session files since
    the last call, so it is cheap enough to check every few seconds on a long job."""

    def __init__(self, kimi_home):
        self.home = Path(kimi_home)
        self.offsets = {}
        self.total = dict(input=0, cached=0, cache_write=0, output=0, calls=0)

    def read(self):
        for f in wire_files(self.home):
            start = self.offsets.get(f, 0)
            try:
                with open(f, "rb") as fh:
                    fh.seek(start)
                    chunk = fh.read()
            except OSError:
                continue
            end = chunk.rfind(b"\n") + 1          # a half-written last line waits for the next read
            self.offsets[f] = start + end
            for line in chunk[:end].decode("utf-8", "replace").splitlines():
                _add(self.total, line)
        return dict(self.total)


def _add(total, line):
    if '"usage.record"' not in line:
        return
    try:
        u = json.loads(line).get("usage") or {}
    except ValueError:
        return
    total["input"] += int(u.get("inputOther") or 0)
    total["cached"] += int(u.get("inputCacheRead") or 0)
    total["cache_write"] += int(u.get("inputCacheCreation") or 0)
    total["output"] += int(u.get("output") or 0)
    total["calls"] += 1


def usage(files):
    """Summed token usage of every model call recorded in the session files."""
    total = dict(input=0, cached=0, cache_write=0, output=0, calls=0)
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    _add(total, line)
        except OSError:
            continue
    return total


def cost(tokens, prices):
    """USD for summed usage at (prompt, cache read, completion) per-token prices; cache writes at the prompt price."""
    prompt, cached, completion = prices
    return round((tokens["input"] + tokens["cache_write"]) * prompt + tokens["cached"] * cached
                 + tokens["output"] * completion, 6)


def month_totals(path, now=None):
    """{"usd": spend, "tokens": tokens used} of a ledger's entries that ended this calendar month."""
    now = time.time() if now is None else now
    month, usd, tokens = time.strftime("%Y-%m", time.localtime(now)), 0.0, 0
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                when = e.get("end") or e.get("start")
                if not (when and time.strftime("%Y-%m", time.localtime(when)) == month):
                    continue
                if type(e.get("total_cost_usd")) in (int, float):
                    usd += e["total_cost_usd"]
                t = e.get("tokens") if isinstance(e.get("tokens"), dict) else {}
                tokens += sum(int(t.get(k) or 0) for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
    except OSError:
        pass
    return dict(usd=round(usd, 4), tokens=tokens)


def month_spend(root, now=None):
    return NOUS.month_spend(root, now)
