"""The live map: position and map while a robot drives.

https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#follow-the-robot"""
from __future__ import annotations

import zlib

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, UTC
from typing import Any

from ._unpack import inflate
from .geometry import Position

_LOGGER = logging.getLogger(__name__)

__all__ = [
    "LiveMapStreamInit",
    "MapUpdateMessage",
    "PositionSample",
    "PositionUpdateMessage",
    "decode_rawmap_to_png",
    "parse_livemap_message",
    "parse_livemap_message_data",
]


@dataclass(frozen=True)
class LiveMapStreamInit:
    """The answer to a request to keep the live map going. The robot sends to a
    fixed topic; `mqtt_topic` is not needed to subscribe."""

    mqtt_topic: str = ""
    initial_map_url: str | None = field(default=None, repr=False)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> LiveMapStreamInit:
        if not isinstance(data, dict):
            return cls()
        topic = data.get("mqtt_topic")
        return cls(
            mqtt_topic=topic if isinstance(topic, str) else "",
            initial_map_url=data.get("livemap_url"),
        )


@dataclass(frozen=True)
class PositionSample:
    """Where the robot was: `point` in metres, `orientation` in radians as the
    robot sends it.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#a-point"""

    point: Position
    orientation: float
    operating_modes: int


@dataclass(frozen=True)
class PositionUpdateMessage:
    """New positions, one or more in a message.
    https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/maps.md#live-map"""

    sequence_number: int
    updates: list[PositionSample]
    last_update_timestamp: datetime
    #: When the robot stops sending unless it is asked again. None when it did not
    #: say.
    expires_at: datetime | None = None

    @classmethod
    def from_json(
        cls, data: dict[str, Any], expire_ts: Any = None
    ) -> PositionUpdateMessage:
        """Reads the `pos_update` object: `cur_path` holds the number of the first
        point, four numbers for each point and the time. Raises ValueError when it
        has another shape; `watch_live_map()` hands that on."""
        cur_path = data.get("cur_path") if isinstance(data, dict) else None
        if not isinstance(cur_path, list):
            msg = f"pos_update without a cur_path list: {data!r}"[:300]
            raise ValueError(msg)
        if len(cur_path) < 2 or (len(cur_path) - 2) % 4 != 0:
            msg = f"cur_path unexpected size: {len(cur_path)}"
            raise ValueError(msg)

        try:
            sequence_number = int(cur_path[0])
            epoch_ts = cur_path[-1]
            point_values = cur_path[1:-1]

            updates = [
                PositionSample(
                    point=(point_values[i], point_values[i + 1]),
                    orientation=point_values[i + 2],
                    operating_modes=int(point_values[i + 3]),
                )
                for i in range(0, len(point_values), 4)
            ]
            timestamp = datetime.fromtimestamp(epoch_ts, tz=UTC)
        except (TypeError, ValueError, OverflowError, OSError) as exc:
            msg = f"cur_path holds what is not a number: {exc}"
            raise ValueError(msg) from exc

        return cls(
            sequence_number=sequence_number,
            updates=updates,
            last_update_timestamp=timestamp,
            expires_at=_as_datetime(expire_ts),
        )


@dataclass(frozen=True)
class MapUpdateMessage:
    """A new floor plan. `livemap_url` is for `download_map_bundle()` and
    `parse_map_bundle()`; None on robots that send updates without it.
    `livemap_url_raw` is for `decode_rawmap_to_png()`.

    Both are signed addresses: do not log them."""

    livemap_url: str | None = field(default=None, repr=False)
    livemap_url_raw: str | None = field(default=None, repr=False)
    timestamp: int | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> MapUpdateMessage:
        if not isinstance(data, dict):
            return cls()
        update = data.get("map_update")
        if not isinstance(update, dict):
            update = {}
        url = update.get("livemap_url")
        raw = update.get("livemap_url_raw")
        if not isinstance(url, str) or not url:
            _LOGGER.debug(
                # Keys only: the values are signed addresses.
                "livemap: map update without livemap_url, keys %s",
                sorted(str(k) for k in update),
            )
        stamp = data.get("timestamp")
        return cls(
            livemap_url=url if isinstance(url, str) and url else None,
            livemap_url_raw=raw if isinstance(raw, str) and raw else None,
            timestamp=stamp if isinstance(stamp, int) and not isinstance(stamp, bool) else None,
        )


