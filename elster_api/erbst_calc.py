"""Inheritance and gift tax (Erbschaft- und Schenkungsteuer) after the ErbStG.

    calc({"art": "schenkung" | "erbschaft", "verwandtschaft": 52, "erwerb": 450000, ...})

Covers what decides the tax for private persons:
  § 15 tax class from the relationship (codes 49-67 = Verwandtschaftsverhaeltnis of the ELSTER
       declarations Schenkungsteuer/Erbschaftsteuer, so one key serves calculation and XML),
  § 16 personal allowance, § 17 pension allowance (inheritance only, spouse/partner, children by age),
  § 13 Abs. 1 Nr. 1 household effects / other movables, § 10 Abs. 5 Nr. 3 lump sum for funeral
       and estate costs (inheritance only), § 10 Abs. 1 rounding down to full 100 euro,
  § 19 rates with the hardship relief of § 19 Abs. 3, § 14 adding up gifts from the same person
       within 10 years (credit = higher of the notional tax at today's rates and the tax paid,
       at least half the tax on the new acquisition alone), § 22 no tax up to 50 euro.
Values are the tax values of the assets (Steuerwerte; real estate, business assets and shares in
companies need their own valuation, which is not done here). Exemptions such as the family home
(§ 13 Abs. 1 Nr. 4a-4c), business relief (§§ 13a-13c, 28a) or § 13d go in "steuerfrei".
"""
import datetime as dt

# code: (label, class for gifts, class on death, allowance, pension allowance kind)
RELATIONS = {
    49: ("Lebenspartner einer aufgehobenen Lebenspartnerschaft", 2, 2, 20000, None),
    50: ("Lebenspartner einer eingetragenen Lebenspartnerschaft", 1, 1, 500000, "partner"),
    51: ("Ehegatte", 1, 1, 500000, "partner"),
    52: ("Kind", 1, 1, 400000, "kind"),
    53: ("Stiefkind", 1, 1, 400000, "kind"),
    54: ("Kind eines verstorbenen Kindes", 1, 1, 400000, None),
    55: ("Kind eines verstorbenen Stiefkindes", 1, 1, 400000, None),
    56: ("Abkömmling eines (Stief-)Enkels", 1, 1, 100000, None),
    57: ("Eltern", 2, 1, 20000, None),        # on death class I with 100000 (§ 15 Abs. 1, § 16 Abs. 1 Nr. 4)
    58: ("Voreltern", 2, 1, 20000, None),
    59: ("Schwester/Bruder", 2, 2, 20000, None),
    60: ("Abkömmling ersten Grades von Schwester/Bruder", 2, 2, 20000, None),
    61: ("Stiefeltern", 2, 2, 20000, None),
    62: ("Schwiegereltern", 2, 2, 20000, None),
    63: ("Schwiegerkind", 2, 2, 20000, None),
    64: ("geschiedener Ehegatte", 2, 2, 20000, None),
    65: ("übriger Erwerber (natürliche Person)", 3, 3, 20000, None),
    66: ("übriger Erwerber (nicht natürliche Person)", 3, 3, 20000, None),
    67: ("Enkel ((Stief-)Kind eines lebenden (Stief-)Kindes)", 1, 1, 200000, None),
}

# § 19 Abs. 1: upper limit of the band -> rate in percent for class I, II, III
BANDS = [(75000, (7, 15, 30)), (300000, (11, 20, 30)), (600000, (15, 25, 30)), (6000000, (19, 30, 30)),
         (13000000, (23, 35, 50)), (26000000, (27, 40, 50)), (None, (30, 43, 50))]

# § 17 Abs. 2: children's pension allowance by age (up to and including the age shown)
CHILD_PENSION = [(5, 52000), (10, 41000), (15, 30700), (20, 20500), (27, 10300)]


def tax_class(code, art):
    rel = RELATIONS[int(code)]
    return rel[2] if art == "erbschaft" else rel[1]


def allowance(code, art):
    rel = RELATIONS[int(code)]
    if art == "erbschaft" and int(code) in (57, 58):
        return 100000
    return rel[3]


def pension_allowance(code, art, age=None):
    """§ 17: only on death; reduced by the capitalised value of tax-free pensions (give it as
    'versorgungsbezuege_kapitalwert')."""
    kind = RELATIONS[int(code)][4]
    if art != "erbschaft" or kind is None:
        return 0
    if kind == "partner":
        return 256000
    if age is None:
        return 0
    for limit, amount in CHILD_PENSION:
        if age <= limit:
            return amount
    return 0


def household_allowance(cls, hausrat, bewegliches):
    """§ 13 Abs. 1 Nr. 1: class I 41000 household effects + 12000 other movables, else 12000 together."""
    if cls == 1:
        return min(hausrat, 41000) + min(bewegliches, 12000)
    return min(hausrat + bewegliches, 12000)


def rate(cls, value):
    for limit, rates in BANDS:
        if limit is None or value <= limit:
            return rates[cls - 1]
    raise AssertionError


def tariff(cls, value):
    """§ 19 with hardship relief § 19 Abs. 3; value already rounded to 100 euro. Returns (tax, rate)."""
    if value <= 0:
        return 0, 0
    p = rate(cls, value)
    tax = value * p // 100
    prev = None
    for limit, _ in BANDS:
        if limit is not None and limit < value:
            prev = limit
    if prev is not None:
        p_prev = rate(cls, prev)
        if p_prev < p:  # only where the rate jumps at the previous limit
            share = 2 if p <= 30 else 4
            relief = prev * p_prev // 100 + (value - prev) * (1 if share == 2 else 3) // share
            tax = min(tax, relief)
    return int(tax), p


