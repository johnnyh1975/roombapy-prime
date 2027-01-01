"""The MQTT topics of a Prime robot.
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/connection.md#topics
"""
from __future__ import annotations


def shadow_base(blid: str, named: str | None) -> str:
    """The start of a shadow's topics; `named=None` is the unnamed shadow."""
    if named:
        return f"$aws/things/{blid}/shadow/name/{named}"
    return f"$aws/things/{blid}/shadow"


def livemap(prefix: str, blid: str) -> str:
    return f"{prefix}/things/{blid}/livemap/update"


def command(prefix: str, blid: str) -> str:
    return f"{prefix}/things/{blid}/cmd"


def mission_timeline(prefix: str, blid: str, direction: str) -> str:
    return f"{prefix}/things/{blid}/mission/timeline/{direction}"


def dock_report(prefix: str, blid: str, kind: str | None) -> str:
    return f"{prefix}/things/{blid}/dock/{kind or '+'}/report"


def rejected_report(prefix: str, blid: str) -> str:
    return f"{prefix}/things/{blid}/rejected/report"
