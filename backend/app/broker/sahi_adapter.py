"""Sahi broker adapter wrapping sahiapi.SahiAPI and sahiapi.SahiFeed."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from app.broker.base import (
    AuthTokenInfo,
    BrokerAccountLockedError,
    BrokerAdapter,
    BrokerAuthError,
    BrokerAuthorisationError,
    BrokerConfigurationError,
    BrokerConnectionError,
    BrokerError,
    BrokerInvalidOrderStateError,
    BrokerInvalidTotpError,
    BrokerIpNotAllowedError,
    BrokerKeyNotApprovedError,
    BrokerMaintenanceError,
    BrokerOrderNotFoundError,
    BrokerRateLimitError,
    BrokerTimeoutError,
    BrokerValidationError,
    CandleDTO,
    CandleSize,
    DepthLevelDTO,
    FeedMode,
    FundsDTO,
    HoldingDTO,
    KeyType,
    MarginQuoteDTO,
    ModifyOrderRequestDTO,
    OptionChainDTO,
    OptionGreeksDTO,
    OptionLegDTO,
    OptionStrikeRowDTO,
    OrderDTO,
    OrderRequestDTO,
    PositionDTO,
    ProfileDTO,
    TickDTO,
    TradeDTO,
    paise_to_rupees,
    rupees_to_paise,
)
from app.broker.rate_limiter import CentralRateLimiter
from app.logging_config import register_masked_secrets

logger = logging.getLogger(__name__)


def _import_sahi() -> tuple[Any, Any, Any, Any, Any]:
    """Lazy import of sahiapi so unit tests can mock or run cleanly."""
    import sahiapi
    from sahiapi import SahiAPI, SahiFeed, get_access_token, token_expires_at, token_scopes

    return sahiapi, SahiAPI, SahiFeed, get_access_token, (token_expires_at, token_scopes)


def _map_sahi_exception(exc: Exception) -> BrokerError:
    """Translate sahiapi exception classes into BrokerError hierarchy."""
    cls_name = type(exc).__name__
    msg = getattr(exc, "message", None) or str(exc)
    status = getattr(exc, "status", None)
    code = getattr(exc, "code", None)
    request_id = getattr(exc, "request_id", None)
    hint = getattr(exc, "hint", "") or ""
    kwargs = {"status": status, "code": code, "request_id": request_id, "hint": hint}

    mapping: dict[str, type[BrokerError]] = {
        "SahiConfigurationException": BrokerConfigurationError,
        "SahiAccountLockedException": BrokerAccountLockedError,
        "SahiAuthenticationException": BrokerAuthError,
        "SahiKeyNotApprovedException": BrokerKeyNotApprovedError,
        "SahiIpNotAllowedException": BrokerIpNotAllowedError,
        "SahiAuthorisationException": BrokerAuthorisationError,
        "SahiValidationException": BrokerValidationError,
        "SahiBadRequestException": BrokerValidationError,
        "SahiOrderNotFoundException": BrokerOrderNotFoundError,
        "SahiInvalidOrderStateException": BrokerInvalidOrderStateError,
        "SahiMaintenanceException": BrokerMaintenanceError,
        "SahiTimeoutException": BrokerTimeoutError,
        "SahiConnectionException": BrokerConnectionError,
    }
    if cls_name == "SahiInvalidTotpException":
        return BrokerInvalidTotpError(
            msg, server_time=getattr(exc, "server_time", None), **kwargs
        )
    if cls_name == "SahiRateLimitException":
        return BrokerRateLimitError(
            msg, retry_after=getattr(exc, "retry_after", None), **kwargs
        )
    target = mapping.get(cls_name, BrokerError)
    return target(msg, **kwargs)


class SahiBrokerAdapter(BrokerAdapter):
    """Production BrokerAdapter backed by official Sahi Python SDK (sahiapi)."""

    KEYRING_SERVICE = "sahi-algo-terminal"
    KEYRING_TOKEN_USER = "active_access_token"

    def __init__(
        self,
        *,
        rate_limiter: CentralRateLimiter | None = None,
        token_cache_path: str = "./data/.sahi_token_cache",
        use_os_keychain: bool = False,
        scrip_master_url: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._limiter = rate_limiter or CentralRateLimiter()
        self._token_cache_path = Path(token_cache_path)
        self._use_os_keychain = use_os_keychain
        self._scrip_master_url = scrip_master_url
        self._timeout = timeout

        self._api: Any = None
        self._feed: Any = None
        self._feed_thread: threading.Thread | None = None
        self._feed_stop_lock = threading.Lock()
        self._key_id: str = ""
        self._key_type: KeyType = "REGULAR"
        self._subscribed_modes: dict[int, FeedMode] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def is_authenticated(self) -> bool:
        if self._api is None:
            return False
        exp = self.token_expires_at
        if exp is None:
            return False
        return exp > datetime.now(timezone.utc) + timedelta(seconds=10)

    @property
    def token_expires_at(self) -> datetime | None:
        if self._api is None:
            return None
        return getattr(self._api, "token_expires_at", None)

    @property
    def token_scopes(self) -> list[str]:
        if self._api is None:
            return []
        scopes = getattr(self._api, "scopes", frozenset())
        return sorted(list(scopes))

    # ------------------------------------------------------------------
    # Token Storage Helpers (never logged, never exposed to browser)
    # ------------------------------------------------------------------

    def _save_token(self, token: str, key_id: str, key_type: KeyType) -> None:
        register_masked_secrets([token])
        payload = f"{key_id}|{key_type}|{token}"
        if self._use_os_keychain:
            try:
                import keyring

                keyring.set_password(self.KEYRING_SERVICE, self.KEYRING_TOKEN_USER, payload)
                return
            except Exception as exc:
                logger.warning("Keyring save failed, falling back to local 0600 file: %s", exc)
        self._token_cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._token_cache_path.write_text(payload, encoding="utf-8")
        try:
            os.chmod(self._token_cache_path, 0o600)
        except OSError:
            pass

    def _load_saved_token(self) -> tuple[str, KeyType, str] | None:
        raw: str | None = None
        if self._use_os_keychain:
            try:
                import keyring

                raw = keyring.get_password(self.KEYRING_SERVICE, self.KEYRING_TOKEN_USER)
            except Exception:
                raw = None
        if not raw and self._token_cache_path.exists():
            raw = self._token_cache_path.read_text(encoding="utf-8").strip()
        if not raw or "|" not in raw:
            return None
        parts = raw.split("|", 2)
        if len(parts) != 3:
            return None
        key_id, key_type, token = parts
        register_masked_secrets([token])
        kt: KeyType = "TOTP" if key_type == "TOTP" else "REGULAR"
        return key_id, kt, token

    def _clear_saved_token(self) -> None:
        if self._use_os_keychain:
            try:
                import keyring

                keyring.delete_password(self.KEYRING_SERVICE, self.KEYRING_TOKEN_USER)
            except Exception:
                pass
        if self._token_cache_path.exists():
            try:
                self._token_cache_path.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------
    # SDK Execution Wrapper
    # ------------------------------------------------------------------

    async def _call_sdk(self, rate_group: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Acquire rate-limit slot and execute synchronous SDK method in worker thread."""
        await self._limiter.acquire(rate_group)
        try:
            return await asyncio.to_thread(fn, *args, **kwargs)
        except Exception as exc:
            mapped = _map_sahi_exception(exc)
            if isinstance(mapped, BrokerRateLimitError):
                self._limiter.notify_rate_limited(rate_group, mapped.retry_after)
            raise mapped from exc

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def authenticate(
        self,
        key_id: str,
        secret: str,
        *,
        key_type: KeyType = "REGULAR",
        totp: str | None = None,
        scopes: list[str] | None = None,
    ) -> AuthTokenInfo:
        register_masked_secrets([secret])
        _, SahiAPI, _, get_access_token, (token_expires_at_fn, token_scopes_fn) = _import_sahi()

        mint_kwargs: dict[str, Any] = {
            "key_id": key_id,
            "secret": secret,
            "timeout": self._timeout,
        }
        if scopes:
            mint_kwargs["scopes"] = scopes
        if key_type == "TOTP":
            if not totp or len(totp.strip()) != 6:
                raise BrokerValidationError("6-digit TOTP code is required for TOTP keys.")
            mint_kwargs["totp"] = totp.strip()

        token_resp = await self._call_sdk("token_mint", get_access_token, **mint_kwargs)
        access_token = token_resp["access_token"]
        register_masked_secrets([access_token])

        api_kwargs: dict[str, Any] = {"timeout": self._timeout}
        if self._scrip_master_url:
            api_kwargs["scrip_master_url"] = self._scrip_master_url
        self._api = SahiAPI(token_resp, **api_kwargs)
        self._key_id = key_id
        self._key_type = key_type
        self._save_token(access_token, key_id, key_type)

        exp_dt = token_expires_at_fn(access_token)
        granted_scopes = sorted(list(token_scopes_fn(access_token)))
        profile = ProfileDTO(user_id="", name="")
        if "profile.read" in granted_scopes or not granted_scopes:
            try:
                profile = await self.get_profile()
            except BrokerError as exc:
                logger.warning("Profile lookup after login returned non-fatal error: %s", exc.message)

        return AuthTokenInfo(
            key_id=key_id,
            key_type=key_type,
            scopes=granted_scopes,
            expires_at=exp_dt,
            expires_in=token_resp.get("expires_in"),
            user_id=profile.user_id,
            user_name=profile.name,
        )

    async def try_restore_session(self) -> AuthTokenInfo | None:
        saved = self._load_saved_token()
        if not saved:
            return None
        key_id, key_type, token = saved
        _, SahiAPI, _, _, (token_expires_at_fn, token_scopes_fn) = _import_sahi()
        try:
            exp_dt = token_expires_at_fn(token)
        except Exception:
            self._clear_saved_token()
            return None

        if exp_dt is None or exp_dt <= datetime.now(timezone.utc) + timedelta(minutes=1):
            self._clear_saved_token()
            return None

        api_kwargs: dict[str, Any] = {"timeout": self._timeout}
        if self._scrip_master_url:
            api_kwargs["scrip_master_url"] = self._scrip_master_url
        self._api = SahiAPI(token, **api_kwargs)
        self._key_id = key_id
        self._key_type = key_type

        granted_scopes = sorted(list(token_scopes_fn(token)))
        profile = ProfileDTO(user_id="", name="")
        if "profile.read" in granted_scopes or not granted_scopes:
            try:
                profile = await self.get_profile()
            except BrokerAuthError:
                # Key may have been revoked
                self._clear_saved_token()
                self._api = None
                return None
            except BrokerError:
                pass

        return AuthTokenInfo(
            key_id=key_id,
            key_type=key_type,
            scopes=granted_scopes,
            expires_at=exp_dt,
            user_id=profile.user_id,
            user_name=profile.name,
        )

    async def logout(self) -> None:
        await self.stop_streams()
        self._api = None
        self._key_id = ""
        self._clear_saved_token()

    def _require_api(self) -> Any:
        if self._api is None:
            raise BrokerAuthError("Not authenticated with Sahi API.", status=401, code="UNAUTHORIZED")
        return self._api

    # ------------------------------------------------------------------
    # Account, Funds & Margins
    # ------------------------------------------------------------------

    async def get_profile(self) -> ProfileDTO:
        api = self._require_api()
        data = await self._call_sdk("profile", api.get_profile)
        return ProfileDTO(user_id=data["user_id"], name=data["name"])

    async def get_funds(self) -> FundsDTO:
        api = self._require_api()
        raw = await self._call_sdk("funds", api.get_funds)
        avail = raw.get("available", {})
        opt_buy = avail.get("options_buying", {})
        bal = raw.get("balance", {})
        util = raw.get("utilised", {})
        prem = raw.get("option_premium", {})
        return FundsDTO(
            stocks_delivery=paise_to_rupees(avail.get("stocks_delivery", 0)),
            intraday_and_fno_selling=paise_to_rupees(avail.get("intraday_and_fno_selling", 0)),
            options_buying_equity_fno=paise_to_rupees(opt_buy.get("equity_fno", 0)),
            options_buying_mcx=paise_to_rupees(opt_buy.get("mcx", 0)),
            options_buying_ncom=paise_to_rupees(opt_buy.get("ncom", 0)),
            opening_balance=paise_to_rupees(bal.get("opening_balance", 0)),
            payin=paise_to_rupees(bal.get("payin", 0)),
            payout=paise_to_rupees(bal.get("payout", 0)),
            collateral=paise_to_rupees(bal.get("collateral", 0)),
            delivery_sell_credit=paise_to_rupees(bal.get("delivery_sell_credit", 0)),
            span_margin=paise_to_rupees(util.get("span", 0)),
            exposure_margin=paise_to_rupees(util.get("exposure", 0)),
            delivery_margin=paise_to_rupees(util.get("delivery_margin", 0)),
            intraday_margin=paise_to_rupees(util.get("intraday_margin", 0)),
            delivery_buy=paise_to_rupees(util.get("delivery_buy", 0)),
            charges=paise_to_rupees(util.get("charges", 0)),
            mtm_loss=paise_to_rupees(util.get("mtm_loss", 0)),
            option_premium_paid=paise_to_rupees(prem.get("paid", 0)),
            option_premium_received=paise_to_rupees(prem.get("received", 0)),
        )

    @staticmethod
    def _order_req_to_sahi_kwargs(req: OrderRequestDTO) -> dict[str, Any]:
        price_paise = 0 if req.order_type in ("MKT", "SL-MKT") else rupees_to_paise(req.price)
        kwargs: dict[str, Any] = {
            "exchange_segment": req.exchange_segment,
            "symbol": req.symbol,
            "txn_type": req.txn_type,
            "qty": req.qty,
            "order_type": req.order_type,
            "product": req.product,
            "validity": req.validity,
            "price": price_paise,
            "variant": req.variant,
        }
        if req.trigger_price is not None and req.order_type in ("SL-LMT", "SL-MKT"):
            kwargs["trigger_price"] = rupees_to_paise(req.trigger_price)
        if req.disclosed_qty is not None:
            kwargs["disclosed_qty"] = req.disclosed_qty
        if req.market_protection is not None and req.order_type in ("MKT", "SL-MKT"):
            kwargs["market_protection"] = req.market_protection
        return kwargs

    async def get_order_margin(self, req: OrderRequestDTO) -> MarginQuoteDTO:
        api = self._require_api()
        kwargs = self._order_req_to_sahi_kwargs(req)
        raw = await self._call_sdk("margins", api.get_order_margin, **kwargs)
        req_m = paise_to_rupees(raw["required_margin"])
        avail_m = paise_to_rupees(raw["available_margin"])
        return MarginQuoteDTO(
            required_margin=req_m,
            available_margin=avail_m,
            affordable=avail_m >= req_m,
        )

    async def get_basket_margin(self, legs: list[OrderRequestDTO]) -> MarginQuoteDTO:
        api = self._require_api()
        sahi_legs = [self._order_req_to_sahi_kwargs(leg) for leg in legs]
        raw = await self._call_sdk("margins", api.get_basket_margin, sahi_legs)
        req_m = paise_to_rupees(raw["required_margin"])
        avail_m = paise_to_rupees(raw["available_margin"])
        return MarginQuoteDTO(
            required_margin=req_m,
            available_margin=avail_m,
            affordable=avail_m >= req_m,
        )

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_order(raw: dict[str, Any]) -> OrderDTO:
        return OrderDTO(
            order_id=str(raw["order_id"]),
            exchange_order_id=str(raw["exchange_order_id"]) if raw.get("exchange_order_id") else None,
            exchange_segment=raw["exchange_segment"],
            symbol=raw["symbol"],
            txn_type=raw["txn_type"],
            order_type=raw["order_type"],
            product=raw["product"],
            validity=raw["validity"],
            qty=int(raw["qty"]),
            disclosed_qty=int(raw.get("disclosed_qty") or 0),
            filled_qty=int(raw.get("filled_qty") or 0),
            price=paise_to_rupees(raw.get("price", 0)),
            trigger_price=paise_to_rupees(raw.get("trigger_price", 0)),
            avg_price=paise_to_rupees(raw.get("avg_price", 0)),
            status=raw["status"],
            rejection_reason=raw.get("rejection_reason"),
            created_at=int(raw.get("created_at") or 0),
            placed_at=raw.get("placed_at"),
            completed_at=raw.get("completed_at"),
            cancelled_at=raw.get("cancelled_at"),
            rejected_at=raw.get("rejected_at"),
            last_modified_at=int(raw.get("last_modified_at") or 0),
        )

    async def place_order(self, req: OrderRequestDTO) -> list[str]:
        api = self._require_api()
        kwargs = self._order_req_to_sahi_kwargs(req)
        raw = await self._call_sdk("order_write", api.place_order, **kwargs)
        return [str(oid) for oid in raw.get("order_ids", [])]

    async def modify_order(self, order_id: str, req: ModifyOrderRequestDTO) -> str:
        api = self._require_api()
        kwargs: dict[str, Any] = {}
        if req.qty is not None:
            kwargs["qty"] = req.qty
        if req.price is not None:
            kwargs["price"] = rupees_to_paise(req.price)
        if req.order_type is not None:
            kwargs["order_type"] = req.order_type
        if req.validity is not None:
            kwargs["validity"] = req.validity
        if req.trigger_price is not None:
            kwargs["trigger_price"] = rupees_to_paise(req.trigger_price)
        if req.disclosed_qty is not None:
            kwargs["disclosed_qty"] = req.disclosed_qty
        if req.market_protection is not None:
            kwargs["market_protection"] = req.market_protection
        raw = await self._call_sdk("order_write", api.modify_order, order_id, **kwargs)
        return str(raw["order_id"])

    async def cancel_order(self, order_id: str) -> None:
        api = self._require_api()
        await self._call_sdk("order_write", api.cancel_order, order_id)

    async def get_orders(self) -> list[OrderDTO]:
        api = self._require_api()
        raw = await self._call_sdk("order_read", api.get_order_list)
        return [self._parse_order(o) for o in raw.get("orders", [])]

    async def get_order_detail(self, order_id: str) -> OrderDTO:
        api = self._require_api()
        raw = await self._call_sdk("order_read", api.get_order_detail, order_id)
        return self._parse_order(raw)

    async def get_trades_for_order(self, order_id: str) -> list[TradeDTO]:
        api = self._require_api()
        raw = await self._call_sdk("order_read", api.get_trade_list_for_order, order_id)
        return [
            TradeDTO(
                exchange_trade_id=str(t["exchange_trade_id"]),
                order_id=str(t["order_id"]),
                exchange_order_id=str(t["exchange_order_id"]) if t.get("exchange_order_id") else None,
                exchange_segment=t["exchange_segment"],
                symbol=t["symbol"],
                txn_type=t["txn_type"],
                product=t["product"],
                qty=int(t["qty"]),
                price=paise_to_rupees(t["price"]),
                traded_at=int(t["traded_at"]),
            )
            for t in raw.get("trades", [])
        ]

    # ------------------------------------------------------------------
    # Portfolio
    # ------------------------------------------------------------------

    async def get_positions(self) -> list[PositionDTO]:
        api = self._require_api()
        raw = await self._call_sdk("positions", api.get_positions)
        return [
            PositionDTO(
                exchange_segment=p["exchange_segment"],
                symbol=p["symbol"],
                instrument_id=int(p["instrument_id"]),
                product=p["product"],
                day_buy_qty=int(p.get("day_buy_qty") or 0),
                day_buy_avg_price=paise_to_rupees(p.get("day_buy_avg_price", 0)),
                day_sell_qty=int(p.get("day_sell_qty") or 0),
                day_sell_avg_price=paise_to_rupees(p.get("day_sell_avg_price", 0)),
                cf_buy_qty=int(p.get("cf_buy_qty") or 0),
                cf_buy_avg_price=paise_to_rupees(p.get("cf_buy_avg_price", 0)),
                cf_sell_qty=int(p.get("cf_sell_qty") or 0),
                cf_sell_avg_price=paise_to_rupees(p.get("cf_sell_avg_price", 0)),
                net_qty=int(p.get("net_qty") or 0),
                net_avg_price=paise_to_rupees(p.get("net_avg_price", 0)),
                realised_pnl=paise_to_rupees(p.get("realised_pnl", 0)),
                last_modified_at=int(p.get("last_modified_at") or 0),
            )
            for p in raw.get("positions", [])
        ]

    async def get_holdings(self) -> list[HoldingDTO]:
        api = self._require_api()
        raw = await self._call_sdk("holdings", api.get_holdings)
        return [
            HoldingDTO(
                isin=h["isin"],
                instrument_ids=[int(i) for i in h.get("instrument_ids", [])],
                t1_qty=int(h.get("t1_qty") or 0),
                dp_qty=int(h.get("dp_qty") or 0),
                holding_qty=int(h.get("holding_qty") or 0),
                holding_avg_price=paise_to_rupees(h.get("holding_avg_price", 0)),
                authorised_qty=int(h.get("authorised_qty") or 0),
                net_qty=int(h.get("net_qty") or 0),
                net_avg_price=paise_to_rupees(h.get("net_avg_price", 0)),
                last_modified_at=int(h.get("last_modified_at") or 0),
            )
            for h in raw.get("holdings", [])
        ]

    # ------------------------------------------------------------------
    # Market Data
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_ts_ms(raw_ts: Any) -> int | None:
        if raw_ts is None:
            return None
        try:
            val = int(raw_ts)
        except (TypeError, ValueError):
            return None
        if val <= 0:
            return None
        # Convert epoch seconds (10 digits) to epoch milliseconds (13 digits) if needed
        return val * 1000 if val < 10_000_000_000 else val

    @staticmethod
    def _parse_tick(raw: dict[str, Any], instrument_id: int | None = None, mode: str = "QUOTE") -> TickDTO:
        iid = int(raw.get("instrument_id") or instrument_id or 0)
        return TickDTO(
            instrument_id=iid,
            exchange_segment=str(raw.get("exchange_segment", "")),
            instrument_type=str(raw.get("instrument_type", "")),
            mode=mode,
            last_trade_price=paise_to_rupees(raw.get("last_trade_price", 0)),
            last_trade_time=SahiBrokerAdapter._normalize_ts_ms(raw.get("last_trade_time")),
            last_trade_qty=int(raw.get("last_trade_qty") or 0),
            volume_today=int(raw.get("volume_today") or 0),
            average_price=paise_to_rupees(raw.get("average_price", 0)),
            open_price=paise_to_rupees(raw.get("open_price", 0)),
            high_price=paise_to_rupees(raw.get("high_price", 0)),
            low_price=paise_to_rupees(raw.get("low_price", 0)),
            prev_close_price=paise_to_rupees(raw.get("prev_close_price", 0)),
            dpr_upper=paise_to_rupees(raw.get("dpr_upper", 0)),
            dpr_lower=paise_to_rupees(raw.get("dpr_lower", 0)),
            yearly_high=paise_to_rupees(raw.get("yearly_high", 0)),
            yearly_low=paise_to_rupees(raw.get("yearly_low", 0)),
            open_interest=raw.get("open_interest"),
            prev_open_interest=raw.get("prev_open_interest"),
            total_buy_qty=int(raw.get("total_buy_qty") or 0),
            total_sell_qty=int(raw.get("total_sell_qty") or 0),
            best_buys=[
                DepthLevelDTO(
                    price=paise_to_rupees(lvl.get("price", 0)),
                    qty=int(lvl.get("qty") or 0),
                    num_orders=int(lvl.get("num_orders") or 0),
                )
                for lvl in (raw.get("best_buys") or [])
            ],
            best_sells=[
                DepthLevelDTO(
                    price=paise_to_rupees(lvl.get("price", 0)),
                    qty=int(lvl.get("qty") or 0),
                    num_orders=int(lvl.get("num_orders") or 0),
                )
                for lvl in (raw.get("best_sells") or [])
            ],
        )

    async def get_ltp(self, instrument_ids: list[int]) -> dict[int, float]:
        api = self._require_api()
        out: dict[int, float] = {}
        for i in range(0, len(instrument_ids), 100):
            chunk = instrument_ids[i : i + 100]
            raw = await self._call_sdk("ltp", api.get_ltp, chunk)
            for k, v in raw.get("data", {}).items():
                if v is not None:
                    out[int(k)] = paise_to_rupees(v["last_trade_price"])
        return out

    async def get_quotes(self, instrument_ids: list[int]) -> dict[int, TickDTO]:
        api = self._require_api()
        out: dict[int, TickDTO] = {}
        for i in range(0, len(instrument_ids), 100):
            chunk = instrument_ids[i : i + 100]
            raw = await self._call_sdk("quotes", api.get_quotes, chunk)
            for k, v in raw.get("data", {}).items():
                if v is not None:
                    out[int(k)] = self._parse_tick(v, instrument_id=int(k), mode="DEPTH")
        return out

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
        api = self._require_api()
        if include_partial:
            raw = await self._call_sdk(
                "candles",
                api.get_candles,
                instrument_id,
                size,
                from_ms,
                to_ms,
                include_partial=True,
                oi=oi,
            )
            rows = raw.get("candles", [])
        else:
            rows = await self._call_sdk(
                "candles",
                api.get_candle_history,
                instrument_id,
                size,
                from_ms,
                to_ms,
                oi=oi,
            )
        return [
            CandleDTO(
                timestamp=int(r[0]),
                open=paise_to_rupees(r[1]),
                high=paise_to_rupees(r[2]),
                low=paise_to_rupees(r[3]),
                close=paise_to_rupees(r[4]),
                volume=int(r[5]),
                open_interest=int(r[6]) if len(r) > 6 else 0,
            )
            for r in rows
        ]

    async def get_option_expiries(self, underlying_id: int) -> list[str]:
        api = self._require_api()
        raw = await self._call_sdk("expiries", api.get_option_expiries, underlying_id)
        return list(raw.get("expiries", []))

    @staticmethod
    def _parse_option_leg(raw: dict[str, Any] | None) -> OptionLegDTO | None:
        if raw is None:
            return None
        greeks_raw = raw.get("greeks")
        greeks = (
            OptionGreeksDTO(
                delta=greeks_raw.get("delta"),
                gamma=greeks_raw.get("gamma"),
                theta=greeks_raw.get("theta"),
                vega=greeks_raw.get("vega"),
            )
            if greeks_raw
            else None
        )
        return OptionLegDTO(
            instrument_id=int(raw["instrument_id"]),
            last_trade_price=paise_to_rupees(raw.get("last_trade_price", 0)),
            last_trade_time=raw.get("last_trade_time"),
            average_price=paise_to_rupees(raw.get("average_price", 0)),
            volume_today=int(raw.get("volume_today") or 0),
            open_interest=raw.get("open_interest"),
            prev_open_interest=raw.get("prev_open_interest"),
            prev_close_price=paise_to_rupees(raw.get("prev_close_price", 0)),
            top_bid_price=paise_to_rupees(raw["top_bid_price"]) if raw.get("top_bid_price") is not None else None,
            top_bid_qty=raw.get("top_bid_qty"),
            top_ask_price=paise_to_rupees(raw["top_ask_price"]) if raw.get("top_ask_price") is not None else None,
            top_ask_qty=raw.get("top_ask_qty"),
            implied_volatility=raw.get("implied_volatility"),
            greeks=greeks,
        )

    async def get_option_chain(
        self, underlying_id: int, expiry: str | None = None
    ) -> OptionChainDTO:
        api = self._require_api()
        raw = await self._call_sdk("optionchain", api.get_option_chain, underlying_id, expiry)
        return OptionChainDTO(
            underlying_id=int(raw["underlying_id"]),
            expiry=str(raw["expiry"]),
            last_price=paise_to_rupees(raw["last_price"]) if raw.get("last_price") is not None else None,
            strikes=[
                OptionStrikeRowDTO(
                    strike=paise_to_rupees(row["strike"]),
                    ce=self._parse_option_leg(row.get("ce")),
                    pe=self._parse_option_leg(row.get("pe")),
                )
                for row in raw.get("strikes", [])
            ],
        )

    # ------------------------------------------------------------------
    # Live WebSocket Streams (SahiFeed in worker thread)
    # ------------------------------------------------------------------

    async def start_streams(
        self,
        *,
        on_tick: Callable[[TickDTO], None],
        on_order_update: Callable[[OrderDTO], None],
        on_order_stream_connect: Callable[[], None],
        on_stream_error: Callable[[str, int | None], None],
    ) -> None:
        api = self._require_api()
        await self.stop_streams()
        await self._limiter.acquire("ws_connect")

        _, _, SahiFeed, _, _ = _import_sahi()
        self._loop = asyncio.get_running_loop()
        feed = SahiFeed(api)
        self._feed = feed

        def _handle_tick(data: dict[str, Any], meta: dict[str, Any]) -> None:
            evt_type = meta.get("type", "")
            if evt_type == "error":
                msg = f"Stream error: {data.get('code')} - {data.get('message')}"
                if self._loop and not self._loop.is_closed():
                    self._loop.call_soon_threadsafe(on_stream_error, msg, None)
                return
            if evt_type not in ("ltp_tick", "quote_tick", "depth_tick"):
                return
            mode_map = {"ltp_tick": "LTP", "quote_tick": "QUOTE", "depth_tick": "DEPTH"}
            tick = self._parse_tick(data, mode=mode_map[evt_type])
            if self._loop and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(on_tick, tick)

        def _handle_order(data: dict[str, Any], _meta: dict[str, Any]) -> None:
            order = self._parse_order(data)
            if self._loop and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(on_order_update, order)

        def _handle_connect() -> None:
            if self._loop and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(on_order_stream_connect)

        scopes = set(self.token_scopes)
        if not scopes or "orders.read" in scopes:
            feed.subscribe_order_updates(_handle_order, on_connect=_handle_connect)

        # Re-apply any remembered subscriptions
        by_mode: dict[FeedMode, list[int]] = {"LTP": [], "QUOTE": [], "DEPTH": []}
        for iid, mode in self._subscribed_modes.items():
            by_mode[mode].append(iid)
        for mode, ids in by_mode.items():
            if ids:
                self._subscribe_on_feed(feed, ids, mode, _handle_tick)

        self._tick_callback = _handle_tick

        def _consume_worker() -> None:
            try:
                feed.consume()
            except Exception as exc:
                close_code = getattr(exc, "close_code", None)
                logger.warning("SahiFeed consume stopped (close_code=%s): %s", close_code, exc)
                if self._loop and not self._loop.is_closed():
                    self._loop.call_soon_threadsafe(on_stream_error, str(exc), close_code)
            else:
                if self._feed is feed and self._loop and not self._loop.is_closed():
                    self._loop.call_soon_threadsafe(
                        on_stream_error, "SahiFeed consumer loop exited cleanly", None
                    )

        self._feed_thread = threading.Thread(
            target=_consume_worker,
            name="sahi-feed-consumer",
            daemon=True,
        )
        self._feed_thread.start()

    @staticmethod
    def _subscribe_on_feed(
        feed: Any,
        instrument_ids: list[int],
        mode: FeedMode,
        callback: Callable[[dict[str, Any], dict[str, Any]], None],
    ) -> None:
        if mode == "LTP":
            feed.subscribe_ltp(instrument_ids, on_data_received=callback)
        elif mode == "DEPTH":
            feed.subscribe_depth(instrument_ids, on_data_received=callback)
        else:
            feed.subscribe_quote(instrument_ids, on_data_received=callback)

    async def subscribe_instruments(
        self, instrument_ids: list[int], mode: FeedMode = "QUOTE"
    ) -> None:
        for iid in instrument_ids:
            self._subscribed_modes[iid] = mode
        if self._feed is not None and instrument_ids:
            cb = getattr(self, "_tick_callback", None)
            await asyncio.to_thread(self._subscribe_on_feed, self._feed, instrument_ids, mode, cb)

    async def unsubscribe_instruments(self, instrument_ids: list[int]) -> None:
        for iid in instrument_ids:
            self._subscribed_modes.pop(iid, None)
        if self._feed is not None and instrument_ids:
            await asyncio.to_thread(self._feed.unsubscribe, instrument_ids)

    async def stop_streams(self) -> None:
        with self._feed_stop_lock:
            feed = self._feed
            self._feed = None
        if feed is not None:
            try:
                await asyncio.to_thread(feed.stop)
            except Exception as exc:
                logger.debug("Error stopping SahiFeed: %s", exc)
        if self._feed_thread is not None and self._feed_thread.is_alive():
            self._feed_thread.join(timeout=2.0)
        self._feed_thread = None