def _as_datetime(value: Any) -> datetime | None:
    """A time in seconds or milliseconds; None for anything else.

    Only seconds have been seen. Values after the year 2200 are taken for
    milliseconds."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value <= 0:
        return None
    seconds = value / 1000.0 if value > 7_258_118_400 else float(value)
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def parse_livemap_message_data(
    data: dict[str, Any] | str
) -> PositionUpdateMessage | MapUpdateMessage:
    """A message of the live map as an object. Raises ValueError for a message
    that is neither a position nor a map."""
    if not isinstance(data, dict):
        msg = f"livemap message is no object: {type(data).__name__}"
        raise ValueError(msg)
    if "pos_update" in data:
        # The expiry is beside `pos_update`, not in it.
        return PositionUpdateMessage.from_json(
            data["pos_update"], expire_ts=data.get("update_expire_ts")
        )
    if "map_update" in data:
        return MapUpdateMessage.from_json(data)
    msg = f"Unrecognized livemap message shape: keys={list(data.keys())}"
    raise ValueError(msg)


def parse_livemap_message(raw_payload: bytes) -> PositionUpdateMessage | MapUpdateMessage:
    """`parse_livemap_message_data()` for the bytes of a message."""
    return parse_livemap_message_data(json.loads(raw_payload))


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            msg = f"rawmap: varint runs past the end at offset {pos}"
            raise ValueError(msg)
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return result, pos


def _take(buf: bytes, pos: int, length: int) -> bytes:
    """`length` bytes from `pos`; ValueError when there are not that many."""
    if pos + length > len(buf):
        msg = f"rawmap: field of {length} bytes at offset {pos} runs past the end ({len(buf)})"
        raise ValueError(msg)
    return buf[pos : pos + length]


def _read_field(buf: bytes, pos: int) -> tuple[int, int, object, int]:
    """(field number, wire type, value, new position)."""
    tag, pos = _read_varint(buf, pos)
    field_num = tag >> 3
    wire_type = tag & 0x7
    # A number or bytes, depending on the wire type.
    value: object
    if wire_type == 0:
        value, pos = _read_varint(buf, pos)
    elif wire_type == 2:
        length, pos = _read_varint(buf, pos)
        value = _take(buf, pos, length)
        pos += length
    elif wire_type == 5:
        value = _take(buf, pos, 4)
        pos += 4
    elif wire_type == 1:
        value = _take(buf, pos, 8)
        pos += 8
    else:
        msg = f"Unsupported protobuf wire type {wire_type} at offset {pos}"
        raise ValueError(msg)
    return field_num, wire_type, value, pos


def _expect_bytes(value: object, what: str) -> bytes:
    """The value when it is bytes, else ValueError."""
    if not isinstance(value, bytes):
        msg = f"rawmap {what}: expected length-delimited bytes, got {type(value).__name__}"
        raise ValueError(msg)
    return value


def _expect_int(value: object, what: str) -> int:
    """The value when it is a number, else ValueError."""
    if not isinstance(value, int):
        msg = f"rawmap {what}: expected a varint, got {type(value).__name__}"
        raise ValueError(msg)
    return value


def _parse_top_level(buf: bytes) -> dict[int, list[tuple[int, object]]]:
    fields: dict[int, list[tuple[int, object]]] = {}
    pos = 0
    while pos < len(buf):
        field_num, wire_type, value, pos = _read_field(buf, pos)
        fields.setdefault(field_num, []).append((wire_type, value))
    return fields


def _maybe_decompress(rawmap_bytes: bytes) -> bytes:
    """Unpacks a grid that is compressed with zlib; others are returned as they are."""
    if not rawmap_bytes[:1] == b"\x78":
        return rawmap_bytes
    try:
        return inflate(rawmap_bytes)
    except zlib.error as exc:
        msg = (
            f"live map payload starts with a zlib header "
            f"({rawmap_bytes[:2].hex()}) but could not be decompressed: {exc}"
        )
        raise ValueError(msg) from exc


def decode_rawmap_to_png(rawmap_bytes: bytes) -> bytes:
    """The grid behind `livemap_url_raw` as a PNG, the right way up.

    Raises ValueError when the data has another layout, and ImportError without
    Pillow (`pip install "roombapy-prime[map]"`)."""
    try:
        from PIL import Image
    except ImportError as exc:
        msg = "decode_rawmap_to_png() needs Pillow -- pip install Pillow"
        raise ImportError(msg) from exc

    rawmap_bytes = _maybe_decompress(rawmap_bytes)
    top = _parse_top_level(rawmap_bytes)

    width = height = None
    if 3 in top:
        _wt, header_raw = top[3][0]
        header_fields = _parse_top_level(_expect_bytes(header_raw, "header (field 3)"))
        for fnum in sorted(header_fields.keys()):
            for wt, val in header_fields[fnum]:
                if wt == 0:
                    if fnum == 2 and width is None:
                        width = _expect_int(val, "width")
                    elif fnum == 3 and height is None:
                        height = _expect_int(val, "height")
    if not (width and height):
        msg = "rawmap header (field 3) didn't contain the expected width/height -- unrecognized layout"
        raise ValueError(msg)

    if 4 not in top:
        msg = "rawmap has no field 4 (grid wrapper) -- unrecognized layout"
        raise ValueError(msg)
    _wt, grid_wrapper = top[4][0]
    inner = _parse_top_level(_expect_bytes(grid_wrapper, "grid wrapper (field 4)"))
    if 1 not in inner:
        msg = "rawmap's field 4 has no field 1 (grid bytes) inside it -- unrecognized layout"
        raise ValueError(msg)
    _wt, grid_raw = inner[1][0]
    grid_bytes = _expect_bytes(grid_raw, "grid bytes (field 4.1)")

    if width * height != len(grid_bytes):
        msg = (
            f"rawmap grid byte count ({len(grid_bytes)}) doesn't match "
            f"width*height ({width}*{height}={width * height}) -- unrecognized layout"
        )
        raise ValueError(msg)

    img = Image.frombytes("L", (width, height), grid_bytes)
    img = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    from io import BytesIO

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
