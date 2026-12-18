"""MCP server of the taxsoma desktop client (stdio, JSON-RPC 2.0, one message per line).

  taxsoma --mcp

An AI agent the user already subscribes to (Claude Desktop, Claude Code, other MCP clients)
starts this process locally and can then check, calculate and prepare ELSTER data.

Safety model:
  * the agent never gets the certificate password and cannot transmit anything;
  * request_send only queues a file: the user opens taxsoma, sees the queued item and sends it
    there with the password (the same confirmation dialog as a manual send);
  * files are read only from paths the agent names, nothing is uploaded anywhere.
"""
import contextlib
import json
import os
import sys

PROTOCOL = "2025-06-18"

TOOLS = [
    {"name": "taxsoma_info",
     "description": "Status of the local taxsoma installation: ERiC version, whether sending is "
                    "possible, storage folder. Call first.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "income_tax",
     "description": "German income tax for a taxable income (zu versteuerndes Einkommen): "
                    "§ 32a tariff, solidarity surcharge, church tax, average and marginal rate.",
     "inputSchema": {"type": "object", "required": ["zve"], "properties": {
         "zve": {"type": "number", "description": "taxable income in euro"},
         "year": {"type": "integer", "default": 2025},
         "joint": {"type": "boolean", "default": False, "description": "joint assessment (Splitting)"},
         "church_rate": {"type": "number", "default": 0,
                         "description": "0, 0.08 (Bavaria, Baden-Württemberg) or 0.09"},
         "extraordinary": {"type": "number", "default": 0,
                           "description": "part of zve that is wages for several years / compensation "
                                          "(Nr. 10 of the wage tax certificate, e.g. working time account "
                                          "paid out after a Störfall, severance): fifth rule § 34 (1) EStG"}}}},
    {"name": "imported_receipts",
     "description": "Receipts ELSTER holds for the user (wage tax certificate, health/care insurance, "
                    "pension contributions, unemployment benefit), as taxsoma took them into the income tax "
                    "return of a year: booked fields with form, line, Kennzahl, value and source; deviations "
                    "from values the user typed in; receipts not booked automatically. taxsoma fetches them "
                    "itself after the user entered the certificate password (the assistant cannot fetch).",
     "inputSchema": {"type": "object", "required": ["year"], "properties": {
         "year": {"type": "integer", "description": "tax year, e.g. 2025"}}}},
    {"name": "describe_xml",
     "description": "Read an ELSTER XML file: Datenart, test or real case, manufacturer id, "
                    "whether identical content was already sent.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {
         "path": {"type": "string", "description": "absolute path of the XML file"}}}},
    {"name": "check_xml",
     "description": "Check an ELSTER XML locally with ERiC (schema and, with a TransferHeader, "
                    "plausibility rules). Nothing is sent.",
     "inputSchema": {"type": "object", "required": ["path", "datenart"], "properties": {
         "path": {"type": "string"},
         "datenart": {"type": "string", "description": "e.g. GrundsteuerBY_2, ESt_2025"}}}},
    {"name": "grundsteuer_by_units",
     "description": "List the units (wirtschaftliche Einheiten) in a Bavarian property tax input "
                    "JSON (format of gst_by_xml.py).",
     "inputSchema": {"type": "object", "required": ["json_path"], "properties": {
         "json_path": {"type": "string"}}}},
    {"name": "grundsteuer_by_build",
     "description": "Build and check the Bavarian property tax declaration (E88) for one unit; "
                    "writes the XML to the taxsoma storage folder and returns its path. "
                    "Nothing is sent.",
     "inputSchema": {"type": "object", "required": ["json_path", "unit"], "properties": {
         "json_path": {"type": "string"}, "unit": {"type": "string"},
         "real_case": {"type": "boolean", "default": False,
                       "description": "without test marker (only for a later real submission)"}}}},
    {"name": "inheritance_gift_tax",
     "description": "German inheritance or gift tax (ErbStG): tax class, allowances (§§ 16, 17, 13), "
                    "rates with hardship relief (§ 19), adding up gifts from the same person within 10 years "
                    "(§ 14). Values are tax values (real estate/business need their own valuation).",
     "inputSchema": {"type": "object", "required": ["art", "verwandtschaft", "erwerb"], "properties": {
         "art": {"type": "string", "enum": ["schenkung", "erbschaft"]},
         "verwandtschaft": {"type": "integer", "description": "ELSTER key 49-67: 51 spouse, 50 registered partner, "
                            "52 child, 53 stepchild, 67 grandchild, 54/55 child of a deceased (step)child, 57 parents, "
                            "58 grandparents, 59 sibling, 60 niece/nephew, 61 step-parents, 62 parents-in-law, "
                            "63 child-in-law, 64 divorced spouse, 49 former partner, 65 other person, 66 legal entity"},
         "erwerb": {"type": "number", "description": "tax value of everything acquired, incl. household effects"},
         "datum": {"type": "string", "description": "YYYY-MM-DD"},
         "hausrat": {"type": "number"}, "bewegliches": {"type": "number"}, "schulden": {"type": "number"},
         "erbfallkosten": {"type": "number"}, "erwerbsnebenkosten": {"type": "number"},
         "pauschale": {"type": "boolean", "default": True,
                       "description": "inheritance only: lump sum for estate costs (§ 10 Abs. 5 Nr. 3); "
                                      "false for a Pflichtteil or legacy, then only proven erbfallkosten"},
         "steuerfrei": {"type": "number", "description": "other exemptions, e.g. family home"},
         "alter_erwerber": {"type": "integer"}, "versorgungsbezuege_kapitalwert": {"type": "number"},
         "vorerwerbe": {"type": "array", "items": {"type": "object", "properties": {
             "wert": {"type": "number"}, "gezahlte_steuer": {"type": "number"}}}}}}},
    {"name": "gift_tax_declaration",
     "description": "Build and check the gift tax declaration (Schenkungsteuererklaerung, ELSTER "
                    "Schenkungsteuer_5) from a JSON object (format: finanzamt, zeitpunkt, zuwender, erwerber "
                    "with verwandtschaft, traeger, bank, gegenstaende {grundvermoegen{anzahl,gesamtwert}, "
                    "guthaben[], wertpapiere[], bauspar[], forderungen[], bargeld, edelmetalle, hausrat, "
                    "bewegliches, rechte}, nebenkosten, vorschenkungen[], bemerkungen; persons: name, vorname, "
                    "geburtsdatum YYYY-MM-DD, idnr, address{street,house_no,zip,city}). Writes the XML to the "
                    "taxsoma folder and returns path, check result and the computed tax. Nothing is sent: "
                    "use request_send with the returned path and datenart for the user to confirm.",
     "inputSchema": {"type": "object", "required": ["data"], "properties": {
         "data": {"type": "object"},
         "real_case": {"type": "boolean", "default": False}}}},
    {"name": "profit_statement_euer",
     "description": "Build and check the Anlage EUER (Einnahmenueberschussrechnung, § 4 Abs. 3 EStG, ELSTER "
                    "EUER_2025) with Anlage AVEUER from a JSON object. Format: jahr, finanzamt (4 digits), "
                    "steuernummer, betrieb {name, vorname, strasse, plz, ort, art, rechtsform 120 trade/140 "
                    "liberal profession/150 other self-employed, einkunftsart 1 agriculture/2 trade/3 "
                    "self-employed, inhaber 1 person A/2 person B/3 both}, einnahmen {ust_pflichtig (net), "
                    "ust_vereinnahmt, ust_erstattet, ust_frei, kleinunternehmer, anlagenverkauf, kfz_privat, "
                    "sonstige_entnahmen}, ausgaben {waren, fremdleistungen, personal, gwg, miete_raeume, "
                    "telekommunikation, reisekosten, fortbildung, beratung, miete_leasing, erhaltung, "
                    "versicherungen, edv, arbeitsmittel, werbung, schuldzinsen_anlage, schuldzinsen_uebrige, "
                    "vorsteuer, ust_an_fa, sonstige, geschenke, bewirtung (deductible 70 %), verpflegung, "
                    "kfz_leasing, kfz_steuer_versicherung, kfz_sonstige}, anlagen [{bezeichnung, angeschafft "
                    "DD.MM.YYYY, kosten, buchwert_anfang, zugang, afa, abgang}] (AfA goes to line 33), "
                    "entnahmen, einlagen (lines 106/107, required for sole proprietors), felder {E60xxxxx: "
                    "value} for other lines. Totals and profit are computed. Not for GmbH/UG. Writes XML and "
                    "preview PDF to the taxsoma folder, returns path, check result and profit. Nothing is "
                    "sent: use request_send with the returned path and datenart.",
     "inputSchema": {"type": "object", "required": ["data"], "properties": {
         "data": {"type": "object"},
         "real_case": {"type": "boolean", "default": False}}}},
    {"name": "rental_income_datev",
     "description": "Read a DATEV Buchungsstapel (EXTF CSV, SKR04, e.g. the 'DATEV Export' of a property management) "
                    "and sum it up per line of the Anlage V (rental income): rent, Umlagen, AfA, interest, repairs, "
                    "operating, administration and other costs, surplus. Balance sheet accounts (bank, deposits) "
                    "are ignored, unknown accounts reported. check=true lets ERiC check an ESt XML of a fictitious "
                    "test person containing this Anlage V (nothing is sent). Saves a JSON to the taxsoma folder.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {
         "path": {"type": "string", "description": "path of the EXTF_Buchungsstapel_*.csv"},
         "check": {"type": "boolean", "default": True}}}},
    {"name": "rental_income_hv",
     "description": "Anlage V (rental income) of a year straight from the property management (Hausverwaltung): "
                    "ONE API call fetches its DATEV Buchungsstapel and the object master data (location, "
                    "Aktenzeichen, living area), then the same as rental_income_datev: sum per line, surplus, "
                    "warnings, check=true lets ERiC check an ESt XML of a fictitious test person (nothing is "
                    "sent). Address and token are set in the tab 'DATEV → Anlage V' (token also from "
                    "~/.hv_api_token). Saves the JSON and the fetched CSV to the taxsoma folder.",
     "inputSchema": {"type": "object", "required": ["year"], "properties": {
         "year": {"type": "integer", "description": "tax year, e.g. 2025"},
         "check": {"type": "boolean", "default": True}}}},
    {"name": "capital_income_kap",
     "description": "Import bank statements of capital income (PDF 'Ertraegnisaufstellung' with KAP columns, e.g. "
                    "flatexDEGIRO / EquatePlus employee shares) into the Anlage KAP of the income tax return "
                    "est/estYYYY.json: capital income (line 7), gains from shares (8), losses (12/13), saver's "
                    "allowance used (16), withheld capital gains tax, Soli, church tax, foreign taxes (37-41). The "
                    "official amounts of the bank overwrite differing values (old value kept as reference). "
                    "dry_run=true only reports. Nothing is sent.",
     "inputSchema": {"type": "object", "required": ["paths"], "properties": {
         "paths": {"type": "array", "items": {"type": "string"}, "description": "PDF files of the bank statements"},
         "year": {"type": "integer", "description": "tax year (default: year printed on the statement)"},
         "dry_run": {"type": "boolean", "default": False}}}},
    {"name": "list_sent",
     "description": "Submissions ELSTER accepted for real from this computer (Transferticket, time).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_scans",
     "description": "Receipts (PDF) the user sent from the taxsoma Scanner app on the phone to this "
                    "computer: file path, size, time. Newest first.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_postfach",
     "description": "Documents from the user's own ELSTER mailbox (tax assessments 'Bescheid', "
                    "assessment data, notices) that taxsoma has archived on this computer: id, Datenart, "
                    "year, metadata, file paths. Fetching new ones needs the certificate password, so only "
                    "the user can start it in the taxsoma window (tab 'Postfach'); ask them to if the list "
                    "looks outdated.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "read_postfach",
     "description": "Content of one archived mailbox document by id (from list_postfach): XML/TXT "
                    "files as text (e.g. Bescheiddaten to compare with the declaration), PDFs only "
                    "by path.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "prepare_letter",
     "description": "Write a letter to the user's tax office (ELSTER 'Sonstige Nachricht'): subject "
                    "(max 99 chars), text (max 15000), optional PDF attachments (paths, e.g. from list_scans "
                    "or list_postfach) and an e-mail for the receipt (required with attachments). The sender "
                    "comes from the taxsoma settings. taxsoma builds and checks it, then puts it in the queue: "
                    "it is only sent after the user confirms it in the taxsoma window.",
     "inputSchema": {"type": "object", "properties": {
         "subject": {"type": "string"}, "text": {"type": "string"},
         "attachments": {"type": "array", "items": {"type": "string"}},
         "email": {"type": "string"}}, "required": ["subject", "text"]}},
    {"name": "request_send",
     "description": "Queue a checked ELSTER XML for sending. The agent cannot send: the user "
                    "confirms in the taxsoma window with the certificate password. Tell the user "
                    "to open taxsoma, tab 'Prüfen & Senden'.",
     "inputSchema": {"type": "object", "required": ["path", "datenart"], "properties": {
         "path": {"type": "string"}, "datenart": {"type": "string"},
         "note": {"type": "string", "description": "short note shown to the user"}}}},
]


