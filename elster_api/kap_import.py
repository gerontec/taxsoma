#!/usr/bin/env python3
"""Take bank tax statements for capital income (PDF) into the Anlage KAP of an income tax return.

    python3 kap_import.py 2025 BANK.pdf [BANK2.pdf ...] [--est ~/steuer/est2025.json] [--dry-run]

Banks do not deliver these statements to the ELSTER receipt retrieval (VaSt), so the PDF of the bank
is the source. Read is the "Ertraegnisaufstellung" layout of flatexDEGIRO (custodian of EquatePlus
employee share plans), whose columns carry the line numbers of the Anlage KAP:

  Kapitalertrag (KAP 7), VE.Gew. Aktien (KAP 8), EBG (KAP 11), n. ausgegl. SV (KAP 12),
  n. ausgegl. AV (KAP 13), i. Anspr. FSA (KAP 16), KESt (KAP 37), SolZ (KAP 38), KiSt (KAP 39),
  a. ausl. QSt (KAP 40), n.a. ausl. QSt (KAP 41)

The columns are found by their header words (word positions via pdfminer.six), amounts are right
aligned under them.
The official amounts of the statement are booked to the cent (ELSTER rounds lines 7-16 to full
euros when the XML is built, est_xml.fmt). Several PDFs (banks) of the same person are added up. Only the section "Kapitalertraege, die dem
inlaendischen Steuerabzug unterlegen haben" is booked (lines 7-16, 37-41); other sections are listed
under "hinweise" with their amounts.

The bank statement is authoritative (user decision 2026-12-09): empty fields are filled and differing
values are overwritten ("korrigiert"; the old value stays in the field as "reference"). Every booked
field carries its source (file name). The person (A/B) is chosen by the name on the statement.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vast_import  # noqa: E402  (Booking, apply, _private_write)

# KAP line -> (kz in estYYYY.json, label). Kz 210/212/217/280-282 as written by WISO / est_prefill;
# lines without a WISO Kz use the ELSTER field number.
LINES = {
    7: ("210", "Kapitalerträge mit inländischem Steuerabzug"),
    8: ("212", "davon Gewinne aus Aktienveräußerungen"),
    11: ("E1901101", "davon Ersatzbemessungsgrundlage"),
    12: ("E1901201", "nicht ausgeglichene Verluste ohne Aktienveräußerungen"),
    13: ("E1901301", "nicht ausgeglichene Verluste aus Aktienveräußerungen"),
    16: ("217", "in Anspruch genommener Sparer-Pauschbetrag (Zeilen 7-15)"),
    37: ("280", "Kapitalertragsteuer"),
    38: ("281", "Solidaritätszuschlag"),
    39: ("282", "Kirchensteuer zur Kapitalertragsteuer"),
    40: ("E1905001", "angerechnete ausländische Steuern"),
    41: ("E1905101", "anrechenbare noch nicht angerechnete ausländische Steuern"),
}
# the three amount rows of a transaction: header words (last word of each column) -> KAP line / key
ROWS = [
    [("A-Wert", "a_wert"), ("V-Wert", "v_wert"), ("EBG", 11), ("Kosten", "kosten")],
    [("Bruttoertrag", "brutto"), ("Kapitalertrag", 7), ("Aktien", 8), ("SV", 12), ("AV", 13), ("FSA", 16)],
    [("KESt", 37), ("SolZ", 38), ("KiSt", 39), ("QSt", 40), ("QSt#2", 41)],
]
SECTION_DOMESTIC = "dem inländischen Steuerabzug unterlegen"
TX_RE = re.compile(r"^\d+/\S")
AMOUNT_RE = re.compile(r"^-?[\d.]+,\d\d$")


def amount(s):
    return float(s.replace(".", "").replace(",", "."))


def words(pdf):
    """Words per page: [(page, y_top, x_min, x_max, text)], y measured from the top like pdftotext -bbox.
    pdfminer.six (pure Python) so the desktop client reads PDFs on Windows and Linux alike."""
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTChar, LTTextContainer, LTTextLine

    def text_lines(obj):
        if isinstance(obj, LTTextLine):
            yield obj
        elif isinstance(obj, LTTextContainer) or hasattr(obj, "__iter__"):
            for o in obj:
                yield from text_lines(o)

    res = []
    for n, page in enumerate(extract_pages(pdf, laparams=LAParams(char_margin=1.0, word_margin=0.15)), 1):
        for line in text_lines(page):
            word, x0, x1, y = "", None, None, None
            for ch in list(line) + [None]:
                c = ch.get_text() if isinstance(ch, LTChar) else " "
                if c.strip():
                    if not word:
                        x0, y = ch.x0, page.height - ch.y1
                    word, x1 = word + c, ch.x1
                elif word:
                    res.append((n, round(y), x0, x1, word))
                    word = ""
    return res


def lines_of(ws):
    """Group words into text lines (same page, same y)."""
    by = {}
    for p, y, x0, x1, t in ws:
        by.setdefault((p, y), []).append((x0, x1, t))
    return [(p, y, sorted(v)) for (p, y), v in sorted(by.items())]


def _columns(lines):
    """Right edges of the columns of the three amount rows, from the table header."""
    cols = [None, None, None]
    for _, _, ws in lines:
        texts = [t for _, _, t in ws]
        for i, row in enumerate(ROWS):
            first = row[0][0]
            if cols[i] is None and first in texts and (i != 0 or "V-Wert" in texts):
                edges, seen = [], {}
                for x0, x1, t in ws:
                    seen[t] = seen.get(t, 0) + 1
                    key = t if seen[t] == 1 else f"{t}#{seen[t]}"
                    for name, target in row:
                        if key == name:
                            edges.append((x1, target))
                if len(edges) == len(row):
                    cols[i] = edges
    return cols


def _cells(ws, edges):
    """Amounts of one row: amount word directly left of an "EUR" whose right edge is a column edge."""
    vals = {}
    for k, (x0, x1, t) in enumerate(ws):
        if t != "EUR" or k == 0:
            continue
        col = min(edges, key=lambda e: abs(e[0] - x1))
        if abs(col[0] - x1) > 8:
            continue
        prev = ws[k - 1][2]
        if AMOUNT_RE.match(prev):
            vals[col[1]] = amount(prev)
    return vals


def parse(pdf):
    """Read one Ertraegnisaufstellung. Returns {bank, jahr, name, transaktionen, summen, hinweise}."""
    lines = lines_of(words(pdf))
    text = "\n".join(" ".join(t for _, _, t in ws) for _, _, ws in lines)
    if "ERTRÄGNISAUFSTELLUNG" not in text or "KAP 7" not in text:
        raise ValueError(f"{os.path.basename(pdf)}: keine Erträgnisaufstellung mit KAP-Spalten (bisher nur flatexDEGIRO / EquatePlus)")
    m = re.search(r"vom 01\.01\.(\d{4}) bis zum 31\.12\.(\d{4})", text)
    year = int(m.group(1)) if m else None
    bank = re.search(r"(flatexDEGIRO Bank \w+|[A-Z][\w-]+ Bank \w+)", text)
    name = re.search(r"\n(?:Herrn|Frau) ([^\n]+)\n", text)
    cols = _columns(lines)
    if None in cols:
        raise ValueError(f"{os.path.basename(pdf)}: Spaltenköpfe der Tabelle nicht gefunden")
    tx, cur, section, row = [], None, "", 0
    for _, _, ws in lines:
        texts = [t for _, _, t in ws]
        joined = " ".join(texts)
        if joined.startswith("Kapitalerträge, die"):
            section = joined
            continue
        if TX_RE.match(texts[0]) and section:
            nr, art = texts[0].split("/", 1)
            isin = next((t for t in texts if re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", t)), None)
            rest = texts[1:]
            cur = {"nr": nr, "art": " ".join([art] + rest[:rest.index(isin)] if isin else [art]).strip(),
                   "isin": isin, "wertpapier": re.sub(r"\s+[\d.,]+\s+St\.$", "", " ".join(rest[rest.index(isin) + 1:])) if isin else "",
                   "inland": SECTION_DOMESTIC in section, "abschnitt": section, "werte": {}}
            tx.append(cur)
            row = 0
            continue
        if cur is None or "EUR" not in texts or row > 2:
            continue
        if row == 0:
            d = [t for t in texts if re.match(r"^\d\d\.\d\d\.\d{4}$", t)]
            cur["datum"] = d[-1] if d else None
        cur["werte"].update(_cells(ws, cols[row]))
        row += 1
    sums = {}
    for t in tx:
        if t["inland"]:
            for k, v in t["werte"].items():
                if isinstance(k, int):
                    sums[k] = round(sums.get(k, 0.0) + v, 2)
    hints = [f"{t['art']} {t['wertpapier']} {t.get('datum') or ''}: Abschnitt „{t['abschnitt']}“ – nicht gebucht, "
             f"Beträge {t['werte']}" for t in tx if not t["inland"]]
    return {"datei": os.path.basename(pdf), "bank": bank.group(1) if bank else None, "jahr": year,
            "name": name.group(1).strip() if name else None, "transaktionen": tx, "summen": sums, "hinweise": hints}


def _person(est, name):
    """A or B by the name on the statement (last name + first name in the return's general data)."""
    g = (est or {}).get("general") or {}
    norm = lambda s: re.sub(r"\W+", " ", (s or "").lower()).split()
    n = set(norm(name))
    for p, key in (("A", "person_a"), ("B", "person_b")):
        pd = g.get(key) or {}
        if n and set(norm(pd.get("name"))) <= n and set(norm(pd.get("first_name"))) & n:
            return p
    return "A"


def booking(stmts, est):
    b = vast_import.Booking()
    for s in stmts:
        person = _person(est, s["name"])
        rec = {"art": s["bank"] or "Bank", "id": s["datei"]}
        for line, v in sorted(s["summen"].items()):
            kz, label = LINES[line]
            b.add("KAP", person, line, kz, label, v, rec)
        for h in s["hinweise"]:
            b.hint(rec, h, person=person)
    return b


def run(year, pdfs, est_path, dry_run=False):
    stmts = [parse(p) for p in pdfs]
    est = None
    if os.path.exists(est_path):
        with open(est_path, encoding="utf-8") as f:
            est = json.load(f)
    if est is None:
        est = {"year": int(year), "source": "kap_import", "general": {}, "forms": []}
    warn = [f"{s['datei']}: Erträgnisaufstellung für {s['jahr']}, nicht {year} – übersprungen"
            for s in stmts if s["jahr"] and s["jahr"] != int(year)]
    stmts = [s for s in stmts if not s["jahr"] or s["jahr"] == int(year)]
    b = booking(stmts, est)
    res = vast_import.apply(est, b, source_prefix="Bankbescheinigung", overwrite=True)
    report = {"year": int(year), "est": est_path, "dateien": [s["datei"] for s in stmts], **res,
              "hinweise": b.hints, "warnungen": warn,
              "transaktionen": [{k: t.get(k) for k in ("art", "wertpapier", "isin", "datum", "inland")} |
                                {"werte": {str(k): v for k, v in t["werte"].items()}}
                                for s in stmts for t in s["transaktionen"]],
              "zeitpunkt": dt.datetime.now().isoformat(timespec="seconds")}
    if not dry_run and stmts:
        os.makedirs(os.path.dirname(est_path) or ".", exist_ok=True)
        vast_import._private_write(est_path, json.dumps(est, ensure_ascii=False, indent=1))
        vast_import._private_write(os.path.join(os.path.dirname(est_path), f"kapimport{year}.json"),
                                   json.dumps(report, ensure_ascii=False, indent=1))
    return report


def fmt_report(r):
    eur = lambda v: f"{v:>12,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    L = [f"Anlage KAP {r['year']} aus {', '.join(r['dateien']) or '–'}"]
    for t in r["transaktionen"]:
        w = t["werte"]
        L.append(f"  {t.get('datum') or '':10} {t['art'][:22]:22} {t['wertpapier'][:14]:14} "
                 f"Ertrag {eur(w.get('7', 0))}  KESt {eur(w.get('37', 0))}")
    for key, title in (("neu", "neu eingetragen"), ("aktualisiert", "aktualisiert"), ("gleich", "unverändert (gleich)"),
                       ("korrigiert", "KORRIGIERT laut Bank"), ("abweichungen", "ABWEICHUNG – eigener Wert bleibt")):
        for i in r[key]:
            extra = f"  (eigener Wert {i['eigener_wert']})" if key == "abweichungen" else (
                f"  (bisher {i['bisher']})" if i.get("bisher") not in (None, "") else "")
            L.append(f"  {title:34} {i['person']} Z. {i['zeile']:>2} {i['text'][:48]:48} {eur(i['beleg'])}{extra}")
    L += [f"  ! {w}" for w in r["warnungen"]] + [f"  i {h['text']}" for h in r["hinweise"]]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("year", type=int)
    ap.add_argument("pdfs", nargs="+")
    ap.add_argument("--est", help="income tax return JSON (default ~/steuer/estYYYY.json)")
    ap.add_argument("--dry-run", action="store_true", help="only show what would be booked")
    ap.add_argument("--json", action="store_true", help="report as JSON")
    a = ap.parse_args()
    est = a.est or os.path.expanduser(f"~/steuer/est{a.year}.json")
    r = run(a.year, a.pdfs, est, a.dry_run)
    print(json.dumps(r, ensure_ascii=False, indent=1) if a.json else fmt_report(r))


if __name__ == "__main__":
    main()
