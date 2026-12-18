"""Command line of the taxsoma desktop client: the tools of the AI interface (mcp_server.TOOLS) as commands.

    taxsoma hilfe                                  list the commands
    taxsoma hilfe kap                              options of one command
    taxsoma kap --paths bank.pdf [--dry-run]       Anlage KAP from bank statements
    taxsoma datev --path EXTF_....csv              DATEV Buchungsstapel -> Anlage V
    taxsoma hv --year 2025                         Anlage V straight from the property management (one API call)
    taxsoma steuer --year 2025                     income tax calculation of est/est2025.json
    taxsoma <command> --json '{"key": ...}'        arguments as one JSON object
    taxsoma <command> ... --ausgabe json           full result as JSON (default: readable text)
    taxsoma llm [<tool> '<json>' | <tool> -]       for language models: JSON in, one JSON document out

On Windows the window program taxsoma.exe has no console: use taxsoma-cli.cmd next to it (it waits for
the result and passes the exit code). Exit code 0 = ok, 1 = the command reported an error, 2 = usage.
Nothing is ever sent from here: "senden" (request_send) only queues a file, the user confirms it in the
taxsoma window with the certificate password, as for the AI interface.
"""
import json
import os
import sys

# short German command names -> (tool name of the AI interface, German summary)
COMMANDS = {
    "info": ("taxsoma_info", "Status: ERiC-Version, Senden möglich, Ablageordner"),
    "steuer": ("income_tax", "Einkommensteuer, Soli und Kirchensteuer zu einem zu versteuernden Einkommen"),
    "belege": ("imported_receipts", "vom ELSTER-Belegabruf übernommene Werte einer Erklärung"),
    "xml-info": ("describe_xml", "ELSTER-XML lesen: Datenart, Test-/Echtfall, Hersteller-ID"),
    "pruefen": ("check_xml", "ELSTER-XML lokal mit ERiC prüfen (nichts wird gesendet)"),
    "gst-einheiten": ("grundsteuer_by_units", "Einheiten der Grundsteuererklärung Bayern auflisten"),
    "gst": ("grundsteuer_by_build", "Grundsteuererklärung Bayern erzeugen und prüfen"),
    "erbst": ("inheritance_gift_tax", "Erbschaft- oder Schenkungsteuer berechnen"),
    "schenkung": ("gift_tax_declaration", "Schenkungsteuererklärung erzeugen und prüfen"),
    "euer": ("profit_statement_euer", "Anlage EÜR erzeugen und prüfen"),
    "datev": ("rental_income_datev", "DATEV-Buchungsstapel → Anlage V (Vermietung)"),
    "hv": ("rental_income_hv", "Anlage V direkt aus der Hausverwaltung abrufen (ein API-Aufruf)"),
    "kap": ("capital_income_kap", "Bankbescheinigungen (PDF) → Anlage KAP"),
    "gesendet": ("list_sent", "von diesem Rechner gesendete Erklärungen"),
    "scans": ("list_scans", "vom Handy empfangene Belege"),
    "postfach": ("list_postfach", "Dokumente aus dem ELSTER-Postfach"),
    "postfach-lesen": ("read_postfach", "ein Postfach-Dokument lesen"),
    "brief": ("prepare_letter", "Brief ans Finanzamt vorbereiten"),
    "senden": ("request_send", "geprüftes XML zum Senden vormerken (Bestätigung im Fenster)"),
}
ALIASES = {k: v[0] for k, v in COMMANDS.items()}


def attach_console():
    """Windowed Windows build: no stdout. Attach to the console of the calling shell (taxsoma-cli.cmd)
    and write UTF-8 to it. Redirected output (> file, | more) is inherited and works without this."""
    if os.name != "nt" or sys.stdout is not None:
        return
    import ctypes
    k = ctypes.windll.kernel32
    if not k.AttachConsole(-1):        # ATTACH_PARENT_PROCESS
        return
    k.SetConsoleOutputCP(65001)
    k.SetConsoleCP(65001)
    sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
    sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)
    sys.stdin = open("CONIN$", "r", encoding="utf-8")


def _tools():
    import mcp_server
    return {t["name"]: t for t in mcp_server.TOOLS}


def _name(cmd, tools):
    cmd = cmd.lower()
    if cmd in ALIASES:
        return ALIASES[cmd]
    if cmd in tools:
        return cmd
    if cmd.replace("-", "_") in tools:
        return cmd.replace("-", "_")
    return None


