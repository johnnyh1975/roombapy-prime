"""Read the photos a Classic robot took of obstacles. PROTOTYPE, WRITES TO THE ACCOUNT.

    roombapy-prime-obstacle-images register --help
    roombapy-prime-obstacle-images fetch --help

`register` adds a key for this computer to the account and the robot, as the app does
for a phone. It needs the local address of the robot. It cannot be undone, and without
the key file the entry is useless and harmless.

`fetch` reads one mission after that: the review, and the photos, decrypted with the
key. It prints a summary without ids, positions and times, and writes photos only to
`--save-dir`.

For robots with a camera (j7 and later).
Nobody has reported a run yet. Open is `cloudEnv`: the tool sends the value the robot
reports, or the one from `--cloud-env`.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/obstacle-images.md"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import ssl
import stat
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

import aiohttp
import aiomqtt

from roombapy_prime import obstacle_images as oi
from roombapy_prime._redact import mask_id
from roombapy_prime.account import CloudAccount
from roombapy_prime.errors import CloudError
from roombapy_prime.rest_client import RestHTTPError

from ._cli import add_account_arguments, require_blid, resolve_credentials, run_and_keep
from .capture_obstacle_review import error_message

#: How long to wait for the robot's state and its epoch answer.
LOCAL_TIMEOUT = 20.0
_EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


class LocalRobot(Protocol):
    async def cloud_env(self) -> str | None: ...

    async def epoch(self, message: dict[str, Any]) -> str: ...


class _MqttRobot:
    """The robot's local MQTT broker (TLS on 8883, BLID and robot
    password), as roombapy talks to it."""

    def __init__(self, client: aiomqtt.Client) -> None:
        self._client = client
        self._reported: dict[str, Any] = {}

    async def _until(self, done: Callable[[dict[str, Any]], bool]) -> None:
        async with asyncio.timeout(LOCAL_TIMEOUT):
            async for message in self._client.messages:
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    payload = message.payload
                    data = json.loads(payload if isinstance(payload, (bytes, str)) else b"")
                    reported = data.get("state", {}).get("reported", {})
                    if isinstance(reported, dict):
                        self._reported.update(reported)
                if done(self._reported):
                    return

    async def cloud_env(self) -> str | None:
        with contextlib.suppress(TimeoutError):
            await self._until(lambda r: "cloudEnv" in r)
        value = self._reported.get("cloudEnv")
        return value if isinstance(value, str) else None

    async def epoch(self, message: dict[str, Any]) -> str:
        self._reported.pop("epochseedencr", None)
        await self._client.publish("delta", json.dumps(message))
        try:
            await self._until(lambda r: isinstance(r.get("epochseedencr"), str))
        except TimeoutError:
            raise SystemExit(
                f"The robot did not answer getEpoch within {LOCAL_TIMEOUT:.0f} s."
            ) from None
        return str(self._reported["epochseedencr"])


@contextlib.asynccontextmanager
async def local_robot(host: str, blid: str, password: str) -> AsyncIterator[LocalRobot]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with contextlib.suppress(ssl.SSLError):
        context.set_ciphers("DEFAULT@SECLEVEL=1")
    async with contextlib.AsyncExitStack() as stack:
        try:
            client = await stack.enter_async_context(aiomqtt.Client(
                host, port=8883, username=blid, password=password, identifier=blid,
                tls_context=context, protocol=aiomqtt.ProtocolVersion.V311,
            ))
        except (aiomqtt.MqttError, OSError) as exc:
            raise SystemExit(_no_local_connection(host, exc)) from None
        await client.subscribe("#")
        yield _MqttRobot(client)


def _no_local_connection(host: str, exc: BaseException) -> str:
    """Why the robot most likely refused: it takes ONE local client.
    Home Assistant (Roomba+ or the core Roomba integration) holds that
    connection while it runs, and the iRobot app can too."""
    return (
        f"Could not connect to the robot at {host} ({type(exc).__name__}). "
        "A Classic robot takes one local connection at a time: disable the "
        "robot's entry in Home Assistant and close the iRobot app for a minute, "
        "then try again. Check the address too."
    )


def _reserve(path: Path) -> None:
    """Create the key file before anything is registered: a key that cannot be saved is
    lost, and its entry in the account stays."""
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        raise SystemExit(f"{path} exists; registering again would replace its key.") from None
    except OSError as exc:
        raise SystemExit(f"Nothing registered: {path} cannot be written ({exc.strerror}).") from None


def save_registration(path: Path, registration: oi.DeviceRegistration) -> None:
    """The key file, readable by its owner only."""
    data = {
        "app_id": registration.app_id,
        "blid": registration.blid,
        "private_key_pem": registration.private_key_pem.decode("ascii"),
        "app_certificate": registration.app_certificate,
        "registration_certificate": registration.registration_certificate,
    }
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def load_registration(path: Path) -> oi.DeviceRegistration:
    data = json.loads(path.read_text(encoding="utf-8"))
    return oi.DeviceRegistration(
        app_id=data["app_id"],
        blid=data["blid"],
        private_key_pem=data["private_key_pem"].encode("ascii"),
        app_certificate=data["app_certificate"],
        registration_certificate=data["registration_certificate"],
    )


def _refusal(exc: CloudError) -> dict[str, Any]:
    if isinstance(exc, RestHTTPError):
        return {"status": exc.status, "message": error_message(exc.raw_response)}
    return {"error": exc.reason.value if exc.reason else type(exc).__name__}


async def register(
    username: str, password: str, country_code: str, blid: str, host: str,
    key_file: Path, *,
    app_id: str | None = None,
    cloud_env: str | None = None,
    connect: Callable[..., contextlib.AbstractAsyncContextManager[LocalRobot]] = local_robot,
) -> dict[str, Any]:
    """Log in with a fresh app id, register a key for `blid`, save it."""
    _reserve(key_file)
    try:
        return await _register(
            username, password, country_code, blid, host, key_file, app_id, cloud_env, connect,
        )
    finally:
        if key_file.stat().st_size == 0:
            key_file.unlink()


async def _register(
    username: str, password: str, country_code: str, blid: str, host: str,
    key_file: Path, app_id: str | None, cloud_env: str | None,
    connect: Callable[..., contextlib.AbstractAsyncContextManager[LocalRobot]],
) -> dict[str, Any]:
    app_id = app_id or f"roombapy-prime-{uuid.uuid4().hex}"
    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(
            session, username, password, country_code, app_id=app_id,
        )
        entry = account.robots.get(blid)
        if entry is None or account.generation(blid) != "classic":
            raise SystemExit(f"Robot {mask_id(blid)} is not a Classic robot on this account.")
        if not entry.password:
            raise SystemExit("The login carries no local password for this robot.")
        async with connect(host, blid, entry.password) as robot:
            reported = await robot.cloud_env()
            env = cloud_env or reported
            if not env:
                raise SystemExit("The robot reported no cloudEnv; give it with --cloud-env.")
            try:
                registration = await oi.register_device(
                    session, account.login_result, blid,
                    app_id=app_id, fetch_epoch=robot.epoch, cloud_env=env,
                )
            except CloudError as exc:
                return {"robot": mask_id(blid), "registered": False, **_refusal(exc)}
    save_registration(key_file, registration)
    return {
        "robot": mask_id(blid),
        "sku": entry.sku,
        "registered": True,
        "cloud_env": env,
        "cloud_env_from": "--cloud-env" if cloud_env else "robot",
        "key_file": str(key_file),
    }


async def fetch(
    username: str, password: str, country_code: str, key_file: Path, mission: int, *,
    save_dir: Path | None = None,
) -> dict[str, Any]:
    """One mission's review, bundle and photos, with the registered key."""
    registration = load_registration(key_file)
    blid = registration.blid
    report: dict[str, Any] = {"robot": mask_id(blid), "mission": mission}
    async with aiohttp.ClientSession() as session:
        account = await CloudAccount.login(
            session, username, password, country_code, app_id=registration.app_id,
        )
        client = account.classic_rest()
        try:
            review = await client.get_mission_image_review(blid, mission)
            url = await client.get_mission_images_url(blid, mission)
        except CloudError as exc:
            return {**report, "review": _refusal(exc)}
        report["review"] = {
            "status": review.status().value,
            "images": len(review.images),
            "class_labels": sorted({i.class_label or "?" for i in review.images}),
            "file_types": review.file_types,
            "key_holders": len(review.key_holders),
            "this_app_id_holds_a_key": review.holds_key(registration.app_id),
        }
        if url is None:
            return {**report, "bundle": "none (404)"}
        try:
            bundle = await client.download_mission_images(url)
        except CloudError as exc:
            return {**report, "bundle": _refusal(exc)}
    files = oi.read_bundle(bundle)
    report["bundle"] = {"bytes": len(bundle), "files": len(files)}
    try:
        images = oi.decrypt_mission_images(
            files, review, registration.key(), registration.app_id
        )
    except oi.ImageBundleError as exc:
        return {**report, "decrypted": {"error": str(exc)}}
    report["decrypted"] = [
        {"class_label": i.image.class_label, "media_type": i.media_type, "bytes": len(i.data)}
        for i in images
    ]
    report["left_out"] = len(review.images) - len(images)
    if save_dir is not None:
        save_dir.mkdir(parents=True, exist_ok=True)
        for index, image in enumerate(images):
            name = f"mission{mission}_{index}{_EXTENSIONS.get(image.media_type or '', '.bin')}"
            (save_dir / name).write_bytes(image.data)
        report["saved_to"] = str(save_dir)
    return report


