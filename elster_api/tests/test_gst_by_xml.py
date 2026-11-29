"""E88 (GrundsteuerBY) generation from invented sample data, without ERiC.

The XSD is part of ERiC and not in the repo; the schema check runs only where
GST_BY_XSD_DIR points at an extracted copy.
"""
import os
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gst_by_xml as g  # noqa: E402

NS = {"e": g.E88_NS}
SAMPLE = {
    "land": "BY", "bufa": "9999", "feststellung": "1", "zeitraum": "2022", "gemeinde": "Musterdorf",
    "flurstuecke": [
        {"gemarkung": "Musterdorf", "zaehler": "10", "nenner": "1", "flaeche": 600, "grundbuchblatt": "100"},
        {"gemarkung": "Musterdorf", "zaehler": "10", "nenner": "2", "flaeche": 400, "grundbuchblatt": "100"},
    ],
    "persons": {
        "a": {"anrede": "02", "first_name": "Max", "name": "Muster", "birth": "01.01.1970", "idnr": "12345678901",
              "street": "Musterweg", "house_no": "1", "zip": "12345", "city": "Musterdorf"},
        "b": {"anrede": "03", "first_name": "Erika", "name": "Muster", "birth": "02.02.1972", "idnr": "10987654321",
              "street": "Musterweg", "house_no": "1", "zip": "12345", "city": "Musterdorf"},
    },
    "sender": "a",
    "units": [
        {"key": "w1", "aktenzeichen": "000/000/0000/000/000/0", "label": "Wohnung 1",
         "street": "Musterweg", "house_no": "1", "eigentumsverh": "4",
         "owners": [["a", 1, 2], ["b", 1, 2]], "empfangsv": "a", "mea": [600, 1000],
         "wohnflaeche": 80, "nutzflaeche": 0, "ergaenzung": "Berichtigung (Beispiel)"},
    ],
}
EWAZ = "9999400000000000001"


def _e88():
    xml = g.datenteil(SAMPLE, SAMPLE["units"][0], EWAZ)
    root = ET.fromstring(xml.encode("utf-8"))
    return xml, root.find(".//e:E88", NS)


def test_sections_in_schema_order():
    _, e88 = _e88()
    assert [c.tag.split("}")[1] for c in e88] == ["GW1", "GW2", "Vorsatz"]
    assert e88.get("version") == "2"


def test_every_parcel_with_the_share_and_the_sums():
    _, e88 = _e88()
    rows = e88.findall(".//e:GemarkungFlur", NS)
    assert len(rows) == 2
    assert all(r.find("e:E7423517", NS).text == "600" for r in rows)
    assert e88.find(".//e:Gesamt_Sum/e:E7421801", NS).text == "1000"
    assert e88.find(".//e:Ang_Wohn/e:Sum/e:E7423501", NS).text == "80"


def test_empty_values_are_left_out():
    xml, e88 = _e88()
    assert e88.find(".//e:E7423616", NS) is None          # no Nutzfläche
    assert "<E7401126" not in xml                          # no Hausnummerzusatz
    assert e88.find(".//e:Vorsatz/e:ID", NS) is None           # IdNr only in the income tax Vorsatz
    owners = e88.findall(".//e:Eigentuemer", NS)
    assert owners[1].find("e:E7404524", NS) is None             # spouse with the same address


def test_correction_goes_into_supplementary_details():
    _, e88 = _e88()
    erg = e88.find(".//e:Erg_Angaben", NS)
    assert erg.find("e:E7411707", NS) is None                   # tick box unknown for 2022
    assert erg.find("e:E7411702", NS).text.startswith("Berichtigung")


@pytest.mark.skipif(not os.path.exists(os.path.join(g.XSD_DIR, "GrundsteuerBY-2.xsd")),
                    reason="ERiC XSD not available (GST_BY_XSD_DIR)")
def test_schema():
    xml, _ = _e88()
    assert g.xsd_check(xml) == []