def _call(api, name, a):
    import tax_calc
    if name != "taxsoma_info" and not api.consented():
        # ERiC licence § 5: the user confirms the privacy notices before using the software
        return {"ok": False, "error": "Bitte taxsoma einmal selbst öffnen und die Datenschutzhinweise "
                                      "bestätigen; danach steht die KI-Schnittstelle zur Verfügung."}
    if name == "taxsoma_info":
        r = api.info()
        r.pop("pin_set", None)  # the agent does not need to know about the password state
        return r
    if name == "income_tax":
        return tax_calc.summary(float(a["zve"]), int(a.get("year", 2025)), bool(a.get("joint")),
                                float(a.get("church_rate", 0)), float(a.get("extraordinary", 0)))
    if name == "imported_receipts":
        return api.belege_report(int(a["year"]))
    if name == "describe_xml":
        return api.describe(a["path"])
    if name == "check_xml":
        return api.check(a["path"], a["datenart"])
    if name == "grundsteuer_by_units":
        return api.gst_units(a["json_path"])
    if name == "grundsteuer_by_build":
        return api.gst_build(a["json_path"], a["unit"], bool(a.get("real_case")))
    if name == "inheritance_gift_tax":
        import erbst_calc
        return dict(erbst_calc.calc(a), ok=True)
    if name == "gift_tax_declaration":
        return api.schenkung_build(a["data"], bool(a.get("real_case")))
    if name == "profit_statement_euer":
        return api.euer_build(a["data"], bool(a.get("real_case")))
    if name == "rental_income_datev":
        return api.datev_anlage_v(a["path"], bool(a.get("check", True)))
    if name == "rental_income_hv":
        return api.hv_anlage_v(int(a["year"]), bool(a.get("check", True)))
    if name == "capital_income_kap":
        return api.kap_import(a["paths"], a.get("year"), bool(a.get("dry_run")))
    if name == "list_sent":
        return {"ok": True, "sent": api.sent_list()}
    if name == "list_scans":
        return {"ok": True, "scans": api.scans()}
    if name == "list_postfach":
        return {"ok": True, "items": api.postfach_items()}
    if name == "read_postfach":
        return api.postfach_read(a["id"])
    if name == "prepare_letter":
        r = api.brief_prepare(a["subject"], a["text"], a.get("attachments") or (), a.get("email", ""))
        if not r["ok"]:
            return r
        q = api.queue_send(r["path"], r["datenart"], f"Brief: {a['subject'][:80]}", source="KI-Agent")
        return {**r, "queued": q}
    if name == "request_send":
        return api.queue_send(a["path"], a["datenart"], a.get("note", ""), source="KI-Agent")
    raise KeyError(f"unknown tool {name}")


