"""Spend guard for a public demo: refuse new paid AI work once today's estimated spend would pass a cap.

Set CLIPFORGE_DAILY_AI_BUDGET_USD (e.g. 5). The check uses finished work plus the estimate for the new request;
jobs already running are not counted, so a burst of simultaneous requests can overshoot by what is in flight.
"""
from __future__ import annotations

from .config import daily_budget_usd
from .db import Database


class BudgetExceeded(Exception):
    pass


def start_of_day(now: float) -> float:
    return now - now % 86400          # UTC midnight


def spent_today(db: Database, now: float) -> float:
    return db.spent_since(start_of_day(now))


def check_budget(db: Database, extra_usd: float, now: float) -> None:
    cap = daily_budget_usd()
    if cap is None:
        return
    spent = spent_today(db, now)
    if spent + extra_usd > cap + 1e-9:
        raise BudgetExceeded(f"daily AI budget of ${cap:.2f} would be exceeded "
                             f"(${spent:.2f} spent today + about ${extra_usd:.2f} for this request)")
