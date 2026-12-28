"""Retry policy with bounded jittered exponential backoff and circuit breaker."""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")


class CircuitBreakerOpenError(RuntimeError):
    """Raised when a dependency circuit breaker is open and calls fail fast."""


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Bounded retry policy with exponential backoff and full jitter."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.05
    max_delay_seconds: float = 2.0
    retryable_exceptions: tuple[type[Exception], ...] = (OSError, TimeoutError)

    async def execute(self, fn: Callable[[], Awaitable[T]]) -> T:
        """Execute an async operation with bounded retries on configured transient errors."""
        last_exc: Exception | None = None
        for attempt in range(1, max(1, self.max_attempts) + 1):
            try:
                return await fn()
            except self.retryable_exceptions as exc:
                last_exc = exc
                if attempt >= self.max_attempts:
                    raise
                ceiling = min(
                    self.max_delay_seconds,
                    self.base_delay_seconds * (2 ** (attempt - 1)),
                )
                delay = random.uniform(0.0, ceiling)  # noqa: S311
                await asyncio.sleep(delay)
        assert last_exc is not None
        raise last_exc


class CircuitBreaker:
    """Simple consecutive-failure circuit breaker for external backing services."""

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        recovery_timeout_seconds: float = 30.0,
    ) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._recovery_timeout_seconds = recovery_timeout_seconds
        self._failures = 0
        self._opened_at: float | None = None

    @property
    def state(self) -> str:
        """Return current circuit state (`closed`, `open`, or `half_open`)."""
        if self._opened_at is None:
            return "closed"
        elapsed = time.monotonic() - self._opened_at
        if elapsed >= self._recovery_timeout_seconds:
            return "half_open"
        return "open"

    async def call(self, fn: Callable[[], Awaitable[T]]) -> T:
        """Run an async call guarded by the circuit breaker."""
        if self.state == "open":
            raise CircuitBreakerOpenError("Circuit breaker is open for dependency.")
        try:
            result = await fn()
        except Exception:
            self._failures += 1
            if self._failures >= self._failure_threshold:
                self._opened_at = time.monotonic()
            raise
        self._failures = 0
        self._opened_at = None
        return result
