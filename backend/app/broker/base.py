"""Broker abstraction interface, normalized rupee-based DTOs, and typed exceptions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field


ExchangeSegment = Literal["NSE", "NFO", "BSE", "BFO"]
TxnType = Literal["B", "S"]
OrderType = Literal["LMT", "MKT", "SL-LMT", "SL-MKT"]
ProductType = Literal["C", "I", "M", "F"]
Validity = Literal["DAY", "IOC"]
OrderVariant = Literal["REGULAR", "AMO"]
OrderStatus = Literal["Open", "OpenPartial", "PartialFilled", "Completed", "Cancelled", "Rejected"]
CandleSize = Literal["1m", "3m", "5m", "15m", "30m", "1h", "1d"]
FeedMode = Literal["LTP", "QUOTE", "DEPTH"]
KeyType = Literal["REGULAR", "TOTP"]


def paise_to_rupees(paise: int | float | None) -> float:
    """Convert integer paise from Sahi API to decimal rupees."""
    if paise is None:
        return 0.0
    return round(float(paise) / 100.0, 4)


def rupees_to_paise(rupees: float | int | None) -> int:
    """Convert decimal rupees from domain/UI to integer paise for Sahi API."""
    if rupees is None:
        return 0
    return int(round(float(rupees) * 100))


# ---------------------------------------------------------------------------
# Typed Broker Exception Hierarchy
# ---------------------------------------------------------------------------

class BrokerError(Exception):
    """Base exception for all broker adapter errors."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        request_id: str | None = None,
        hint: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.request_id = request_id
        self.hint = hint


class BrokerConfigurationError(BrokerError):
    """Invalid local configuration or misuse before sending request."""


class BrokerAuthError(BrokerError):
    """Authentication failed, token expired, or key revoked (401)."""


class BrokerAccountLockedError(BrokerAuthError):
    """Trading account is frozen or locked."""


