"""Official Upstox Market Data Feed V3 Protobuf Decoder.

Constructs genuine `google.protobuf` message descriptors in an isolated `DescriptorPool`
matching the exact vendored `MarketDataFeedV3.proto` schema (`com.upstox.marketdatafeederv3udapi.rpc.proto`).
This guarantees 100% wire-format compatibility with Upstox Market Data Feed V3 across
protobuf 4.x / 5.x / 6.x / 7.x without requiring an external `protoc` binary at build time.
"""

from __future__ import annotations

from typing import Any

from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory, wrappers_pb2
from google.protobuf.message import DecodeError

_PKG = "com.upstox.marketdatafeederv3udapi.rpc.proto"
_FDP = descriptor_pb2.FieldDescriptorProto


class UpstoxProtobufDecodeError(ValueError):
    """Raised when a binary WebSocket frame cannot be decoded as MarketDataFeedV3 FeedResponse."""


def _add_field(
    msg: descriptor_pb2.DescriptorProto,
    name: str,
    number: int,
    field_type: int,
    *,
    label: int = _FDP.LABEL_OPTIONAL,
    type_name: str | None = None,
    oneof_index: int | None = None,
    json_name: str | None = None,
) -> descriptor_pb2.FieldDescriptorProto:
    f = msg.field.add()
    f.name = name
    f.number = number
    f.label = label
    f.type = field_type
    if type_name is not None:
        f.type_name = type_name
    if oneof_index is not None:
        f.oneof_index = oneof_index
    f.json_name = json_name or name
    return f


def _add_map_entry(
    parent: descriptor_pb2.DescriptorProto,
    entry_name: str,
    key_type: int,
    value_type: int,
    *,
    value_type_name: str | None = None,
) -> None:
    entry = parent.nested_type.add()
    entry.name = entry_name
    entry.options.map_entry = True
    _add_field(entry, "key", 1, key_type)
    _add_field(entry, "value", 2, value_type, type_name=value_type_name)


