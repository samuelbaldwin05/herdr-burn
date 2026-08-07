"""Price normalized token records against a data-driven rate table.

Rates live in ``pricing/rates.json`` as USD per million tokens. Model families
are matched by substring (opus / sonnet / haiku / fable). An unknown model is
never assigned a guessed price -- its tokens are still counted, but its dollar
cost is reported as n/a (``dollars`` is ``None`` when nothing could be priced).
"""
from __future__ import annotations

import json
import os
from typing import Iterable, Optional

_PER_MILLION = 1_000_000.0


def load_rates(path: Optional[str] = None) -> dict:
    """Load the pricing table. Defaults to the bundled ``pricing/rates.json``."""
    if path is None:
        path = os.path.join(
            os.path.dirname(__file__), os.pardir, "pricing", "rates.json"
        )
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def match_family(model: Optional[str], rates: dict) -> Optional[dict]:
    """Return the first rate family whose ``match`` substring is in ``model``."""
    if not model:
        return None
    name = model.lower()
    for fam in rates.get("families", []):
        token = fam.get("match", "")
        if token and token in name:
            return fam
    return None


def context_window_for(model: Optional[str], rates: dict) -> int:
    """Context-window size (tokens) for ``model``, for the context-% badge.

    Uses the matched family's ``context`` field, else ``rates['default_context']``,
    else 200000. Approximate by design; unknown models get the default.
    """
    fam = match_family(model, rates)
    if fam and fam.get("context"):
        return int(fam["context"])
    return int(rates.get("default_context", 200000))


def _record_cost(rec: dict, fam: dict) -> dict:
    """Per-bucket dollars for one priced record.

    Cache-write is split across the 5-minute and 1-hour tiers, which carry
    different rates -- pricing both with one number is the bug the tests guard.
    """
    return {
        "input": rec["tok_in"] / _PER_MILLION * fam["input"],
        "output": rec["tok_out"] / _PER_MILLION * fam["output"],
        "cache_read": rec["tok_cache_read"] / _PER_MILLION * fam["cache_read"],
        "cache_write": (
            rec["tok_cache_write_5m"] / _PER_MILLION * fam["cache_write_5m"]
            + rec["tok_cache_write_1h"] / _PER_MILLION * fam["cache_write_1h"]
        ),
    }


def price_records(records: Iterable[dict], rates: dict) -> dict:
    """Aggregate cost over records.

    Returns a summary dict:
      - ``dollars``: total USD across priced records, or ``None`` if none could
        be priced (every record was an unknown model).
      - ``tok_total``: total tokens across all records (priced or not).
      - ``by_bucket``: dollars broken out by input / output / cache_read /
        cache_write.
      - ``cache_write_share``: cache_write dollars / total dollars (0.0 if no
        dollars).
      - ``unknown_models``: sorted list of model names with no rate family.
      - ``unknown_tokens``: tokens belonging to unknown-model records.
      - ``priced_count``: how many records were priced.
    """
    by_bucket = {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0}
    tok_total = 0
    priced_count = 0
    unknown_models = set()
    unknown_tokens = 0

    for rec in records:
        rec_tokens = (
            rec["tok_in"]
            + rec["tok_out"]
            + rec["tok_cache_read"]
            + rec["tok_cache_write"]
        )
        tok_total += rec_tokens
        fam = match_family(rec.get("model"), rates)
        if fam is None:
            if rec.get("model"):
                unknown_models.add(rec["model"])
            unknown_tokens += rec_tokens
            continue
        priced_count += 1
        for bucket, amount in _record_cost(rec, fam).items():
            by_bucket[bucket] += amount

    dollars = sum(by_bucket.values()) if priced_count else None
    cache_write_share = by_bucket["cache_write"] / dollars if dollars else 0.0

    return {
        "dollars": dollars,
        "tok_total": tok_total,
        "by_bucket": by_bucket,
        "cache_write_share": cache_write_share,
        "unknown_models": sorted(unknown_models),
        "unknown_tokens": unknown_tokens,
        "priced_count": priced_count,
    }
