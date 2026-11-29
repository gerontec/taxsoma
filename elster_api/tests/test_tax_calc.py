"""Structural checks of the § 32a tariff (no ERiC, no private data)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tax_calc  # noqa: E402

YEARS = sorted(tax_calc.TARIFF)


@pytest.mark.parametrize("year", YEARS)
def test_basic_allowance_is_tax_free(year):
    assert tax_calc.tariff(tax_calc.TARIFF[year][0], year) == 0


@pytest.mark.parametrize("year", YEARS)
def test_tariff_is_monotonic(year):
    last = -1
    for zve in range(0, 400001, 500):
        tax = tax_calc.tariff(zve, year)
        assert tax >= last
        last = tax


@pytest.mark.parametrize("year", YEARS)
def test_tariff_is_continuous_at_zone_borders(year):
    # one euro more income may raise the tax by at most one euro (top rate 45 %)
    for border in tax_calc.TARIFF[year][1:4]:
        assert 0 <= tax_calc.tariff(border + 1, year) - tax_calc.tariff(border, year) <= 1


@pytest.mark.parametrize("year", YEARS)
def test_splitting(year):
    for zve in (30000, 80000, 300000):
        assert tax_calc.income_tax(zve, year, joint=True) == 2 * tax_calc.tariff(zve / 2, year)


def test_unknown_year():
    with pytest.raises(ValueError):
        tax_calc.tariff(50000, 1999)
