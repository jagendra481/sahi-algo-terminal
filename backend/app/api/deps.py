"""FastAPI dependency container holding singleton application services."""

from __future__ import annotations

from dataclasses import dataclass
from fastapi import Request

from app.broker.base import BrokerAdapter
from app.broker.paper_broker import PaperBroker
from app.broker.rate_limiter import CentralRateLimiter
from app.config import Settings
from app.risk.engine import RiskEngine
from app.services.ai_analyst_service import AiAnalystService
from app.services.alert_service import AlertService
from app.services.approval_service import ApprovalService
from app.services.auth_service import AuthService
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


@dataclass
class AppContainer:
    settings: Settings
    rate_limiter: CentralRateLimiter
    broker: BrokerAdapter
    paper_broker: PaperBroker
    event_bus: EventBus
    auth_service: AuthService
    instrument_service: InstrumentService
    marketdata_service: MarketDataService
    candle_service: CandleService
    order_manager: OrderManager
    portfolio_service: PortfolioService
    protective_manager: ProtectiveOrderManager
    options_service: OptionsService
    multichart_service: MultiChartService
    strategy_runner: StrategyRunner
    approval_service: ApprovalService
    ai_analyst: AiAnalystService
    risk_engine: RiskEngine
    alert_service: AlertService
    report_service: ReportService
    reconciliation_service: ReconciliationService


def get_container(request: Request) -> AppContainer:
    """Retrieve the AppContainer stored on FastAPI app.state."""
    return request.app.state.container