def _confirm(skip: bool) -> None:
    if skip:
        return
    print(
        "This registers a key for this tool on your iRobot account and robot, as a\n"
        "phone does. It cannot be undone from here; deleting the key file makes it\n"
        "useless. Type 'register' to go on: ", end="",
    )
    if input().strip() != "register":
        raise SystemExit("Nothing registered.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prototype: register an app key for obstacle photos, then read them.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register", help="Register a key (writes to the account).")
    add_account_arguments(reg)
    reg.add_argument("--host", required=True, help="The robot's local IP address.")
    reg.add_argument("--key-file", type=Path, required=True)
    reg.add_argument("--app-id", default=None)
    reg.add_argument("--cloud-env", default=None,
                     help="The environment to send; the robot's reported cloudEnv without it.")
    reg.add_argument("--yes", action="store_true", help="Skip the confirmation.")
    get = sub.add_parser("fetch", help="Read one mission's photos (read-only).")
    add_account_arguments(get)
    get.add_argument("--key-file", type=Path, required=True)
    get.add_argument("--mission", type=int, required=True)
    get.add_argument("--save-dir", type=Path, default=None,
                     help="Write the decrypted photos here; nowhere without it.")
    args = parser.parse_args()
    if args.command == "register":
        require_blid(args)
    username, password = resolve_credentials(args)

    job: Awaitable[dict[str, Any]]
    if args.command == "register":
        _confirm(args.yes)
        job = register(
            username, password, args.country_code, args.blid, args.host, args.key_file,
            app_id=args.app_id, cloud_env=args.cloud_env,
        )
    else:
        job = fetch(username, password, args.country_code, args.key_file, args.mission,
                    save_dir=args.save_dir)
    code, result = run_and_keep(job)
    if result is not None:
        print(json.dumps(result, indent=2, sort_keys=True))
    sys.exit(code)


if __name__ == "__main__":
    main()
