"""Bavarian property tax maths on invented figures."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import grundsteuer_by as g  # noqa: E402


def test_house_alone():
    r = g.messbetrag(600, (1, 1), wohnflaeche=120, hebesatz=400)
    assert r["aequivalenzbetrag_grund"] == 24.0          # 600 m² × 0,04 €
    assert r["aequivalenzbetrag_wohnen"] == 60.0         # 120 m² × 0,50 €
    assert r["grundsteuermessbetrag"] == 66.0            # 24 + 60 × 70 %
    assert r["grundsteuer_jahr"] == 264.0


def test_condominium_share_and_rounding_down():
    r = g.messbetrag(1001, (333, 1000), wohnflaeche=75.9, nutzflaeche=10.9)
    assert r["flaeche_grund_m2"] == 333                  # 333,33 → 333
    assert (r["wohnflaeche_m2"], r["nutzflaeche_m2"]) == (75, 10)
    assert r["grundsteuermessbetrag"] == round(13.32 + 37.5 * 0.7 + 5.0, 2)


def test_large_parcel_warns():
    assert g.messbetrag(12000)["warnungen"]


def test_invalid_share():
    with pytest.raises(ValueError):
        g.messbetrag(500, (3, 2))