class BrokerInvalidTotpError(BrokerAuthError):
    """Wrong TOTP code (includes optional server_time for clock drift check)."""

    def __init__(self, message: str, *, server_time: str | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.server_time = server_time


class BrokerAuthorisationError(BrokerError):
    """Token lacks required scope (403)."""


class BrokerKeyNotApprovedError(BrokerAuthorisationError):
    """Regular API key has not been approved for today in Sahi dashboard."""


class BrokerIpNotAllowedError(BrokerAuthorisationError):
    """Order write rejected because egress IP is not registered (403 IP_NOT_ALLOWED)."""


class BrokerValidationError(BrokerError):
    """Request rejected by broker validation rules (400/422)."""


class BrokerOrderNotFoundError(BrokerError):
    """Order ID not found on today's book (404 ORDER_NOT_FOUND)."""


class BrokerInvalidOrderStateError(BrokerError):
    """Order cannot be modified or cancelled in its current terminal state (409)."""


class BrokerRateLimitError(BrokerError):
    """Rate limit hit (429)."""

    def __init__(self, message: str, *, retry_after: float | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class BrokerMaintenanceError(BrokerError):
    """Broker OMS in daily maintenance window 04:45-07:00 IST (503 UNDER_MAINTENANCE)."""


class BrokerTimeoutError(BrokerError):
    """No reply arrived within request timeout; write may have succeeded."""


class BrokerConnectionError(BrokerError):
    """Network/DNS/TLS failure before request was sent."""


# ---------------------------------------------------------------------------
# Normalized Domain DTOs (All monetary values in RUPEES)
# ---------------------------------------------------------------------------

class AuthTokenInfo(BaseModel):
    """Normalized token metadata (never expose raw access_token to frontend)."""

    key_id: str
    key_type: KeyType = "REGULAR"
    scopes: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None
    expires_in: int | None = None
    user_id: str = ""
    user_name: str = ""


class ProfileDTO(BaseModel):
    user_id: str
    name: str


class FundsDTO(BaseModel):
    stocks_delivery: float = 0.0
    intraday_and_fno_selling: float = 0.0
    options_buying_equity_fno: float = 0.0
    options_buying_mcx: float = 0.0
    options_buying_ncom: float = 0.0
    opening_balance: float = 0.0
    payin: float = 0.0
    payout: float = 0.0
    collateral: float = 0.0
    delivery_sell_credit: float = 0.0
    span_margin: float = 0.0
    exposure_margin: float = 0.0
    delivery_margin: float = 0.0
    intraday_margin: float = 0.0
    delivery_buy: float = 0.0
    charges: float = 0.0
    mtm_loss: float = 0.0
    option_premium_paid: float = 0.0
    option_premium_received: float = 0.0


class MarginQuoteDTO(BaseModel):
    required_margin: float
    available_margin: float
    affordable: bool
    price_used: float = 0.0
    qty: int = 0
    charges: float = 0.0
    total_required: float = 0.0
    account_mode: str = "LIVE"
    is_estimated: bool = False
    margin_note: str = ""


class OrderRequestDTO(BaseModel):
    exchange_segment: ExchangeSegment
    symbol: str
    txn_type: TxnType
    qty: int = Field(gt=0)
    order_type: OrderType
    product: ProductType
    validity: Validity = "DAY"
    price: float = Field(default=0.0, ge=0.0)
    trigger_price: float | None = Field(default=None, ge=0.0)
    disclosed_qty: int | None = Field(default=None, ge=0)
    market_protection: float | None = None
    variant: OrderVariant = "REGULAR"


class ProtectiveSpec(BaseModel):
    """Automatic broker-side SL / Target / Trailing OCO protection attached to an entry order."""

    enabled: bool = True
    sl_order_type: Literal["SL-MKT", "SL-LMT"] = "SL-MKT"
    sl_trigger_price: float = Field(default=0.0, ge=0.0)
    sl_limit_price: float = Field(default=0.0, ge=0.0)
    sl_pct: float = Field(default=0.0, ge=0.0)
    sl_pts: float = Field(default=0.0, ge=0.0)
    sl_limit_buffer_pct: float = Field(default=2.0, ge=0.1, le=25.0)
    target_price: float = Field(default=0.0, ge=0.0)
    target_pct: float = Field(default=0.0, ge=0.0)
    target_pts: float = Field(default=0.0, ge=0.0)
    trailing_sl_pct: float = Field(default=0.0, ge=0.0)
    trailing_sl_pts: float = Field(default=0.0, ge=0.0)
    default_live_sl_pct: float = Field(default=10.0, ge=0.5, le=90.0)


class ModifyOrderRequestDTO(BaseModel):
    qty: int | None = Field(default=None, gt=0)
    price: float | None = Field(default=None, ge=0.0)
    order_type: OrderType | None = None
    validity: Validity | None = None
    trigger_price: float | None = Field(default=None, ge=0.0)
    disclosed_qty: int | None = Field(default=None, ge=0)
    market_protection: float | None = None


class OrderDTO(BaseModel):
    order_id: str
    exchange_order_id: str | None = None
    exchange_segment: ExchangeSegment
    symbol: str
    txn_type: TxnType
    order_type: OrderType
    product: ProductType
    validity: Validity
    qty: int
    disclosed_qty: int = 0
    filled_qty: int = 0
    price: float = 0.0
    trigger_price: float = 0.0
    avg_price: float = 0.0
    status: OrderStatus
    rejection_reason: str | None = None
    created_at: int = 0
    placed_at: int | None = None
    completed_at: int | None = None
    cancelled_at: int | None = None
    rejected_at: int | None = None
    last_modified_at: int = 0


class TradeDTO(BaseModel):
    exchange_trade_id: str
    order_id: str
    exchange_order_id: str | None = None
    exchange_segment: ExchangeSegment
    symbol: str
    txn_type: TxnType
    product: ProductType
    qty: int
    price: float
    traded_at: int


class PositionDTO(BaseModel):
    exchange_segment: ExchangeSegment
    symbol: str
    instrument_id: int
    product: ProductType
    day_buy_qty: int = 0
    day_buy_avg_price: float = 0.0
    day_sell_qty: int = 0
    day_sell_avg_price: float = 0.0
    cf_buy_qty: int = 0
    cf_buy_avg_price: float = 0.0
    cf_sell_qty: int = 0
    cf_sell_avg_price: float = 0.0
    net_qty: int = 0
    net_avg_price: float = 0.0
    realised_pnl: float = 0.0
    unrealised_pnl: float = 0.0
    ltp: float = 0.0
    last_modified_at: int = 0


class HoldingDTO(BaseModel):
    isin: str
    instrument_ids: list[int] = Field(default_factory=list)
    symbol: str = ""
    company_name: str = ""
    t1_qty: int = 0
    dp_qty: int = 0
    holding_qty: int = 0
    holding_avg_price: float = 0.0
    authorised_qty: int = 0
    net_qty: int = 0
    net_avg_price: float = 0.0
    ltp: float = 0.0
    pnl: float = 0.0
    last_modified_at: int = 0


class DepthLevelDTO(BaseModel):
    price: float
    qty: int
    num_orders: int = 0


class TickDTO(BaseModel):
    instrument_id: int
    exchange_segment: str = ""
    instrument_type: str = ""
    mode: str = "LTP"
    last_trade_price: float = 0.0
    last_trade_time: int | None = None
    last_trade_qty: int = 0
    volume_today: int = 0
    average_price: float = 0.0
    open_price: float = 0.0
    high_price: float = 0.0
    low_price: float = 0.0
    prev_close_price: float = 0.0
    dpr_upper: float = 0.0
    dpr_lower: float = 0.0
    yearly_high: float = 0.0
    yearly_low: float = 0.0
    open_interest: int | None = None
    prev_open_interest: int | None = None
    total_buy_qty: int = 0
    total_sell_qty: int = 0
    best_buys: list[DepthLevelDTO] = Field(default_factory=list)
    best_sells: list[DepthLevelDTO] = Field(default_factory=list)
    source: str = "sahi_ws"
    received_at_ms: int = 0


class CandleDTO(BaseModel):
    timestamp: int  # epoch ms
    open: float
    high: float
    low: float
    close: float
    volume: int
    open_interest: int = 0


class OptionGreeksDTO(BaseModel):
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None


class OptionLegDTO(BaseModel):
    instrument_id: int
    last_trade_price: float = 0.0
    last_trade_time: int | None = None
    average_price: float = 0.0
    volume_today: int = 0
    open_interest: int | None = None
    prev_open_interest: int | None = None
    prev_close_price: float = 0.0
    top_bid_price: float | None = None
    top_bid_qty: int | None = None
    top_ask_price: float | None = None
    top_ask_qty: int | None = None
    implied_volatility: float | None = None
    greeks: OptionGreeksDTO | None = None


class OptionStrikeRowDTO(BaseModel):
    strike: float
    ce: OptionLegDTO | None = None
    pe: OptionLegDTO | None = None


class OptionChainDTO(BaseModel):
    underlying_id: int
    expiry: str
    last_price: float | None = None
    strikes: list[OptionStrikeRowDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Abstract BrokerAdapter Interface
# ---------------------------------------------------------------------------

class BrokerAdapter(ABC):
    """Broker-agnostic contract; all Sahi SDK specifics live behind this boundary."""

    @property
    @abstractmethod
    def is_authenticated(self) -> bool:
        """Whether a non-expired access token is loaded."""

    @property
    @abstractmethod
    def token_expires_at(self) -> datetime | None:
        """UTC datetime when current token expires (06:00 IST)."""

    @property
    @abstractmethod
    def token_scopes(self) -> list[str]:
        """Scopes granted to the active token."""

    @abstractmethod
    async def authenticate(
        self,
        key_id: str,
        secret: str,
        *,
        key_type: KeyType = "REGULAR",
        totp: str | None = None,
        scopes: list[str] | None = None,
    ) -> AuthTokenInfo:
        """Mint or reuse a daily access token and verify identity."""

    @abstractmethod
    async def try_restore_session(self) -> AuthTokenInfo | None:
        """Restore a cached valid token from secure local storage if available."""

    @abstractmethod
    async def logout(self) -> None:
        """Clear in-memory & cached token and stop streams."""

    @abstractmethod
    async def get_profile(self) -> ProfileDTO:
        """Fetch user profile."""

    @abstractmethod
    async def get_funds(self) -> FundsDTO:
        """Fetch available funds and utilized margin."""

    @abstractmethod
    async def get_order_margin(self, req: OrderRequestDTO) -> MarginQuoteDTO:
        """Quote required and available margin for one order."""

    @abstractmethod
    async def get_basket_margin(self, legs: list[OrderRequestDTO]) -> MarginQuoteDTO:
        """Quote netted margin for a 1-10 leg basket."""

    @abstractmethod
    async def place_order(self, req: OrderRequestDTO) -> list[str]:
        """Place order and return broker order IDs."""

    @abstractmethod
    async def modify_order(self, order_id: str, req: ModifyOrderRequestDTO) -> str:
        """Modify an open order."""

    @abstractmethod
    async def cancel_order(self, order_id: str) -> None:
        """Cancel an open order."""

    @abstractmethod
    async def get_orders(self) -> list[OrderDTO]:
        """Return today's order book."""

    @abstractmethod
    async def get_order_detail(self, order_id: str) -> OrderDTO:
        """Return details for a single order."""

    @abstractmethod
    async def get_trades_for_order(self, order_id: str) -> list[TradeDTO]:
        """Return individual fills for an order."""

    @abstractmethod
    async def get_positions(self) -> list[PositionDTO]:
        """Return today's positions."""

    @abstractmethod
    async def get_holdings(self) -> list[HoldingDTO]:
        """Return demat holdings."""

    @abstractmethod
    async def get_ltp(self, instrument_ids: list[int]) -> dict[int, float]:
        """Return last traded prices in rupees for up to 100 instruments."""

    @abstractmethod
    async def get_quotes(self, instrument_ids: list[int]) -> dict[int, TickDTO]:
        """Return full quote + market depth in rupees for up to 100 instruments."""

    @abstractmethod
    async def get_candles(
        self,
        instrument_id: int,
        size: CandleSize,
        from_ms: int,
        to_ms: int,
        *,
        include_partial: bool = False,
        oi: bool = False,
    ) -> list[CandleDTO]:
        """Return historical OHLCV candles (paged automatically if >2500)."""

    @abstractmethod
    async def get_option_expiries(self, underlying_id: int) -> list[str]:
        """Return available option expiries (YYYY-MM-DD)."""

    @abstractmethod
    async def get_option_chain(
        self, underlying_id: int, expiry: str | None = None
    ) -> OptionChainDTO:
        """Return full option chain with IV and Greeks."""

    @abstractmethod
    async def start_streams(
        self,
        *,
        on_tick: Callable[[TickDTO], None],
        on_order_update: Callable[[OrderDTO], None],
        on_order_stream_connect: Callable[[], None],
        on_stream_error: Callable[[str, int | None], None],
    ) -> None:
        """Start live market-data & order-update WebSocket streams."""

    @abstractmethod
    async def subscribe_instruments(
        self, instrument_ids: list[int], mode: FeedMode = "QUOTE"
    ) -> None:
        """Subscribe instruments on the live feed."""

    @abstractmethod
    async def unsubscribe_instruments(self, instrument_ids: list[int]) -> None:
        """Unsubscribe instruments from the live feed."""

    @abstractmethod
    async def stop_streams(self) -> None:
        """Stop live WebSocket streams."""
