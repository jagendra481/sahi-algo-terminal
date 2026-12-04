"""Authentication, session lifecycle, 06:00 IST rotation, and PAPER/LIVE mode state."""

from __future__ import annotations

import logging
from datetime import datetime, time as dt_time, timezone
from typing import Literal
from zoneinfo import ZoneInfo

import pyotp

from app.broker.base import (
    AuthTokenInfo,
    BrokerAdapter,
    BrokerError,
    KeyType,
)
from app.config import Settings
from app.logging_config import register_masked_secrets
from app.services.event_bus import EventBus

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

ExecutionMode = Literal["PAPER", "LIVE"]


def get_ist_now() -> datetime:
    """Return current time in Asia/Kolkata."""
    return datetime.now(IST)


def get_market_phase(now_ist: datetime | None = None) -> dict[str, object]:
    """Return NSE/BSE trading session phase and maintenance window status."""
    now = now_ist or get_ist_now()
    t = now.time()
    is_weekday = now.weekday() < 5
    in_maintenance = dt_time(4, 45) <= t < dt_time(7, 0)
    in_preopen = is_weekday and dt_time(9, 0) <= t < dt_time(9, 15)
    in_market = is_weekday and dt_time(9, 15) <= t < dt_time(15, 30)

    if in_maintenance:
        phase = "MAINTENANCE"
    elif in_market:
        phase = "OPEN"
    elif in_preopen:
        phase = "PRE_OPEN"
    else:
        phase = "CLOSED"

    return {
        "phase": phase,
        "is_open": in_market,
        "in_maintenance": in_maintenance,
        "ist_time": now.strftime("%H:%M:%S IST"),
    }