def _reply(mid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    if error:
        msg["error"] = error
    else:
        msg["result"] = result
    out = sys.__stdout__
    out.write(json.dumps(msg, ensure_ascii=False) + "\n")
    out.flush()


def serve(api, version):
    """Read JSON-RPC requests from stdin until EOF. Everything else printed goes to stderr."""
    # MCP stdio is UTF-8; on Windows Python would use the ANSI code page (cp1252) for pipes and
    # write "ä" as one byte 0xE4, which clients cannot decode
    for stream in (sys.stdin, sys.__stdout__, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace" if stream is sys.stderr else "strict")
    stdin = sys.stdin
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            _reply(None, error={"code": -32700, "message": "parse error"})
            continue
        mid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        if mid is None:  # notification (e.g. notifications/initialized)
            continue
        if method == "initialize":
            _reply(mid, {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                         "capabilities": {"tools": {}},
                         "serverInfo": {"name": "taxsoma", "version": version},
                         "instructions": "taxsoma checks and prepares German tax data (ELSTER) "
                                         "locally. You cannot send: use request_send and ask the "
                                         "user to confirm in the taxsoma window."})
        elif method == "ping":
            _reply(mid, {})
        elif method == "tools/list":
            _reply(mid, {"tools": TOOLS})
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            try:
                # library prints (vast, gst_by_xml) must not corrupt the protocol stream
                with contextlib.redirect_stdout(sys.stderr):
                    res = _call(api, name, args)
                is_err = isinstance(res, dict) and res.get("ok") is False
                if isinstance(res, dict):
                    res.pop("trace", None)
                _reply(mid, {"content": [{"type": "text",
                                          "text": json.dumps(res, ensure_ascii=False, indent=1)}],
                             "isError": is_err})
            except Exception as e:
                _reply(mid, {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}],
                             "isError": True})
        else:
            _reply(mid, error={"code": -32601, "message": f"method not found: {method}"})


def client_config(exe):
    """Snippet for claude_desktop_config.json (and other MCP clients)."""
    return {"mcpServers": {"taxsoma": {"command": exe, "args": ["--mcp"]}}}


if __name__ == "__main__":
    sys.exit("start through taxsoma_client.py --mcp")
