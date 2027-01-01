"""What a Classic robot has said since its connection stands."""
from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from roombapy import RoombaClient


class Heard:
    """After a lost connection roombapy still has the old state. Somebody may have changed a
    schedule in the app meanwhile, and writing back the old ones would delete it. So this
    knows which keys the robot has sent on the connection that stands now."""

    def __init__(self, client: RoombaClient) -> None:
        self.client = client
        self._keys = set(client.reported)
        #: Whether the robot has fallen silent since, and so has told everything.
        self.complete = False
        self._detach = (
            client.register_on_message_callback(self._message),
            client.register_on_connection_state_callback(self._another_connection))

    def _message(self, message: Any) -> None:
        state = message.get("state") if isinstance(message, dict) else None
        reported = state.get("reported") if isinstance(state, dict) else None
        if isinstance(reported, dict):
            self._keys |= reported.keys()

    def _another_connection(self, *_state: object) -> None:
        self._keys.clear()
        self.complete = False

    def has(self, *keys: str) -> bool:
        return self._keys.issuperset(keys)

    def reported(self) -> dict[str, Any]:
        """A copy, for roombapy changes the one it keeps."""
        return copy.deepcopy(
            {key: value for key, value in self.client.reported.items() if key in self._keys})

    def end(self) -> None:
        for detach in self._detach:
            detach()
