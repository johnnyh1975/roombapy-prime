"""Ending a run that has something to put right first: Ctrl+C, a closed terminal, a kill.

Python ends a program with the second Ctrl+C, and with the first SIGTERM, whatever it is
just doing. That would leave a setting changed or a robot driving.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys
import threading
from collections.abc import Callable, Coroutine, Iterator
from typing import Any

#: So often Ctrl+C has to come again to end the run without what is still to be done.
GIVE_UP = 3
#: When something that has to be done first is mentioned, and how often again.
FIRST_WORD = 5.0
NEXT_WORD = 30.0
#: Windows has SIGBREAK for a closed window, and no SIGHUP.
_SIGNALS = ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK")


class Screen:
    """Standard output that never fails. `| tee` ends with the same Ctrl+C, and a closed
    terminal is gone too: every print would then end what is still to be done."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream

    def _safely(self, work: Callable[[], Any]) -> Any:
        try:
            return work()
        except (OSError, ValueError):
            with contextlib.suppress(OSError, ValueError):
                # For what is still buffered, which Python writes at its end.
                os.dup2(os.open(os.devnull, os.O_WRONLY), self._stream.fileno())
            self._stream = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
            return None

    def write(self, text: str) -> int:
        self._safely(lambda: self._stream.write(text))
        return len(text)

    def flush(self) -> None:
        self._safely(lambda: self._stream.flush())

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


class Stopper:
    """Cancels the run once; after that it only says what is still being done."""

    def __init__(self) -> None:
        self._asked = 0
        self._note = ""
        self._giving_up = False

    @contextlib.contextmanager
    def listening(self) -> Iterator[None]:
        """Takes the signals over, for the task that calls this in the main thread."""
        loop, task = asyncio.get_running_loop(), asyncio.current_task()
        assert task is not None

        def told(_number: int, _frame: object) -> None:
            loop.call_soon_threadsafe(self.stop, task)

        before = {}
        for number in (getattr(signal, name) for name in _SIGNALS if hasattr(signal, name)):
            # Ignored from outside: started with nohup.
            if signal.getsignal(number) is not signal.SIG_IGN:
                before[number] = signal.signal(number, told)
        awake = asyncio.ensure_future(_stay_awake()) if sys.platform == "win32" else None
        try:
            yield
        finally:
            if awake is not None:
                awake.cancel()
            for number, handler in before.items():
                signal.signal(number, handler)

    def stop(self, task: asyncio.Task[Any]) -> None:
        """What a signal does."""
        self._asked += 1
        left = GIVE_UP + 1 - self._asked
        if self._asked == 1:
            task.cancel()
            print(f"\nStopping. {self._note}")
        elif left > 0:
            print(f"\n{self._note or 'Ending.'} To end without that, press Ctrl+C {left} times more.")
        else:
            self._giving_up = True
            task.cancel()

    async def finish(self, work: Coroutine[Any, Any, None], note: str) -> None:
        """Does this to its end, also when the run is being stopped, and only then stops.
        When it takes long, it says so: a silent window gets closed."""
        outer, self._note = self._note, note
        if self._asked:
            print(note)
        task, stopped, patience = asyncio.ensure_future(work), False, FIRST_WORD
        try:
            while not task.done():
                try:
                    if not (await asyncio.wait({task}, timeout=patience))[0]:
                        print(f"  ... {note} Please leave this window open.")
                        patience = NEXT_WORD
                except asyncio.CancelledError:
                    stopped = True
                    if self._giving_up:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                        raise
        finally:
            self._note = outer
        if stopped:
            raise asyncio.CancelledError
        task.result()


async def _stay_awake() -> None:
    """On Windows a signal does not wake the loop."""
    while True:
        await asyncio.sleep(0.5)


#: Questions whose thread still waits for the keyboard.
_waiting: set[asyncio.Future[str | None]] = set()


async def ask(question: str) -> str | None:
    """What the person types, None without a keyboard. In a thread: a robot drops a
    connection that is silent while somebody thinks."""
    loop = asyncio.get_running_loop()
    answer: asyncio.Future[str | None] = loop.create_future()
    _waiting.add(answer)

    def arrived(text: str | None) -> None:
        _waiting.discard(answer)
        if not answer.done():
            answer.set_result(text)

    def read() -> None:
        try:
            text: str | None = input(question).strip()
        except (EOFError, OSError, ValueError):
            text = None
        with contextlib.suppress(RuntimeError):  # The run has ended meanwhile.
            loop.call_soon_threadsafe(arrived, text)

    threading.Thread(target=read, daemon=True).start()
    return await answer


async def yes(question: str) -> bool:
    """Only y, yes, j and ja are a yes; Enter is a no."""
    return (await ask(f"{question} [y/N] ") or "").lower() in ("j", "ja", "y", "yes")


def leave(code: int) -> None:
    """Ends the program. A thread that still waits for the keyboard would keep it."""
    sys.stdout.flush()
    sys.stderr.flush()
    if _waiting:
        os._exit(code)
    raise SystemExit(code)
