"""FastAPI application entrypoint and lifecycle orchestrator."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    account,
    ai_analyst as ai_analyst_api,
    auth,
    backtest,
    charts as charts_api,
    marketdata,
    options as options_api,
    orders,
    portfolio,
    reports,
    risk,
    settings as settings_api,
    strategies,
    system as system_api,
    ws_relay,
)
from app.api.deps import AppContainer
from app.broker.paper_broker import PaperBroker
from app.broker.rate_limiter import CentralRateLimiter
from app.broker.sahi_adapter import SahiBrokerAdapter
from app.config import get_settings
from app.logging_config import register_masked_secrets, setup_logging
from app.models.database import create_all_tables, dispose_db, init_db_engine
from app.risk.engine import RiskEngine
from app.services.ai_analyst_service import AiAnalystService
from app.services.alert_service import AlertService
from app.services.approval_service import ApprovalService
from app.services.auth_service import IST, AuthService
from app.services.candle_service import CandleService
from app.services.event_bus import EventBus
from app.services.instrument_service import InstrumentService
from app.services.marketdata_service import MarketDataService
from app.services.multichart_service import MultiChartService
from app.services.options_service import OptionsService
from app.services.order_manager import OrderManager
from app.services.portfolio_service import PortfolioService
from app.services.protective_orders import ProtectiveOrderManager
from app.services.reconciliation_service import ReconciliationService
from app.services.report_service import ReportService
from app.strategy_engine.runner import StrategyRunner

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_dir, settings.log_level)
    register_masked_secrets(
        [
            settings.sahi_secret,
            settings.sahi_totp_secret,
            settings.telegram_bot_token,
            settings.smtp_password,
        ]
    )

    init_db_engine(settings.database_url)
    await create_all_tables()

    rate_limiter = CentralRateLimiter()
    broker = SahiBrokerAdapter(
        rate_limiter=rate_limiter,
        token_cache_path=settings.token_cache_path,
        use_os_keychain=settings.use_os_keychain,
        scrip_master_url=settings.sahi_scrip_master_url,
    )
    event_bus = EventBus()
    paper_broker = PaperBroker(event_bus)
    auth_service = AuthService(broker, settings, event_bus, live_locked_by_default=True)
    instrument_service = InstrumentService(settings.sahi_scrip_master_url, event_bus)
    marketdata_service = MarketDataService(
        broker,
        auth_service,
        event_bus,
        stale_seconds=settings.feed_stale_seconds,
    )
    candle_service = CandleService(broker, auth_service, event_bus)
    order_manager = OrderManager(
        broker, paper_broker, auth_service, instrument_service, marketdata_service, event_bus
    )
    portfolio_service = PortfolioService(
        broker, paper_broker, auth_service, marketdata_service, instrument_service, event_bus
    )
    options_service = OptionsService(
        broker, auth_service, marketdata_service, order_manager, event_bus
    )
    strategy_runner = StrategyRunner(candle_service, order_manager, event_bus, options_service=options_service)
    risk_engine = RiskEngine(settings, auth_service, marketdata_service, event_bus)
    alert_service = AlertService(settings, event_bus)
    approval_service = ApprovalService(
        order_manager=order_manager,
        auth_service=auth_service,
        marketdata_service=marketdata_service,
        risk_engine=risk_engine,
        alert_service=alert_service,
        bus=event_bus,
        default_mode="APPROVE",
    )
    protective_manager = ProtectiveOrderManager(
        broker,
        paper_broker,
        auth_service,
        instrument_service,
        marketdata_service,
        alert_service,
        event_bus,
    )
    ai_analyst = AiAnalystService(
        settings=settings,
        candle_service=candle_service,
        marketdata_service=marketdata_service,
        instrument_service=instrument_service,
        order_manager=order_manager,
        approval_service=approval_service,
        portfolio_service=portfolio_service,
        protective_manager=protective_manager,
        options_service=options_service,
        bus=event_bus,
    )
    multichart_service = MultiChartService(marketdata_service, alert_service, event_bus)
    report_service = ReportService()
    reconciliation_service = ReconciliationService(
        auth_service, portfolio_service, strategy_runner, alert_service, event_bus
    )

    # Wire cross-service risk, protective SL/OCO & alert callbacks
    setattr(portfolio_service, "_cancel_order_cb", order_manager.cancel_order)
    order_manager.attach_risk_and_alerts(risk_engine, alert_service)
    order_manager.attach_protective_manager(protective_manager)
    strategy_runner.attach_protective_manager(protective_manager)
    strategy_runner.attach_risk_engine(risk_engine)
    strategy_runner.attach_approval_service(approval_service)
    strategy_runner.attach_ai_analyst(ai_analyst)
    protective_manager.attach_callbacks(
        portfolio_service=portfolio_service,
        strategy_sync_cb=strategy_runner.sync_bracket_exit,
    )
    reconciliation_service.attach_protective_manager(protective_manager)
    risk_engine.attach_callbacks(
        alert_service=alert_service,
        portfolio_provider=portfolio_service,
        strategy_stopper=strategy_runner.stop_all_strategies,
    )

    def _on_tick_protective(tick: Any) -> None:
        if not protective_manager._brackets:
            return
        try:
            task = asyncio.create_task(protective_manager.on_tick(tick))
            task.add_done_callback(
                lambda t: logger.warning("Protective trailing tick error: %s", t.exception())
                if not t.cancelled() and t.exception() is not None
                else None
            )
        except RuntimeError:
            pass

    # Wire live ticks to CandleService, PaperBroker, MultiChart alerts & StrategyRunner
    def _on_tick_strategy(tick: Any) -> None:
        if strategy_runner.active_count <= 0:
            return
        try:
            task = asyncio.create_task(strategy_runner.on_tick(tick))
            task.add_done_callback(
                lambda t: logger.warning("Strategy tick hook error: %s", t.exception())
                if not t.cancelled() and t.exception() is not None
                else None
            )
        except RuntimeError:
            pass

    def _on_tick_ai_eval(tick: Any) -> None:
        if not ai_analyst._latest_by_symbol:
            return
        try:
            task = asyncio.create_task(ai_analyst.evaluate_tick_outcomes(tick))
            task.add_done_callback(
                lambda t: logger.warning("AI outcome eval error: %s", t.exception())
                if not t.cancelled() and t.exception() is not None
                else None
            )
        except RuntimeError:
            pass

    marketdata_service.register_tick_listener(candle_service.on_tick)
    marketdata_service.register_tick_listener(paper_broker.on_tick)
    marketdata_service.register_tick_listener(_on_tick_protective)
    marketdata_service.register_tick_listener(_on_tick_ai_eval)
    marketdata_service.register_tick_listener(multichart_service.on_tick)
    marketdata_service.register_tick_listener(_on_tick_strategy)

    # Start coalesced 8 Hz WebSocket market-data batch pump & lightweight event-loop lag monitor
    event_bus.start_batch_pump(interval_s=0.125)

    async def _loop_lag_probe() -> None:
        loop = asyncio.get_running_loop()
        while True:
            t0 = loop.time()
            await asyncio.sleep(1.0)
            lag_ms = max(0.0, (loop.time() - t0 - 1.0) * 1000.0)
            marketdata_service.event_loop_lag_ms = round(lag_ms, 2)

    lag_task = asyncio.create_task(_loop_lag_probe())

    container = AppContainer(
        settings=settings,
        rate_limiter=rate_limiter,
        broker=broker,
        paper_broker=paper_broker,
        event_bus=event_bus,
        auth_service=auth_service,
        instrument_service=instrument_service,
        marketdata_service=marketdata_service,
        candle_service=candle_service,
        order_manager=order_manager,
        portfolio_service=portfolio_service,
        protective_manager=protective_manager,
        options_service=options_service,
        multichart_service=multichart_service,
        strategy_runner=strategy_runner,
        approval_service=approval_service,
        ai_analyst=ai_analyst,
        risk_engine=risk_engine,
        alert_service=alert_service,
        report_service=report_service,
        reconciliation_service=reconciliation_service,
    )
    app.state.container = container

    await multichart_service.refresh_alert_cache()
    count = await instrument_service.initialize_count()
    scrip_task: asyncio.Task[None] | None = None
    if count == 0 and settings.auto_download_scrip_master:
        async def _initial_scrip_download() -> None:
            try:
                await instrument_service.refresh_scrip_master(force=True)
            except Exception as exc:
                event_bus.emit_log("WARNING", "SCRIP_MASTER", f"Initial scrip master download skipped/failed: {exc}")
        scrip_task = asyncio.create_task(_initial_scrip_download())

    restored = await auth_service.startup_restore()
    if restored is not None:
        await marketdata_service.start()
        try:
            await portfolio_service.sync_orders()
        except Exception as exc:
            logger.warning("Initial order sync failed: %s", exc)
    try:
        await protective_manager.reconcile_startup_brackets()
    except Exception as exc:
        logger.warning("Startup protective bracket reconciliation failed: %s", exc)

    scheduler = AsyncIOScheduler(timezone=IST)
    scheduler.add_job(
        auth_service.rotate_if_possible,
        CronTrigger(hour=6, minute=0, second=5, timezone=IST),
        id="daily_token_rotation",
        replace_existing=True,
    )
    scheduler.add_job(
        lambda: instrument_service.refresh_scrip_master(force=True),
        CronTrigger(hour=6, minute=5, second=0, timezone=IST),
        id="daily_scrip_master_refresh",
        replace_existing=True,
    )
    eod_hh, eod_mm = map(int, settings.auto_squareoff_ist.split(":"))
    scheduler.add_job(
        lambda: risk_engine.trigger_kill_switch(reason=f"Auto EOD Square-Off ({settings.auto_squareoff_ist} IST)", square_off_positions=True),
        CronTrigger(hour=eod_hh, minute=eod_mm, second=0, day_of_week="mon-fri", timezone=IST),
        id="daily_eod_squareoff",
        replace_existing=True,
    )
    scheduler.add_job(
        auth_service.publish_status,
        "interval",
        seconds=30,
        id="session_status_tick",
        replace_existing=True,
    )
    scheduler.add_job(
        reconciliation_service.reconcile_now,
        "interval",
        minutes=2,
        id="periodic_broker_reconciliation",
        replace_existing=True,
    )
    scheduler.start()
    event_bus.emit_log("INFO", "SYSTEM", "Sahi Algo Terminal backend started in PAPER mode.")

    try:
        yield
    finally:
        if not lag_task.done():
            lag_task.cancel()
        if scrip_task is not None and not scrip_task.done():
            scrip_task.cancel()
        await event_bus.stop_batch_pump()
        await strategy_runner.stop_all_strategies()
        scheduler.shutdown(wait=False)
        await marketdata_service.stop()
        await dispose_db()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Sahi Algorithmic Trading Platform",
        version="0.4.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth.router)
    app.include_router(account.router)
    app.include_router(portfolio.router)
    app.include_router(orders.router)
    app.include_router(marketdata.router)
    app.include_router(charts_api.router)
    app.include_router(options_api.router)
    app.include_router(strategies.router)
    app.include_router(backtest.router)
    app.include_router(risk.router)
    app.include_router(reports.router)
    app.include_router(settings_api.router)
    app.include_router(ai_analyst_api.router)
    app.include_router(system_api.router)
    app.include_router(ws_relay.router)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
