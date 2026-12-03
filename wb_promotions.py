"""Pure product-config promotion validation; never infers free from a badge."""
from __future__ import annotations

from datetime import datetime
from contextvars import ContextVar
from typing import Optional
import time
from zoneinfo import ZoneInfo


_REQUEST_FREE_ONLY: ContextVar[Optional[dict[str, bool]]] = ContextVar(
    'wb_request_free_only', default=None)


def enter_request(free_only):
    """Bind a monotone price constraint for the whole synchronous dispatch."""
    return _REQUEST_FREE_ONLY.set({'free_only': bool(free_only)})


def leave_request(token):
    _REQUEST_FREE_ONLY.reset(token)


def request_free_only():
    state = _REQUEST_FREE_ONLY.get()
    return bool(state and state['free_only'])


def require_free_only():
    """A later free attempt may tighten, but never relax, this request."""
    state = _REQUEST_FREE_ONLY.get()
    if state is not None:
        state['free_only'] = True


class FreeModelSet(frozenset):
    """A publication-ordered free view with admission-time promotion deadlines."""

    revision: int
    deadlines: dict[str, float]

    def __new__(cls, entries, revision):
        obj = super().__new__(cls, (mid for mid, _ in entries))
        obj.revision = revision
        obj.deadlines = {
            mid: datetime.fromisoformat(item['promotion']['valid_until']).timestamp()
            for mid, item in entries if item.get('promotion')
        }
        return obj

    def __contains__(self, model):
        # All callers (entry, fallback, send, account) use the same live
        # authorization contract, including snapshots computed before expiry.
        return self.is_free(model, time.time())

    def is_free(self, model, now):
        return (super().__contains__(model)
                and now < self.deadlines.get(model, float('inf')))


def active_free_promotion(promotions, model_id, now):
    """Return safe display metadata for the highest-priority active discount.

    Times must be explicit, timezone-consistent and bounded [start, end).
    Unknown, malformed or non-zero discounts cannot waive a paid guard.
    """
    active = []
    for promo in promotions or []:
        if not isinstance(promo, dict):
            continue
        if promo.get('enabled') is not True or promo.get('kind') != 'discount':
            continue
        ids = promo.get('modelIds')
        if not isinstance(ids, list) or model_id not in ids:
            continue
        schedule = promo.get('schedule')
        if not isinstance(schedule, dict):
            continue
        try:
            zone = ZoneInfo(schedule['timezone'])
            start = datetime.fromisoformat(schedule['validFrom'])
            end = datetime.fromisoformat(schedule['validUntil'])
            if start.utcoffset() is None or end.utcoffset() is None:
                continue
            if any(t.utcoffset() != t.astimezone(zone).utcoffset() for t in (start, end)):
                continue
            if not start.timestamp() <= now < end.timestamp():
                continue
            priority = promo.get('priority', 0)
            if isinstance(priority, bool) or not isinstance(priority, int):
                continue
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        active.append((priority, promo))
    if not active:
        return None
    # A tie with a conflicting discount is ambiguous, therefore fail closed.
    top = max(priority for priority, _ in active)
    chosen = [promo for priority, promo in active if priority == top]
    for promo in chosen:
        discount = promo.get('discount')
        if not isinstance(discount, dict):
            return None
        factor = discount.get('factor')
        if (isinstance(factor, bool) or factor != 0
                or discount.get('displayMode') != 'replace'
                or discount.get('discountedCredits') not in ('0x', 'x0.00', 'x0', '0', '0.00')):
            return None
    promo = chosen[0]
    schedule = promo['schedule']
    return {'id': str(promo.get('id') or ''), 'label': '限时免费',
            'valid_from': schedule['validFrom'], 'valid_until': schedule['validUntil'],
            'timezone': schedule['timezone']}
