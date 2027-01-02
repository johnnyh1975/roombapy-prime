"""The search for robots on the local network.

roombapy's real search runs, with this computer in place of the whole network. SYNTHETIC
answers with the keys that roombapy reads."""
from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncGenerator
from dataclasses import replace
from functools import partial
from typing import Any, cast

import pytest
import pytest_asyncio
import roombapy

from roombapy_prime import (
    CloudErrorReason,
    Home,
    InvalidArgumentError,
    RobotKind,
    ShadowConnectionError,
    ShadowError,
    _discovery,
    discover_robots,
)
from roombapy_prime.tests.test_classic_local import ADDRESS, _Robot
from roombapy_prime.tests.test_classic_local import robots as robots  # noqa: F401 - a fixture
from roombapy_prime.tests.test_classic_local import upstairs as upstairs  # noqa: F401
from roombapy_prime.tests.test_home import CLASSIC, home as home  # noqa: F401 - a fixture


class _Network(asyncio.DatagramProtocol):
    """Every robot there is, behind one port."""

    def __init__(self) -> None:
        self.robots: list[dict[str, Any]] = []
        self.asked = 0
        #: So many questions get lost.
        self.lost = 0

    def has(self, blid: str, address: str = ADDRESS, **more: Any) -> None:
        self.robots.append({
            "hostname": f"iRobot-{blid}", "robotname": "Upstairs", "ip": address,
            "mac": f"aa:bb:cc:dd:ee:{len(self.robots):02x}", "sw": "3.20.7", "sku": "i355640",
            "cap": {"pmaps": 5}, **more})

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.DatagramTransport, transport)

    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        if data != b"irobotmcs":
            return
        self.asked += 1
        if self.asked > self.lost:
            for one in self.robots:
                self.transport.sendto(json.dumps(one).encode(), addr)


@pytest_asyncio.fixture
async def network(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[_Network, None]:
    transport, protocol = await asyncio.get_running_loop().create_datagram_endpoint(
        _Network, local_addr=("127.0.0.1", 0))
    monkeypatch.setattr(roombapy.discovery, "UDP_ADDRESS", "127.0.0.1")
    monkeypatch.setattr(roombapy, "RoombaDiscovery", partial(
        roombapy.RoombaDiscovery, port=transport.get_extra_info("sockname")[1], bind_port=0))
    monkeypatch.setattr(_discovery, "_ROUND", 0.05)
    yield protocol
    transport.close()


@pytest.mark.asyncio
async def test_what_answers_is_found_and_says_what_it_is(network: _Network) -> None:
    network.has("0123456789ABCDEF")
    network.has("B", "192.0.2.9", robotname="Garage", sku="R980040", cap={"pose": 1})
    network.has("C", "192.0.2.8", robotname="", sku="ZZZ9999", cap=None)

    nameless, garage, upstairs = await discover_robots(wait=0.1)  # noqa: F811

    assert (garage.blid, garage.address, garage.name, garage.sku, garage.firmware) == (
        "B", "192.0.2.9", "Garage", "R980040", "3.20.7")
    assert [one.kind for one in (nameless, garage, upstairs)] == [
        RobotKind.UNKNOWN, RobotKind.CLASSIC_EPHEMERAL, RobotKind.CLASSIC_SMART]
    assert nameless.name is None
    assert "0123456789ABCDEF" not in repr(upstairs)


@pytest.mark.asyncio
async def test_one_address_is_asked_and_the_answer_ends_it(network: _Network) -> None:
    network.has("A")

    async with asyncio.timeout(5):
        (found,) = await discover_robots("127.0.0.1", wait=60)

    assert found.blid == "A"


@pytest.mark.asyncio
async def test_a_question_that_gets_lost_is_asked_again(network: _Network) -> None:
    network.has("A")
    network.lost = 7  # More than the five of one round.

    assert [one.blid for one in await discover_robots(wait=0.5)] == ["A"]


@pytest.mark.asyncio
async def test_nobody_there_is_an_empty_list(network: _Network) -> None:
    assert await discover_robots(wait=0.06) == []
    assert await discover_robots("127.0.0.1", wait=0.06) == []
    with pytest.raises(InvalidArgumentError, match="wait takes seconds"):
        await discover_robots(wait="5")  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.parametrize(("address", "wait", "says"), [
    (None, None, "wait takes seconds"), ("", 1, "address of the robot is missing"),
    (7, 1, "not a int"), ("a" * 70, 1, "is not an address")])
async def test_a_search_with_wrong_arguments_asks_nobody(
    network: _Network, address: Any, wait: Any, says: str
) -> None:
    with pytest.raises(InvalidArgumentError, match=says):
        await discover_robots(address, wait=wait)
    assert network.asked == 0


@pytest.mark.asyncio
async def test_one_search_right_after_the_other(
    network: _Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both need the same port."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    monkeypatch.setattr(roombapy, "RoombaDiscovery", partial(
        roombapy.RoombaDiscovery, bind_port=port))
    network.has("A")

    for _ in range(3):
        assert [one.blid for one in await discover_robots("127.0.0.1", wait=5)] == ["A"]


