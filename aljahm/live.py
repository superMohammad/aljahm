"""Per-run controls another thread may change while the run works: the attempt limit, retry guidance, and a mailbox."""

import threading
import time
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class UserMessage:
    """One message the person sent to a running job: free text and any files they attached under /work."""

    text: str
    files: tuple[str, ...]
    at: float


class Mailbox:
    """Messages the person sends to a running job. The HTTP thread pushes; the run drains once per turn.

    Delivery is exactly-once and in order: drain() removes and returns everything pending in one atomic step,
    so a message is never dropped and never seen twice.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: deque[UserMessage] = deque()

    def push(self, text: str, files: tuple[str, ...]) -> UserMessage:
        message = UserMessage(text=text, files=files, at=time.time())
        with self._lock:
            self._pending.append(message)
        return message

    def drain(self) -> tuple[UserMessage, ...]:
        with self._lock:
            drained = tuple(self._pending)
            self._pending.clear()
        return drained

    @property
    def pending(self) -> int:
        with self._lock:
            return len(self._pending)


class RunControls:
    """Settings of a running job that the API can change mid-run, read by the run at each turn boundary.

    Like cancel.Budget, a change takes effect at the next turn, not instantly. max_attempts starts from the
    run's spec; retry_guidance starts empty and is appended verbatim to the retry prompt when set.
    """

    def __init__(self, max_attempts: int, retry_guidance: str) -> None:
        self._lock = threading.Lock()
        self._max_attempts = max_attempts
        self._retry_guidance = retry_guidance
        self.mailbox = Mailbox()

    @property
    def max_attempts(self) -> int:
        with self._lock:
            return self._max_attempts

    def set_max_attempts(self, max_attempts: int) -> None:
        with self._lock:
            self._max_attempts = max_attempts

    @property
    def retry_guidance(self) -> str:
        with self._lock:
            return self._retry_guidance

    def set_retry_guidance(self, retry_guidance: str) -> None:
        with self._lock:
            self._retry_guidance = retry_guidance