def round_down_100(v):
    return int(v) // 100 * 100 if v > 0 else 0


def calc(d):
    """d: art, verwandtschaft (49-67), erwerb (tax value of everything acquired, incl. hausrat and
    bewegliches), optional: datum (YYYY-MM-DD), hausrat, bewegliches, schulden (debts taken over,
    estate debts), erbfallkosten (actual costs; on death the lump sum applies if higher),
    pauschale (default true; false for a Pflichtteil or legacy: no lump sum, only proven costs),
    steuerfrei (other exemptions), alter_erwerber (for children's pension allowance),
    versorgungsbezuege_kapitalwert, vorerwerbe: [{wert, gezahlte_steuer}] within 10 years from the
    same person (§ 14)."""
    art = d.get("art", "schenkung")
    if art not in ("schenkung", "erbschaft"):
        raise ValueError("art: schenkung oder erbschaft")
    code = int(d["verwandtschaft"])
    if code not in RELATIONS:
        raise ValueError(f"verwandtschaft: Schlüssel 49-67, nicht {code}")
    year = int(str(d.get("datum") or dt.date.today().isoformat())[:4])
    erwerb = float(d.get("erwerb") or 0)
    hausrat, bewegliches = float(d.get("hausrat") or 0), float(d.get("bewegliches") or 0)
    cls = tax_class(code, art)
    steps = [("Erwerb (Steuerwerte)", erwerb)]

    frei_13 = household_allowance(cls, hausrat, bewegliches)
    if frei_13:
        steps.append(("Hausrat/bewegliche Gegenstände steuerfrei (§ 13 Abs. 1 Nr. 1)", -frei_13))
    steuerfrei = float(d.get("steuerfrei") or 0)
    if steuerfrei:
        steps.append(("weitere Befreiungen (§§ 13-13d, 28a)", -steuerfrei))
    schulden = float(d.get("schulden") or 0)
    if schulden:
        steps.append(("Schulden/Nachlassverbindlichkeiten (§ 10 Abs. 5)", -schulden))
    if art == "erbschaft":
        pauschale = 15000 if year >= 2025 else 10300  # raised by the Jahressteuergesetz 2024
        if d.get("pauschale", True):
            kosten = max(float(d.get("erbfallkosten") or 0), pauschale)
            steps.append((f"Erbfallkosten (§ 10 Abs. 5 Nr. 3, mindestens Pauschale {pauschale} €)", -kosten))
        else:  # Pflichtteil/Vermaechtnis: the lump sum is for the heirs, here only proven costs
            kosten = float(d.get("erbfallkosten") or 0)
            if kosten:
                steps.append(("Erbfallkosten, nachgewiesen (§ 10 Abs. 5 Nr. 3)", -kosten))
    else:
        kosten = float(d.get("erwerbsnebenkosten") or 0)
        if kosten:
            steps.append(("Erwerbsnebenkosten", -kosten))
    bereicherung = max(sum(v for _, v in steps), 0)

    vor = d.get("vorerwerbe") or []
    vor_wert = sum(float(v.get("wert") or 0) for v in vor)
    vor_paid = sum(float(v.get("gezahlte_steuer") or 0) for v in vor)

    frei_16 = allowance(code, art)
    frei_17 = max(pension_allowance(code, art, d.get("alter_erwerber")) - float(d.get("versorgungsbezuege_kapitalwert") or 0), 0)
    gesamt = bereicherung + vor_wert
    stpfl = round_down_100(gesamt - frei_16 - frei_17)
    tax_total, p = tariff(cls, stpfl)

    credit = 0
    if vor:
        # § 14 Abs. 1: notional tax on the earlier gifts at today's law, or the tax actually paid if higher
        fiktiv, _ = tariff(cls, round_down_100(vor_wert - frei_16 - frei_17))
        credit = max(fiktiv, vor_paid)
    tax = max(tax_total - credit, 0)
    if vor:
        alone, _ = tariff(cls, round_down_100(bereicherung - frei_16 - frei_17))  # § 14 Abs. 1 S. 4
        tax = max(tax, alone // 2)
    if tax <= 50:  # § 22
        tax = 0
    return {
        "art": art, "verwandtschaft": code, "verwandtschaft_text": RELATIONS[code][0],
        "steuerklasse": cls, "schritte": [{"text": t, "betrag": round(v, 2)} for t, v in steps],
        "bereicherung": round(bereicherung, 2),
        "vorerwerbe_10_jahre": round(vor_wert, 2), "persoenlicher_freibetrag": frei_16,
        "versorgungsfreibetrag": frei_17, "steuerpflichtiger_erwerb": stpfl,
        "steuersatz_prozent": p, "steuer_gesamterwerb": tax_total, "anrechnung_vorerwerbe": int(credit),
        "steuer": int(tax),
        "hinweise": ([] if art == "erbschaft" or d.get("anzeige_ok") else
                     ["Schenkungen sind dem Finanzamt binnen 3 Monaten anzuzeigen (§ 30 ErbStG), auch steuerfreie."])
        + (["Grundstücke, Betriebsvermögen und Anteile brauchen eigene Bewertung (Feststellungserklärung)."]
           if d.get("mit_grundbesitz") else []),
    }


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(calc(json.load(sys.stdin)), indent=1, ensure_ascii=False))
