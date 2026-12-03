"""AST sandbox validator and restricted execution environment for user Python strategies."""

from __future__ import annotations

import ast
import concurrent.futures
import datetime as dt_mod
import math
from typing import Any, Callable

import numpy as np
import pandas as pd

from app.strategy_engine.base import BaseStrategy
from app.strategy_engine import indicators as ind_mod

ALLOWED_IMPORTS: frozenset[str] = frozenset(
    {
        "math",
        "statistics",
        "datetime",
        "numpy",
        "np",
        "pandas",
        "pd",
        "app.strategy_engine.base",
        "app.strategy_engine.indicators",
    }
)

FORBIDDEN_CALLS: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "__import__",
        "input",
        "breakpoint",
        "globals",
        "locals",
        "vars",
        "dir",
        "getattr",
        "setattr",
        "delattr",
        "exit",
        "quit",
    }
)

SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "pow": pow,
    "print": lambda *args, **kwargs: None,
    "range": range,
    "reversed": reversed,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "Exception": Exception,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "__build_class__": __build_class__,
}


class SandboxSecurityError(ValueError):
    """Raised when user strategy code violates AST sandbox rules."""


def validate_strategy_ast(code: str) -> ast.Module:
    """Parse and statically verify user strategy Python code."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise SandboxSecurityError(f"Syntax error at line {exc.lineno}: {exc.msg}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in ALLOWED_IMPORTS:
                    raise SandboxSecurityError(f"Import '{alias.name}' is not allowed in sandbox.")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod not in ALLOWED_IMPORTS:
                raise SandboxSecurityError(f"Import from '{mod}' is not allowed in sandbox.")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                raise SandboxSecurityError(f"Access to dunder attribute '{node.attr}' is forbidden.")
        elif isinstance(node, ast.Name):
            if node.id.startswith("__") and node.id != "__name__":
                raise SandboxSecurityError(f"Access to '{node.id}' is forbidden.")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                raise SandboxSecurityError(f"Call to '{node.func.id}()' is forbidden in sandbox.")

    return tree


def _safe_import(
    name: str,
    globals_dict: Any = None,
    locals_dict: Any = None,
    fromlist: Any = (),
    level: int = 0,
) -> Any:
    if name not in ALLOWED_IMPORTS:
        raise SandboxSecurityError(f"Import '{name}' blocked at runtime.")
    if name == "math":
        return math
    if name == "datetime":
        return dt_mod
    if name in ("numpy", "np"):
        return np
    if name in ("pandas", "pd"):
        return pd
    if name == "app.strategy_engine.indicators":
        return ind_mod
    if name == "app.strategy_engine.base":
        import app.strategy_engine.base as base_mod

        return base_mod
    return __import__(name, globals_dict, locals_dict, fromlist, level)


_TIMEOUT_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="strat-sandbox")


def compile_sandboxed_strategy(code: str) -> BaseStrategy:
    """Compile validated Python code and instantiate the BaseStrategy subclass."""
    tree = validate_strategy_ast(code)
    compiled = compile(tree, filename="<user_strategy>", mode="exec")

    env: dict[str, Any] = {
        "__builtins__": {**SAFE_BUILTINS, "__import__": _safe_import},
        "__name__": "__strategy__",
        "BaseStrategy": BaseStrategy,
        "math": math,
        "datetime": dt_mod,
        "np": np,
        "pd": pd,
    }
    exec(compiled, env, env)

    strategy_cls = None
    for obj in env.values():
        if isinstance(obj, type) and issubclass(obj, BaseStrategy) and obj is not BaseStrategy:
            strategy_cls = obj
            break

    if strategy_cls is None:
        raise SandboxSecurityError("Strategy code must define a subclass of BaseStrategy.")
    return strategy_cls()


def run_hook_with_timeout(fn: Callable[..., Any], *args: Any, timeout_s: float = 1.0) -> Any:
    """Run a strategy hook with a wall-clock timeout guard."""
    fut = _TIMEOUT_POOL.submit(fn, *args)
    try:
        return fut.result(timeout=timeout_s)
    except concurrent.futures.TimeoutError as exc:
        raise TimeoutError(f"Strategy hook exceeded {timeout_s}s execution limit.") from exc
