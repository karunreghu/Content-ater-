"""Upstox API v2 option-chain provider.

Docs: https://upstox.com/developer/api-documentation/get-pc-option-chain
Note: Upstox access tokens expire daily (around 03:30 IST), so you need to
generate a fresh one each trading day.
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import requests

from .base import ChainSnapshot, OptionChainProvider, ProviderError
from ..timeutil import IST

BASE_URL = "https://api.upstox.com/v2"
NIFTY_KEY = "NSE_INDEX|Nifty 50"


class UpstoxProvider(OptionChainProvider):
    name = "upstox"

    def __init__(self, access_token: str, session: requests.Session | None = None, timeout: float = 15):
        if not access_token:
            raise ProviderError("UPSTOX_ACCESS_TOKEN is not set")
        self.session = session or requests.Session()
        self.session.headers.update({
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
        })
        self.timeout = timeout

    def _get(self, path: str, params: dict) -> dict:
        resp = self.session.get(f"{BASE_URL}{path}", params=params, timeout=self.timeout)
        if resp.status_code == 401:
            raise ProviderError("Upstox rejected the access token (401). Generate a new one for today.")
        if not resp.ok:
            raise ProviderError(f"Upstox {path} failed: HTTP {resp.status_code} {resp.text[:200]}")
        body = resp.json()
        if body.get("status") != "success":
            raise ProviderError(f"Upstox {path} error: {body}")
        return body

    def expiries(self) -> list[date]:
        body = self._get("/option/contract", {"instrument_key": NIFTY_KEY})
        return sorted({date.fromisoformat(c["expiry"][:10]) for c in body.get("data", [])})

    def option_chain(self, expiry: date) -> ChainSnapshot:
        body = self._get("/option/chain", {"instrument_key": NIFTY_KEY, "expiry_date": expiry.isoformat()})
        rows, spot = [], None
        for item in body.get("data", []):
            spot = item.get("underlying_spot_price", spot)
            ce = item.get("call_options") or {}
            pe = item.get("put_options") or {}
            ce_md, pe_md = ce.get("market_data") or {}, pe.get("market_data") or {}
            ce_g, pe_g = ce.get("option_greeks") or {}, pe.get("option_greeks") or {}
            rows.append({
                "strike": item["strike_price"],
                "ce_ltp": ce_md.get("ltp", 0), "ce_oi": ce_md.get("oi", 0),
                "ce_prev_oi": ce_md.get("prev_oi", 0), "ce_volume": ce_md.get("volume", 0),
                "ce_iv": ce_g.get("iv", 0),
                "pe_ltp": pe_md.get("ltp", 0), "pe_oi": pe_md.get("oi", 0),
                "pe_prev_oi": pe_md.get("prev_oi", 0), "pe_volume": pe_md.get("volume", 0),
                "pe_iv": pe_g.get("iv", 0),
            })
        if not rows or not spot:
            raise ProviderError("Upstox returned an empty option chain")
        chain = pd.DataFrame(rows).fillna(0)
        return ChainSnapshot(timestamp=datetime.now(IST), expiry=expiry, spot=float(spot), chain=chain)
