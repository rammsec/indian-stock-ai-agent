"""Upstox Market Data Feed V3 Integration for BharatAlpha (PAPER / READ-ONLY ONLY)."""

from .adapters import UpstoxReadOnlyMarketFeed, UpstoxReadOnlyTickAdapter
from .auth import (
    UPSTOX_ENV_KEYS,
    UPSTOX_PROFILE_URL,
    UPSTOX_WS_AUTHORIZE_V3_URL,
    UpstoxAuthClient,
    UpstoxAuthError,
    UpstoxAuthStatus,
    UpstoxCredentials,
    UpstoxCredentialsMissingError,
    UpstoxTokenExpiredError,
)
from .candle_aggregator import (
    DEFAULT_UPSTOX_TIMEFRAMES,
    UpstoxCandle,
    UpstoxCandleAggregator,
    UpstoxCandleTimeframe,
)
from .collector import (
    UpstoxCollectorConfig,
    UpstoxCollectorMetrics,
    UpstoxMarketDataCollector,
    UpstoxSubscriptionMode,
    build_subscription_payload,
    compute_backoff_delay,
)
from .instruments import (
    BHARATALPHA_INITIAL_UNIVERSE,
    UPSTOX_NSE_INSTRUMENTS_URL,
    UpstoxInstrumentMaster,
    UpstoxInstrumentRecord,
    UpstoxInstrumentResolutionError,
    parse_upstox_instruments_payload,
)
from .normalizer import (
    ConnectionStatusLiteral,
    DepthLevel,
    NormalizedUpstoxTick,
    SuppliedOHLC,
    normalize_feed_response,
)
from .proto_decoder import (
    UpstoxProtobufDecodeError,
    decode_feed_response_bytes,
    encode_feed_response_dict,
)
from .safety import (
    LIVE_ORDERS_ENABLED,
    LIVE_TRADING_ENABLED,
    READ_ONLY_MODE,
    TRADING_MODE,
    UpstoxSafetyViolationError,
    assert_read_only_upstox_url,
    assert_upstox_paper_only,
    redact_sensitive_text,
)

__all__ = [
    "BHARATALPHA_INITIAL_UNIVERSE",
    "ConnectionStatusLiteral",
    "DEFAULT_UPSTOX_TIMEFRAMES",
    "DepthLevel",
    "LIVE_ORDERS_ENABLED",
    "LIVE_TRADING_ENABLED",
    "NormalizedUpstoxTick",
    "READ_ONLY_MODE",
    "SuppliedOHLC",
    "TRADING_MODE",
    "UPSTOX_ENV_KEYS",
    "UPSTOX_NSE_INSTRUMENTS_URL",
    "UPSTOX_PROFILE_URL",
    "UPSTOX_WS_AUTHORIZE_V3_URL",
    "UpstoxAuthClient",
    "UpstoxAuthError",
    "UpstoxAuthStatus",
    "UpstoxCandle",
    "UpstoxCandleAggregator",
    "UpstoxCandleTimeframe",
    "UpstoxCollectorConfig",
    "UpstoxCollectorMetrics",
    "UpstoxCredentials",
    "UpstoxCredentialsMissingError",
    "UpstoxInstrumentMaster",
    "UpstoxInstrumentRecord",
    "UpstoxInstrumentResolutionError",
    "UpstoxMarketDataCollector",
    "UpstoxProtobufDecodeError",
    "UpstoxReadOnlyMarketFeed",
    "UpstoxReadOnlyTickAdapter",
    "UpstoxSafetyViolationError",
    "UpstoxSubscriptionMode",
    "UpstoxTokenExpiredError",
    "assert_read_only_upstox_url",
    "assert_upstox_paper_only",
    "build_subscription_payload",
    "compute_backoff_delay",
    "decode_feed_response_bytes",
    "encode_feed_response_dict",
    "normalize_feed_response",
    "parse_upstox_instruments_payload",
    "redact_sensitive_text",
]