class AuthService:
    """Manages Sahi authentication, daily 06:00 IST rotation, and execution mode."""

    def __init__(
        self,
        broker: BrokerAdapter,
        settings: Settings,
        bus: EventBus,
        *,
        live_locked_by_default: bool = False,
    ) -> None:
        self._broker = broker
        self._settings = settings
        self._bus = bus

        self._execution_mode: ExecutionMode = settings.default_execution_mode
        self._live_locked_by_default: bool = live_locked_by_default
        self._live_unlocked: bool = not live_locked_by_default
        self._live_confirmed_at: datetime | None = None
        self._session_info: AuthTokenInfo | None = None
        self._session_expired: bool = False
        self._last_ip_error: str | None = None

        # Runtime verification markers for the Go-Live gate
        self._egress_ip: str | None = None
        self._static_ip_verified: bool = False
        self._kill_switch_tested: bool = False
        self._reconciliation_tested: bool = False
        self._one_lot_plan_acked: bool = False

        # In-memory credentials only for unattended TOTP rotation (never exposed/logged)
        self._runtime_key_id: str = settings.sahi_key_id
        self._runtime_secret: str = settings.sahi_secret
        self._runtime_key_type: KeyType = settings.sahi_key_type
        self._runtime_totp_secret: str = settings.sahi_totp_secret
        register_masked_secrets([self._runtime_secret, self._runtime_totp_secret])

    @property
    def execution_mode(self) -> ExecutionMode:
        return self._execution_mode

    @property
    def is_authenticated(self) -> bool:
        return self._broker.is_authenticated and not self._session_expired

    @property
    def session_expired(self) -> bool:
        if self._session_info and self._broker.token_expires_at:
            if datetime.now(timezone.utc) >= self._broker.token_expires_at:
                self._session_expired = True
        return self._session_expired

    @property
    def last_ip_error(self) -> str | None:
        return self._last_ip_error

    def record_ip_error(self, message: str | None) -> None:
        self._last_ip_error = message
        if message:
            self._bus.emit_log("ERROR", "STATIC_IP", message)

    def clear_ip_error(self) -> None:
        self._last_ip_error = None

    @property
    def live_unlocked(self) -> bool:
        return self._live_unlocked

    def unlock_live(self, *, ack_phrase: str, checklist_passed: bool) -> bool:
        """Unlock LIVE trading only when Go-Live checklist passes and explicit phrase matches."""
        if not checklist_passed:
            raise ValueError(
                "Go-Live checklist has incomplete prerequisites. Fix or verify all blockers first."
            )
        if ack_phrase.strip().upper() != "UNLOCK LIVE":
            raise ValueError("Type 'UNLOCK LIVE' exactly to unlock live trading.")
        self._live_unlocked = True
        self._bus.emit_log("WARNING", "MODE", "LIVE mode gate UNLOCKED by operator.")
        self.publish_status()
        return self._live_unlocked

    def lock_live(self) -> None:
        """Lock LIVE mode and revert immediately to PAPER trading."""
        self._live_unlocked = False
        if self._execution_mode == "LIVE":
            self._execution_mode = "PAPER"
            self._live_confirmed_at = None
        self._bus.emit_log("INFO", "MODE", "LIVE mode LOCKED; operating in PAPER mode.")
        self.publish_status()

    def set_execution_mode(self, mode: ExecutionMode, *, confirm_live: bool = False) -> ExecutionMode:
        """Switch between PAPER (default) and LIVE mode (requires explicit unlock + confirmation)."""
        if mode == "LIVE":
            if not self._live_unlocked:
                raise ValueError(
                    "LIVE mode is LOCKED. Complete the Go-Live checklist on System Health and explicitly unlock LIVE mode first."
                )
            if not confirm_live:
                raise ValueError("Switching to LIVE trading requires explicit confirmation.")
            if not self.is_authenticated:
                raise ValueError("Authenticate with Sahi credentials before switching to LIVE mode.")
            self._execution_mode = "LIVE"
            self._live_confirmed_at = datetime.now(timezone.utc)
            self._bus.emit_log("WARNING", "MODE", "Switched execution mode to LIVE trading.")
        else:
            self._execution_mode = "PAPER"
            self._live_confirmed_at = None
            self._bus.emit_log("INFO", "MODE", "Switched execution mode to PAPER trading.")
        self.publish_status()
        return self._execution_mode

    async def startup_restore(self) -> AuthTokenInfo | None:
        """Restore cached valid token on startup or auto-login if .env has TOTP secret."""
        info = await self._broker.try_restore_session()
        if info is not None:
            self._session_info = info
            self._session_expired = False
            self._bus.emit_log("INFO", "AUTH", f"Restored Sahi session for key {info.key_id}.")
            return info

        if self._runtime_key_id and self._runtime_secret:
            if self._runtime_key_type == "TOTP" and self._runtime_totp_secret:
                try:
                    return await self.login(
                        key_id=self._runtime_key_id,
                        secret=self._runtime_secret,
                        key_type="TOTP",
                        totp_secret=self._runtime_totp_secret,
                    )
                except BrokerError as exc:
                    self._bus.emit_log("WARNING", "AUTH", f"Startup auto-login failed: {exc.message}")
        return None

    async def login(
        self,
        *,
        key_id: str,
        secret: str,
        key_type: KeyType = "REGULAR",
        totp_code: str | None = None,
        totp_secret: str | None = None,
        scopes: list[str] | None = None,
    ) -> AuthTokenInfo:
        """Authenticate against Sahi using Regular or TOTP key."""
        register_masked_secrets([secret, totp_secret])
        resolved_totp = totp_code
        if key_type == "TOTP" and not resolved_totp and totp_secret:
            resolved_totp = pyotp.TOTP(totp_secret.strip()).now()

        info = await self._broker.authenticate(
            key_id=key_id.strip(),
            secret=secret.strip(),
            key_type=key_type,
            totp=resolved_totp,
            scopes=scopes,
        )
        self._runtime_key_id = key_id.strip()
        self._runtime_secret = secret.strip()
        self._runtime_key_type = key_type
        if totp_secret:
            self._runtime_totp_secret = totp_secret.strip()

        self._session_info = info
        self._session_expired = False
        self._last_ip_error = None
        self._bus.emit_log(
            "INFO",
            "AUTH",
            f"Authenticated Sahi {key_type} key {info.key_id} (user={info.user_id or 'N/A'}).",
        )
        self.publish_status()
        return info

    async def rotate_if_possible(self) -> bool:
        """Attempt unattended token rotation (succeeds automatically for TOTP keys)."""
        if not (self._runtime_key_id and self._runtime_secret):
            self.mark_expired("Session expired at 06:00 IST. Please re-authenticate.")
            return False

        if self._runtime_key_type == "TOTP" and self._runtime_totp_secret:
            try:
                await self.login(
                    key_id=self._runtime_key_id,
                    secret=self._runtime_secret,
                    key_type="TOTP",
                    totp_secret=self._runtime_totp_secret,
                )
                self._bus.emit_log("INFO", "AUTH", "Auto-rotated daily Sahi TOTP access token.")
                return True
            except BrokerError as exc:
                self.mark_expired(f"Auto token rotation failed: {exc.message}")
                return False

        self.mark_expired("Daily session expired at 06:00 IST. Approve Regular key and re-login.")
        return False

    def mark_expired(self, reason: str) -> None:
        self._session_expired = True
        self._bus.emit_log("ERROR", "AUTH", reason)
        self.publish_status()

    async def logout(self) -> None:
        await self._broker.logout()
        self._session_info = None
        self._session_expired = False
        self._execution_mode = "PAPER"
        self._live_confirmed_at = None
        if self._live_locked_by_default:
            self._live_unlocked = False
        self._bus.emit_log("INFO", "AUTH", "Logged out of Sahi session; reverted to PAPER mode.")
        self.publish_status()

    def get_status(self) -> dict[str, object]:
        exp = self._broker.token_expires_at
        seconds_left: int | None = None
        if exp is not None:
            seconds_left = max(0, int((exp - datetime.now(timezone.utc)).total_seconds()))
        market = get_market_phase()
        return {
            "authenticated": self.is_authenticated,
            "session_expired": self.session_expired,
            "execution_mode": self._execution_mode,
            "live_unlocked": self._live_unlocked,
            "key_id": self._session_info.key_id if self._session_info else (self._runtime_key_id or None),
            "key_type": self._session_info.key_type if self._session_info else self._runtime_key_type,
            "user_id": self._session_info.user_id if self._session_info else "",
            "user_name": self._session_info.user_name if self._session_info else "",
            "scopes": self._broker.token_scopes,
            "expires_at": exp.isoformat() if exp else None,
            "expires_in_seconds": seconds_left,
            "has_totp_auto_rotate": bool(self._runtime_key_type == "TOTP" and self._runtime_totp_secret),
            "static_ip_error": self._last_ip_error,
            "market": market,
        }

    def publish_status(self) -> None:
        self._bus.publish("session_status", self.get_status())
