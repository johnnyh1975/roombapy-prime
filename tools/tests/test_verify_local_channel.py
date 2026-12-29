"""roombapy-prime-verify-local-channel: what it finds, and that it sends no command."""

from __future__ import annotations

import argparse
import ssl
from unittest.mock import MagicMock, patch

import pytest

from roombapy_prime_tools import verify_local_channel

_HOST = "192.0.2.50"


@pytest.fixture
def run(monkeypatch, capsys):
    """Runs the steps against a scripted network. `tls` has the end of each
    handshake; returns the output and the handshakes that were tried."""

    def _run(answers=(), ports=(), tls=(), ip=None):
        tried = []
        ends = iter(tls)

        def handshake(_host, _port, **options):
            tried.append(options)
            return next(ends)

        monkeypatch.setattr(verify_local_channel, "_discover", lambda: list(answers))
        monkeypatch.setattr(
            verify_local_channel, "_port_open",
            lambda _host, port: (port in ports, "open" if port in ports else "refused"),
        )
        monkeypatch.setattr(verify_local_channel, "_tls_handshake", handshake)
        assert verify_local_channel._run(argparse.Namespace(ip=ip)) == 0
        return capsys.readouterr().out, tried

    return _run


class TestTheSteps:
    @pytest.mark.parametrize("key", ["sw", "softwareVer", "firmware"])
    def test_model_and_firmware_are_shown_whatever_the_key(self, run, key):
        out, _ = run(answers=[{"_from": _HOST, "sku": "W155020", key: "p25-705"}])
        assert "sku      W155020" in out and "firmware p25-705" in out
        assert "[2/4]" in out and "[3/4]" not in out

    def test_the_output_can_go_into_an_issue(self, run):
        out, _ = run(answers=[{
            "_from": _HOST, "ip": _HOST, "mac": "aa:bb:cc:dd:ee:ff", "robotname": "Attic",
            "hostname": "iRobot-0123456789ABCDEF", "robotid": "0123456789ABCDEF",
            "sku": "W155020", "sw": "p25-705",
        }, {"_from": _HOST, "raw": f"0123456789ABCDEF AA:BB:CC:DD:EE:FF {_HOST}"}])
        for private in (_HOST, "0123456789ABCDEF", "aa:bb:cc", "AA:BB:CC", "Attic"):
            assert private not in out
        assert "…CDEF" in out and "W155020" in out

    def test_silence_ends_the_run(self, run):
        out, _ = run()
        assert "no answer" in out and "--ip" in out and "[2/4]" not in out

    def test_an_address_skips_the_discovery(self, run):
        out, _ = run(ip=_HOST)
        assert "[1/4]" not in out and "TCP connect to …" in out and _HOST not in out

    def test_the_second_port_is_tried(self, run):
        out, _ = run(ip=_HOST, ports=(8884,), tls=[(True, "completed")])
        assert ":8884 ..." in out

    def test_a_completed_handshake_is_not_followed_by_a_login(self, run):
        out, tried = run(ip=_HOST, ports=(8883,), tls=[(True, "completed, TLSv1.3")])
        assert tried == [{}]
        assert "does not log in" in out

    def test_three_handshakes_each_without_one_more_signature(self, run):
        """ricrog1135 (W155020, p25-705+9.3.6+I3.8.149): the first two fail with
        BAD_SIGNATURE. The reset of the third is SYNTHETIC."""
        out, tried = run(ip=_HOST, ports=(8883,), tls=[
            (False, "SSLError: BAD_SIGNATURE"), (False, "SSLError: BAD_SIGNATURE"),
            (False, "ConnectionResetError: reset by peer"),
        ])
        assert [options.get("max_version") for options in tried] == [
            None, ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_2,
        ]
        assert "kRSA" in tried[2]["ciphers"]
        assert "does not offer such" in out and "[4/4]" not in out


class TestDiscovery:
    def test_a_json_answer_is_parsed(self):
        from roombapy_prime_tools.verify_local_channel import _discover

        sock = MagicMock()
        sock.recvfrom.side_effect = [
            (b'{"hostname": "iRobot-ABC", "ip": "192.0.2.50"}',
             ("192.0.2.50", 5678)),
            TimeoutError(),
        ]

        with patch("socket.socket", return_value=sock):
            found = _discover()

        assert {call.args[0] for call in sock.sendto.call_args_list} == {b"irobotmcs"}
        assert found[0]["hostname"] == "iRobot-ABC"
        assert found[0]["_from"] == "192.0.2.50"

    def test_a_non_json_answer_is_reported_not_dropped(self):
        """Something else on port 5678 is a finding too, and silently
        discarding it would hide it."""
        from roombapy_prime_tools.verify_local_channel import _discover

        sock = MagicMock()
        sock.recvfrom.side_effect = [
            (b"\x00\x01not json", ("192.0.2.9", 5678)),
            TimeoutError(),
        ]

        with patch("socket.socket", return_value=sock):
            found = _discover()

        assert "raw" in found[0]

    def test_silence_is_an_empty_list_not_an_error(self):
        from roombapy_prime_tools.verify_local_channel import _discover

        sock = MagicMock()
        sock.recvfrom.side_effect = TimeoutError()

        with patch("socket.socket", return_value=sock):
            assert _discover() == []