def usage(tools, cmd=None, out=None):
    out = out or sys.stdout
    if cmd:
        name = _name(cmd, tools)
        t = tools.get(name)
        if not t:
            print(f"unbekannter Befehl: {cmd}", file=out)
            return 2
        short = next((k for k, v in ALIASES.items() if v == name), name)
        print(f"taxsoma {short}   ({name})\n\n{t['description']}\n", file=out)
        props = t["inputSchema"].get("properties", {})
        req = set(t["inputSchema"].get("required", []))
        for k, p in props.items():
            typ = p.get("type", "string")
            hint = {"array": "WERT [WERT ...]", "boolean": "", "object": "JSON | @datei.json"}.get(typ, typ.upper())
            print(f"  --{k.replace('_', '-')} {hint}".rstrip() + ("   (Pflicht)" if k in req else "")
                  + (f"\n      {p['description']}" if p.get("description") else ""), file=out)
        if not props:
            print("  keine Optionen", file=out)
        return 0
    print("taxsoma – Befehlszeile (dieselben Funktionen wie die Reiter und die KI-Schnittstelle)\n\n"
          "  taxsoma <befehl> [--option wert ...] [--ausgabe json]\n\nBefehle:", file=out)
    for short, (name, text) in COMMANDS.items():
        if name in tools:
            print(f"  {short:15} {text}", file=out)
    print("\nOptionen eines Befehls: taxsoma hilfe <befehl>. Ergebnis als JSON: --ausgabe json.\n"
          "Für Sprachmodelle: taxsoma llm (nur JSON, Werkzeugliste mit Schema).", file=out)
    return 0


def _value(raw, typ):
    if typ == "integer":
        return int(raw)
    if typ == "number":
        return float(raw.replace(",", "."))
    if typ == "object":
        if raw.startswith("@"):
            with open(raw[1:], encoding="utf-8") as f:
                return json.load(f)
        return json.loads(raw) if raw.lstrip().startswith("{") else raw   # a path is accepted too
    return raw


def parse(args, schema):
    """--key value / --flag / --key v1 v2 (arrays) / --json '{...}' -> dict. Raises ValueError."""
    props = schema.get("properties", {})
    res, i = {}, 0
    while i < len(args):
        a = args[i]
        if not a.startswith("--"):
            raise ValueError(f"unerwartet: {a}")
        key = a[2:].replace("-", "_")
        if key == "json":
            res.update(json.loads(args[i + 1]))
            i += 2
            continue
        if key == "dry_run" and key not in props:
            raise ValueError("--dry-run gibt es bei diesem Befehl nicht")
        if key not in props:
            raise ValueError(f"unbekannte Option --{a[2:]}")
        typ = props[key].get("type", "string")
        if typ == "boolean":
            nxt = args[i + 1] if i + 1 < len(args) else ""
            if nxt.lower() in ("ja", "nein", "true", "false", "1", "0"):
                res[key] = nxt.lower() in ("ja", "true", "1")
                i += 2
            else:
                res[key] = True
                i += 1
            continue
        vals = []
        i += 1
        while i < len(args) and not args[i].startswith("--"):
            vals.append(args[i])
            i += 1
        if not vals:
            raise ValueError(f"--{a[2:]} braucht einen Wert")
        if typ == "array":
            item = props[key].get("items", {}).get("type", "string")
            res[key] = [_value(v, item) for v in vals]
        elif len(vals) > 1:
            raise ValueError(f"--{a[2:]} nimmt genau einen Wert")
        else:
            res[key] = _value(vals[0], typ)
    missing = [k for k in schema.get("required", []) if k not in res]
    if missing:
        raise ValueError("fehlt: " + ", ".join("--" + k.replace("_", "-") for k in missing))
    return res


def main(api, argv):
    """argv without the program name. Returns the exit code. Never raises: in the windowed Windows build
    an unhandled exception opens an error dialog, which hangs an ssh or scheduled-task call forever."""
    attach_console()
    # Windows writes redirected output (pipe, ssh, > file) in the ANSI code page (cp1252): "→" and
    # many other characters would raise; the command line always writes UTF-8
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass
    try:
        return _main(api, argv)
    except Exception as e:   # noqa: BLE001 - last resort, see docstring
        import traceback
        if sys.stderr is not None:
            traceback.print_exc()
            print(f"Fehler: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


LLM_USAGE = ("taxsoma llm                      -> this JSON: all tools with input schema\n"
             "taxsoma llm <tool> '<json>'      -> call a tool, arguments as one JSON object\n"
             "taxsoma llm <tool> -             -> arguments as JSON from stdin (also when stdin is a pipe)\n"
             "<tool> = tool name or short command (e.g. erbst = inheritance_gift_tax). stdout carries exactly "
             "one JSON document; errors are {\"ok\": false, \"error\": ...}. Exit code 0 ok, 1 the tool "
             "reported an error, 2 bad call. No window is opened and nothing is sent.")


def _check_args(params, schema):
    """Unknown keys, missing required keys and plain type errors, so the model gets a precise message."""
    props = schema.get("properties", {})
    unknown = [k for k in params if k not in props]
    if unknown:
        return f"unknown argument(s) {unknown}; allowed: {sorted(props)}"
    missing = [k for k in schema.get("required", []) if k not in params]
    if missing:
        return f"missing required argument(s) {missing}"
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
             "array": list, "object": (dict, str)}
    for k, v in params.items():
        typ = props[k].get("type")
        ok = types.get(typ)
        if ok and (not isinstance(v, ok) or (typ in ("integer", "number") and isinstance(v, bool))):
            return f"argument {k}: expected {typ}, got {type(v).__name__}"
        enum = props[k].get("enum")
        if enum and v not in enum:
            return f"argument {k}: one of {enum}"
    return None


