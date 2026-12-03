"""Phase 1 unit tests: paise<->rupees, secret masking, rate limiter, and Sahi adapter mapping."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.broker.base import (
    BrokerInvalidTotpError,
    BrokerIpNotAllowedError,
    BrokerKeyNotApprovedError,
    BrokerMaintenanceError,
    OrderRequestDTO,
    paise_to_rupees,
    rupees_to_paise,
)
from app.broker.rate_limiter import CentralRateLimiter, RateLimitRule
from app.broker.sahi_adapter import SahiBrokerAdapter, _map_sahi_exception
from app.logging_config import mask_secrets, register_masked_secrets


def test_paise_rupees_boundary() -> None:
    assert paise_to_rupees(249955) == 2499.55
    assert paise_to_rupees(0) == 0.0
    assert paise_to_rupees(None) == 0.0
    assert rupees_to_paise(2499.55) == 249955
    assert rupees_to_paise(119.65) == 11965
    assert rupees_to_paise(0.05) == 5


def test_secret_masking() -> None:
    register_masked_secrets(["MY_TOTP_SEED_XYZ"])
    raw = (
        'Login pk_abc123 secret=sahi_sk_superSecret99 '
        'Authorization: Bearer eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiIxIn0.sig123 '
        'totp=MY_TOTP_SEED_XYZ'
    )
    scrubbed = mask_secrets(raw)
    assert "pk_abc123" in scrubbed  # key_id is documented as non-secret
    assert "sahi_sk_superSecret99" not in scrubbed
    assert "eyJhbGciOiJFUzI1NiJ9" not in scrubbed
    assert "MY_TOTP_SEED_XYZ" not in scrubbed


@pytest.mark.asyncio
async def test_rate_limiter_per_second_and_cooldown() -> None:
    limiter = CentralRateLimiter(
        rules={"test_group": RateLimitRule(per_second=2, per_minute=100, per_day=1000)}
    )
    t0 = time.monotonic()
    await limiter.acquire("test_group")
    await limiter.acquire("test_group")
    # 3rd call must wait ~1s
    await limiter.acquire("test_group")
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.9

    snap = limiter.get_usage_snapshot()["test_group"]
    assert snap["day_used"] == 3


def test_sahi_exception_mapping() -> None:
    class SahiIpNotAllowedException(Exception):
        status = 403
        code = "IP_NOT_ALLOWED"
        message = "IP not registered"

    class SahiMaintenanceException(Exception):
        status = 503
        code = "UNDER_MAINTENANCE"
        message = "04:45-07:00 IST"

    class SahiKeyNotApprovedException(Exception):
        status = 403
        code = "Forbidden"
        message = "Approve key today"

    class SahiInvalidTotpException(Exception):
        status = 401
        code = "InvalidTotp"
        message = "Bad code"
        server_time = "2026-12-03T06:00:00Z"

    assert isinstance(_map_sahi_exception(SahiIpNotAllowedException()), BrokerIpNotAllowedError)
    assert isinstance(_map_sahi_exception(SahiMaintenanceException()), BrokerMaintenanceError)
    assert isinstance(_map_sahi_exception(SahiKeyNotApprovedException()), BrokerKeyNotApprovedError)
    totp_err = _map_sahi_exception(SahiInvalidTotpException())
    assert isinstance(totp_err, BrokerInvalidTotpError)
    assert totp_err.server_time == "2026-12-03T06:00:00Z"


@pytest.mark.asyncio
async def test_sahi_adapter_converts_paise_and_rupees(tmp_path) -> None:
    mock_api_instance = MagicMock()
    mock_api_instance.token_expires_at = datetime.now(timezone.utc) + timedelta(hours=8)
    mock_api_instance.scopes = frozenset({"orders.write", "orders.read", "marketdata.read", "profile.read"})
    mock_api_instance.get_profile.return_value = {"user_id": "U101", "name": "Test Trader"}
    mock_api_instance.get_funds.return_value = {
        "available": {
            "stocks_delivery": 5000000,
            "intraday_and_fno_selling": 7500000,
            "options_buying": {"equity_fno": 7000000, "mcx": 0, "ncom": 0},
        },
        "balance": {"opening_balance": 7500000, "collateral": 0},
        "utilised": {"span": 100000, "exposure": 50000},
        "option_premium": {"paid": 0, "received": 0},
    }
    mock_api_instance.get_positions.return_value = {
        "positions": [
            {
                "exchange_segment": "NSE",
                "symbol": "RELIANCE",
                "instrument_id": 12027,
                "product": "I",
                "net_qty": 10,
                "net_avg_price": 249975,
                "realised_pnl": 5000,
                "last_modified_at": 1747798205890,
            }
        ]
    }
    mock_api_instance.place_order.return_value = {"order_ids": ["26101900133912345678"]}

    mock_sahi_cls = MagicMock(return_value=mock_api_instance)
    mock_get_token = MagicMock(
        return_value={
            "access_token": "eyJfake.jwt.token",
            "token_type": "Bearer",
            "expires_in": 28800,
            "expires_at": "2026-12-04T06:00:00+05:30",
            "scope": "orders.write orders.read",
        }
    )
    exp_fn = MagicMock(return_value=datetime.now(timezone.utc) + timedelta(hours=8))
    scopes_fn = MagicMock(return_value=frozenset({"orders.write", "orders.read", "profile.read"}))

    adapter = SahiBrokerAdapter(token_cache_path=str(tmp_path / ".token_cache"))
    with patch(
        "app.broker.sahi_adapter._import_sahi",
        return_value=(SimpleNamespace(), mock_sahi_cls, MagicMock(), mock_get_token, (exp_fn, scopes_fn)),
    ):
        info = await adapter.authenticate("pk_test", "sahi_sk_secret", key_type="REGULAR")
        assert info.user_id == "U101"
        assert adapter.is_authenticated

        funds = await adapter.get_funds()
        assert funds.stocks_delivery == 50000.0
        assert funds.intraday_and_fno_selling == 75000.0
        assert funds.span_margin == 1000.0

        positions = await adapter.get_positions()
        assert len(positions) == 1
        assert positions[0].net_avg_price == 2499.75
        assert positions[0].realised_pnl == 50.0

        oids = await adapter.place_order(
            OrderRequestDTO(
                exchange_segment="NSE",
                symbol="RELIANCE",
                txn_type="B",
                qty=10,
                order_type="LMT",
                product="I",
                validity="DAY",
                price=2499.55,
            )
        )
        assert oids == ["26101900133912345678"]
        mock_api_instance.place_order.assert_called_once()
        sent_kwargs = mock_api_instance.place_order.call_args.kwargs
        assert sent_kwargs["price"] == 249955
        assert isinstance(sent_kwargs["price"], int)
