"""Unpacking a download with a limit, so that a small one cannot fill the memory."""
from __future__ import annotations

import bz2
import gzip
import lzma
import zlib
from io import BytesIO

#: Private helpers only; nothing here is part of the models namespace.
__all__: list[str]
__all__ = []

#: Far above every recorded file: a map has less than 1 MiB, photos a few.
MAX_UNPACKED_BYTES = 64 * 1024 * 1024


def unpack(data: bytes, limit: int = MAX_UNPACKED_BYTES) -> bytes:
    """The content of gzip, bzip2 or xz data, other data as it is.

    Raises ValueError for data that is cut short, damaged or too large."""
    stream: gzip.GzipFile | bz2.BZ2File | lzma.LZMAFile
    if data[:2] == b"\x1f\x8b":
        stream = gzip.GzipFile(fileobj=BytesIO(data))
    elif data[:3] == b"BZh":
        stream = bz2.BZ2File(BytesIO(data))
    elif data[:6] == b"\xfd7zXZ\x00":
        stream = lzma.LZMAFile(BytesIO(data))
    else:
        return data
    try:
        with stream:
            plain = stream.read(limit + 1)
    except (OSError, EOFError, zlib.error, lzma.LZMAError) as exc:
        msg = f"the compressed data cannot be read: {exc}"
        raise ValueError(msg) from exc
    if len(plain) > limit:
        msg = f"unpacks to more than {limit // 1024 // 1024} MiB"
        raise ValueError(msg)
    return plain


def inflate(data: bytes, limit: int = MAX_UNPACKED_BYTES) -> bytes:
    """The content of zlib data. Raises zlib.error, or ValueError when it is too large."""
    inflater = zlib.decompressobj()
    plain = inflater.decompress(data, limit + 1)
    if len(plain) > limit:
        msg = f"unpacks to more than {limit // 1024 // 1024} MiB"
        raise ValueError(msg)
    if not inflater.eof:
        msg = "incomplete or truncated stream"
        raise zlib.error(msg)
    return plain
