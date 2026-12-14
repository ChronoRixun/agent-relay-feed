# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Free models from xKiro (an OpenAI-compatible gateway) run by the Kimi CLI, the same way as Nous Portal models.

Only models that xKiro offers free of charge have profiles. They are paid for with xKiro's daily free-model token
quota and then any bonus tokens on the account, not money, so each job has a token cap instead of a spend cap
(`xkiro_max_tokens_per_job`). Before a job starts, xKiro's public model list must show the model still costs nothing;
if it does not, or the list cannot be read, the job is refused rather than risk a charge.

The key is read from `xkiro_api_key_file` and given to the Kimi CLI process only, as XKIRO_API_KEY.
"""
from nous import Gateway

BASE_URL = "https://api.xkiro.com/v1"
KEY_ENV = "XKIRO_API_KEY"
LEDGER = "xkiro-ledger.jsonl"

# Kimi model alias -> xKiro model id. All are free: their fallback prices are zero, and they run only while the
# live list confirms they are free.
MODELS = {
    "xkiro/deepseek-v4.1-flash-free": dict(id="deepseek/deepseek-v4.1-flash-free", free=True,
                                           efforts=["low", "medium", "high", "xhigh", "max"],
                                           context=1000000, prices=(0.0, 0.0, 0.0)),
    "xkiro/glm-5.3-flash-free": dict(id="z-ai/glm-5.3-flash-free", free=True,
                                     efforts=["low", "medium", "high", "xhigh", "max"],
                                     context=1000000, prices=(0.0, 0.0, 0.0)),
    "xkiro/qwen3-coder-plus-free": dict(id="qwen/qwen3-coder-plus:free", free=True, efforts=[],
                                        prices=(0.0, 0.0, 0.0)),
    "xkiro/muse-ember-1.1-free": dict(id="meta/muse-ember-1.1:free", free=True, efforts=[],
                                      prices=(0.0, 0.0, 0.0)),
}


def _price(p):
    """(prompt, cache read, completion) USD per token from an xKiro pricing entry (numbers per million tokens)."""
    if str(p.get("unit") or "per_1m_tokens") != "per_1m_tokens":
        raise ValueError(f"unknown price unit {p.get('unit')!r}")
    prompt, completion = float(p["input"]) / 1e6, float(p["output"]) / 1e6
    return prompt, float(p.get("cache_read", p["input"])) / 1e6, completion


XKIRO = Gateway("xkiro", "xKiro", BASE_URL, KEY_ENV, "xkiro_api_key_file", LEDGER, MODELS, _price,
                token_cap_config="xkiro_max_tokens_per_job")
