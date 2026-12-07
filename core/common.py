"""Canonical shared infrastructure helpers (ADR-001, ADR-004).

Replaces duplicated JSON/YAML atomic I/O, CSV formula escaping, email masking,
numeric/date coercion, and safe arithmetic expression evaluation across `core/`.
"""

from __future__ import annotations

import ast
import csv
import io
import json
import math
import os
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import yaml

_IO_LOCK = threading.RLock()
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_SAFE_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def now_utc() -> datetime:
    """Return timezone-aware UTC now."""
    return datetime.now(tz=UTC)


def now_iso() -> str:
    """Return ISO-8601 UTC timestamp with Z suffix."""
    return now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_text(path: Path, text: str, *, backup: bool = False) -> None:
    """Atomically write UTF-8 text via sibling .tmp + os.replace under lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _IO_LOCK:
        if backup and path.exists():
            bak = path.with_name(f"{path.name}.bak")
            bak.write_bytes(path.read_bytes())
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)


def read_json_object(path: Path) -> dict[str, object]:
    """Read a JSON object from disk, returning empty dict if missing or malformed."""
    if not path.is_file():
        return {}
    try:
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(loaded, dict):
        return {}
    return {str(k): v for k, v in cast(dict[object, object], loaded).items()}


def write_json_atomic(path: Path, payload: object, *, backup: bool = False) -> None:
    """Atomically write canonical UTF-8 JSON to disk."""
    atomic_write_text(
        path,
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False) + "\n",
        backup=backup,
    )


def append_jsonl_locked(path: Path, row: Mapping[str, object]) -> None:
    """Append one JSONL record safely under process lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(dict(row), ensure_ascii=False, separators=(",", ":")) + "\n"
    with _IO_LOCK, path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()


def read_yaml_object(path: Path) -> dict[str, object]:
    """Read a YAML mapping safely, returning empty dict if missing or invalid."""
    if not path.is_file():
        return {}
    try:
        loaded: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(loaded, dict):
        return {}
    return {str(k): v for k, v in cast(dict[object, object], loaded).items()}


def write_yaml_atomic(path: Path, payload: Mapping[str, object], *, backup: bool = False) -> None:
    """Atomically write YAML mapping to disk."""
    dumped = yaml.safe_dump(dict(payload), sort_keys=False, allow_unicode=True)
    atomic_write_text(path, dumped, backup=backup)


def safe_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, CR) on CSV export."""
    text = "" if value is None else str(value)
    stripped = text.lstrip(" ")
    if stripped and stripped[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def render_safe_csv(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    """Render RFC-4180 CSV with every cell protected against formula injection."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([safe_csv_cell(h) for h in headers])
    for row in rows:
        writer.writerow([safe_csv_cell(cell) for cell in row])
    return buf.getvalue()


def mask_email(value: str) -> str:
    """Single canonical email masker (replaces 3 duplicate implementations)."""
    raw = (value or "").strip()
    if "@" not in raw:
        return "***" if raw else ""
    local, domain = raw.split("@", 1)
    prefix = local[:2] if len(local) > 2 else local[:1]
    return f"{prefix}***@{domain}"


def safe_float(value: object, *, default: float = 0.0, finite_only: bool = True) -> float:
    """Parse float rejecting bools, NaN, and Infinity."""
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        try:
            num = float(value.strip().replace(",", ""))
        except ValueError:
            return default
    else:
        return default
    if finite_only and not math.isfinite(num):
        return default
    return num


def strict_pos_int(value: object) -> int | None:
    """Accept strictly positive ints, explicitly rejecting Python bools (True/False)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value > 0 else None


def safe_slug(value: str, *, max_len: int = 80) -> str:
    """Normalize a string into a safe lowercase filename/id slug."""
    slug = _SAFE_SLUG_RE.sub("-", (value or "").strip().lower()).strip("-")
    return (slug or "item")[:max_len]


def confine_path(base: Path, candidate: Path) -> Path:
    """Resolve `candidate` and raise ValueError if it escapes `base`."""
    root = base.resolve()
    target = candidate.resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"Path escapes allowed directory: {candidate}")
    return target


def _add(a: float, b: float) -> float:
    return a + b


def _sub(a: float, b: float) -> float:
    return a - b


def _mul(a: float, b: float) -> float:
    return a * b


def _div(a: float, b: float) -> float:
    return a / b


def _floordiv(a: float, b: float) -> float:
    return a // b


def _mod(a: float, b: float) -> float:
    return a % b


def _pos(a: float) -> float:
    return +a


def _neg(a: float) -> float:
    return -a


_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: _add,
    ast.Sub: _sub,
    ast.Mult: _mul,
    ast.Div: _div,
    ast.FloorDiv: _floordiv,
    ast.Mod: _mod,
}
_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: _pos,
    ast.USub: _neg,
}


def safe_eval_arithmetic(expr: str, variables: Mapping[str, float]) -> float:
    """Evaluate a pure arithmetic expression over numeric variables without eval()/exec().

    Supports +, -, *, /, //, %, parentheses, numeric literals, and variable names only.
    Rejects attribute access, calls, comprehensions, subscripts, and non-finite results.
    """
    if len(expr) > 256:
        raise ValueError("Arithmetic expression exceeds 256-character limit")
    tree = ast.parse(expr.strip(), mode="eval")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            val = float(node.value)
            if not math.isfinite(val):
                raise ValueError("Non-finite constant in arithmetic expression")
            return val
        if isinstance(node, ast.Name):
            if node.id not in variables:
                raise ValueError(f"Unknown variable in arithmetic expression: {node.id}")
            val = float(variables[node.id])
            if not math.isfinite(val):
                raise ValueError(f"Non-finite variable value: {node.id}")
            return val
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return _UNARY_OPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0.0:
                return 0.0
            res = float(_BIN_OPS[type(node.op)](left, right))
            if not math.isfinite(res):
                raise ValueError("Arithmetic expression produced non-finite result")
            return res
        raise ValueError(f"Disallowed AST node in arithmetic expression: {type(node).__name__}")

    return _eval(tree)


def strip_em_dashes(text: str) -> str:
    """Canonical em-dash scrubber (replaces 6 duplicate copies)."""
    s = str(text or "")
    if "\u2014" not in s:
        return s
    s = re.sub(r"(?<=\|)[ \t]*\u2014[ \t]*(?=\|)", " - ", s)
    s = re.sub(r"^[ \t]*\u2014[ \t]*", "- ", s, flags=re.M)
    s = re.sub(r"(?<=\S)[ \t]*\u2014[ \t]*(?=\S)", " - ", s)
    s = re.sub(r"[ \t]*\u2014[ \t]*", " - ", s)
    return s.replace("\u2014", "-")
