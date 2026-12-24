"""The statistics the tool needs, written out with the standard library only.

* Welch's t-test (two groups, unequal variances) with an exact p-value from
  Student's t distribution. The distribution's tail area is a regularised
  incomplete beta function, computed with the usual continued fraction.
* Benjamini-Hochberg adjustment, because a diff tests dozens of functions at
  once and "1 in 100 by chance" stops meaning much after 100 tries.
* Small helpers used by the benchmarks: confidence interval of a mean,
  Spearman rank correlation, and a bootstrap interval for a ratio of means.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta function I_x(a, b), for a, b > 0 and 0 <= x <= 1."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_front = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    front = math.exp(log_front)
    # The continued fraction converges fast only on one side of the mean;
    # on the other side use the symmetry I_x(a, b) = 1 - I_(1-x)(b, a).
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_continued_fraction(a, b, x) / a
    return 1.0 - front * _beta_continued_fraction(b, a, 1.0 - x) / b


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """Modified Lentz evaluation of the incomplete-beta continued fraction."""
    tiny = 1e-300
    c = 1.0
    d = 1.0 - (a + b) * x / (a + 1.0)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    result = d
    for m in range(1, 400):
        m2 = 2 * m
        numerator = m * (b - m) * x / ((a + m2 - 1.0) * (a + m2))
        d = 1.0 + numerator * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + numerator / c
        c = c if abs(c) > tiny else tiny
        result *= d * c
        numerator = -(a + m) * (a + b + m) * x / ((a + m2) * (a + m2 + 1.0))
        d = 1.0 + numerator * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + numerator / c
        c = c if abs(c) > tiny else tiny
        step = d * c
        result *= step
        if abs(step - 1.0) < 1e-14:
            break
    return result


def t_two_sided_p(t: float, df: float) -> float:
    """P(|T| >= |t|) for Student's t with ``df`` degrees of freedom."""
    if math.isnan(t) or df <= 0:
        return 1.0
    if math.isinf(t):
        return 0.0
    return betainc(df / 2.0, 0.5, df / (df + t * t))


def t_quantile(p: float, df: float) -> float:
    """Value q with P(T <= q) = p, found by bisection (0.5 < p < 1)."""
    if not 0.5 < p < 1.0:
        raise ValueError("p must be between 0.5 and 1")
    lo, hi = 0.0, 1e6
    target = 2.0 * (1.0 - p)
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_two_sided_p(mid, df) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def mean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def variance(values: Sequence[float]) -> float:
    """Sample variance (divides by n - 1). Zero for fewer than two values."""
    n = len(values)
    if n < 2:
        return 0.0
    m = mean(values)
    return math.fsum((v - m) ** 2 for v in values) / (n - 1)


def welch_t_test(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    """Welch's unequal-variance t-test. Returns (t, degrees of freedom, two-sided p).

    Needs at least two values per group. If neither group varies at all the
    answer is decided by whether the means differ.
    """
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        raise ValueError("each group needs at least two values")
    ma, mb = mean(a), mean(b)
    sa, sb = variance(a) / na, variance(b) / nb
    spread = sa + sb
    if spread <= 0.0:
        same = math.isclose(ma, mb, rel_tol=1e-12, abs_tol=1e-15)
        return (0.0, float(na + nb - 2), 1.0) if same else (math.inf, float(na + nb - 2), 0.0)
    t = (mb - ma) / math.sqrt(spread)
    df = spread**2 / (sa**2 / (na - 1) + sb**2 / (nb - 1))
    return t, df, t_two_sided_p(t, df)


def benjamini_hochberg(p_values: Sequence[float]) -> list[float]:
    """Adjusted p-values (q-values) controlling the false discovery rate."""
    n = len(p_values)
    order = sorted(range(n), key=lambda i: p_values[i])
    adjusted = [1.0] * n
    running = 1.0
    for rank in range(n, 0, -1):
        i = order[rank - 1]
        running = min(running, p_values[i] * n / rank)
        adjusted[i] = running
    return adjusted


def mean_confidence_interval(
    values: Sequence[float], confidence: float = 0.95
) -> tuple[float, float]:
    """(mean, half-width) of a t-based confidence interval for the mean."""
    n = len(values)
    if n < 2:
        return (values[0] if values else math.nan), math.nan
    half = t_quantile(0.5 + confidence / 2.0, n - 1) * math.sqrt(variance(values) / n)
    return mean(values), half


def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2.0 + 1.0  # ties share the average rank
        i = j + 1
    return ranks


def spearman(a: Sequence[float], b: Sequence[float]) -> float:
    """Spearman rank correlation (Pearson correlation of the ranks)."""
    if len(a) != len(b) or len(a) < 2:
        raise ValueError("need two equally long sequences of at least two values")
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = mean(ra), mean(rb)
    cov = math.fsum((x - ma) * (y - mb) for x, y in zip(ra, rb, strict=True))
    va = math.fsum((x - ma) ** 2 for x in ra)
    vb = math.fsum((y - mb) ** 2 for y in rb)
    if va == 0 or vb == 0:
        return math.nan
    return cov / math.sqrt(va * vb)


def bootstrap_ratio_interval(
    numerator: Sequence[float],
    denominator: Sequence[float],
    confidence: float = 0.95,
    resamples: int = 10_000,
    seed: int = 12345,
) -> tuple[float, float, float]:
    """(ratio of means, low, high): percentile bootstrap, resampling each group."""
    rng = random.Random(seed)
    nn, nd = len(numerator), len(denominator)
    ratios = []
    for _ in range(resamples):
        top = math.fsum(numerator[rng.randrange(nn)] for _ in range(nn)) / nn
        bottom = math.fsum(denominator[rng.randrange(nd)] for _ in range(nd)) / nd
        ratios.append(top / bottom)
    ratios.sort()
    tail = (1.0 - confidence) / 2.0
    low = ratios[int(tail * resamples)]
    high = ratios[min(resamples - 1, int((1.0 - tail) * resamples))]
    return mean(numerator) / mean(denominator), low, high
