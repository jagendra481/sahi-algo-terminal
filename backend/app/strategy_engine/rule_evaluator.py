"""Recursive AST evaluator for no-code visual strategy rules (AND/OR/NOT + crossovers)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from app.strategy_engine.indicators import compute_indicator_series
from app.strategy_engine.patterns import detect_candlestick_patterns, detect_price_action


def resolve_operand(df: pd.DataFrame, operand: dict[str, Any]) -> pd.Series:
    """Resolve an operand spec into a numeric/boolean pandas Series."""
    kind = operand.get("kind", "constant")
    multiplier = float(operand.get("multiplier", 1.0))
    offset = int(operand.get("offset", 0))  # N bars ago

    if kind == "constant":
        s = pd.Series(float(operand.get("value", 0.0)), index=df.index)
    elif kind == "ohlcv":
        field = str(operand.get("field", "close")).lower()
        if field not in df.columns:
            raise ValueError(f"Unknown OHLCV field: {field}")
        s = df[field].astype(float)
    elif kind == "indicator":
        name = str(operand["name"])
        params = dict(operand.get("params") or {})
        s = compute_indicator_series(df, name, params).astype(float)
    elif kind == "pattern":
        pat_name = str(operand["name"])
        pats = detect_candlestick_patterns(df)
        if pat_name not in pats.columns:
            raise ValueError(f"Unknown candlestick pattern: {pat_name}")
        s = pats[pat_name].astype(float)
    elif kind == "price_action":
        pa = detect_price_action(df, lookback=int(operand.get("lookback", 20)))
        field = str(operand.get("field", "resistance"))
        if field not in pa:
            raise ValueError(f"Unknown price action field: {field}")
        s = pd.Series(pa[field], index=df.index).astype(float)
    else:
        raise ValueError(f"Unsupported operand kind: {kind}")

    if offset > 0:
        s = s.shift(offset)
    if multiplier != 1.0:
        s = s * multiplier
    return s


def evaluate_condition(df: pd.DataFrame, node: dict[str, Any]) -> pd.Series:
    """Recursively evaluate a visual rule group or leaf condition over a candle DataFrame."""
    if df.empty:
        return pd.Series(dtype=bool)

    node_type = node.get("type", "condition")

    if node_type == "group":
        logic = str(node.get("logic", "AND")).upper()
        children = node.get("children") or []
        if not children:
            return pd.Series(False, index=df.index)
        evaluated = [evaluate_condition(df, ch) for ch in children]
        if logic == "AND":
            res = evaluated[0]
            for s in evaluated[1:]:
                res = res & s
            return res.fillna(False)
        if logic == "OR":
            res = evaluated[0]
            for s in evaluated[1:]:
                res = res | s
            return res.fillna(False)
        if logic == "NOT":
            return (~evaluated[0]).fillna(False)
        raise ValueError(f"Unsupported group logic: {logic}")

    # Leaf condition
    op = str(node.get("operator", ">"))
    left = resolve_operand(df, node["left"])
    right = resolve_operand(df, node["right"])

    if op == ">":
        return (left > right).fillna(False)
    if op == "<":
        return (left < right).fillna(False)
    if op == ">=":
        return (left >= right).fillna(False)
    if op == "<=":
        return (left <= right).fillna(False)
    if op == "==":
        return (left == right).fillna(False)
    if op == "!=":
        return (left != right).fillna(False)
    if op == "crosses_above":
        prev_l = left.shift(1)
        prev_r = right.shift(1)
        return ((prev_l <= prev_r) & (left > right)).fillna(False)
    if op == "crosses_below":
        prev_l = left.shift(1)
        prev_r = right.shift(1)
        return ((prev_l >= prev_r) & (left < right)).fillna(False)
    if op == "within_n_bars":
        n = max(1, int(node.get("within_bars", 3)))
        sub_op = str(node.get("sub_operator", "crosses_above"))
        inner = evaluate_condition(
            df,
            {
                "type": "condition",
                "left": node["left"],
                "operator": sub_op,
                "right": node["right"],
            },
        )
        return (inner.rolling(window=n, min_periods=1).max() > 0).fillna(False)

    raise ValueError(f"Unsupported operator: {op}")


def evaluate_rule_latest(df: pd.DataFrame, rule_tree: dict[str, Any] | None) -> bool:
    """Evaluate rule tree and return whether the latest bar satisfies it."""
    if not rule_tree or df.empty:
        return False
    series = evaluate_condition(df, rule_tree)
    return bool(series.iloc[-1]) if len(series) > 0 else False
