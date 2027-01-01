"""Ending a run that has something to put right first: Ctrl+C, a closed terminal, a kill.

Python ends a program with the second Ctrl+C, and with the first SIGTERM, whatever it is
just doing. That would leave a setting changed or a robot driving.
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import os
import signal
import sys
import threading
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from contextvars import ContextVar
from typing import Any, ParamSpec, TypeVar

_P = ParamSpec("_P")
_T = TypeVar("_T")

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
        # A Windows console in cp1252 has not every letter, and that is no stream that is gone.
        with contextlib.suppress(AttributeError, OSError, ValueError):
            stream.reconfigure(errors="replace")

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

    @property
    def stopping(self) -> bool:
        return self._asked > 0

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
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)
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


#: The one that listens to the signals of this run.
_current: ContextVar[Stopper | None] = ContextVar("stopper", default=None)


def stoppable(run: Callable[_P, Awaitable[_T]]) -> Callable[_P, Coroutine[Any, Any, _T]]:
    """For the run of a tool that puts something right at its end, with `finish()`: no
    signal ends it before that, and no output that is gone."""
    @functools.wraps(run)
    async def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        for name in ("stdout", "stderr"):
            if not isinstance(getattr(sys, name), Screen):
                setattr(sys, name, Screen(getattr(sys, name)))
        with Stopper().listening():
            return await run(*args, **kwargs)
    return wrapped


def is_stopping() -> bool:
    """Whether the run is being stopped. What has to be put right is still done then, and
    nothing new is begun."""
    return (stopper := _current.get()) is not None and stopper.stopping


async def finish(work: Awaitable[_T], note: str) -> _T:
    """The result of `work`, waited for also while the run is being stopped. The caller then
    goes on with what has to be put right; questions are not asked any more."""
    done: list[_T] = []
    failed: list[Exception] = []

    async def kept() -> None:
        try:
            done.append(await work)
        except Exception as err:  # noqa: BLE001 - raised below, where a stop would hide it
            failed.append(err)

    try:
        await (_current.get() or Stopper()).finish(kept(), note)
    except asyncio.CancelledError:
        if not done and not failed:
            raise
        if (this := asyncio.current_task()) is not None:
            this.uncancel()
    if failed:
        raise failed[0]
    return done[0]


async def _stay_awake() -> None:
    """On Windows a signal does not wake the loop."""
    while True:
        await asyncio.sleep(0.5)


#: Questions whose thread still waits for the keyboard.
_waiting: set[asyncio.Future[str | None]] = set()


async def ask(question: str) -> str | None:
    """What the person types, None without a keyboard. In a thread: a robot drops a
    connection that is silent while somebody thinks. A run that is being stopped asks
    nothing."""
    if (stopper := _current.get()) is not None and stopper.stopping:
        raise asyncio.CancelledError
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
        except (EOFError, OSError, ValueError, RuntimeError):  # The last one without a stdin.
            text = None
        with contextlib.suppress(RuntimeError):  # The run has ended meanwhile.
            loop.call_soon_threadsafe(arrived, text)

    threading.Thread(target=read, daemon=True).start()
    return await answer


async def yes(question: str) -> bool:
    """Only y, yes, j and ja are a yes; Enter is a no."""
    return (await ask(f"{question} [y/N] ") or "").lower() in ("j", "ja", "y", "yes")


def let_go(code: int = 0) -> None:
    """At the end of a program: a thread that still waits for the keyboard would keep it."""
    sys.stdout.flush()
    sys.stderr.flush()
    if _waiting:
        os._exit(code)


def leave(code: int) -> None:
    """Ends the program."""
    let_go(code)
    raise SystemExit(code)
