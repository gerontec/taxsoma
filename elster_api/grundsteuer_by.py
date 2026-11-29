#!/usr/bin/env python3
"""Bavarian property tax (BayGrStG, Flächenmodell) for one wirtschaftliche Einheit.

Pure functions, no I/O. Rules used:
- areas rounded down to full m² (Art. 2 Abs. 5)
- Äquivalenzzahlen 0,04 €/m² land, 0,50 €/m² building area (Art. 3 Abs. 1)
- Äquivalenzbetrag of the land rounded down to full cent
- Grundsteuermesszahl 100 %, for living space 70 % (Art. 4 Abs. 1)
- tax = Messbetrag × Hebesatz of the municipality
Not covered (a warning is returned): land above 10 000 m² (degressive formula), reductions
(Baudenkmal, sozialer Wohnungsbau, Betrieb der Land- und Forstwirtschaft), exemptions.
Rooms that belong to a flat but are not living space (cellar) are not declared at all.
"""
import math

LAND_EUR_M2 = 0.04
BUILDING_EUR_M2 = 0.50
MESSZAHL_WOHNEN = 0.70
MESSZAHL_SONST = 1.00


def _floor_cent(v):
    return math.floor(round(v * 100, 6)) / 100


def messbetrag(land_m2, share=(1, 1), wohnflaeche=0, nutzflaeche=0, hebesatz=None):
    """land_m2: whole parcel area; share: (Zähler, Nenner) of the unit, e.g. (294, 1000)."""
    num, den = share
    if land_m2 < 0 or wohnflaeche < 0 or nutzflaeche < 0 or num <= 0 or den <= 0 or num > den:
        raise ValueError("areas must be >= 0 and the share a fraction <= 1")
    land = math.floor(land_m2 * num / den)
    wohn, nutz = math.floor(wohnflaeche), math.floor(nutzflaeche)
    aeq_land = _floor_cent(land * LAND_EUR_M2)
    aeq_wohn = wohn * BUILDING_EUR_M2
    aeq_nutz = nutz * BUILDING_EUR_M2
    mb = _floor_cent(aeq_land * MESSZAHL_SONST + aeq_wohn * MESSZAHL_WOHNEN + aeq_nutz * MESSZAHL_SONST)
    res = {
        "flaeche_grund_m2": land, "wohnflaeche_m2": wohn, "nutzflaeche_m2": nutz,
        "aequivalenzbetrag_grund": aeq_land, "aequivalenzbetrag_wohnen": aeq_wohn,
        "aequivalenzbetrag_nutzung": aeq_nutz, "grundsteuermessbetrag": mb, "warnungen": [],
    }
    if land_m2 > 10000:
        res["warnungen"].append("Flächen über 10.000 m² werden degressiv angesetzt (Art. 3 Abs. 1 Satz 2); hier nicht berücksichtigt.")
    if hebesatz is not None:
        res["hebesatz_prozent"] = hebesatz
        res["grundsteuer_jahr"] = round(mb * hebesatz / 100 + 1e-9, 2)
    return res