@pytest.mark.asyncio
async def test_an_answer_without_an_address_is_no_robot(network: _Network) -> None:
    network.has("A", "")
    network.has("B")

    assert [one.blid for one in await discover_robots(wait=0.1)] == ["B"]


@pytest.mark.asyncio
async def test_a_search_that_cannot_start_says_why(
    upstairs: Any, home: Home, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as taken:
        taken.bind(("127.0.0.1", 0))
        monkeypatch.setattr(roombapy, "RoombaDiscovery", partial(
            roombapy.RoombaDiscovery, port=taken.getsockname()[1]))
        for call in (discover_robots(wait=0.1), home.discover_local(wait=0.1)):
            with pytest.raises(ShadowConnectionError, match="holds UDP port 5678") as caught:
                await call
            assert caught.value.reason is CloudErrorReason.CONNECTION_FAILED


@pytest.mark.asyncio
async def test_an_address_that_does_not_exist_says_so(
    network: _Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unknown(*_args: Any, **_more: Any) -> None:
        raise socket.gaierror("unknown name")

    monkeypatch.setattr(socket, "getaddrinfo", unknown)
    with pytest.raises(ShadowConnectionError, match="Cannot resolve roomba.*Check the address"):
        await discover_robots("roomba", wait=1)


# --- a home ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_home_finds_its_robots_and_ends_when_all_are_there(
    home: Home, upstairs: Any, robots: list[_Robot], network: _Network  # noqa: F811
) -> None:
    network.has(CLASSIC.lower())
    network.has("SOMEBODYELSES", "192.0.2.77")

    async with asyncio.timeout(5):
        found = await home.discover_local(wait=60)

    assert found == [upstairs]
    assert robots == []  # Nothing is connected yet.
    assert (await upstairs.get_current_state()).bat_pct is not None


@pytest.mark.asyncio
async def test_a_new_address_is_taken_only_without_a_connection(
    home: Home, upstairs: Any, robots: list[_Robot], network: _Network  # noqa: F811
) -> None:
    await upstairs.use_local(ADDRESS)
    await upstairs.get_current_state()
    way = upstairs._source()
    network.has(CLASSIC, "192.0.2.99")

    assert await home.discover_local(wait=1) == [upstairs]
    assert upstairs._source() is way

    await robots[0].disconnect()
    await home.discover_local(wait=1)
    await upstairs.get_current_state()
    assert [one.address for one in robots] == [ADDRESS, "192.0.2.99"]

    # Where it is already, nothing changes either.
    await robots[1].disconnect()
    way = upstairs._source()
    await home.discover_local(wait=1)
    assert upstairs._source() is way


@pytest.mark.asyncio
async def test_a_new_password_is_taken_at_the_same_address(
    home: Home, upstairs: Any, network: _Network, robots: list[_Robot]  # noqa: F811
) -> None:
    await upstairs.use_local(ADDRESS)
    home.account._login_result.robots[CLASSIC] = replace(
        upstairs._entry, password="newer")
    network.has(CLASSIC)

    await home.discover_local(wait=1)
    await upstairs.get_current_state()

    assert [one.password for one in robots] == ["newer"]


@pytest.mark.asyncio
async def test_a_home_that_closes_ends_the_search(
    home: Home, upstairs: Any, network: _Network  # noqa: F811
) -> None:
    searching = asyncio.ensure_future(home.discover_local(wait=60))
    await asyncio.sleep(0.02)

    await home.close()

    with pytest.raises(ShadowError, match="was closed"):
        await asyncio.wait_for(searching, 5)


@pytest.mark.asyncio
async def test_a_client_of_the_caller_stays(
    home: Home, upstairs: Any, network: _Network  # noqa: F811
) -> None:
    client = _Robot("192.0.2.5", CLASSIC, "local")
    await upstairs.use_local(client=client)
    network.has(CLASSIC)

    await home.discover_local(wait=1)

    with pytest.raises(ShadowError, match="call its connect"):
        await upstairs.get_current_state()


@pytest.mark.asyncio
async def test_a_robot_without_a_password_is_not_looked_for(
    home: Home, upstairs: Any, network: _Network, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    caplog.set_level("INFO")
    home.account._login_result.robots[CLASSIC] = replace(upstairs._entry, password=None)

    assert await home.discover_local(wait=60) == []
    assert network.asked == 0
    assert "local password is not known" in caplog.text
    assert CLASSIC not in caplog.text


@pytest.mark.asyncio
async def test_a_closed_home_does_not_search(home: Home, network: _Network) -> None:  # noqa: F811
    await home.close()

    with pytest.raises(ShadowError, match="was closed"):
        await home.discover_local()
    assert network.asked == 0


@pytest.mark.asyncio
async def test_the_search_logs_no_whole_id_and_no_hardware_address(
    network: _Network, caplog: pytest.LogCaptureFixture
) -> None:
    network.has("0123456789ABCDEF")
    with caplog.at_level("DEBUG"):
        (found,) = await discover_robots(wait=0.3)
    assert found.blid == "0123456789ABCDEF"
    assert "Received response" in caplog.text and "…CDEF" in caplog.text
    assert found.blid not in caplog.text and "aa:bb:cc" not in caplog.text
