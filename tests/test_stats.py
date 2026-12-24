import math

import pytest

from sampleprof.stats import (
    benjamini_hochberg,
    betainc,
    bootstrap_ratio_interval,
    mean_confidence_interval,
    spearman,
    t_quantile,
    t_two_sided_p,
    variance,
    welch_t_test,
)


def t_tail_by_integration(t: float, df: float) -> float:
    """Independent check: integrate Student's t density with Simpson's rule."""
    const = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    n, upper = 200_000, 400.0
    h = (upper - t) / n
    total = 0.0
    for i in range(n + 1):
        x = t + i * h
        weight = 1 if i in (0, n) else (4 if i % 2 else 2)
        total += weight * const * (1 + x * x / df) ** (-(df + 1) / 2)
    return 2 * total * h / 3


def test_betainc_edges_and_symmetry():
    assert betainc(2, 3, 0) == 0 and betainc(2, 3, 1) == 1
    assert betainc(1, 1, 0.3) == pytest.approx(0.3)  # uniform distribution
    assert betainc(2, 5, 0.4) == pytest.approx(1 - betainc(5, 2, 0.6))
    assert betainc(2, 2, 0.5) == pytest.approx(0.5)


# Two-sided 5 % critical values from any printed t table.
@pytest.mark.parametrize(
    ("t", "df"), [(12.706, 1), (4.303, 2), (2.571, 5), (2.228, 10), (2.086, 20), (1.984, 100)]
)
def test_p_value_matches_printed_t_table(t, df):
    assert t_two_sided_p(t, df) == pytest.approx(0.05, abs=2e-4)


@pytest.mark.parametrize(("t", "df"), [(0.5, 3.7), (2.3, 11.2), (4.0, 6.0), (1.0, 38.5)])
def test_p_value_matches_numerical_integration(t, df):
    assert t_two_sided_p(t, df) == pytest.approx(t_tail_by_integration(t, df), rel=2e-3)


def test_p_value_edge_cases():
    assert t_two_sided_p(0.0, 5) == pytest.approx(1.0)
    assert t_two_sided_p(math.inf, 5) == 0.0
    assert t_two_sided_p(math.nan, 5) == 1.0
    assert t_two_sided_p(-2.228, 10) == pytest.approx(t_two_sided_p(2.228, 10))


def test_t_quantile_inverts_p_value():
    assert t_quantile(0.975, 10) == pytest.approx(2.228, abs=1e-3)
    assert t_quantile(0.975, 1_000_000) == pytest.approx(1.96, abs=1e-3)
    with pytest.raises(ValueError):
        t_quantile(0.4, 10)


def test_welch_by_hand():
    a, b = [1.0, 2.0, 3.0, 4.0, 5.0], [2.0, 4.0, 6.0, 8.0, 10.0]
    t, df, p = welch_t_test(a, b)
    # means 3 and 6, variances 2.5 and 10 -> standard error sqrt(0.5 + 2) = 1.5811
    assert t == pytest.approx(3 / math.sqrt(2.5))
    assert df == pytest.approx(2.5**2 / (0.5**2 / 4 + 2.0**2 / 4))
    assert p == pytest.approx(t_tail_by_integration(t, df), rel=2e-3)


def test_welch_identical_groups_and_zero_variance():
    assert welch_t_test([1, 2, 3], [1, 2, 3])[2] == pytest.approx(1.0)
    assert welch_t_test([2, 2, 2], [2, 2, 2])[2] == 1.0
    assert welch_t_test([2, 2, 2], [3, 3, 3])[2] == 0.0
    with pytest.raises(ValueError):
        welch_t_test([1], [1, 2])


def test_benjamini_hochberg_worked_example():
    assert benjamini_hochberg([0.01, 0.04, 0.03, 0.005]) == pytest.approx([0.02, 0.04, 0.04, 0.02])
    assert benjamini_hochberg([]) == []
    assert benjamini_hochberg([0.5]) == [0.5]
    assert all(q <= 1 for q in benjamini_hochberg([0.9, 0.95, 0.99]))


def test_variance_and_confidence_interval():
    assert variance([5.0]) == 0.0
    assert variance([1.0, 2.0, 3.0, 4.0]) == pytest.approx(5 / 3)
    m, half = mean_confidence_interval([10.0, 12.0, 14.0])
    assert m == 12 and half == pytest.approx(4.303 * 2 / math.sqrt(3), rel=1e-3)
    assert math.isnan(mean_confidence_interval([1.0])[1])


def test_spearman():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [9, 7, 5, 1]) == pytest.approx(-1.0)
    assert spearman([1, 2, 2, 3], [1, 2, 2, 3]) == pytest.approx(1.0)  # ties
    assert math.isnan(spearman([1, 1, 1], [1, 2, 3]))
    with pytest.raises(ValueError):
        spearman([1], [1])


def test_bootstrap_ratio_is_repeatable_and_brackets_the_ratio():
    slow, fast = [1.10, 1.12, 1.09, 1.11, 1.13], [1.00, 1.01, 0.99, 1.00, 1.02]
    first = bootstrap_ratio_interval(slow, fast, resamples=2000)
    assert first == bootstrap_ratio_interval(slow, fast, resamples=2000)
    ratio, low, high = first
    assert low <= ratio <= high and ratio == pytest.approx(1.1056, abs=1e-3)
