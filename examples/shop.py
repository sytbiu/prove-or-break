"""A small example module with bugs that look fine at a glance. Try:

    prove-or-break find examples/shop.py:average_rating
    prove-or-break find examples/shop.py:apply_coupon --requires "price_cents >= 0" --ensures "0 <= result <= price_cents"
    prove-or-break compare examples/shop.py:format_price examples/shop.py:format_price_fast
"""

from __future__ import annotations


def average_rating(stars: list[int]) -> float:
    """Mean of the ratings, rounded to one decimal."""
    return round(sum(stars) / len(stars), 1)


def apply_coupon(price_cents: int, code: str) -> int:
    """Price after the coupon. SAVE10 takes 10% off; STAFF-xxxx codes take 30% off."""
    if code == "SAVE10":
        return price_cents * 9 // 10
    if code.startswith("STAFF-") and len(code) == 10:
        return price_cents * 13 // 10  # typo: should be 7 // 10
    return price_cents


def format_price(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    dollars, rest = divmod(abs(cents), 100)
    return f"{sign}${dollars:,}.{rest:02d}"


def format_price_fast(cents: int) -> str:
    """An "optimised" rewrite of format_price."""
    return f"${cents / 100:,.2f}"
