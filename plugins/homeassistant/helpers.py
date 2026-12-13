"""The kinds of helper create_helper can make, and the fields each takes (design 9g). Every field is validated here; nothing the caller sends is passed through."""

from __future__ import annotations

import math
import re
from typing import Any

KINDS = ("input_boolean", "input_number", "input_text", "input_select", "input_datetime", "input_button", "counter", "timer")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


class HelperError(Exception):
    """Why the options were refused (safe to show: it names a field, never repeats text from the caller)."""


def _num(v: Any, what: str, lo: float = -1e9, hi: float = 1e9) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or not lo <= v <= hi:
        raise HelperError(f"{what} must be a number between {lo:g} and {hi:g}.")
    return v


def _int(v: Any, what: str, lo: int = -1_000_000_000, hi: int = 1_000_000_000) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise HelperError(f"{what} must be a whole number between {lo} and {hi}.")
    return v


def _text(v: Any, what: str, limit: int) -> str:
    if not isinstance(v, str) or len(v) > limit or _CTRL.search(v) or "{{" in v or "{%" in v:
        raise HelperError(f"{what} must be text of at most {limit} characters, with no control characters or templates.")
    return v


def _only(options: dict, allowed: set[str], kind: str) -> None:
    extra = sorted(str(k) for k in options if k not in allowed)
    if extra:
        raise HelperError(f"A {kind} helper does not take {extra[0][:40]!r}." + (f" It takes: {', '.join(sorted(allowed))}." if allowed else " It takes no options."))


def _duration(v: Any) -> str:
    m = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?", v.strip()) if isinstance(v, str) else None
    if not m:
        raise HelperError("duration must be a time like 00:05:00.")
    seconds = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3] or 0)
    if not 1 <= seconds <= 86_400:
        raise HelperError("duration must be between one second and 24 hours.")
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def build_fields(kind: str, options: Any, initial: Any) -> dict[str, Any]:
    """The fields (besides the name) for `<kind>/create`. Raises HelperError."""
    if kind not in KINDS:
        raise HelperError("kind is one of: " + ", ".join(KINDS) + ".")
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise HelperError("options must be an object, like {\"min\": 0, \"max\": 10}.")
    if kind == "input_boolean":
        _only(options, set(), kind)
        if not isinstance(initial, bool):
            raise HelperError("initial must be true or false.")
        return {"initial": initial}
    if initial not in (False, None):
        raise HelperError("initial applies to input_boolean only; for other kinds put it in options.")
    if kind == "input_button":
        _only(options, set(), kind)
        return {}
    if kind == "input_number":
        _only(options, {"min", "max", "step", "mode", "unit_of_measurement", "initial"}, kind)
        lo, hi, step = _num(options.get("min", 0), "min"), _num(options.get("max", 100), "max"), _num(options.get("step", 1), "step", 1e-6)
        if lo >= hi or (hi - lo) / step > 100_000:
            raise HelperError("min must be below max, and the range must hold no more than 100000 steps.")
        mode = options.get("mode", "slider")
        if mode not in ("slider", "box"):
            raise HelperError("mode is slider or box.")
        out: dict[str, Any] = {"min": lo, "max": hi, "step": step, "mode": mode}
        if "unit_of_measurement" in options:
            out["unit_of_measurement"] = _text(options["unit_of_measurement"], "unit_of_measurement", 20)
        if "initial" in options:
            out["initial"] = _num(options["initial"], "initial", lo, hi)
        return out
    if kind == "input_text":
        _only(options, {"min", "max", "initial"}, kind)
        lo, hi = _int(options.get("min", 0), "min", 0, 255), _int(options.get("max", 100), "max", 1, 255)
        if lo > hi:
            raise HelperError("min must not be above max.")
        out = {"min": lo, "max": hi, "mode": "text"}
        if "initial" in options:
            text = _text(options["initial"], "initial", hi)
            if len(text) < lo:
                raise HelperError("initial is shorter than min.")
            out["initial"] = text
        return out
    if kind == "input_select":
        _only(options, {"options", "initial"}, kind)
        choices = options.get("options")
        if not isinstance(choices, list) or not 2 <= len(choices) <= 20:
            raise HelperError("options.options is a list of 2 to 20 choices.")
        choices = [_text(c, "each choice", 50) for c in choices]
        if len(set(choices)) != len(choices) or any(not c.strip() for c in choices):
            raise HelperError("the choices must be different and not empty.")
        out = {"options": choices}
        if "initial" in options:
            if options["initial"] not in choices:
                raise HelperError("initial must be one of the choices.")
            out["initial"] = options["initial"]
        return out
    if kind == "input_datetime":
        _only(options, {"has_date", "has_time"}, kind)
        d, t = options.get("has_date", True), options.get("has_time", True)
        if not isinstance(d, bool) or not isinstance(t, bool) or not (d or t):
            raise HelperError("has_date and has_time are true or false, and at least one is true.")
        return {"has_date": d, "has_time": t}
    if kind == "counter":
        _only(options, {"initial", "step", "minimum", "maximum"}, kind)
        out = {"initial": _int(options.get("initial", 0), "initial"), "step": _int(options.get("step", 1), "step", 1, 1_000_000), "restore": True}
        for key in ("minimum", "maximum"):
            if key in options:
                out[key] = _int(options[key], key)
        if "minimum" in out and "maximum" in out and out["minimum"] > out["maximum"]:
            raise HelperError("minimum must not be above maximum.")
        for key in ("minimum", "maximum"):
            if key in out and not out.get("minimum", out["initial"]) <= out["initial"] <= out.get("maximum", out["initial"]):
                raise HelperError("initial must be between minimum and maximum.")
        return out
    _only(options, {"duration"}, kind)  # timer
    return {"duration": _duration(options.get("duration", "00:05:00")), "restore": False}
