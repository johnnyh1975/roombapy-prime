"""Handling the errors this library raises.

The other examples show the happy path. This one shows what to do when
things fail, because the distinction that matters is not obvious from
the names: one authentication failure will never succeed on retry, and
the rest might.

    export ROOMBAPY_PRIME_USERNAME=you@example.com
    export ROOMBAPY_PRIME_PASSWORD=hunter2
    python examples/error_handling.py
"""

import asyncio
import os
import sys

from roombapy_prime import (
    AuthConnectionError,
    AuthCredentialsError,
    AuthError,
    AuthRateLimitedError,
    AuthSSLError,
    AuthTimeoutError,
    ErrorReason,
    Home,
    RestError,
    open_home,
)

ATTEMPTS = 3


async def use(home: Home) -> None:
    """What a program does with its robots. One that fails does not stop the others."""
    for report in await home.get_current_states():
        name = report.robot.name
        if report.error is not None:
            # A ShadowError: no connection, or no answer in time.
            print(f"{name} did not answer: {report.error}")
        elif report.is_online is False:
            # Normal for a robot that is switched off, not a bug. The cloud still has
            # its last state.
            print(f"{name} is offline")
        elif report.state is not None:
            print(f"{name}: {report.state.activity or 'unknown'}")

        try:
            missions = await report.robot.list_missions(limit=1)
        except RestError as err:
            # HTTP: iRobot's API is unreachable or slow. What you have read before
            # is still good.
            print(f"No history: {err}")
        else:
            print(f"Last mission: {missions[0].result if missions else 'none'}")


def may_work_later(err: AuthError) -> bool:
    return isinstance(err, (AuthTimeoutError, AuthConnectionError)) or err.reason in (
        ErrorReason.RATE_LIMITED, ErrorReason.SERVER_ERROR)


def advice(err: AuthError) -> str:
    """What to tell the user about a login that no second attempt helps."""
    if isinstance(err, AuthCredentialsError):
        # The reason decides: a locked account needs ten quiet minutes, and a new
        # password does not help.
        if err.reason is ErrorReason.ACCOUNT_LOCKED:
            return "Account locked after too many attempts: wait ten minutes."
        return "Login rejected: check the username and password."
    if isinstance(err, AuthRateLimitedError):
        # iRobot limits how many app sessions an account may have. Signing out of the
        # phone app frees one.
        return "Too many active sessions. Sign out of the iRobot app."
    if isinstance(err, AuthSSLError):
        # Something intercepts the connection, or the system's certificates are out of
        # date. Retrying hides the cause.
        return f"TLS verification failed: {err}"
    return f"The login failed: {err}"


async def main() -> int:
    username = os.environ.get("ROOMBAPY_PRIME_USERNAME")
    password = os.environ.get("ROOMBAPY_PRIME_PASSWORD")
    if not username or not password:
        print("Set ROOMBAPY_PRIME_USERNAME and ROOMBAPY_PRIME_PASSWORD.")
        return 1
    country = os.environ.get("ROOMBAPY_PRIME_COUNTRY", "US")

    for attempt in range(1, ATTEMPTS + 1):
        try:
            async with open_home(username, password, country) as home:
                await use(home)
                return 0

        # THE ONE DISTINCTION THAT MATTERS. Some logins never arrived, or the service was
        # busy; they may work a moment later. A rejected login fails again, and each
        # attempt makes a lock last longer, so it is not repeated.
        except AuthError as err:
            if not may_work_later(err):
                print(advice(err))
                return 1
            if attempt == ATTEMPTS:
                print(f"Giving up after {ATTEMPTS} attempts: {err}")
                return 1
            # The server may say how long.
            wait = err.retry_after or 2 ** attempt
            print(f"Attempt {attempt} failed ({err}); retrying in {wait}s")
            await asyncio.sleep(wait)

    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
