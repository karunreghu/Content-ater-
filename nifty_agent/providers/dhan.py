"""Dhan API v2 option-chain provider.

Docs: https://dhanhq.co/docs/v2/option-chain/
Dhan allows one option-chain request every 3 seconds.
"""
from __future__ import annotations

import time
from datetime import date, datetime

import pandas as pd
import requests

from .base import ChainSnapshot, OptionChainProvider, ProviderError
from ..timeutil import IST

BASE_URL = "https://api.dhan.co/v2"
NIFTY_SCRIP = 13          # Dhan security id for the NIFTY 50 index
NIFTY_SEGMENT = "IDX_I"
MIN_INTERVAL_S = 3.1


class DhanProvider(OptionChainProvider):
    name = "dhan"

    def __init__(self, client_id: str, access_token: str, session: requests.Session | None = None, timeout: float = 15):
        if not client_id or not access_token:
            raise ProviderError("DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN must both be set")
        self.session = session or requests.Session()
        self.session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json",
            "access-token": access_token,
            "client-id": client_id,
        })
        self.timeout = timeout
        self._last_call = 0.0

    def _post(self, path: str, payload: dict) -> dict:
        wait = MIN_INTERVAL_S - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        resp = self.session.post(f"{BASE_URL}{path}", json=payload, timeout=self.timeout)
        self._last_call = time.monotonic()
        if resp.status_code in (401, 403):
            raise ProviderError(f"Dhan rejected the credentials (HTTP {resp.status_code}).")
        if not resp.ok:
            raise ProviderError(f"Dhan {path} failed: HTTP {resp.status_code} {resp.text[:200]}")
        body = resp.json()
        if body.get("status") != "success":
            raise ProviderError(f"Dhan {path} error: {body}")
        return body

    def expiries(self) -> list[date]:
        body = self._post("/optionchain/expirylist", {"UnderlyingScrip": NIFTY_SCRIP, "UnderlyingSeg": NIFTY_SEGMENT})
        return sorted(date.fromisoformat(d[:10]) for d in body.get("data", []))

    def option_chain(self, expiry: date) -> ChainSnapshot:
        body = self._post("/optionchain", {
            "UnderlyingScrip": NIFTY_SCRIP,
            "UnderlyingSeg": NIFTY_SEGMENT,
            "Expiry": expiry.isoformat(),
        })
        data = body.get("data") or {}
        spot = data.get("last_price")
        rows = []
        for strike, legs in (data.get("oc") or {}).items():
            ce, pe = legs.get("ce") or {}, legs.get("pe") or {}
            rows.append({
                "strike": float(strike),
                "ce_ltp": ce.get("last_price", 0), "ce_oi": ce.get("oi", 0),
                "ce_prev_oi": ce.get("previous_oi", 0), "ce_volume": ce.get("volume", 0),
                "ce_iv": ce.get("implied_volatility", 0),
                "pe_ltp": pe.get("last_price", 0), "pe_oi": pe.get("oi", 0),
                "pe_prev_oi": pe.get("previous_oi", 0), "pe_volume": pe.get("volume", 0),
                "pe_iv": pe.get("implied_volatility", 0),
            })
        if not rows or not spot:
            raise ProviderError("Dhan returned an empty option chain")
        chain = pd.DataFrame(rows).fillna(0)
        return ChainSnapshot(timestamp=datetime.now(IST), expiry=expiry, spot=float(spot), chain=chain)
