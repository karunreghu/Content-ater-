"""Common option-chain representation shared by all data providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime

import pandas as pd

# Every provider must return a chain DataFrame with exactly these columns,
# one row per strike. IV is in percent (e.g. 13.5), OI in contracts/units as
# reported by the broker (only ratios and changes are used downstream).
CHAIN_COLUMNS = [
    "strike",
    "ce_ltp", "ce_oi", "ce_prev_oi", "ce_volume", "ce_iv",
    "pe_ltp", "pe_oi", "pe_prev_oi", "pe_volume", "pe_iv",
]


@dataclass
class ChainSnapshot:
    timestamp: datetime        # timezone-aware, IST
    expiry: date
    spot: float
    chain: pd.DataFrame        # columns = CHAIN_COLUMNS

    def __post_init__(self) -> None:
        missing = set(CHAIN_COLUMNS) - set(self.chain.columns)
        if missing:
            raise ValueError(f"chain is missing columns: {sorted(missing)}")
        self.chain = (
            self.chain[CHAIN_COLUMNS]
            .astype(float)
            .sort_values("strike")
            .reset_index(drop=True)
        )


class ProviderError(RuntimeError):
    pass


class OptionChainProvider(ABC):
    name: str = "base"

    @abstractmethod
    def expiries(self) -> list[date]:
        """Upcoming Nifty option expiries, sorted ascending."""

    @abstractmethod
    def option_chain(self, expiry: date) -> ChainSnapshot:
        """Full Nifty option chain for one expiry."""

    def nearest_expiry(self, today: date) -> date:
        upcoming = [e for e in self.expiries() if e >= today]
        if not upcoming:
            raise ProviderError("provider returned no upcoming expiries")
        return upcoming[0]