def llm_main(api, argv):
    """Command line for language models: JSON in, exactly one JSON document out."""
    tools = _tools()

    def out(obj, code):
        print(json.dumps(obj, ensure_ascii=False, indent=1))
        return code

    if not argv or argv[0] in ("tools", "hilfe", "help", "-h", "--help"):
        short = {v[0]: k for k, v in COMMANDS.items()}
        return out({"ok": True, "usage": LLM_USAGE,
                    "tools": [{"name": t["name"], "command": short.get(t["name"]),
                               "description": t["description"], "inputSchema": t["inputSchema"]}
                              for t in tools.values()]}, 0)
    name = _name(argv[0], tools)
    if not name:
        return out({"ok": False, "error": f"unknown tool {argv[0]!r}", "tools": sorted(tools)}, 2)
    if len(argv) > 2:
        return out({"ok": False, "error": "pass the arguments as ONE JSON object (quote it)",
                    "usage": LLM_USAGE}, 2)
    raw = argv[1] if len(argv) == 2 else None
    if raw == "-" or (raw is None and sys.stdin is not None and not sys.stdin.isatty()):
        raw = sys.stdin.read()
    try:
        params = json.loads(raw) if raw and raw.strip() else {}
    except json.JSONDecodeError as e:
        return out({"ok": False, "error": f"arguments are no valid JSON: {e}"}, 2)
    if not isinstance(params, dict):
        return out({"ok": False, "error": "arguments must be a JSON object"}, 2)
    err = _check_args(params, tools[name]["inputSchema"])
    if err:
        return out({"ok": False, "tool": name, "error": err, "inputSchema": tools[name]["inputSchema"]}, 2)
    import mcp_server
    try:
        res = mcp_server._call(api, name, params)
    except Exception as e:   # noqa: BLE001 - the model needs the message, not a traceback
        return out({"ok": False, "tool": name, "error": f"{type(e).__name__}: {e}"}, 1)
    if isinstance(res, dict):
        res.pop("trace", None)
        return out(res, 1 if res.get("ok") is False else 0)
    return out({"ok": True, "result": res}, 0)


def _main(api, argv):
    if argv and argv[0] == "llm":
        return llm_main(api, argv[1:])
    tools = _tools()
    if not argv or argv[0] in ("hilfe", "help", "-h", "--help", "befehle", "tools"):
        return usage(tools, argv[1] if len(argv) > 1 else None)
    name = _name(argv[0], tools)
    if not name:
        print(f"unbekannter Befehl: {argv[0]} (Liste: taxsoma hilfe)", file=sys.stderr)
        return 2
    args = list(argv[1:])
    as_json = False
    if "--ausgabe" in args:
        k = args.index("--ausgabe")
        as_json = (args[k + 1] if k + 1 < len(args) else "") == "json"
        del args[k:k + 2]
    if "-h" in args or "--hilfe" in args or "--help" in args:
        return usage(tools, argv[0])
    try:
        params = parse(args, tools[name]["inputSchema"])
    except (ValueError, IndexError, json.JSONDecodeError) as e:
        print(f"{e}\n(Optionen: taxsoma hilfe {argv[0]})", file=sys.stderr)
        return 2
    import mcp_server
    try:
        res = mcp_server._call(api, name, params)
    except Exception as e:
        print(f"Fehler: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if isinstance(res, dict):
        res.pop("trace", None)
    failed = isinstance(res, dict) and res.get("ok") is False
    if as_json or not (isinstance(res, dict) and isinstance(res.get("text"), str)):
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(res["text"])
        for k in ("path", "est", "xml", "pdf"):
            if isinstance(res.get(k), str):
                print(f"{k}: {res[k]}")
    if failed and not as_json:
        print("Fehler: " + str(res.get("error") or res.get("result") or "siehe --ausgabe json"), file=sys.stderr)
    return 1 if failed else 0
