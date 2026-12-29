"""models/_unpack.py, and the two readers of downloads that use it."""
from __future__ import annotations

import bz2
import gzip
import io
import lzma
import tarfile
import zlib

import pytest

from roombapy_prime.models import parse_map_bundle
from roombapy_prime.models import _unpack as unpack_module
from roombapy_prime.models._unpack import inflate, unpack

_PACK = [gzip.compress, bz2.compress, lzma.compress]


def _tar(content: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        info = tarfile.TarInfo("rooms.geojson")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


@pytest.mark.parametrize("pack", _PACK)
def test_every_kind_is_unpacked_up_to_the_limit(pack) -> None:
    assert unpack(pack(b"x" * 100), 100) == b"x" * 100
    with pytest.raises(ValueError, match="unpacks to more"):
        unpack(pack(b"x" * 101), 100)


@pytest.mark.parametrize("pack", _PACK)
def test_data_that_is_cut_short_is_a_value_error(pack) -> None:
    with pytest.raises(ValueError):
        unpack(pack(bytes(range(256)) * 50)[:-10])


def test_other_data_stays_as_it_is() -> None:
    assert unpack(b"plain") == b"plain"


def test_zlib_data_has_the_same_limit() -> None:
    assert inflate(zlib.compress(b"x" * 100), 100) == b"x" * 100
    with pytest.raises(ValueError, match="unpacks to more"):
        inflate(zlib.compress(b"x" * 101), 100)
    with pytest.raises(zlib.error):
        inflate(zlib.compress(b"x" * 100)[:-3])


@pytest.mark.parametrize("pack", _PACK)
def test_a_map_file_is_read_from_every_kind(pack) -> None:
    assert parse_map_bundle(pack(_tar(b"{}"))) == {"rooms": {}}


def test_a_small_map_file_cannot_fill_the_memory() -> None:
    bomb = gzip.compress(b"\0" * (unpack_module.MAX_UNPACKED_BYTES + 1))
    assert len(bomb) < 100_000
    with pytest.raises(ValueError, match="more than 64 MiB"):
        parse_map_bundle(bomb)


def test_a_file_nested_too_deep_stays_text() -> None:
    deep = b"[" * 200_000
    assert parse_map_bundle(_tar(deep)) == {"rooms": deep.decode()}
