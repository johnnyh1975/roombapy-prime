"""Does a Prime robot answer on the local network?

    roombapy-prime-verify-local-channel [--ip 192.0.2.50]

Needs no account. Sends no command to the robot. Use `--ip` when the robot is
in another subnet, where a broadcast does not reach it.

Four steps; it stops at the first that fails:

1. UDP discovery: does the robot answer `irobotmcs` on port 5678?
2. TCP: is port 8883 or 8884 open?
3. TLS: does a handshake complete, and if not, how does it fail?
4. When it completes, the tool ends there. It does not log in.

Ids and addresses are shortened, so the output can go into an issue.

The answer to step 1 has the model and the firmware. Report it even when a later
step fails. No answer is the normal state: a robot opens the channel only while it
is being set up in the app, and closes it at the next restart.

What is known about the local channel:
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import ssl
import sys
from typing import Any

from roombapy_prime._redact import redact_ids

_DISCOVERY_PORT = 5678
_DISCOVERY_MESSAGE = b"irobotmcs"
#: Assumed: 8883 is the port of Classic robots. No source names one for Prime.
_CONTROL_PORTS = (8883, 8884)
_MAC = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")


def _subnet_broadcast() -> str | None:
    """The /24 broadcast address of the interface that routes out. Connecting a UDP
    socket sends nothing; the system only picks the local address."""
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            local_ip = probe.getsockname()[0]
        finally:
            probe.close()
    except OSError:
        return None

    parts = local_ip.split(".")
    if len(parts) != 4:
        return None
    parts[3] = "255"
    return ".".join(parts)


def _parse_discovery_reply(data: bytes) -> dict[str, Any]:
    """One answer to the discovery. Some robots put two bytes with the length before
    the JSON. What cannot be read comes back as `raw`, so that the report shows it."""
    try:
        return dict(json.loads(data.decode("utf-8", "replace")))
    except ValueError:
        pass

    try:
        length = int.from_bytes(data[:2], "big")
        return dict(json.loads(data[2 : 2 + length].decode("utf-8", "replace")))
    except (ValueError, IndexError):
        return {"raw": data[:120].decode("utf-8", "replace")}


def _blid_from(payload: dict[str, Any]) -> str | None:
    """The BLID, or the part of the hostname that carries it (`iRobot-<blid>`,
    `Roomba-<blid>`)."""
    robot_id = payload.get("robotid")
    if isinstance(robot_id, str) and robot_id:
        return robot_id

    hostname = payload.get("hostname")
    if not isinstance(hostname, str):
        return None
    for prefix in ("iRobot-", "Roomba-"):
        if hostname.startswith(prefix):
            return hostname[len(prefix) :] or None
    return None


#: Fields of an answer that name the robot, its owner or the home network.
_PRIVATE = ("hostname", "robotid", "robotname", "ip", "_from", "mac")


def _short(value: Any) -> str:
    """The end of an address or id: enough to tell two robots apart."""
    text = str(value)
    return "…" + (text.rsplit(".", 1)[-1] if text.count(".") == 3 else text[-4:])


def _to_share(answer: dict[str, Any]) -> str:
    """The answer as text for a public issue."""
    masked = {
        key: "[REDACTED]" if key == "robotname" else _short(value) if key in _PRIVATE else value
        for key, value in answer.items()
    }
    text = redact_ids(json.dumps(masked, ensure_ascii=False))
    text = _MAC.sub("[MAC]", text)
    return text.replace(str(answer.get("_from") or "\0"), _short(answer.get("_from")))


def _discover(timeout: float = 5.0) -> list[dict[str, Any]]:
    """Broadcast `irobotmcs` and collect the answers, one for each address.

    Sent to the broadcast address of the subnet and to 255.255.255.255: some routers
    drop the second, which would look like a robot that does not answer."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    targets = [t for t in (_subnet_broadcast(), "255.255.255.255") if t]

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(timeout)

    try:
        for target in targets:
            try:
                sock.sendto(_DISCOVERY_MESSAGE, (target, _DISCOVERY_PORT))
            except OSError:
                # The other address may still reach the robot.
                continue

        while True:
            try:
                data, addr = sock.recvfrom(4096)
            except TimeoutError:
                break
            except OSError:
                break

            # Two broadcasts, so a robot can answer twice.
            if addr[0] in seen:
                continue
            seen.add(addr[0])

            payload = _parse_discovery_reply(data)
            payload["_from"] = addr[0]
            blid = _blid_from(payload)
            if blid:
                payload.setdefault("robotid", blid)
            found.append(payload)
    finally:
        sock.close()

    return found


