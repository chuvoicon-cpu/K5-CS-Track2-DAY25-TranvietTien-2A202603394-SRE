"""Reliability hooks for the Day 25 gateway."""
from __future__ import annotations

import random
import threading
import time

CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 2,
    "request_timeout_s": 0.70,
    "max_inflight": 12,
    "tenant_rate_per_s": 9.0,
    "tenant_burst": 14,
    "breaker_failure_threshold": 3,
    "breaker_reset_s": 2.0,
}

BACKOFF_BASE_S = 0.05
BACKOFF_CAP_S = 0.20


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Return capped full-jitter backoff with a bounded Retry-After floor."""
    exponent = min(max(attempt - 1, 0), 2)
    ceiling = min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2 ** exponent)
    delay = rng.uniform(0.0, ceiling)
    return min(BACKOFF_CAP_S, max(delay, retry_after_s or 0.0))


def is_retryable(status: int) -> bool:
    """The mock advertises at least 1 s on 429, past the 800 ms TTFT SLO."""
    return status in (502, 503, 504)


class CircuitBreaker:
    """Allow one half-open probe and ignore results from older admissions."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self._failures = 0
        self._retry_at = 0.0
        self._generation = 0
        self._admission = threading.local()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self.state == "half-open":
                return False
            if self.state == "open":
                if now() < self._retry_at:
                    return False
                self.state = "half-open"
            self._admission.generation = self._generation
            return True

    def record(self, success: bool) -> None:
        with self._lock:
            if getattr(self._admission, "generation", None) != self._generation:
                return
            if success:
                self._failures = 0
                if self.state == "half-open":
                    self.state = "closed"
                    self._generation += 1
                return
            self._failures += 1
            if self.state == "half-open" or self._failures >= self.failure_threshold:
                self.state = "open"
                self._retry_at = now() + self.reset_s
                self._generation += 1


class TokenBucket:
    """Refill and deduct under the same lock for each tenant."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self._tokens = float(burst)
        self._updated_at = now()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            current = now()
            self._tokens = min(self.burst, self._tokens + (current - self._updated_at) * self.rate_per_s)
            self._updated_at = current
            if self._tokens < 1.0:
                return False
            self._tokens -= 1.0
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Bound queue depth using the gateway's in-flight snapshot."""
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
