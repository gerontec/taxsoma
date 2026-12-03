"""vast_import with made-up receipts (no personal data)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import vast_import as vi  # noqa: E402

A, B = "11111111111", "22222222222"
NS = 'xmlns="http://finkonsens.de/elster/vast"'


def lstb(idnr, brutto, lst, elstam, extra=""):
    els = "".join(f"<ELStAM><GueltigAb>{g}</GueltigAb><Steuerklasse><Klasse>{k}</Klasse></Steuerklasse></ELStAM>"
                  for g, k in elstam)
    return (f'<VaSt_LStB {NS} version="202501"><ArbGName>X GmbH</ArbGName><Allgemein><IdNr>{idnr}</IdNr></Allgemein>'
            f"<Dauer><Jahr>2025</Jahr><Anfang>0101</Anfang><Ende>3112</Ende></Dauer><Besteuerungsmerkmal>{els}"
            f"</Besteuerungsmerkmal><Besteuerungsgrund><BruttoArbLohn>{brutto}</BruttoArbLohn><LSteuer>{lst}</LSteuer>"
            f"<Soli>0</Soli><ArbnKiSteuer>10.50</ArbnKiSteuer><ArbnAnteilRenVers>930</ArbnAnteilRenVers>{extra}"
            f"</Besteuerungsgrund></VaSt_LStB>")


def krv(idnr):
    rows = "".join(f"<Beitragsdaten><BetragArt>{c}</BetragArt><MerkmalBeitragArt>2</MerkmalBeitragArt>"
                   f"<Betrag>{v}</Betrag></Beitragsdaten>" for c, v in (("01", 4000), ("05", 400), ("06", 100)))
    return (f'<VaSt_KRV {NS} version="202501"><BetroffenerFall><Meldejahr>2025</Meldejahr><BetroffenePerson>'
            f"<NatPerson><IdNr>{idnr}</IdNr></NatPerson></BetroffenePerson></BetroffenerFall>"
            f"<Vertragsdaten>{rows}</Vertragsdaten></VaSt_KRV>")


def setup(tmp):
    d = tmp / "belege" / "2025"
    d.mkdir(parents=True)
    files = {
        f"1111_VaSt_LStB_va1.xml": lstb(A, "3000.40", "900", [("0101", "4"), ("0201", "6")]),
        f"1111_VaSt_LStB_va2.xml": lstb(A, "50000", "8000", [("0101", "3")],
                                        "<ErmStBetrMKalJahr>12000</ErmStBetrMKalJahr><StFreiPrKrankVers>800</StFreiPrKrankVers>"),
        f"2222_VaSt_LStB_vb1.xml": lstb(B, "20000", "1500", [("0101", "5")]),
        f"1111_VaSt_KRV_vk1.xml": krv(A),
        f"1111_VaSt_LErsL_vl1.xml": (f'<VaSt_LErsL {NS}><Zuflussjahr>2025</Zuflussjahr><LeistungsEmpfaenger><IdNr>{A}'
                                     "</IdNr></LeistungsEmpfaenger><Leistung><Betrag>1234.56</Betrag>"
                                     "<Art>Arbeitslosengeld</Art></Leistung></VaSt_LErsL>"),
    }
    for n, x in files.items():
        (d / n).write_text(x, encoding="utf-8")
    return str(tmp / "belege")


def fields(est):
    return {(f["form"], f.get("person"), x.get("kz")): x for f in est["forms"] for x in f["fields"]}


def test_new_return(tmp_path):
    belege = setup(tmp_path)
    est_path = str(tmp_path / "est" / "est2025.json")
    r = vi.run(2025, belege, est_path, extra_ids=[A, B])
    est = json.load(open(est_path, encoding="utf-8"))
    f = fields(est)
    assert f[("N", "A", "111")]["value"] == 3000.4          # last valid class 6 -> kz 111
    assert f[("N", "A", "110")]["value"] == 50000
    assert f[("N", "A", "168")]["value"] == 3                # class of the main employer
    assert f[("N", "A", "165")]["value"] == 12000            # fifth rule amount
    assert f[("N", "B", "110")]["value"] == 20000
    assert f[("Vorsorgeaufwand", None, "300")]["value"] == 1860
    assert f[("Vorsorgeaufwand", None, "400")]["value"] == 930
    assert f[("Vorsorgeaufwand", None, "350")]["value"] == 4000
    assert f[("Vorsorgeaufwand", None, "352")]["value"] == 100
    assert f[("ESt1A", None, "120")]["value"] == 1234.56
    assert f[("N", "A", "110")]["source"].startswith("Belegabruf")
    assert any("private Krankenversicherung" in h["text"] for h in r["hinweise"])
    assert oct(os.stat(est_path).st_mode & 0o777) == "0o600"
    again = vi.run(2025, belege, est_path)
    assert not again["neu"] and not again["aktualisiert"] and not again["abweichungen"]


def test_own_value_kept(tmp_path):
    belege = setup(tmp_path)
    est_path = tmp_path / "est2025.json"
    est = {"year": 2025, "general": {"person_a": {"idnr": A}, "person_b": {"idnr": B}}, "forms": [
        {"form": "N", "person": "A", "fields": [
            {"line": 5, "kz": "110", "label": "Bruttoarbeitslohn", "value": 49000, "kind": "variable"},
            {"line": 6, "kz": "140", "label": "Lohnsteuer", "value": 7000, "kind": "edata"},
            {"line": 8, "kz": "142", "label": "Kirchensteuer", "value": 10, "kind": "edata"}]}]}
    est_path.write_text(json.dumps(est), encoding="utf-8")
    r = vi.run(2025, belege, str(est_path))
    f = fields(json.load(open(est_path, encoding="utf-8")))
    assert f[("N", "A", "110")]["value"] == 49000            # typed in by the user: kept
    assert [x["kz"] for x in r["abweichungen"]] == ["110"]
    assert f[("N", "A", "140")]["value"] == 8000             # edata: replaced, old value as reference
    assert f[("N", "A", "140")]["reference"] == 7000
    assert "142" in [x["kz"] for x in r["gleich"]]           # 10 vs 10.50: rounding, not a change