def _port_open(host: str, port: int, timeout: float = 5.0) -> tuple[bool, str]:
    """Whether a TCP connect succeeds. No TLS, no data."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "open"
    except TimeoutError:
        return False, "timed out"
    except OSError as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _tls_handshake(
    host: str,
    port: int,
    timeout: float = 8.0,
    max_version: ssl.TLSVersion | None = None,
    ciphers: str = "DEFAULT@SECLEVEL=1",
) -> tuple[bool, str]:
    """Try a TLS handshake and say how it ends.

    Certificates are not checked and weak ciphers are allowed: this is to learn which
    part fails, and no data is sent."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        context.set_ciphers(ciphers)
    except ssl.SSLError:
        pass
    if max_version is not None:
        context.maximum_version = max_version

    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                return True, f"completed, {tls.version()}"
    except ssl.SSLError as exc:
        return False, f"SSLError: {exc}"
    except TimeoutError:
        return False, "timed out"
    except OSError as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _firmware(answer: dict[str, Any]) -> str:
    """The key is not documented, so three spellings are tried."""
    return str(answer.get("sw") or answer.get("softwareVer") or answer.get("firmware") or "?")


def _step_discovery() -> str | None:
    """The address of the first robot that answers."""
    print(f"[1/4] UDP discovery on port {_DISCOVERY_PORT} ...")
    answers = _discover()
    if not answers:
        print(
            "      no answer.\n\n"
            "      The robot does not announce itself on the local network. That\n"
            "      is the normal state, and worth reporting.\n\n"
            "      A robot in another subnet cannot hear a broadcast; try --ip."
        )
        return None

    for answer in answers:
        print(
            f"      robot {_short(answer.get('hostname', '?'))}  at {_short(answer['_from'])}\n"
            f"        sku      {answer.get('sku') or '?'}\n"
            f"        firmware {_firmware(answer)}\n"
            f"        full     {_to_share(answer)[:300]}"
        )
    print("\n      Please include the sku and firmware in a report.")
    if len(answers) > 1:
        print(f"\n      {len(answers)} robots answered; checking the first.")
    return str(answers[0]["_from"])


def _step_port(host: str) -> int | None:
    """The first control port that is open."""
    print(f"\n[2/4] TCP connect to {_short(host)} ...")
    for candidate in _CONTROL_PORTS:
        ok, detail = _port_open(host, candidate)
        print(f"      :{candidate}  {detail}")
        if ok:
            return candidate
    print(
        "\n      No control port is open. If the robot answered in step 1, it\n"
        "      announces itself and refuses connections; worth reporting."
    )
    return None


def _step_tls(host: str, port: int) -> bool:
    """Try three handshakes, each without one more thing that can fail.

    The robot signs with a key that does not fit its certificate. TLS 1.3 carries
    the signature in CertificateVerify, TLS 1.2 with ECDHE in ServerKeyExchange. A
    static RSA suite has no signature of the server at all."""
    tls12 = ssl.TLSVersion.TLSv1_2
    print(f"\n[3/4] TLS handshake with {_short(host)}:{port} ...")
    ok, detail = _tls_handshake(host, port)
    print(f"      default    {detail}")
    if not ok:
        ok, detail = _tls_handshake(host, port, max_version=tls12)
        print(f"      TLS 1.2    {detail}")
    if not ok:
        # The cap also keeps out the TLS 1.3 suites, which kRSA does not filter.
        ok, detail = _tls_handshake(
            host, port, max_version=tls12, ciphers="kRSA:@SECLEVEL=0"
        )
        print(f"      static RSA {detail}")
    if ok:
        return True

    print("\n      The port is open and TLS does not complete.")
    if "reset" in detail.lower():
        print(
            "      The robot reset the static RSA attempt: it does not offer such\n"
            "      a suite. The other two need a signature that does not fit its\n"
            "      certificate."
        )
    print(
        "      A TLS library that skips this check is needed to go on.\n\n"
        "      Please report the three lines above."
    )
    return False


def _run(args: argparse.Namespace) -> int:
    print("Local channel check: no command is sent to the robot.\n")
    if args.ip:
        print(f"[skip] UDP discovery, using --ip {_short(args.ip)}")
        host = args.ip
    else:
        host = _step_discovery()
    if host is None:
        return 0
    port = _step_port(host)
    if port is None or not _step_tls(host, port):
        return 0
    print(
        "\n[4/4] TLS completed. The tool does not log in.\n\n"
        "      Nobody has reported this yet. Please open an issue with the lines\n"
        "      above and the robot's SKU and firmware."
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Check whether a robot still answers on the local channel. "
            "Sends no commands and needs no account."
        )
    )
    parser.add_argument(
        "--ip", default=None, help="Skip discovery and use this address."
    )
    args = parser.parse_args()
    sys.exit(_run(args))


if __name__ == "__main__":
    main()
