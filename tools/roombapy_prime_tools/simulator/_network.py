"""Leads the addresses of the simulated home to this computer, for this process only."""
from __future__ import annotations

import contextlib
import datetime
import errno
import os
import socket
import ssl
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp.connector
import aiohttp.resolver
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _name(text: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])


class Certificates:
    """A certificate authority of its own, and one certificate for all simulated names."""

    def __init__(self, hosts: Sequence[str], folder: Path) -> None:
        now = datetime.datetime.now(datetime.UTC)
        authority, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())

        def start(subject: str, public: Any) -> x509.CertificateBuilder:
            return (
                x509.CertificateBuilder().subject_name(_name(subject))
                .issuer_name(_name("Simulated home")).public_key(public)
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=7))
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                    authority.public_key()), False))

        usage = dict.fromkeys((
            "content_commitment", "key_encipherment", "data_encipherment", "key_agreement",
            "encipher_only", "decipher_only"), False)
        root = (
            start("Simulated home", authority.public_key())
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True, **usage), True)
            .sign(authority, hashes.SHA256()))
        own = (
            start(hosts[0][:60], key.public_key())
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(one) for one in hosts]), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .sign(authority, hashes.SHA256()))
        #: What a client has to trust.
        self.authority = folder / "authority.pem"
        self.authority.write_bytes(root.public_bytes(serialization.Encoding.PEM))
        both = folder / "server.pem"
        both.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption())
            + own.public_bytes(serialization.Encoding.PEM))
        self.server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.server.load_cert_chain(both)


@contextlib.contextmanager
def certificates(hosts: Sequence[str]) -> Iterator[Certificates]:
    with tempfile.TemporaryDirectory(prefix="simulated-home-") as folder:
        yield Certificates(hosts, Path(folder))


#: In the environment while a simulated home runs, for a report that somebody may send.
MARK = "ROOMBAPY_PRIME_SIMULATED"
#: Where a Classic robot listens.
_ROBOT_PORT = 8883


def _number(port: Any) -> int:
    """A port as `getaddrinfo` takes it: a number, a service or nothing."""
    text = port.decode() if isinstance(port, bytes) else port
    if isinstance(text, str) and not text.isdecimal():
        return socket.getservbyname(text)
    return int(text or 0)


@contextlib.contextmanager
def redirected(ports: Mapping[tuple[str, int], int], authority: Path) -> Iterator[None]:
    """Within it, a connection to one of these hosts and ports goes to a port of this
    computer. No real robot is reached: port 8883 of every other address is refused. No
    real cloud either, should an address get around this: only the certificates of the
    simulated home are trusted."""
    if getattr(socket.getaddrinfo, "simulated", False):
        raise RuntimeError(
            "Another simulated home is running in this process. One at a time: put all "
            "robots into one SimulatedHome")
    real = socket.getaddrinfo
    hosts = {host for host, _port in ports}

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        name = str(host.decode() if isinstance(host, bytes) else host).lower().rstrip(".")
        if name in hosts:
            # Where nobody listens: refused, as at home.
            return real("127.0.0.1", ports.get((name, _number(port)), 9), *args, **kwargs)
        if port and _number(port) == _ROBOT_PORT:
            raise ConnectionRefusedError(
                errno.ECONNREFUSED, f"{name} is no robot of the simulated home")
        return real(host, port, *args, **kwargs)

    getaddrinfo.simulated = True  # type: ignore[attr-defined]
    trusted = ssl.create_default_context(cafile=str(authority))
    with (
        patch.object(socket, "getaddrinfo", getaddrinfo),
        # With aiodns installed aiohttp asks the name server itself.
        patch.object(aiohttp.connector, "DefaultResolver", aiohttp.resolver.ThreadedResolver),
        # aiohttp makes its context when it is imported, before SSL_CERT_FILE is set here.
        patch.object(aiohttp.connector, "_SSL_CONTEXT_VERIFIED", trusted),
        patch.dict(os.environ, {"SSL_CERT_FILE": str(authority), MARK: "1"}),
    ):
        yield
