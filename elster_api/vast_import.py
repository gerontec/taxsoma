#!/usr/bin/env python3
"""Take the receipts fetched by vast.py (Belegabruf) into an income tax return estYYYY.json.

    python3 vast_import.py 2025 [--belege ~/steuer/belege] [--est ~/steuer/est2025.json] [--dry-run]

What is taken over (form fields as est_calc.py / est_xml.py read them; A = person_a, B = person_b):
  VaSt_LStB   Anlage N: Steuerklasse (168), gross wage (110 / 111 for class 6), wage tax (140/141),
              Soli (150), church tax (142/143), wages for several years / compensation (165, fifth rule)
              Anlage Vorsorgeaufwand: employee/employer pension insurance (300/304, B 400/404),
              employee health, care and unemployment insurance (320/323/370, B 420/423/470)
              Anlage ESt 1 A: benefits under the progression clause (120, e.g. short-time allowance)
  VaSt_LErsL  ESt 1 A 120: wage replacement benefits (unemployment benefit, ...)
  VaSt_KRV    private health/care insurance of the policy holder: basic cover (350), compulsory care
              insurance (351), refunds (352); B 450/451/452
  VaSt_RUE    Rürup contributions (303 / 403)
  VaSt_RIE    Riester own contribution (Anlage AV, person A)
Everything else (pensions VaSt_RBM, statutory insurance paid directly, tax-free employer subsidies,
pension payments in the wage tax certificate, other receipt kinds) is listed under "hinweise" with
its amount, so nothing goes missing silently, but is not booked.

Rules: a field is filled when it is empty, of kind "edata" (delivered electronically, see
est_prefill.py) or was filled by an earlier import. A value the user typed in is never overwritten:
if the receipt says something else, both are reported under "abweichungen". Every booked field
carries "source" (receipt kind and id) and the import is repeatable (same receipts -> same values).
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

KINDS = {
    "master": "master data, carried over",
    "carry": "recurring, carried over unchanged",
    "variable": "recurring, prefilled with last year's value, amount must be checked",
    "edata": "delivered electronically (Belegabruf / eDaten), last year's value only as reference",
    "oneoff": "one-off, not carried over",
}

# Vorsorgeaufwand: person A uses 3xx, person B 4xx (same last two digits)
VORSORGE = {  # LStB element -> (last digits, line, label)
    "ArbnAnteilRenVers": ("00", 4, "AN-Anteil Rentenversicherung"),
    "ArbgAnteilRenVers": ("04", 9, "AG-Anteil Rentenversicherung"),
    "ArbnAnteilKrankVers": ("20", 11, "AN-Beiträge Krankenversicherung"),
    "ArbnAnteilPflegVers": ("23", 13, "AN-Beiträge Pflegeversicherung"),
    "ArbnAnteilArblVers": ("70", 43, "AN-Beiträge Arbeitslosenversicherung"),
}
# LStB elements reported but not booked (meaning from the VaSt_LStB-2025 schema)
LSTB_HINTS = {
    "StFreiGeKrankVers": "steuerfreie AG-Zuschüsse gesetzliche Krankenversicherung",
    "StFreiPrKrankVers": "steuerfreie AG-Zuschüsse private Krankenversicherung",
    "StFreiGePflegVers": "steuerfreie AG-Zuschüsse gesetzliche Pflegeversicherung",
    "BeitrPrKrankVers": "nachgewiesene Beiträge private Kranken-/Pflegeversicherung (Arbeitgeber)",
    "ArbgAnteilBerufsVers": "AG-Anteil berufsständische Versorgung",
    "ArbnAnteilBerufsVers": "AN-Anteil berufsständische Versorgung",
    "StFreiArbgLeistg": "steuerfreie AG-Leistungen Fahrten Wohnung–Arbeit (mindern die Entfernungspauschale)",
    "PauschArbgLeistg": "pauschal besteuerte AG-Leistungen Fahrten Wohnung–Arbeit",
    "StFreiFahrtKAusw": "steuerfreie Fahrtkosten Auswärtstätigkeit",
    "StFreiVerpfleg": "steuerfreie Verpflegung Auswärtstätigkeit",
    "StFreiDopHaushalt": "steuerfreie Leistungen doppelte Haushaltsführung",
    "StFreiArbLohnDBA": "steuerfreier Arbeitslohn nach DBA",
    "StFreiArbLohnATE": "steuerfreier Arbeitslohn nach Auslandstätigkeitserlass",
    "EhegKiSteuer": "Kirchensteuer des Ehegatten",
    "ArbnAnteilZusatzVers": "AN-Anteil Zusatzversorgung",
    "ArbgAnteilZusatzVers": "steuerpflichtiger Beitrag Zusatzversorgung",
    "ArbnAnteilWBUmlage": "Winterbeschäftigungs-Umlage",
    "Steuerfreibetrag": "eingetragener Steuerfreibetrag",
}
KRV_CODES = {  # BetragArt -> (last digits, line, label) for private insurance (MerkmalBeitragArt 2)
    "01": ("50", 23, "PKV Basisabsicherung"),
    "05": ("51", 24, "Pflege-Pflichtversicherung"),
    "06": ("52", 25, "PKV/PPV erstattet"),
    "10": ("52", 25, "PKV/PPV erstattet"),
}


def local(tag):
    return tag.split("}")[-1]


def first(e, name):
    for x in e.iter():
        if local(x.tag) == name and (x.text or "").strip():
            return x.text.strip()
    return None


def all_named(e, name):
    return [x for x in e.iter() if local(x.tag) == name]


def amount(text):
    if text in (None, ""):
        return 0.0
    return float(str(text).replace(",", "."))


def parse(path):
    """One receipt -> {art, id, idnr, file, root}."""
    root = ET.parse(path).getroot()
    name = os.path.basename(path)
    m = re.match(r"\d{4}_(VaSt_[A-Za-z0-9]+?)_(\w+)\.xml$", name)
    art = local(root.tag) if local(root.tag).startswith("VaSt_") else (m.group(1) if m else "?")
    return {"art": art, "id": m.group(2) if m else name, "file": name, "root": root,
            "idnr": first(root, "IdNr") or first(root, "PersIdNr")}


def receipts(belege_dir, year):
    return [parse(p) for p in sorted(glob.glob(os.path.join(belege_dir, str(year), "*.xml")))]


class Booking:
    """Collects values per field; sums several receipts for the same field."""

    def __init__(self):
        self.fields = {}   # (form, person, line, kz) -> {label, value, sources}
        self.hints = []

    def add(self, form, person, line, kz, label, value, rec, replace=False):
        if value in (None, ""):
            return
        key = (form, person, line, kz)
        f = self.fields.setdefault(key, {"label": label, "value": 0.0 if not replace else None, "sources": []})
        if replace:
            f["value"] = value
        else:
            f["value"] = round((f["value"] or 0.0) + amount(value), 2)
        src = f"{rec['art']} {rec['id']}"
        if src not in f["sources"]:
            f["sources"].append(src)

    def hint(self, rec, text, value=None, person=None):
        self.hints.append({"beleg": rec["art"], "id": rec["id"], "person": person, "text": text,
                           "betrag": None if value is None else amount(value)})


def book(recs, persons, year):
    """persons: {idnr: "A"/"B"}. Returns Booking."""
    b = Booking()
    for r in recs:
        root, art = r["root"], r["art"]
        p = persons.get(r["idnr"] or "")
        if art in ("VaSt_Pers1", "VaSt_Pers2", "VaSt_Pers3"):
            continue  # master data, see master_data()
        if art == "VaSt_LStB":
            if p is None:
                b.hint(r, "Lohnsteuerbescheinigung einer Person, die nicht Person A/B der Erklärung ist")
                continue
            if first(root, "Jahr") and int(first(root, "Jahr")) != int(year):
                b.hint(r, f"Lohnsteuerbescheinigung für {first(root, 'Jahr')}, nicht {year}", person=p)
                continue
            # the class valid last (GueltigAb DDMM) decides between line 5/6/8 kz 110.. and kz 111.. (class 6)
            elstam = sorted(((first(e, "GueltigAb") or "0101")[2:4] + (first(e, "GueltigAb") or "0101")[:2],
                             first(e, "Klasse")) for e in all_named(root, "ELStAM"))
            classes = [c for _, c in elstam if c]
            six = bool(classes) and classes[-1] == "6"
            g = next(iter(all_named(root, "Besteuerungsgrund")), root)
            if six:
                b.add("N", p, 5, "111", "Bruttoarbeitslohn StKl 6", first(g, "BruttoArbLohn"), r)
                b.add("N", p, 6, "141", "Lohnsteuer StKl 6", first(g, "LSteuer"), r)
                b.add("N", p, 8, "143", "Kirchensteuer StKl 6", first(g, "ArbnKiSteuer"), r)
            else:
                b.add("N", p, 5, "110", "Bruttoarbeitslohn", first(g, "BruttoArbLohn"), r)
                b.add("N", p, 6, "140", "Lohnsteuer", first(g, "LSteuer"), r)
                b.add("N", p, 8, "142", "Kirchensteuer", first(g, "ArbnKiSteuer"), r)
                last = [c for c in classes if c != "6"]
                if last:
                    b.add("N", p, 4, "168", "Steuerklasse", int(last[-1]), r, replace=True)
            b.add("N", p, 7, "150", "Solidaritätszuschlag", first(g, "Soli"), r)
            b.add("N", p, 17, "165", "Arbeitslohn für mehrere Jahre / Entschädigungen (in Zeile 5 enthalten)",
                  first(g, "ErmStBetrMKalJahr"), r)
            pre = "3" if p == "A" else "4"
            for el, (digits, line, label) in VORSORGE.items():
                b.add("Vorsorgeaufwand", None, line, pre + digits, f"{label} {p}", first(g, el), r)
            pv = first(g, "LeistungenProgVorbeh")
            if pv:
                b.add("ESt1A", None, 35, "120", "Einkommensersatzleistungen (Progressionsvorbehalt)", pv, r)
            for el, text in LSTB_HINTS.items():
                v = first(g, el) if el != "Steuerfreibetrag" else first(root, el)
                if v and amount(v):
                    b.hint(r, text, v, p)
            for e in all_named(root, "Versorgungsbezuege") + all_named(root, "VersBezuege"):
                b.hint(r, "Versorgungsbezüge in der Lohnsteuerbescheinigung – bitte Anlage N Zeilen 11-16 prüfen",
                       first(e, "Wert"), p)
        elif art == "VaSt_LErsL":
            if p is None:
                b.hint(r, "Lohnersatzleistung einer anderen Person", first(root, "Betrag"))
                continue
            for e in all_named(root, "Leistung"):
                b.add("ESt1A", None, 35, "120", "Einkommensersatzleistungen (Progressionsvorbehalt)",
                      first(e, "Betrag"), r)
        elif art == "VaSt_KRV":
            insured = None
            holder = None
            for e in all_named(root, "BetroffenePerson"):
                for c in e:
                    if local(c.tag) == "NatPerson":
                        insured = first(c, "IdNr")
                    elif local(c.tag) == "WeiterePerson":
                        holder = first(c, "IdNr")
            who = persons.get(holder or insured or "")
            if who is None or (insured and insured not in persons):
                b.hint(r, "Kranken-/Pflegeversicherung für eine andere Person (z. B. Kind: Anlage Kind)")
                continue
            for e in all_named(root, "Beitragsdaten"):
                code, kind, value = first(e, "BetragArt"), first(e, "MerkmalBeitragArt"), first(e, "Betrag")
                if kind == "2" and code in KRV_CODES:
                    digits, line, label = KRV_CODES[code]
                    b.add("Vorsorgeaufwand", None, line, ("3" if who == "A" else "4") + digits,
                          f"{label} {who}", value, r)
                else:
                    b.hint(r, f"Kranken-/Pflegeversicherung Beitragsart {code} "
                              f"({'gesetzlich' if kind == '1' else 'privat'}) – nicht automatisch zugeordnet",
                           value, who)
        elif art == "VaSt_RUE":
            if p is None:
                b.hint(r, "Rürup-Beiträge einer anderen Person")
                continue
            for e in all_named(root, "Werte"):
                if first(e, "ZahlJahr") in (None, str(year)):
                    b.add("Vorsorgeaufwand", None, 8, ("3" if p == "A" else "4") + "03", f"Rürup-Beiträge {p}",
                          first(e, "Betrag"), r)
        elif art == "VaSt_RIE":
            if p != "A":
                b.hint(r, "Riester-Beiträge (nur Person A wird berechnet)", first(root, "Betrag"), p)
                continue
            for e in all_named(root, "BeitragsDaten"):
                b.add("AV", None, None, None, "Riester-Eigenbeitrag A", first(e, "Betrag"), r)
        else:
            total = sum(amount(x.text) for x in all_named(root, "Betrag") if (x.text or "").strip())
            b.hint(r, f"{art}: nicht automatisch übernommen, bitte selbst eintragen", total or None, p)
    return b


def master_data(recs, persons):
    """Personal data from VaSt_Pers1/2/3 (for a new return)."""
    out = {}
    for r in recs:
        p = persons.get(r["idnr"] or "")
        if p is None:
            continue
        root = r["root"]
        d = out.setdefault(p, {})
        if r["art"] == "VaSt_Pers1":
            d.update({k: v for k, v in {"name": first(root, "Name"), "first_name": first(root, "Vorname"),
                                        "birth": first(root, "GebDat"), "iban": first(root, "IBAN"),
                                        "street": first(root, "Str"), "house_no": first(root, "HausNr"),
                                        "zip": first(root, "Plz"), "city": first(root, "Ort")}.items() if v})
        elif r["art"] == "VaSt_Pers2" and first(root, "Religion"):
            d["religion"] = first(root, "Religion").upper()
        elif r["art"] == "VaSt_Pers3" and first(root, "Steuernummer"):
            d["tax_number"] = first(root, "Steuernummer")
    return out


def persons_of(est, recs, extra_ids=()):
    """idnr -> A/B: from the return, else in the order given, else the owner of VaSt_Pers1 first."""
    g = (est or {}).get("general", {})
    m = {}
    for k, p in (("person_a", "A"), ("person_b", "B")):
        idnr = (g.get(k) or {}).get("idnr")
        if idnr:
            m[re.sub(r"\D", "", str(idnr))] = p
    order = [i for i in extra_ids if i] + [r["idnr"] for r in recs if r["art"] == "VaSt_Pers1"] + \
        [r["idnr"] for r in recs]
    for i in order:
        if i and i not in m and len(m) < 2:
            m[i] = "B" if "A" in m.values() else "A"
    return m


def new_return(year, persons, master):
    g = {"assessment": "joint" if len(persons) > 1 else "single"}
    for idnr, p in persons.items():
        md = master.get(p, {})
        g["person_" + p.lower()] = {"idnr": idnr, **{k: md[k] for k in ("name", "first_name", "birth", "religion")
                                                    if k in md}}
    a = master.get("A", {})
    if a.get("tax_number"):
        g["tax_number"] = a["tax_number"]
    if a.get("iban"):
        g["iban"] = a["iban"]
    if a.get("street"):
        g["address"] = {k: a.get(k) for k in ("street", "house_no", "zip", "city")}
    return {"year": int(year), "source": "Belegabruf (taxsoma)", "kinds": KINDS, "general": g, "forms": []}


def _form(est, form, person):
    for f in est["forms"]:
        if f["form"] == form and f.get("person") == person:
            return f
    f = {"form": form, "person": person, "fields": []} if person else {"form": form, "fields": []}
    est["forms"].append(f)
    return f


def _field(form, line, kz, label):
    for fld in form["fields"]:
        if kz is None:
            if fld.get("kz") is None and label.split(" (")[0] in fld.get("label", ""):
                return fld
        elif fld.get("kz") == kz and (line is None or fld.get("line") in (None, line)):
            return fld
    return None


def apply(est, booking, stamp=None, source_prefix="Belegabruf", overwrite=False):
    """Book into est (in place). Returns {neu, aktualisiert, gleich, abweichungen}.
    source_prefix names the import in each field's "source" (kap_import: "Bankbescheinigung").
    overwrite: the receipt is authoritative, a differing own value is replaced ("korrigiert"; the old
    value stays in the field as "reference")."""
    stamp = stamp or dt.datetime.now().isoformat(timespec="seconds")
    res = {"neu": [], "aktualisiert": [], "gleich": [], "abweichungen": [], "korrigiert": []}
    for (form, person, line, kz), f in sorted(booking.fields.items(), key=lambda x: str(x[0])):
        value = f["value"]
        if isinstance(value, float) and value.is_integer():
            value = int(value) if kz != "120" else value
        source = f"{source_prefix}: " + ", ".join(f["sources"])
        frm = _form(est, form, person)
        fld = _field(frm, line, kz, f["label"])
        item = {"form": form, "person": person, "zeile": line, "kz": kz, "text": f["label"], "beleg": value,
                "quelle": f["sources"]}
        if fld is None:
            frm["fields"].append({"line": line, "kz": kz, "label": f["label"], "value": value, "kind": "edata",
                                  "source": source, "imported": stamp})
            res["neu"].append(item)
            continue
        old = fld.get("value")
        # whole-euro entries (WISO, paper form) against receipts with cents: below 1 euro is rounding
        # with overwrite (official values of a bank statement) only the exact cent amount counts as equal
        tol = 0.005 if overwrite else (1 if kz != "168" else 0.5)
        same = old not in (None, "") and abs(amount(old) - amount(value)) < tol
        if same:
            fld.setdefault("source", source)
            res["gleich"].append(item)
        elif old in (None, "", 0) or fld.get("kind") == "edata" or str(fld.get("source", "")).startswith(source_prefix):
            if old not in (None, "", 0) and "reference" not in fld:
                fld["reference"] = old
            fld.update(value=value, source=source, imported=stamp)
            res["aktualisiert" if old not in (None, "", 0) else "neu"].append(dict(item, bisher=old))
        elif overwrite:
            fld.setdefault("reference", old)
            fld.update(value=value, source=source, imported=stamp, kind="edata")
            res["korrigiert"].append(dict(item, bisher=old))
        else:
            res["abweichungen"].append(dict(item, eigener_wert=old))
    return res


def run(year, belege_dir, est_path, extra_ids=(), dry_run=False):
    """Import all receipts of a year into est_path (created if missing). Returns a report dict."""
    recs = receipts(belege_dir, year)
    est = None
    if os.path.exists(est_path):
        with open(est_path, encoding="utf-8") as f:
            est = json.load(f)
    persons = persons_of(est, recs, extra_ids)
    if est is None:
        est = new_return(year, persons, master_data(recs, persons))
    booking = book(recs, persons, year)
    res = apply(est, booking)
    report = {"year": int(year), "est": est_path, "belege": len(recs),
              "personen": {p: "…" + i[-4:] for i, p in persons.items()}, **res, "hinweise": booking.hints,
              "zeitpunkt": dt.datetime.now().isoformat(timespec="seconds")}
    if not dry_run and recs:
        os.makedirs(os.path.dirname(est_path) or ".", exist_ok=True)
        _private_write(est_path, json.dumps(est, ensure_ascii=False, indent=1))
        _private_write(os.path.join(os.path.dirname(est_path), f"belegimport{year}.json"),
                       json.dumps(report, ensure_ascii=False, indent=1))
    return report


def _private_write(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("year", type=int)
    ap.add_argument("--belege", default="~/steuer/belege")
    ap.add_argument("--est", help="default <EST_DATA_DIR or ~/steuer>/estYYYY.json")
    ap.add_argument("--dry-run", action="store_true", help="only report, write nothing")
    a = ap.parse_args()
    est = a.est or os.path.join(os.environ.get("EST_DATA_DIR", os.path.expanduser("~/steuer")), f"est{a.year}.json")
    r = run(a.year, os.path.expanduser(a.belege), os.path.expanduser(est), dry_run=a.dry_run)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
