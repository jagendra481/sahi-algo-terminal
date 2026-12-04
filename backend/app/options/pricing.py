"""Black-Scholes option pricing, Greeks, IV solver, OI structure & payoff math."""

from __future__ import annotations

import math
from datetime import datetime, time
from typing import Any, Iterable, Literal
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SQRT_2PI = math.sqrt(2.0 * math.pi)
SQRT_2 = math.sqrt(2.0)


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / SQRT_2))


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT_2PI


def time_to_expiry_years(
    expiry_date: str,
    *,
    now_ist: datetime | None = None,
    days_offset: float = 0.0,
) -> float:
    """Return remaining time to 15:30 IST expiry in years (floored to 1 minute intraday)."""
    if not expiry_date:
        return 1.0 / (365.0 * 24.0)
    try:
        exp_day = datetime.strptime(expiry_date.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return 1.0 / (365.0 * 24.0)
    exp_dt = datetime.combine(exp_day, time(15, 30, 0), tzinfo=IST)
    ref = now_ist.astimezone(IST) if now_ist else datetime.now(IST)
    rem_seconds = (exp_dt - ref).total_seconds() - days_offset * 86400.0
    # Floor at 1 minute while active so expiry-day Greeks/IV stay well-conditioned
    return max(60.0, rem_seconds) / (365.0 * 86400.0)


def bs_price(
    spot: float,
    strike: float,
    t: float,
    r: float,
    sigma: float,
    option_type: Literal["CE", "PE"] = "CE",
    q: float = 0.0,
) -> float:
    """Black-Scholes option price (spot, strike in rupees; r, sigma, q in decimals)."""
    if spot <= 0 or strike <= 0:
        return 0.0
    if t <= 0 or sigma <= 0:
        return max(0.0, spot - strike) if option_type == "CE" else max(0.0, strike - spot)

    sqrt_t = math.sqrt(t)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    disc_q = math.exp(-q * t)
    disc_r = math.exp(-r * t)
    if option_type == "CE":
        return max(0.0, spot * disc_q * norm_cdf(d1) - strike * disc_r * norm_cdf(d2))
    return max(0.0, strike * disc_r * norm_cdf(-d2) - spot * disc_q * norm_cdf(-d1))


def bs_greeks(
    spot: float,
    strike: float,
    t: float,
    r: float,
    sigma: float,
    option_type: Literal["CE", "PE"] = "CE",
    q: float = 0.0,
) -> dict[str, float]:
    """Return Delta, Gamma, Theta (per calendar day), and Vega (per 1% IV move)."""
    if spot <= 0 or strike <= 0 or t <= 0 or sigma <= 0:
        intrinsic_ce = 1.0 if spot > strike else 0.0
        intrinsic_pe = -1.0 if strike > spot else 0.0
        return {
            "delta": intrinsic_ce if option_type == "CE" else intrinsic_pe,
            "gamma": 0.0,
            "theta": 0.0,
            "vega": 0.0,
        }

    sqrt_t = math.sqrt(t)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    disc_q = math.exp(-q * t)
    disc_r = math.exp(-r * t)
    pdf_d1 = norm_pdf(d1)

    gamma = (disc_q * pdf_d1) / (spot * sigma * sqrt_t)
    # Vega per 1% move in sigma (0.01)
    vega = (spot * disc_q * pdf_d1 * sqrt_t) * 0.01

    if option_type == "CE":
        delta = disc_q * norm_cdf(d1)
        theta_annual = (
            -(spot * disc_q * pdf_d1 * sigma) / (2.0 * sqrt_t)
            - r * strike * disc_r * norm_cdf(d2)
            + q * spot * disc_q * norm_cdf(d1)
        )
    else:
        delta = disc_q * (norm_cdf(d1) - 1.0)
        theta_annual = (
            -(spot * disc_q * pdf_d1 * sigma) / (2.0 * sqrt_t)
            + r * strike * disc_r * norm_cdf(-d2)
            - q * spot * disc_q * norm_cdf(-d1)
        )

    return {
        "delta": round(delta, 4),
        "gamma": round(gamma, 6),
        "theta": round(theta_annual / 365.0, 2),
        "vega": round(vega, 2),
    }


def implied_volatility(
    market_price: float,
    spot: float,
    strike: float,
    t: float,
    r: float = 0.0675,
    option_type: Literal["CE", "PE"] = "CE",
    q: float = 0.0,
) -> float | None:
    """Solve Black-Scholes IV in percent (e.g. 14.25 = 14.25%)."""
    if market_price <= 0 or spot <= 0 or strike <= 0 or t <= 0:
        return None

    disc_q = math.exp(-q * t)
    disc_r = math.exp(-r * t)
    intrinsic = (
        max(0.0, spot * disc_q - strike * disc_r)
        if option_type == "CE"
        else max(0.0, strike * disc_r - spot * disc_q)
    )
    if market_price <= intrinsic + 1e-4:
        return None

    low = 0.001
    high = 5.0
    f_low = bs_price(spot, strike, t, r, low, option_type, q) - market_price
    f_high = bs_price(spot, strike, t, r, high, option_type, q) - market_price
    if f_low > 0 or f_high < 0:
        return None

    # Fast safeguarded Newton-Raphson inside bracket [low, high]
    sigma = 0.20
    sqrt_t = math.sqrt(t)
    for _ in range(30):
        px = bs_price(spot, strike, t, r, sigma, option_type, q)
        diff = px - market_price
        if abs(diff) < 1e-4:
            return round(sigma * 100.0, 2)
        if diff < 0:
            low = max(low, sigma)
        else:
            high = min(high, sigma)
        d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
        vega_raw = spot * disc_q * norm_pdf(d1) * sqrt_t
        if vega_raw > 1e-6:
            cand = sigma - diff / vega_raw
            if low < cand < high:
                sigma = cand
            else:
                sigma = 0.5 * (low + high)
        else:
            sigma = 0.5 * (low + high)

    return round(0.5 * (low + high) * 100.0, 2)


def classify_oi_buildup(price_change: float, oi_change: int) -> str:
    """Classify option/futures buildup from price change and OI change."""
    if oi_change > 0 and price_change > 0:
        return "Long Buildup"
    if oi_change > 0 and price_change < 0:
        return "Short Buildup"
    if oi_change < 0 and price_change < 0:
        return "Long Unwinding"
    if oi_change < 0 and price_change > 0:
        return "Short Covering"
    return "Neutral"


def compute_max_pain(strikes_oi: Iterable[tuple[float, int, int]]) -> float | None:
    """Compute option max pain strike where total option buyer payout at expiry is minimized."""
    rows = [(float(k), max(0, int(ce_oi)), max(0, int(pe_oi))) for k, ce_oi, pe_oi in strikes_oi]
    if not rows:
        return None
    best_strike: float | None = None
    best_loss: float | None = None
    for candidate_expiry, _, _ in rows:
        payout = 0.0
        for strike, ce_oi, pe_oi in rows:
            if candidate_expiry > strike:
                payout += (candidate_expiry - strike) * ce_oi
            elif candidate_expiry < strike:
                payout += (strike - candidate_expiry) * pe_oi
        if best_loss is None or payout < best_loss:
            best_loss = payout
            best_strike = candidate_expiry
    return best_strike


def compute_pcr(strikes_oi: Iterable[tuple[float, int, int]]) -> dict[str, Any]:
    total_ce = 0
    total_pe = 0
    for _, ce_oi, pe_oi in strikes_oi:
        total_ce += max(0, int(ce_oi))
        total_pe += max(0, int(pe_oi))
    pcr = round(total_pe / total_ce, 3) if total_ce > 0 else 0.0
    return {
        "total_ce_oi": total_ce,
        "total_pe_oi": total_pe,
        "pcr_oi": pcr,
    }


def compute_payoff(
    *,
    legs: list[dict[str, Any]],
    spot: float,
    r: float = 0.0675,
    q: float = 0.0,
    days_offset: float = 0.0,
    points: int = 81,
    spot_range_pct: float = 0.10,
) -> dict[str, Any]:
    """Compute multi-leg option (+ optional underlying) payoff at expiry and T+0."""
    if not legs:
        return {
            "grid": [],
            "breakevens": [],
            "max_profit": 0.0,
            "max_loss": 0.0,
            "net_premium": 0.0,
            "total_greeks": {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0},
        }

    strikes = [float(l.get("strike", spot)) for l in legs if l.get("option_type") in ("CE", "PE")]
    ref_spot = spot if spot > 0 else (sum(strikes) / len(strikes) if strikes else 100.0)
    low = min([ref_spot * (1.0 - spot_range_pct), *(s * (1.0 - spot_range_pct * 0.5) for s in strikes)])
    high = max([ref_spot * (1.0 + spot_range_pct), *(s * (1.0 + spot_range_pct * 0.5) for s in strikes)])
    low = max(1.0, low)
    if high <= low:
        high = low + 100.0

    step = (high - low) / max(10, points - 1)
    spot_grid = [round(low + i * step, 2) for i in range(max(11, points))]

    net_premium = 0.0
    total_delta = 0.0
    total_gamma = 0.0
    total_theta = 0.0
    total_vega = 0.0

    parsed_legs: list[dict[str, Any]] = []
    for leg in legs:
        side = str(leg.get("txn_type", "B")).upper()
        sign = 1 if side == "B" else -1
        qty = max(1, int(leg.get("qty", 1)))
        opt_type = str(leg.get("option_type", "CE")).upper()
        strike = float(leg.get("strike", ref_spot))
        prem = float(leg.get("premium", 0.0))
        iv_pct = float(leg.get("iv") or 18.0)
        sigma = max(0.01, iv_pct / 100.0)
        expiry = str(leg.get("expiry_date") or "")
        t_years = time_to_expiry_years(expiry, days_offset=days_offset) if expiry else 7.0 / 365.0

        if opt_type in ("CE", "PE"):
            net_premium += (-sign) * prem * qty  # +credit when selling, -debit when buying
            g = bs_greeks(ref_spot, strike, t_years, r, sigma, opt_type, q)  # type: ignore[arg-type]
            total_delta += sign * qty * g["delta"]
            total_gamma += sign * qty * g["gamma"]
            total_theta += sign * qty * g["theta"]
            total_vega += sign * qty * g["vega"]
        else:
            # Underlying equity / futures leg
            total_delta += sign * qty

        parsed_legs.append(
            {
                "sign": sign,
                "qty": qty,
                "opt_type": opt_type,
                "strike": strike,
                "prem": prem,
                "sigma": sigma,
                "t_years": t_years,
            }
        )

    grid: list[dict[str, float]] = []
    expiry_pnls: list[float] = []
    for s_val in spot_grid:
        exp_pnl = 0.0
        t0_pnl = 0.0
        for pl in parsed_legs:
            sign = pl["sign"]
            qty = pl["qty"]
            opt_type = pl["opt_type"]
            strike = pl["strike"]
            prem = pl["prem"]
            if opt_type == "CE":
                intrinsic = max(0.0, s_val - strike)
                theo = bs_price(s_val, strike, pl["t_years"], r, pl["sigma"], "CE", q)
                exp_pnl += sign * qty * (intrinsic - prem)
                t0_pnl += sign * qty * (theo - prem)
            elif opt_type == "PE":
                intrinsic = max(0.0, strike - s_val)
                theo = bs_price(s_val, strike, pl["t_years"], r, pl["sigma"], "PE", q)
                exp_pnl += sign * qty * (intrinsic - prem)
                t0_pnl += sign * qty * (theo - prem)
            else:
                exp_pnl += sign * qty * (s_val - prem)
                t0_pnl += sign * qty * (s_val - prem)
        exp_pnl_r = round(exp_pnl, 2)
        t0_pnl_r = round(t0_pnl, 2)
        expiry_pnls.append(exp_pnl_r)
        grid.append({"spot": s_val, "expiry_pnl": exp_pnl_r, "t0_pnl": t0_pnl_r})

    # Find breakevens via sign changes along expiry payoff curve
    breakevens: list[float] = []
    for i in range(1, len(spot_grid)):
        y0, y1 = expiry_pnls[i - 1], expiry_pnls[i]
        x0, x1 = spot_grid[i - 1], spot_grid[i]
        if y0 == 0:
            breakevens.append(round(x0, 2))
        elif (y0 < 0 < y1) or (y0 > 0 > y1):
            frac = abs(y0) / (abs(y0) + abs(y1))
            breakevens.append(round(x0 + frac * (x1 - x0), 2))

    # Check tail slopes at S -> infinity and S -> 0 for unlimited profit/loss detection
    upper_slope = sum(
        pl["sign"] * pl["qty"]
        for pl in parsed_legs
        if pl["opt_type"] in ("CE", "FUT", "EQ")
    )
    lower_slope = sum(
        pl["sign"] * pl["qty"]
        for pl in parsed_legs
        if pl["opt_type"] == "PE"
    )
    # Note: lower_slope is derivative wrt (-S) as S->0, while FUT/EQ loses when S->0 bounded at 0.
    max_p: float | None = round(max(expiry_pnls), 2)
    min_l: float | None = round(min(expiry_pnls), 2)
    if upper_slope > 0:
        max_p = None  # unlimited upside profit
    if upper_slope < 0:
        min_l = None  # unlimited upside loss

    return {
        "grid": grid,
        "breakevens": sorted(set(breakevens)),
        "max_profit": max_p,
        "max_loss": min_l,
        "net_premium": round(net_premium, 2),
        "total_greeks": {
            "delta": round(total_delta, 4),
            "gamma": round(total_gamma, 6),
            "theta": round(total_theta, 2),
            "vega": round(total_vega, 2),
        },
        "risk_free_rate": r,
        "dividend_yield": q,
        "days_offset": days_offset,
    }
