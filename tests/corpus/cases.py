"""Properties for the corpus functions: what each must satisfy, and how to generate its inputs."""

SMALL_INTS = "st.integers(-1000, 1000)"
SMALL_LISTS = "st.lists(st.integers(-1000, 1000), max_size=12)"

CASES = {
    "binary_search": dict(
        requires=["xs == sorted(xs)"],
        ensures=["(result == -1) == (x not in xs)", "result == -1 or xs[result] == x"],
        strategies={"xs": SMALL_LISTS, "x": SMALL_INTS},
    ),
    "median": dict(
        ensures=["result == statistics.median(xs)"],
        strategies={"xs": SMALL_LISTS},
        ignore_deliberate=True,
    ),
    "is_leap_year": dict(ensures=["result == calendar.isleap(year)"], strategies={"year": "st.integers(1, 9999)"}),
    "chunks": dict(
        requires=["n > 0"],
        ensures=["[y for c in result for y in c] == xs", "all(0 < len(c) <= n for c in result)"],
        strategies={"xs": SMALL_LISTS, "n": "st.integers(-3, 6)"},
    ),
    "dedupe": dict(ensures=["result == list(dict.fromkeys(xs))"], strategies={"xs": SMALL_LISTS}),
    "percent": dict(ensures=["isinstance(result, float)"], strategies={"part": SMALL_INTS, "total": SMALL_INTS},
                    ignore_deliberate=True),
    "truncate": dict(ensures=["len(result) <= max(n, 0) or result == s", "s.startswith(result.removesuffix('...'))"],
                     strategies={"n": "st.integers(-2, 12)"}),
    "slugify": dict(ensures=["result == '' or re.fullmatch(r'[a-z0-9]+(-[a-z0-9]+)*', result) is not None"]),
    "merge_intervals": dict(
        requires=["all(a <= b for a, b in xs)"],
        ensures=[
            "all(result[i][1] < result[i + 1][0] for i in range(len(result) - 1))",
            "{p for a, b in xs for p in range(a, b + 1)} == {p for a, b in result for p in range(a, b + 1)}",
        ],
        strategies={"xs": "st.lists(st.tuples(st.integers(0, 40), st.integers(0, 40)), max_size=8)"},
    ),
    "format_cents": dict(ensures=["int(result.replace('$', '').replace('.', '')) == cents"],
                         strategies={"cents": "st.integers(-10**7, 10**7)"}),
    "gcd": dict(ensures=["result == math.gcd(a, b)"], strategies={"a": SMALL_INTS, "b": SMALL_INTS}),
    "discount": dict(requires=["price_cents >= 0"], ensures=["result <= price_cents"],
                     strategies={"price_cents": "st.integers(0, 10**6)"}),
    "parse_version": dict(ignore_deliberate=True),
}

# Found only by the symbolic search in practice: random text almost never starts with "VIP" and has length 8.
SYMBOLIC_ONLY = {"discount"}
