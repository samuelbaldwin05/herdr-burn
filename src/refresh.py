"""Refresh pricing/context data in rates.json from an authoritative source.

This is the ONLY networked part of herdr-burn, and it is opt-in: you run
`herdr-burn --update-rates` (or schedule it). The reporter never calls it and
never touches the network — it only reads the local rates.json this writes.

Two sources, in priority order:

1. ``config.rates_source_url`` — a LiteLLM-style ``model_prices_and_context_window``
   JSON (per-token costs + ``max_input_tokens``). Covers Anthropic, OpenAI, and
   others "if set up", exactly as asked. Third-party; trust it at your discretion.
2. The official **Anthropic Models API** (``GET /v1/models``) for context windows
   (``max_input_tokens``). First-party and exact, but has NO pricing — Anthropic
   publishes prices only on the pricing page, so prices are left untouched by this
   path and must be maintained by hand or via source (1).

Both the fetch and the merge are kept separate so the merge logic is unit-tested
offline. Network failures are reported, never raised into the reporter.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Dict, List, Optional, Tuple

_PER_MILLION = 1_000_000.0
_MODELS_URL = "https://api.anthropic.com/v1/models"


def _family_of(model_name: str, rates: dict) -> Optional[dict]:
    name = (model_name or "").lower()
    for fam in rates.get("families", []):
        token = fam.get("match", "")
        if token and token in name:
            return fam
    return None


# --- pure merge functions (unit-tested in tests/test_refresh.py) -------------

def apply_anthropic_models(rates: dict, models: List[dict]) -> List[str]:
    """Update each family's ``context`` from Anthropic Models API entries.

    ``models`` is the ``data`` list from ``GET /v1/models``; each entry has ``id``
    and (since 2026-03) ``max_input_tokens``. Returns human-readable change lines.
    Prices are untouched — the Models API does not expose them.
    """
    changes = []
    for m in models:
        ctx = m.get("max_input_tokens")
        if not ctx:
            continue
        fam = _family_of(m.get("id", ""), rates)
        if fam is not None and fam.get("context") != int(ctx):
            changes.append(
                "{}: context {} -> {}".format(fam["match"], fam.get("context"), int(ctx))
            )
            fam["context"] = int(ctx)
    return changes


def apply_litellm(rates: dict, data: Dict[str, dict]) -> List[str]:
    """Update prices + context from a LiteLLM-style price map.

    Keys are model names; values carry per-token costs (``input_cost_per_token``,
    ``output_cost_per_token``, ``cache_read_input_token_cost``,
    ``cache_creation_input_token_cost``) and ``max_input_tokens``. Per-token costs
    are converted to per-million to match rates.json. Returns change lines.
    """
    changes = []
    for model_name, entry in data.items():
        if not isinstance(entry, dict):
            continue
        fam = _family_of(model_name, rates)
        if fam is None:
            continue
        updates: List[Tuple[str, float]] = []
        if "input_cost_per_token" in entry:
            updates.append(("input", entry["input_cost_per_token"] * _PER_MILLION))
        if "output_cost_per_token" in entry:
            updates.append(("output", entry["output_cost_per_token"] * _PER_MILLION))
        if "cache_read_input_token_cost" in entry:
            updates.append(("cache_read", entry["cache_read_input_token_cost"] * _PER_MILLION))
        if "cache_creation_input_token_cost" in entry:
            # LiteLLM has one cache-write figure; map to the 5m tier, leave 1h.
            updates.append(("cache_write_5m", entry["cache_creation_input_token_cost"] * _PER_MILLION))
        if entry.get("max_input_tokens"):
            updates.append(("context", int(entry["max_input_tokens"])))
        for key, value in updates:
            if fam.get(key) != value:
                changes.append("{}.{}: {} -> {}".format(fam["match"], key, fam.get(key), value))
                fam[key] = value
    return changes


# --- network + orchestration (not unit-tested) ------------------------------

def _fetch_json(url: str, headers: Dict[str, str], timeout: float = 15.0) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (opt-in, user URL)
        return json.loads(resp.read().decode("utf-8"))


def update(rates_path: str, cfg: dict) -> Tuple[bool, str]:
    """Refresh ``rates_path`` in place. Returns (changed, message)."""
    try:
        with open(rates_path, "r", encoding="utf-8") as fh:
            rates = json.load(fh)
    except (OSError, ValueError) as exc:
        return False, "cannot read {}: {}".format(rates_path, exc)

    source_url = cfg.get("rates_source_url") or ""
    changes: List[str] = []
    origin = ""

    if source_url:
        try:
            data = _fetch_json(source_url, {"Accept": "application/json"})
        except Exception as exc:  # noqa: BLE001 (report, don't raise)
            return False, "fetch failed ({}): {}".format(source_url, exc)
        changes = apply_litellm(rates, data)
        origin = source_url
    else:
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            return False, (
                "no source configured. Set ANTHROPIC_API_KEY to refresh context "
                "windows from the official Models API, or set config.rates_source_url "
                "to a LiteLLM-style price feed to refresh prices too. Prices have no "
                "official machine-readable source."
            )
        try:
            payload = _fetch_json(
                _MODELS_URL,
                {"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            )
        except Exception as exc:  # noqa: BLE001
            return False, "Models API fetch failed: {}".format(exc)
        changes = apply_anthropic_models(rates, payload.get("data", []))
        origin = "Anthropic Models API (context windows only; prices unchanged)"

    if not changes:
        return False, "no changes (rates already current) from {}".format(origin)

    tmp = rates_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rates, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, rates_path)
    return True, "updated {} from {}:\n  {}".format(
        rates_path, origin, "\n  ".join(changes)
    )
