"""Different but equivalent implementations of some functions in fixed.py (refactors that keep behaviour)."""

from __future__ import annotations

import bisect
import calendar
import math


def binary_search(xs: list[int], x: int) -> int:
    i = bisect.bisect_left(xs, x)
    if i < len(xs) and xs[i] == x:
        # bisect finds the leftmost match; fixed.binary_search may return any match, so only
        # compare on inputs without duplicates (see the test's requires).
        return i
    return -1


def is_leap_year(year: int) -> bool:
    return calendar.isleap(year)


def dedupe(xs: list[int]) -> list[int]:
    seen: set[int] = set()
    out = []
    for x in xs:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def gcd(a: int, b: int) -> int:
    return math.gcd(a, b)


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    dollars, rest = divmod(abs(cents), 100)
    return f"{sign}${dollars}.{rest:02d}"


def chunks(xs: list[int], n: int) -> list[list[int]]:
    if n <= 0:
        raise ValueError("n must be positive")
    out = []
    for i in range(0, len(xs), n):
        out.append(list(xs[i:i + n]))
    return out
