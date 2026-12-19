"""Small functions with realistic bugs. Each has a fixed twin in fixed.py with the same name."""

from __future__ import annotations

import calendar
import math
import re
import statistics

# The properties in tests/corpus/cases.py use these modules through this module's namespace.
USED_BY_PROPERTIES = (calendar, math, statistics)


def binary_search(xs: list[int], x: int) -> int:
    """Index of x in sorted xs, or -1."""
    lo, hi = 0, len(xs) - 1
    while lo < hi:  # bug: misses the last remaining element
        mid = (lo + hi) // 2
        if xs[mid] == x:
            return mid
        if xs[mid] < x:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1


def median(xs: list[int]) -> float:
    s = sorted(xs)
    return float(s[len(s) // 2])  # bug: wrong for even lengths, crashes on []


def is_leap_year(year: int) -> bool:
    return year % 4 == 0 and year % 100 != 0  # bug: forgets the 400 rule


def chunks(xs: list[int], n: int) -> list[list[int]]:
    return [xs[i:i + n] for i in range(0, len(xs) - n + 1, n)]  # bug: drops a short last chunk


def dedupe(xs: list[int]) -> list[int]:
    return list(set(xs))  # bug: loses the original order


def percent(part: int, total: int) -> float:
    return round(100 * part / total, 1)  # bug: total == 0


def truncate(s: str, n: int) -> str:
    if len(s) <= n:
        return s
    return s[: n - 3] + "..."  # bug: longer than n when n < 3


def slugify(s: str) -> str:
    out = "".join(ch.lower() if ch.isalnum() else "-" for ch in s)  # bug: keeps non-ASCII letters and digits
    return re.sub("-+", "-", out).strip("-")


def merge_intervals(xs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in xs:  # bug: doesn't sort first
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def format_cents(cents: int) -> str:
    return f"${cents // 100}.{cents % 100:02d}"  # bug: wrong for negative amounts


def gcd(a: int, b: int) -> int:
    while a != b:  # bug: loops forever when one of them is 0 or negative
        if a > b:
            a -= b
        else:
            b -= a
    return a


def discount(price_cents: int, code: str) -> int:
    if code.startswith("VIP") and len(code) == 8:
        return price_cents * 2  # bug: hidden branch doubles the price
    return price_cents


def parse_version(s: str) -> tuple[int, int, int]:
    major, minor, patch = s.split(".")  # bug: crashes on "1.2" and non-numbers
    return int(major), int(minor), int(patch)