class TestTheHandshakeReportsHowItFails:
    def test_a_refused_port_says_so(self):
        from roombapy_prime_tools.verify_local_channel import _port_open

        with patch(
            "socket.create_connection",
            side_effect=ConnectionRefusedError("refused"),
        ):
            ok, detail = _port_open("192.0.2.50", 8883)

        assert not ok
        assert "ConnectionRefusedError" in detail

    def test_an_ssl_error_is_passed_through_verbatim(self):
        """The exact error names which part of the handshake failed.
        Summarising it to 'TLS failed' throws away the finding."""
        from roombapy_prime_tools.verify_local_channel import _tls_handshake

        with patch(
            "socket.create_connection",
            side_effect=ssl.SSLError("CERTIFICATE_VERIFY_FAILED unusual"),
        ):
            ok, detail = _tls_handshake("192.0.2.50", 8883)

        assert not ok
        assert "unusual" in detail


class TestTheTlsTwelveFallback:
    def test_the_cap_reaches_the_context(self):
        from roombapy_prime_tools.verify_local_channel import _tls_handshake

        context = MagicMock()
        with patch("ssl.SSLContext", return_value=context), patch(
            "socket.create_connection", side_effect=OSError("nope")
        ):
            _tls_handshake("h", 8883, max_version=ssl.TLSVersion.TLSv1_2)

        assert context.maximum_version == ssl.TLSVersion.TLSv1_2


    def test_no_cap_means_no_restriction(self):
        """The default attempt must not silently downgrade — if 1.3
        works, that is itself the answer."""
        from roombapy_prime_tools.verify_local_channel import _tls_handshake

        context = MagicMock()
        context.maximum_version = "untouched"
        with patch("ssl.SSLContext", return_value=context), patch(
            "socket.create_connection", side_effect=OSError("nope")
        ):
            _tls_handshake("h", 8883)

        assert context.maximum_version == "untouched"


class TestDiscoveryRobustness:
    """Three cases learned from samm-git/irobot-explore's parser.

    All three share a failure mode: the robot answers, we fail to
    hear it, and the run reports silence. Silence is the one answer
    this tool must not produce by accident -- it reads as "the
    firmware dropped the local channel", which is the question being
    asked.
    """

    def test_length_prefixed_json_is_parsed(self) -> None:
        """Some robots prefix the JSON with a 2-byte big-endian
        length. Plain json.loads() throws, and dropping the reply
        would look exactly like no reply."""
        from roombapy_prime_tools.verify_local_channel import _parse_discovery_reply

        body = b'{"sku": "W155020", "sw": "p25-705+9.3.6"}'
        framed = len(body).to_bytes(2, "big") + body

        assert _parse_discovery_reply(framed)["sku"] == "W155020"
        # And the plain form still works.
        assert _parse_discovery_reply(body)["sku"] == "W155020"

    def test_unparseable_data_is_reported_not_dropped(self) -> None:
        from roombapy_prime_tools.verify_local_channel import _parse_discovery_reply

        assert "raw" in _parse_discovery_reply(b"\xff\xfe not json at all")

    def test_blid_falls_back_to_hostname(self) -> None:
        """`iRobot-<blid>` / `Roomba-<blid>`. Without this a robot
        omitting `robotid` looks unidentifiable when the BLID was in
        the next field along."""
        from roombapy_prime_tools.verify_local_channel import _blid_from

        assert _blid_from({"robotid": "ABC"}) == "ABC"
        assert _blid_from({"hostname": "iRobot-CB82370F"}) == "CB82370F"
        assert _blid_from({"hostname": "Roomba-DEADBEEF"}) == "DEADBEEF"
        # Real robotid wins over the hostname.
        assert _blid_from({"robotid": "ABC", "hostname": "iRobot-XYZ"}) == "ABC"
        assert _blid_from({"hostname": "some-other-device"}) is None
        assert _blid_from({}) is None

    def test_subnet_broadcast_is_derived_from_the_routing_interface(self) -> None:
        """The probe socket sends nothing -- it only makes the OS pick
        a source address. Mocked here because the suite blocks real
        sockets, which is the correct default."""
        fake = MagicMock()
        fake.getsockname.return_value = ("192.0.2.217", 54321)
        with patch.object(verify_local_channel.socket, "socket", return_value=fake):
            assert verify_local_channel._subnet_broadcast() == "192.0.2.255"
        # Nothing was transmitted.
        fake.send.assert_not_called()
        fake.sendto.assert_not_called()

    def test_subnet_broadcast_returns_none_when_it_cannot_tell(self) -> None:
        """A None target is skipped by _discover rather than crashing
        it -- the global broadcast still goes out."""
        with patch.object(
            verify_local_channel.socket, "socket", side_effect=OSError("no route")
        ):
            assert verify_local_channel._subnet_broadcast() is None
