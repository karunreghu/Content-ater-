from .base import CHAIN_COLUMNS, ChainSnapshot, OptionChainProvider, ProviderError
from ..config import Config


def make_provider(cfg: Config) -> OptionChainProvider:
    if cfg.provider == "upstox":
        from .upstox import UpstoxProvider
        return UpstoxProvider(cfg.upstox_access_token)
    if cfg.provider == "dhan":
        from .dhan import DhanProvider
        return DhanProvider(cfg.dhan_client_id, cfg.dhan_access_token)
    raise ProviderError(f"Unknown PROVIDER '{cfg.provider}' (use 'upstox' or 'dhan')")


__all__ = ["CHAIN_COLUMNS", "ChainSnapshot", "OptionChainProvider", "ProviderError", "make_provider"]