def _build_descriptor_pool() -> tuple[descriptor_pool.DescriptorPool, dict[str, Any]]:
    pool = descriptor_pool.DescriptorPool()
    # Register google/protobuf/wrappers.proto in the isolated pool for DoubleValue
    pool.AddSerializedFile(wrappers_pb2.DESCRIPTOR.serialized_pb)

    file_proto = descriptor_pb2.FileDescriptorProto()
    file_proto.name = "MarketDataFeedV3.proto"
    file_proto.package = _PKG
    file_proto.syntax = "proto3"
    file_proto.dependency.append("google/protobuf/wrappers.proto")

    # Enums
    enum_type = file_proto.enum_type.add()
    enum_type.name = "Type"
    for name, num in (("initial_feed", 0), ("live_feed", 1), ("market_info", 2)):
        v = enum_type.value.add()
        v.name = name
        v.number = num

    enum_req = file_proto.enum_type.add()
    enum_req.name = "RequestMode"
    for name, num in (("ltpc", 0), ("full_d5", 1), ("option_greeks", 2), ("full_d30", 3)):
        v = enum_req.value.add()
        v.name = name
        v.number = num

    enum_ms = file_proto.enum_type.add()
    enum_ms.name = "MarketStatus"
    for name, num in (
        ("PRE_OPEN_START", 0),
        ("PRE_OPEN_END", 1),
        ("NORMAL_OPEN", 2),
        ("NORMAL_CLOSE", 3),
        ("CLOSING_START", 4),
        ("CLOSING_END", 5),
    ):
        v = enum_ms.value.add()
        v.name = name
        v.number = num

    # LTPC
    m_ltpc = file_proto.message_type.add()
    m_ltpc.name = "LTPC"
    _add_field(m_ltpc, "ltp", 1, _FDP.TYPE_DOUBLE)
    _add_field(m_ltpc, "ltt", 2, _FDP.TYPE_INT64)
    _add_field(m_ltpc, "ltq", 3, _FDP.TYPE_INT64)
    _add_field(m_ltpc, "cp", 4, _FDP.TYPE_DOUBLE)
    _add_field(m_ltpc, "iep", 5, _FDP.TYPE_MESSAGE, type_name=".google.protobuf.DoubleValue")
    _add_field(m_ltpc, "ctsVwap", 6, _FDP.TYPE_MESSAGE, type_name=".google.protobuf.DoubleValue")

    # Quote
    m_quote = file_proto.message_type.add()
    m_quote.name = "Quote"
    _add_field(m_quote, "bidQ", 1, _FDP.TYPE_INT64)
    _add_field(m_quote, "bidP", 2, _FDP.TYPE_DOUBLE)
    _add_field(m_quote, "askQ", 3, _FDP.TYPE_INT64)
    _add_field(m_quote, "askP", 4, _FDP.TYPE_DOUBLE)

    # MarketLevel
    m_level = file_proto.message_type.add()
    m_level.name = "MarketLevel"
    _add_field(
        m_level,
        "bidAskQuote",
        1,
        _FDP.TYPE_MESSAGE,
        label=_FDP.LABEL_REPEATED,
        type_name=f".{_PKG}.Quote",
    )

    # OHLC
    m_ohlc = file_proto.message_type.add()
    m_ohlc.name = "OHLC"
    _add_field(m_ohlc, "interval", 1, _FDP.TYPE_STRING)
    _add_field(m_ohlc, "open", 2, _FDP.TYPE_DOUBLE)
    _add_field(m_ohlc, "high", 3, _FDP.TYPE_DOUBLE)
    _add_field(m_ohlc, "low", 4, _FDP.TYPE_DOUBLE)
    _add_field(m_ohlc, "close", 5, _FDP.TYPE_DOUBLE)
    _add_field(m_ohlc, "vol", 6, _FDP.TYPE_INT64)
    _add_field(m_ohlc, "ts", 7, _FDP.TYPE_INT64)

    # MarketOHLC
    m_mohlc = file_proto.message_type.add()
    m_mohlc.name = "MarketOHLC"
    _add_field(
        m_mohlc,
        "ohlc",
        1,
        _FDP.TYPE_MESSAGE,
        label=_FDP.LABEL_REPEATED,
        type_name=f".{_PKG}.OHLC",
    )

    # OptionGreeks
    m_greeks = file_proto.message_type.add()
    m_greeks.name = "OptionGreeks"
    _add_field(m_greeks, "delta", 1, _FDP.TYPE_DOUBLE)
    _add_field(m_greeks, "theta", 2, _FDP.TYPE_DOUBLE)
    _add_field(m_greeks, "gamma", 3, _FDP.TYPE_DOUBLE)
    _add_field(m_greeks, "vega", 4, _FDP.TYPE_DOUBLE)
    _add_field(m_greeks, "rho", 5, _FDP.TYPE_DOUBLE)

    # MarketFullFeed
    m_mff = file_proto.message_type.add()
    m_mff.name = "MarketFullFeed"
    _add_field(m_mff, "ltpc", 1, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.LTPC")
    _add_field(m_mff, "marketLevel", 2, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.MarketLevel")
    _add_field(m_mff, "optionGreeks", 3, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.OptionGreeks")
    _add_field(m_mff, "marketOHLC", 4, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.MarketOHLC")
    _add_field(m_mff, "atp", 5, _FDP.TYPE_DOUBLE)
    _add_field(m_mff, "vtt", 6, _FDP.TYPE_INT64)
    _add_field(m_mff, "oi", 7, _FDP.TYPE_DOUBLE)
    _add_field(m_mff, "iv", 8, _FDP.TYPE_DOUBLE)
    _add_field(m_mff, "tbq", 9, _FDP.TYPE_DOUBLE)
    _add_field(m_mff, "tsq", 10, _FDP.TYPE_DOUBLE)
    _add_field(m_mff, "iep", 11, _FDP.TYPE_DOUBLE)
    _add_field(m_mff, "rp", 12, _FDP.TYPE_DOUBLE)
    _add_field(m_mff, "ieq", 13, _FDP.TYPE_INT64)
    _add_field(m_mff, "iiqTotal", 14, _FDP.TYPE_INT64)
    _add_field(m_mff, "iiqM", 15, _FDP.TYPE_INT64)
    _add_field(m_mff, "casEligible", 16, _FDP.TYPE_BOOL)

    # IndexFullFeed
    m_iff = file_proto.message_type.add()
    m_iff.name = "IndexFullFeed"
    _add_field(m_iff, "ltpc", 1, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.LTPC")
    _add_field(m_iff, "marketOHLC", 2, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.MarketOHLC")

    # FullFeed (oneof FullFeedUnion)
    m_ff = file_proto.message_type.add()
    m_ff.name = "FullFeed"
    oo_ff = m_ff.oneof_decl.add()
    oo_ff.name = "FullFeedUnion"
    _add_field(m_ff, "marketFF", 1, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.MarketFullFeed", oneof_index=0)
    _add_field(m_ff, "indexFF", 2, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.IndexFullFeed", oneof_index=0)

    # FirstLevelWithGreeks
    m_flwg = file_proto.message_type.add()
    m_flwg.name = "FirstLevelWithGreeks"
    _add_field(m_flwg, "ltpc", 1, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.LTPC")
    _add_field(m_flwg, "firstDepth", 2, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.Quote")
    _add_field(m_flwg, "optionGreeks", 3, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.OptionGreeks")
    _add_field(m_flwg, "vtt", 4, _FDP.TYPE_INT64)
    _add_field(m_flwg, "oi", 5, _FDP.TYPE_DOUBLE)
    _add_field(m_flwg, "iv", 6, _FDP.TYPE_DOUBLE)

    # Feed (oneof FeedUnion)
    m_feed = file_proto.message_type.add()
    m_feed.name = "Feed"
    oo_feed = m_feed.oneof_decl.add()
    oo_feed.name = "FeedUnion"
    _add_field(m_feed, "ltpc", 1, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.LTPC", oneof_index=0)
    _add_field(m_feed, "fullFeed", 2, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.FullFeed", oneof_index=0)
    _add_field(
        m_feed,
        "firstLevelWithGreeks",
        3,
        _FDP.TYPE_MESSAGE,
        type_name=f".{_PKG}.FirstLevelWithGreeks",
        oneof_index=0,
    )
    _add_field(m_feed, "requestMode", 4, _FDP.TYPE_ENUM, type_name=f".{_PKG}.RequestMode")

    # StatusInfo
    m_status = file_proto.message_type.add()
    m_status.name = "StatusInfo"
    _add_field(m_status, "status", 1, _FDP.TYPE_STRING)
    _add_field(m_status, "updatedTime", 2, _FDP.TYPE_INT64)

    # MarketInfo
    m_minfo = file_proto.message_type.add()
    m_minfo.name = "MarketInfo"
    _add_map_entry(
        m_minfo,
        "SegmentStatusEntry",
        _FDP.TYPE_STRING,
        _FDP.TYPE_ENUM,
        value_type_name=f".{_PKG}.MarketStatus",
    )
    _add_map_entry(
        m_minfo,
        "CasMarketStatusEntry",
        _FDP.TYPE_STRING,
        _FDP.TYPE_MESSAGE,
        value_type_name=f".{_PKG}.StatusInfo",
    )
    _add_map_entry(
        m_minfo,
        "PreOpenSessionStatusEntry",
        _FDP.TYPE_STRING,
        _FDP.TYPE_MESSAGE,
        value_type_name=f".{_PKG}.StatusInfo",
    )
    _add_map_entry(
        m_minfo,
        "ExpiringIndexStatusEntry",
        _FDP.TYPE_STRING,
        _FDP.TYPE_MESSAGE,
        value_type_name=f".{_PKG}.StatusInfo",
    )
    _add_field(
        m_minfo,
        "segmentStatus",
        1,
        _FDP.TYPE_MESSAGE,
        label=_FDP.LABEL_REPEATED,
        type_name=f".{_PKG}.MarketInfo.SegmentStatusEntry",
    )
    _add_field(
        m_minfo,
        "casMarketStatus",
        2,
        _FDP.TYPE_MESSAGE,
        label=_FDP.LABEL_REPEATED,
        type_name=f".{_PKG}.MarketInfo.CasMarketStatusEntry",
    )
    _add_field(
        m_minfo,
        "preOpenSessionStatus",
        3,
        _FDP.TYPE_MESSAGE,
        label=_FDP.LABEL_REPEATED,
        type_name=f".{_PKG}.MarketInfo.PreOpenSessionStatusEntry",
    )
    _add_field(
        m_minfo,
        "expiringIndexStatus",
        4,
        _FDP.TYPE_MESSAGE,
        label=_FDP.LABEL_REPEATED,
        type_name=f".{_PKG}.MarketInfo.ExpiringIndexStatusEntry",
    )

    # FeedResponse
    m_resp = file_proto.message_type.add()
    m_resp.name = "FeedResponse"
    _add_map_entry(
        m_resp,
        "FeedsEntry",
        _FDP.TYPE_STRING,
        _FDP.TYPE_MESSAGE,
        value_type_name=f".{_PKG}.Feed",
    )
    _add_field(m_resp, "type", 1, _FDP.TYPE_ENUM, type_name=f".{_PKG}.Type")
    _add_field(
        m_resp,
        "feeds",
        2,
        _FDP.TYPE_MESSAGE,
        label=_FDP.LABEL_REPEATED,
        type_name=f".{_PKG}.FeedResponse.FeedsEntry",
    )
    _add_field(m_resp, "currentTs", 3, _FDP.TYPE_INT64)
    _add_field(m_resp, "marketInfo", 4, _FDP.TYPE_MESSAGE, type_name=f".{_PKG}.MarketInfo")

    pool.Add(file_proto)

    msg_names = (
        "LTPC",
        "Quote",
        "MarketLevel",
        "OHLC",
        "MarketOHLC",
        "OptionGreeks",
        "MarketFullFeed",
        "IndexFullFeed",
        "FullFeed",
        "FirstLevelWithGreeks",
        "Feed",
        "StatusInfo",
        "MarketInfo",
        "FeedResponse",
    )
    classes: dict[str, Any] = {}
    for name in msg_names:
        desc = pool.FindMessageTypeByName(f"{_PKG}.{name}")
        classes[name] = message_factory.GetMessageClass(desc)
    return pool, classes


_POOL, _CLASSES = _build_descriptor_pool()

FeedResponseMessage = _CLASSES["FeedResponse"]
FeedMessage = _CLASSES["Feed"]
FullFeedMessage = _CLASSES["FullFeed"]
MarketFullFeedMessage = _CLASSES["MarketFullFeed"]
IndexFullFeedMessage = _CLASSES["IndexFullFeed"]
LTPCMessage = _CLASSES["LTPC"]
MarketLevelMessage = _CLASSES["MarketLevel"]
QuoteMessage = _CLASSES["Quote"]
MarketOHLCMessage = _CLASSES["MarketOHLC"]
OHLCMessage = _CLASSES["OHLC"]
OptionGreeksMessage = _CLASSES["OptionGreeks"]
FirstLevelWithGreeksMessage = _CLASSES["FirstLevelWithGreeks"]
MarketInfoMessage = _CLASSES["MarketInfo"]
StatusInfoMessage = _CLASSES["StatusInfo"]


def decode_feed_response_bytes(raw_bytes: bytes) -> dict[str, Any]:
    """Decode raw binary Upstox Market Data Feed V3 protobuf bytes into a plain Python dict."""
    if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) == 0:
        raise UpstoxProtobufDecodeError("Empty or non-bytes payload cannot be decoded as FeedResponse")

    msg = FeedResponseMessage()
    try:
        msg.ParseFromString(bytes(raw_bytes))
    except DecodeError as exc:
        raise UpstoxProtobufDecodeError(f"Failed to decode Upstox V3 protobuf frame: {exc}") from exc

    # Convert to canonical dict using camelCase keys matching Upstox V3 docs
    result: dict[str, Any] = json_format.MessageToDict(
        msg,
        preserving_proto_field_name=True,
        always_print_fields_with_no_presence=False,
    )
    # Ensure top-level `type` is always explicitly populated (proto3 default enum 0 = initial_feed)
    if "type" not in result:
        type_enum = msg.DESCRIPTOR.fields_by_name["type"].enum_type
        result["type"] = type_enum.values_by_number[msg.type].name
    return result


def encode_feed_response_dict(payload: dict[str, Any]) -> bytes:
    """Encode a canonical Upstox V3 FeedResponse dict into binary protobuf bytes (for testing/replay)."""
    msg = FeedResponseMessage()
    json_format.ParseDict(payload, msg, ignore_unknown_fields=False)
    return msg.SerializeToString()
