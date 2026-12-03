"""Multi-timeframe live OHLCV candle aggregator with historical warm-up."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from app.broker.base import BrokerAdapter, BrokerError, CandleDTO, CandleSize, TickDTO
from app.services.auth_service import AuthService
from app.services.event_bus import EventBus

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

Timeframe = Literal["1s", "1m", "3m", "5m", "15m", "30m", "1h", "1d"]

INTERVAL_MS: dict[Timeframe, int] = {
    "1s": 1_000,
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "1d": 86_400_000,
}

# Market opens at 09:15 IST = 03:45 UTC; offset aligns intraday bars to 09:15 IST
_IST_SESSION_ANCHOR_OFFSET_MS = (3 * 3600 + 45 * 60) * 1000


def align_bucket_ms(ts_ms: int, timeframe: Timeframe) -> int:
    """Align epoch ms to IST market-open bar boundaries."""
    interval = INTERVAL_MS[timeframe]
    if timeframe == "1d":
        dt_ist = datetime.fromtimestamp(ts_ms / 1000.0, tz=IST)
        midnight_ist = datetime(dt_ist.year, dt_ist.month, dt_ist.day, 0, 0, 0, tzinfo=IST)
        return int(midnight_ist.timestamp() * 1000)
    if timeframe == "1s":
        return (ts_ms // 1000) * 1000
    shifted = ts_ms - _IST_SESSION_ANCHOR_OFFSET_MS
    return ((shifted // interval) * interval) + _IST_SESSION_ANCHOR_OFFSET_MS


class CandleService:
    """Aggregates live ticks into OHLCV bars and warms history via Sahi REST API."""

    def __init__(
        self,
        broker: BrokerAdapter,
        auth_service: AuthService,
        bus: EventBus,
        *,
        max_bars: int = 2000,
    ) -> None:
        self._broker = broker
        self._auth = auth_service
        self._bus = bus
        self._max_bars = max_bars
        # (instrument_id, timeframe) -> deque[CandleDTO]
        self._series: dict[tuple[int, Timeframe], deque[CandleDTO]] = defaultdict(
            lambda: deque(maxlen=self._max_bars)
        )
        self._last_day_volume: dict[int, int] = {}

    def on_tick(self, tick: TickDTO) -> None:
        """Fold an incoming live tick into all active timeframe buckets."""
        if tick.last_trade_price <= 0:
            return
        ts_ms = tick.last_trade_time or int(time.time() * 1000)
        price = tick.last_trade_price

        prev_vol = self._last_day_volume.get(tick.instrument_id)
        if tick.volume_today > 0 and prev_vol is not None and tick.volume_today >= prev_vol:
            vol_delta = tick.volume_today - prev_vol
        else:
            vol_delta = tick.last_trade_qty
        if tick.volume_today > 0:
            self._last_day_volume[tick.instrument_id] = tick.volume_today

        oi = int(tick.open_interest or 0)

        for tf in INTERVAL_MS:
            key = (tick.instrument_id, tf)
            series = self._series[key]
            bucket_ts = align_bucket_ms(ts_ms, tf)

            if series and series[-1].timestamp == bucket_ts:
                bar = series[-1]
                bar.high = max(bar.high, price)
                bar.low = min(bar.low, price)
                bar.close = price
                bar.volume += vol_delta
                if oi:
                    bar.open_interest = oi
            else:
                if series and series[-1].timestamp > bucket_ts:
                    continue  # ignore out-of-order stale tick
                bar = CandleDTO(
                    timestamp=bucket_ts,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=vol_delta,
                    open_interest=oi,
                )
                series.append(bar)

            self._bus.publish(
                "candle_update",
                {
                    "instrument_id": tick.instrument_id,
                    "timeframe": tf,
                    "candle": bar.model_dump(),
                },
            )

    def get_cached_candles(self, instrument_id: int, timeframe: Timeframe) -> list[CandleDTO]:
        return list(self._series.get((instrument_id, timeframe), ()))

    async def get_candles(
        self,
        instrument_id: int,
        timeframe: Timeframe,
        *,
        days: int = 5,
        oi: bool = False,
    ) -> list[CandleDTO]:
        """Return historical + live-stitched candles for an instrument and timeframe."""
        key = (instrument_id, timeframe)
        cached = self._series.get(key)

        if timeframe != "1s" and self._auth.is_authenticated and (not cached or len(cached) < 50):
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            from_ms = now_ms - max(1, days) * 86_400_000
            size: CandleSize = timeframe  # type: ignore[assignment]
            try:
                hist = await self._broker.get_candles(
                    instrument_id,
                    size,
                    from_ms,
                    now_ms,
                    include_partial=False,
                    oi=oi,
                )
                if hist:
                    target = self._series[key]
                    existing_tail = [c for c in target if c.timestamp > hist[-1].timestamp]
                    target.clear()
                    target.extend(hist[-self._max_bars :])
                    target.extend(existing_tail)
            except BrokerError as exc:
                logger.warning("Historical candle fetch failed for %s (%s): %s", instrument_id, timeframe, exc.message)

        return list(self._series[key])
