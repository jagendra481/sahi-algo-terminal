"""Central per-endpoint-group rate limiter matching Sahi v1 API budgets."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class RateLimitRule:
    """Rate limit ceilings over second, minute, and day windows."""

    per_second: int | None
    per_minute: int | None
    per_day: int | None


# Exact Sahi v1 endpoint-group budgets (docs.sahi.com/api/v1/reference/#rate-limits)
SAHI_RATE_LIMITS: Dict[str, RateLimitRule] = {
    "order_write": RateLimitRule(per_second=10, per_minute=250, per_day=10_000),
    "order_read": RateLimitRule(per_second=5, per_minute=250, per_day=10_000),
    "positions": RateLimitRule(per_second=5, per_minute=250, per_day=10_000),
    "holdings": RateLimitRule(per_second=5, per_minute=250, per_day=10_000),
    "funds": RateLimitRule(per_second=1, per_minute=None, per_day=None),
    "margins": RateLimitRule(per_second=5, per_minute=250, per_day=10_000),
    "profile": RateLimitRule(per_second=1, per_minute=None, per_day=None),
    "ltp": RateLimitRule(per_second=1, per_minute=None, per_day=None),
    "quotes": RateLimitRule(per_second=1, per_minute=None, per_day=None),
    "candles": RateLimitRule(per_second=2, per_minute=250, per_day=100_000),
    "optionchain": RateLimitRule(per_second=2, per_minute=120, per_day=20_000),
    "expiries": RateLimitRule(per_second=5, per_minute=250, per_day=10_000),
    "ws_connect": RateLimitRule(per_second=5, per_minute=250, per_day=10_000),
    "token_mint": RateLimitRule(per_second=1, per_minute=5, per_day=100),
}


class _BucketState:
    def __init__(self) -> None:
        self.sec_hits: deque[float] = deque()
        self.min_hits: deque[float] = deque()
        self.day_hits: deque[float] = deque()
        self.cooldown_until: float = 0.0
        self.lock = asyncio.Lock()


class CentralRateLimiter:
    """Async sliding-window rate limiter with Retry-After backoff coordination."""

    def __init__(self, rules: Dict[str, RateLimitRule] | None = None) -> None:
        self._rules = rules or SAHI_RATE_LIMITS
        self._buckets: Dict[str, _BucketState] = {
            name: _BucketState() for name in self._rules
        }

    def _get_bucket(self, group: str) -> tuple[RateLimitRule, _BucketState]:
        if group not in self._rules:
            raise ValueError(f"Unknown rate-limit group: {group}")
        return self._rules[group], self._buckets[group]

    @staticmethod
    def _prune(bucket: _BucketState, now: float) -> None:
        while bucket.sec_hits and now - bucket.sec_hits[0] >= 1.0:
            bucket.sec_hits.popleft()
        while bucket.min_hits and now - bucket.min_hits[0] >= 60.0:
            bucket.min_hits.popleft()
        while bucket.day_hits and now - bucket.day_hits[0] >= 86400.0:
            bucket.day_hits.popleft()

    async def acquire(self, group: str) -> None:
        """Wait until a request slot is available in the endpoint group's windows."""
        rule, bucket = self._get_bucket(group)
        async with bucket.lock:
            while True:
                now = time.monotonic()
                self._prune(bucket, now)

                wait_times: list[float] = []
                if bucket.cooldown_until > now:
                    wait_times.append(bucket.cooldown_until - now)
                if rule.per_second and len(bucket.sec_hits) >= rule.per_second:
                    wait_times.append(1.0 - (now - bucket.sec_hits[0]) + 0.01)
                if rule.per_minute and len(bucket.min_hits) >= rule.per_minute:
                    wait_times.append(60.0 - (now - bucket.min_hits[0]) + 0.02)
                if rule.per_day and len(bucket.day_hits) >= rule.per_day:
                    wait_times.append(86400.0 - (now - bucket.day_hits[0]) + 0.05)

                if not wait_times:
                    bucket.sec_hits.append(now)
                    bucket.min_hits.append(now)
                    bucket.day_hits.append(now)
                    return

                await asyncio.sleep(max(0.01, max(wait_times)))

    def notify_rate_limited(self, group: str, retry_after_seconds: float | None = None) -> None:
        """Apply server-returned Retry-After backoff to all callers of a group."""
        _, bucket = self._get_bucket(group)
        delay = retry_after_seconds if retry_after_seconds and retry_after_seconds > 0 else 2.0
        bucket.cooldown_until = max(bucket.cooldown_until, time.monotonic() + delay)

    def get_usage_snapshot(self) -> dict[str, dict[str, int | float | None]]:
        """Return current per-group window counts for observability."""
        now = time.monotonic()
        snapshot: dict[str, dict[str, int | float | None]] = {}
        for name, rule in self._rules.items():
            bucket = self._buckets[name]
            self._prune(bucket, now)
            snapshot[name] = {
                "sec_used": len(bucket.sec_hits),
                "sec_limit": rule.per_second,
                "min_used": len(bucket.min_hits),
                "min_limit": rule.per_minute,
                "day_used": len(bucket.day_hits),
                "day_limit": rule.per_day,
                "cooldown_remaining_s": round(max(0.0, bucket.cooldown_until - now), 2),
            }
        return snapshot
