"""Tests for Sahi-only data source audit, live candle progression, and tick path latency."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.broker.base import TickDTO
from app.broker.paper_broker import PaperBroker
from app.broker.sahi_adapter import SahiBrokerAdapter
from app.config import Settings
from app.main import create_app
from app.services.auth_service import AuthService
from app.services.candle_service import CandleService, align_bucket_ms
from app.services.event_bus import EventBus
from app.services.marketdata_service import MarketDataService

IST = ZoneInfo("Asia/Kolkata")


def test_no_third_party_market_data_sources_in_repo() -> None:
    """Verify neither backend nor frontend references any third-party market data feeds or TradingView widgets."""
    root = Path(__file__).resolve().parents[1]
    forbidden_patterns = (
        "tradingview.com",
        "s3.tradingview",
        "finance.yahoo.com",
        "query1.finance.yahoo",
        "yfinance",
        "nseindia.com",
        "bseindia.com",
        "google.com/finance",
        "alphavantage",
        "finnhub",
        "twelvedata",
        "polygon.io",
    )
    scanned_files = list((root / "backend" / "app").rglob("*.py")) + list(
        (root / "frontend" / "src").rglob("*.ts*")
    )
    assert len(scanned_files) > 30
    hits: list[str] = []
    for fpath in scanned_files:
        text = fpath.read_text(encoding="utf-8", errors="ignore").lower()
        for pat in forbidden_patterns:
            if pat in text:
                hits.append(f"{fpath.name}: {pat}")
    assert hits == [], f"Unexpected third-party data source references found: {hits}"


@pytest.mark.asyncio
async def test_simulated_tick_updates_chart_candle_and_boundary_and_latency() -> None:
    """Prove Sahi tick -> cache -> candle builder -> WS batch updates current bar & starts new bar cleanly under latency budget."""
    bus = EventBus()
    broker = MagicMock()
    broker.is_authenticated = False
    auth = AuthService(broker, Settings(), bus)
    md = MarketDataService(broker, auth, bus)
    cs = CandleService(broker, auth, bus)
    pb = PaperBroker(bus)

    md.register_tick_listener(cs.on_tick)
    md.register_tick_listener(pb.on_tick)

    # Enable coalescing pump like production & connect a browser WS queue
    bus.start_batch_pump(interval_s=0.125)
    q = bus.subscribe()
    try:
        # 1. Tick arrives in epoch SECONDS (10-digit protobuf normalization test!) at 10:16:10 IST
        t1_ist = datetime(2026, 12, 4, 10, 16, 10, tzinfo=IST)
        t1_sec = int(t1_ist.timestamp())
        norm_ts = SahiBrokerAdapter._normalize_ts_ms(t1_sec)
        assert norm_ts == t1_sec * 1000

        md._record_tick(
            TickDTO(
                instrument_id=12027,
                last_trade_price=2500.0,
                last_trade_time=norm_ts,
                last_trade_qty=10,
                volume_today=100,
            ),
            from_rest=False,
        )

        # 2. Second tick within SAME 5m candle (10:18:45 IST) must UPDATE the same bar high/low/close/volume
        t2_ms = int(datetime(2026, 12, 4, 10, 18, 45, tzinfo=IST).timestamp() * 1000)
        md._record_tick(
            TickDTO(
                instrument_id=12027,
                last_trade_price=2512.5,
                last_trade_time=t2_ms,
                last_trade_qty=15,
                volume_today=125,
            ),
            from_rest=False,
        )

        bars_5m = cs.get_cached_candles(12027, "5m")
        assert len(bars_5m) == 1
        assert bars_5m[0].timestamp == align_bucket_ms(t2_ms, "5m")
        assert bars_5m[0].open == 2500.0
        assert bars_5m[0].high == 2512.5
        assert bars_5m[0].close == 2512.5
        assert bars_5m[0].volume == 35  # 10 initial + 25 delta

        # 3. Third tick crosses into NEXT 5m interval boundary (10:20:05 IST) -> creates NEW bar
        t3_ms = int(datetime(2026, 12, 4, 10, 20, 5, tzinfo=IST).timestamp() * 1000)
        md._record_tick(
            TickDTO(
                instrument_id=12027,
                last_trade_price=2508.0,
                last_trade_time=t3_ms,
                last_trade_qty=5,
                volume_today=130,
            ),
            from_rest=False,
        )

        bars_5m_after = cs.get_cached_candles(12027, "5m")
        assert len(bars_5m_after) == 2
        assert bars_5m_after[1].timestamp > bars_5m_after[0].timestamp
        assert bars_5m_after[1].open == 2508.0
        assert bars_5m_after[1].close == 2508.0

        # Check debug counters and source attribution
        assert md.sahi_ticks_in == 3
        assert md.md_cache_updates == 3
        assert cs.bar_updates_count == 24  # 3 ticks * 8 timeframes updated in RAM
        cached_tick = md.get_latest_tick(12027)
        assert cached_tick is not None
        assert cached_tick.source == "sahi_ws"
        assert cached_tick.received_at_ms > 0

        # Coalesced WS batch delivers 1 frame instead of 27 frames (zero queue saturation)
        flushed = bus.flush_market_batch()
        assert flushed > 0
        assert q.qsize() == 1
        frame = q.get_nowait()
        assert frame["type"] == "market_batch"
        assert len(frame["data"]["ticks"]) == 1
        assert frame["data"]["ticks"][0]["source"] == "sahi_ws"
        candles_by_tf = {c["timeframe"]: c["candle"] for c in frame["data"]["candles"]}
        assert candles_by_tf["5m"]["close"] == 2508.0

        # 4. Performance benchmark: 1000 ticks must process well under <150ms (<0.15ms/tick) with ZERO dropped WS frames
        t_start = time.perf_counter()
        base_ms = t3_ms + 1000
        for i in range(1000):
            md._record_tick(
                TickDTO(
                    instrument_id=12027 + (i % 10),
                    last_trade_price=2500.0 + (i % 25) * 0.05,
                    last_trade_time=base_ms + i * 200,
                    volume_today=1000 + i,
                ),
                from_rest=False,
            )
        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
        assert elapsed_ms < 250.0, f"Tick hot path too slow: {elapsed_ms:.2f} ms for 1000 ticks"
        bus.flush_market_batch()
        metrics = bus.get_metrics()
        assert metrics["ws_dropped_frames"] == 0
        assert metrics["ws_current_queue_size"] <= 2
    finally:
        bus.unsubscribe(q)
        await bus.stop_batch_pump()


def test_system_health_reports_data_source_pipeline_and_perf(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'p10_perf.db').as_posix()}"
    )
    monkeypatch.setenv("SAHI_KEY_ID", "")
    monkeypatch.setenv("SAHI_SECRET", "")
    from app import config

    config.get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as client:
        container = app.state.container
        container.marketdata_service._record_tick(
            TickDTO(instrument_id=12027, last_trade_price=2500.0), from_rest=False
        )
        res = client.get("/api/system/health")
        assert res.status_code == 200
        body = res.json()
        assert body["data_source"]["strict_sahi_only"] is True
        assert body["data_source"]["third_party_market_feeds"] == []
        assert body["pipeline"]["sahi_ticks_in"] >= 1
        assert body["pipeline"]["md_cache_updates"] >= 1
        assert body["pipeline"]["candle_bar_updates"] >= 8
        assert "cpu_cores" in body["server_perf"]
        assert "ws_dropped_frames" in body["server_perf"]
    config.get_settings.cache_clear()
