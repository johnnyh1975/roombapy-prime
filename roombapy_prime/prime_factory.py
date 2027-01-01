"""Wires a login, the MQTT and the REST client into a `PrimeRobot`."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import aiohttp

from ._deprecation import warn_deprecated
from .auth import _APP_ID, DEFAULT_REQUEST_TIMEOUT, LoginResult, login
from .mqtt_client import PrimeMqttClient, RobotChannel
from .prime_robot import PrimeRobot, Relogin
from .rest import PrimeRestClient
from .robots import Listed


async def build_prime_robot(
    session: aiohttp.ClientSession,
    username: str,
    password: str,
    country_code: str,
    blid: str | None = None,
    *,
    auto_refresh: bool = False,
    login_result: LoginResult | None = None,
    relogin: Relogin | None = None,
    mqtt_client: PrimeMqttClient | RobotChannel | None = None,
    app_id: str = _APP_ID,
    request_timeout: float | None = DEFAULT_REQUEST_TIMEOUT,
    from_classic: bool = False,
) -> PrimeRobot:
    """A robot, not connected yet. `CloudAccount.prime_robot()` calls this.

    `blid` may be left out when the account has one robot. A `login_result` saves
    the login; whether it is still fresh is the caller's business. `relogin` renews
    the login, for MQTT and for REST on HTTP 403. Without it, `auto_refresh=True`
    logs in with the given credentials, which stay in memory. `mqtt_client` is a
    connection to share. `from_classic` is for a Classic robot, whose error numbers
    mean something else.

    Raises AuthError."""
    if login_result is None:
        login_result = await login(
            session, username, password, country_code, app_id,
            request_timeout=request_timeout,
        )
    target_blid = blid or login_result.primary_blid()

    if mqtt_client is None:
        mqtt_client = PrimeMqttClient(
            token=login_result.token_for_blid(target_blid),
            endpoint=login_result.mqtt_endpoint,
            blid=target_blid,
        )

    if relogin is None and auto_refresh:

        async def _own_relogin() -> LoginResult:
            return await login(
                session, username, password, country_code, app_id,
                request_timeout=request_timeout,
            )

        relogin = _own_relogin

    return assemble_prime_robot(
        session, login_result, target_blid, mqtt_client=mqtt_client, relogin=relogin,
        request_timeout=request_timeout, from_classic=from_classic,
    )


def assemble_prime_robot(
    session: aiohttp.ClientSession, login_result: LoginResult, blid: str, *,
    mqtt_client: PrimeMqttClient | RobotChannel | None, relogin: Relogin | None,
    request_timeout: float | None, from_classic: bool = False,
    listed: Listed | None = None, open_channel: Callable[[], RobotChannel] | None = None,
) -> PrimeRobot:
    """The robot from a login. `listed` and `open_channel` as in `PrimeRobot`."""
    rest_client = PrimeRestClient(
        session=session,
        http_base_auth=login_result.http_base_auth,
        credentials=login_result.credentials,
        relogin=relogin,
        request_timeout=request_timeout,
    )

    robot = PrimeRobot(
        blid=blid,
        robot_id=getattr(login_result.robots.get(blid), "robot_id", None),
        mqtt_client=mqtt_client,
        rest_client=rest_client,
        relogin=relogin,
        irbt_topic_prefix=login_result.irbt_topic_prefix_for(blid),
        deployment=login_result.deployment,
        svc_deployment_id=getattr(
            login_result.robots.get(blid), "svc_deployment_id", None
        ),
        from_classic=from_classic,
        listed=listed or (lambda: login_result.robots),
        open_channel=open_channel,
    )
    # Renewals by REST alone notice a new topic prefix too.
    rest_client._relogin = robot._session.relogin
    return robot


class PrimeFactory:
    """Deprecated: use `CloudAccount.login()` and `account.prime_robot()`.

    Two robots of one account built here throw each other off the connection."""

    @staticmethod
    async def create_prime_robot(*args: Any, **kwargs: Any) -> PrimeRobot:
        """Deprecated; see the class docstring. Same arguments as before."""
        warn_deprecated(
            "PrimeFactory.create_prime_robot()",
            "use CloudAccount.login() and account.prime_robot() "
            "(allow_classic=True for a Classic robot on the cloud)",
        )
        return await build_prime_robot(*args, **kwargs)


