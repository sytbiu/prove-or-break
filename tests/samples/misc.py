"""Functions for the unit tests of prove-or-break itself."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass


def forever(x: int) -> int:
    while True:
        pass


def stubborn(x: int) -> int:
    """Swallows the first interrupt, then keeps looping; must still be stopped."""
    try:
        while True:
            pass
    except BaseException:
        pass
    while True:
        pass


def recurse(n: int) -> int:
    return recurse(n + 1)


def validate(n: int) -> int:
    if n < 0:
        raise ValueError("negative")
    return n


def load(s: str) -> dict:
    return json.loads(s)


def noisy(x: int) -> int:
    print("hello from the code under test")
    return x


def crash_process(x: int) -> int:
    os._exit(3)


def no_hints(x, y: int):
    return y


def with_default(x: int, flag=True) -> int:
    return x


def star(*args: int) -> int:
    return 0


async def later(x: int) -> int:
    return x


def kwonly(a: int, *, scale: int) -> int:
    return a * scale // scale  # ZeroDivisionError when scale == 0


@dataclass
class Point:
    x: int
    y: int

    def norm1(self) -> int:
        return abs(self.x) + abs(self.y)

    @staticmethod
    def origin_distance(x: int) -> int:
        return abs(x)

    @classmethod
    def make(cls, x: int) -> int:
        return x


def takes_point(p: Point) -> int:
    if p.x == 7 and p.y == 7:
        raise RuntimeError("lucky")
    return p.x


def broken_import_free(x: int) -> int:
    return x
