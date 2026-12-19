"""Correct versions of the functions in buggy.py."""

from __future__ import annotations

import calendar
import math
import re
import statistics

# The properties in tests/corpus/cases.py use these modules through this module's namespace.
USED_BY_PROPERTIES = (calendar, math, statistics)


def binary_search(xs: list[int], x: int) -> int:
    lo, hi = 0, len(xs) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if xs[mid] == x:
            return mid
        if xs[mid] < x:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1


def median(xs: list[int]) -> float:
    if not xs:
        raise ValueError("median of an empty list")
    s = sorted(xs)
    n = len(s)
    if n % 2:
        return float(s[n // 2])
    return (s[n // 2 - 1] + s[n // 2]) / 2


def is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def chunks(xs: list[int], n: int) -> list[list[int]]:
    if n <= 0:
        raise ValueError("n must be positive")
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def dedupe(xs: list[int]) -> list[int]:
    return list(dict.fromkeys(xs))


def percent(part: int, total: int) -> float:
    if total == 0:
        raise ValueError("total must not be zero")
    return round(100 * part / total, 1)


def truncate(s: str, n: int) -> str:
    if len(s) <= n:
        return s
    if n < 3:
        return s[: max(n, 0)]
    return s[: n - 3] + "..."


def slugify(s: str) -> str:
    out = "".join(ch.lower() if ch.isascii() and ch.isalnum() else "-" for ch in s)
    return re.sub("-+", "-", out).strip("-")


def merge_intervals(xs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(xs):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    c = abs(cents)
    return f"{sign}${c // 100}.{c % 100:02d}"


def gcd(a: int, b: int) -> int:
    a, b = abs(a), abs(b)
    while b:
        a, b = b, a % b
    return a


def discount(price_cents: int, code: str) -> int:
    return price_cents


def parse_version(s: str) -> tuple[int, int, int]:
    parts = s.split(".")
    if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts):
        raise ValueError(f"not a version: {s!r}")
    return int(parts[0]), int(parts[1]), int(parts[2])
