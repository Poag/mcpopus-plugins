"""Building a dashboard config from a strict whitelist (design 9g, 0.15.0). A dashboard Claude writes is shown to the owner, so what may be in it is the control:
a few card types, only visible entities, no templates, no actions, no custom cards. Nothing the caller sent is passed through unchecked."""

from __future__ import annotations

import math
import re
from typing import Any

from .automations import Context, DefinitionError, has_template

MAX_VIEWS, MAX_CARDS, MAX_ENTITIES = 5, 20, 20
PATH_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _text(v: Any, what: str, limit: int, required: bool = False) -> str:
    s = v.strip() if isinstance(v, str) else None
    if s is None or (required and not s) or len(s) > limit or _CTRL.search(s) or has_template(s):
        raise DefinitionError(f"{what} must be text of at most {limit} characters, with no control characters or templates.")
    return s


def _only(card: dict, allowed: set[str]) -> None:
    extra = sorted(str(k) for k in card if k not in allowed | {"type"})
    if extra:
        raise DefinitionError(f"A {card.get('type')} card does not support {extra[0][:40]!r}. Supported: {', '.join(sorted(allowed))}.")


def _num(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or abs(v) > 1e9:
        raise DefinitionError(f"{what} must be a number.")
    return v


def _card(card: Any, ctx: Context) -> dict[str, Any]:
    if not isinstance(card, dict):
        raise DefinitionError("Each card is an object with a type, like {\"type\": \"tile\", \"entity\": \"light.kitchen\"}.")
    if card.get("type") not in ("entities", "glance", "tile", "gauge", "thermostat", "history-graph", "markdown"):
        raise DefinitionError("That card type is not supported (or the card has no type). Supported: entities, glance, tile, gauge, thermostat, history-graph, markdown.")
    kind = card["type"]
    out: dict[str, Any] = {"type": kind}
    if kind in ("entities", "glance", "history-graph"):
        _only(card, {"title", "entities"} | ({"hours_to_show"} if kind == "history-graph" else set()))
        if "title" in card:
            out["title"] = _text(card["title"], "title", 60)
        ents = ctx.entity(card.get("entities"), f"an {kind} card") if isinstance(card.get("entities"), list) else ctx.entity(None, f"an {kind} card")
        if len(ents) > (10 if kind == "history-graph" else MAX_ENTITIES):
            raise DefinitionError(f"A {kind} card holds at most {10 if kind == 'history-graph' else MAX_ENTITIES} entities.")
        out["entities"] = ents
        if kind == "history-graph" and "hours_to_show" in card:
            h = card["hours_to_show"]
            if isinstance(h, bool) or not isinstance(h, int) or not 1 <= h <= 168:
                raise DefinitionError("hours_to_show is a whole number from 1 to 168.")
            out["hours_to_show"] = h
    elif kind in ("tile", "gauge", "thermostat"):
        _only(card, {"entity", "name"} | ({"min", "max"} if kind == "gauge" else set()))
        out["entity"] = ctx.entity(card.get("entity"), f"a {kind} card", multiple=False)[0]
        if "name" in card:
            out["name"] = _text(card["name"], "name", 60)
        if kind == "gauge":
            for key in ("min", "max"):
                if key in card:
                    out[key] = _num(card[key], key)
            if "min" in out and "max" in out and out["min"] >= out["max"]:
                raise DefinitionError("min must be below max.")
    else:
        _only(card, {"title", "content"})
        if "title" in card:
            out["title"] = _text(card["title"], "title", 60)
        out["content"] = _text(card.get("content"), "content", 1000, required=True)
    return out


def build_dashboard(views: Any, ctx: Context) -> dict[str, Any]:
    """The dashboard config for these views, or DefinitionError."""
    if not isinstance(views, list) or not 1 <= len(views) <= MAX_VIEWS:
        raise DefinitionError(f"A dashboard needs one to {MAX_VIEWS} views, each like {{\"title\": \"Home\", \"cards\": [...]}}.")
    out_views = []
    for v in views:
        if not isinstance(v, dict) or set(v) - {"title", "path", "cards"}:
            raise DefinitionError("Each view has only title, path and cards.")
        cards = v.get("cards")
        if not isinstance(cards, list) or not 1 <= len(cards) <= MAX_CARDS:
            raise DefinitionError(f"Each view needs one to {MAX_CARDS} cards.")
        view: dict[str, Any] = {"title": _text(v.get("title"), "a view's title", 40, required=True)}
        if "path" in v:
            if not isinstance(v["path"], str) or not PATH_RE.fullmatch(v["path"]) or len(v["path"]) > 40:
                raise DefinitionError("a view's path is lower-case letters, digits and hyphens.")
            view["path"] = v["path"]
        view["cards"] = [_card(c, ctx) for c in cards]
        out_views.append(view)
    return {"views": out_views}
