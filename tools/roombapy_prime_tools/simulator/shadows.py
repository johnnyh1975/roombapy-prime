"""The Device Shadow service of AWS IoT: a document for each robot and name, what was asked
for (`desired`) beside what the robot said (`reported`).

Errors and documents:
https://docs.aws.amazon.com/iot/latest/developerguide/device-shadow-error-messages.html
https://docs.aws.amazon.com/iot/latest/developerguide/device-shadow-document.html"""
from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

#: The messages of one request, in their order: the end of the topic and the document.
Answers = list[tuple[str, dict[str, Any]]]


@dataclass(frozen=True)
class ShadowLimits:
    """As documented by AWS, for one shadow."""

    document_bytes: int = 8 * 1024
    #: Levels within `desired` or `reported`. The documentation says 8 on the page of the
    #: quotas, and 6 in the text of the error.
    nesting: int = 8
    requests_per_second: int = 20
    in_flight: int = 10
    client_token_bytes: int = 64


class ShadowRefused(Exception):
    """A request ends with this code and message on `…/rejected`."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _merge(into: dict[str, Any], change: dict[str, Any]) -> None:
    """Objects are merged, everything else is replaced, null takes a key away."""
    for key, value in change.items():
        if value is None:
            into.pop(key, None)
        elif isinstance(value, dict) and isinstance(into.get(key), dict):
            _merge(into[key], value)
        else:
            into[key] = copy.deepcopy(value)


def _difference(desired: dict[str, Any], reported: dict[str, Any]) -> dict[str, Any]:
    """What was asked for and is not so yet, which AWS calls the delta."""
    delta: dict[str, Any] = {}
    for key, value in desired.items():
        said = reported.get(key)
        if isinstance(value, dict) and isinstance(said, dict):
            if below := _difference(value, said):
                delta[key] = below
        elif value != said:
            delta[key] = value
    return delta


def _stamped(value: Any, now: int) -> Any:
    if isinstance(value, dict):
        return {key: _stamped(one, now) for key, one in value.items()}
    return {"timestamp": now}


def _depth(value: Any) -> int:
    if isinstance(value, dict):
        return 1 + max(map(_depth, value.values()), default=0)
    if isinstance(value, list):
        return 1 + max(map(_depth, value), default=0)
    return 0


@dataclass
class Shadow:
    desired: dict[str, Any] = field(default_factory=dict)
    reported: dict[str, Any] = field(default_factory=dict)
    version: int = 1

    @property
    def state(self) -> dict[str, Any]:
        """The sections that hold something, with the delta."""
        sections = {
            "desired": self.desired, "reported": self.reported,
            "delta": _difference(self.desired, self.reported),
        }
        return {name: copy.deepcopy(one) for name, one in sections.items() if one}


class Shadows:
    """The documents of all robots, and what comes back for each request."""

    def __init__(self, limits: ShadowLimits | None = None) -> None:
        self.limits = limits or ShadowLimits()
        self._documents: dict[tuple[str, str | None], Shadow] = {}
        self._recent: dict[tuple[str, str | None], list[float]] = {}
        #: Called with the robot, the name and the delta after a change somebody asked for.
        self.on_delta: Callable[[str, str | None, dict[str, Any]], None] = lambda *_: None

    def document(self, thing: str, name: str | None) -> Shadow:
        """The document of a robot, made when there is none."""
        return self._documents.setdefault((thing, name), Shadow())

    def remove(self, thing: str, name: str | None) -> None:
        self._documents.pop((thing, name), None)

    def report(self, thing: str, name: str | None, reported: dict[str, Any]) -> Answers:
        """The robot says how it is. What was asked for and is so now stays in `desired`."""
        return self._update(thing, name, {"state": {"reported": reported}})

    def ask(self, thing: str, name: str | None, request: str, payload: bytes) -> Answers:
        """A `get` or an `update` of a client."""
        token = None
        try:
            body = self._body(payload, request)
            token = body.get("clientToken")
            if token is not None and len(str(token).encode()) > self.limits.client_token_bytes:
                token = None
                raise ShadowRefused(400, "Invalid clientToken")
            self._count(thing, name)
            if request == "get":
                answers = [("get/accepted", self._whole(thing, name))]
            else:
                answers = self._update(thing, name, body)
        except ShadowRefused as error:
            refusal = {"code": error.code, "message": str(error), "timestamp": int(time.time())}
            answers = [(f"{request}/rejected", refusal)]
        if token is not None:
            for _topic, document in answers:
                document["clientToken"] = token
        return answers

    def _count(self, thing: str, name: str | None) -> None:
        now = time.monotonic()
        recent = [at for at in self._recent.get((thing, name), []) if now - at < 1]
        if len(recent) >= self.limits.requests_per_second:
            raise ShadowRefused(429, "Too many requests")
        self._recent[thing, name] = [*recent, now]

    def _body(self, payload: bytes, request: str) -> dict[str, Any]:
        if not payload and request == "get":
            return {}
        try:
            body = json.loads(payload)
        except ValueError:
            raise ShadowRefused(400, "Invalid JSON") from None
        if not isinstance(body, dict):
            raise ShadowRefused(400, "Invalid JSON")
        return body

    def _whole(self, thing: str, name: str | None) -> dict[str, Any]:
        shadow = self._documents.get((thing, name))
        if shadow is None:
            raise ShadowRefused(404, f"No shadow exists with name: '{name}'" if name
                                else "Thing not found")
        now, state = int(time.time()), shadow.state
        kept = {key: value for key, value in state.items() if key != "delta"}
        return {"state": state, "metadata": _stamped(kept, now),
                "version": shadow.version, "timestamp": now}

    def _checked(self, body: dict[str, Any], shadow: Shadow) -> dict[str, dict[str, Any] | None]:
        state = body.get("state")
        if "state" not in body:
            raise ShadowRefused(400, "Missing required node: state")
        if not isinstance(state, dict):
            raise ShadowRefused(400, "State node must be an object")
        for section in ("desired", "reported"):
            if not isinstance(state.get(section, {}), dict | None):
                raise ShadowRefused(400, f"{section.capitalize()} node must be an object")
        if set(state) - {"desired", "reported"}:
            raise ShadowRefused(400, "State contains an invalid node")
        if max(map(_depth, state.values()), default=0) > self.limits.nesting:
            raise ShadowRefused(400, "JSON contains too many levels of nesting; maximum is 6")
        version = body.get("version")
        if version is not None and version != shadow.version:
            raise ShadowRefused(409, "Version conflict")
        return state

    def _update(self, thing: str, name: str | None, body: dict[str, Any]) -> Answers:
        shadow = self._documents.get((thing, name)) or Shadow(version=0)
        state = self._checked(body, shadow)
        changed = copy.deepcopy(shadow)
        for section in ("desired", "reported"):
            if section in state:
                change = state[section]
                if change is None:
                    setattr(changed, section, {})
                else:
                    _merge(getattr(changed, section), change)
        size = len(json.dumps({"desired": changed.desired, "reported": changed.reported},
                              separators=(",", ":")).encode())
        if size > self.limits.document_bytes:
            raise ShadowRefused(413, "The payload exceeds the maximum size allowed")
        now, before = int(time.time()), shadow.state
        changed.version += 1
        self._documents[thing, name] = changed
        answers: Answers = [("update/accepted", {
            "state": copy.deepcopy(state), "metadata": _stamped(state, now),
            "version": changed.version, "timestamp": now,
        })]
        delta = changed.state.get("delta", {})
        if delta and "desired" in state:
            answers.append(("update/delta", {
                "state": delta, "metadata": _stamped(delta, now),
                "version": changed.version, "timestamp": now,
            }))
            self.on_delta(thing, name, copy.deepcopy(delta))
        before.pop("delta", None)
        after = changed.state
        after.pop("delta", None)
        answers.append(("update/documents", {
            "previous": {"state": before, "version": shadow.version},
            "current": {"state": after, "version": changed.version}, "timestamp": now,
        }))
        return answers
