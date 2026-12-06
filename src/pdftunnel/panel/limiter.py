"""The sign-in limit: 5 wrong passwords from one address within 15 minutes, and that address
waits until the 15 minutes have passed. Kept in memory; a restart forgets."""

import time
from collections import deque
from collections.abc import Callable

TRIES = 5
WINDOW_SECONDS = 15 * 60.0
# A stranger must not fill the memory with addresses: past this, the oldest are forgotten
MAX_ADDRESSES = 10_000


class SignInLimit:
    def __init__(
        self,
        tries: int = TRIES,
        window: float = WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        max_addresses: int = MAX_ADDRESSES,
    ) -> None:
        self._tries = tries
        self._window = window
        self._clock = clock
        self._max_addresses = max_addresses
        self._failures: dict[str, deque[float]] = {}

    def _recent(self, address: str) -> deque[float]:
        failures = self._failures.get(address)
        if failures is None:
            return deque()
        horizon = self._clock() - self._window
        while failures and failures[0] <= horizon:
            failures.popleft()
        if not failures:
            del self._failures[address]
        return failures

    def wait_seconds(self, address: str) -> float:
        """How long this address must still wait; 0 when it may try."""
        failures = self._recent(address)
        if len(failures) < self._tries:
            return 0.0
        return max(0.0, failures[0] + self._window - self._clock())

    def failed(self, address: str) -> None:
        failures = self._recent(address)
        failures.append(self._clock())
        self._failures[address] = failures
        while len(self._failures) > self._max_addresses:
            del self._failures[next(iter(self._failures))]

    def succeeded(self, address: str) -> None:
        self._failures.pop(address, None)
