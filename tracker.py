"""Wohnungstracker Duesseldorf - taeglicher ImmoScout24-Scan mit Verlauf.

Befehle:
  python tracker.py probe    # 1 Seite abrufen, Rohdaten nach debug/ schreiben (zum Testen)
  python tracker.py scan     # kompletter Scan, Datenbank aktualisieren
  python tracker.py report   # HTML-Bericht erzeugen (report.html)
  python tracker.py daily    # scan + report (fuer die Aufgabenplanung)
  python tracker.py serve    # Web-Oberflaeche auf http://localhost:8765
"""
import datetime as dt
import html
import json
import re
import sqlite3
import statistics
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "wohnungen.db"
LOG = BASE / "tracker.log"
API = "https://api.mobile.immobilienscout24.de"
HEADERS = {
    "User-Agent": "ImmoScout_27.12_26.2_._",
    "Content-Type": "application/json",
    "Accept": "application/json",
}
PAGESIZE = 50


def log(msg):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass  # Logdatei gesperrt - Scan trotzdem fortsetzen


STATUS = BASE / "scan_status.json"
STALE_SECONDS = 600  # ohne Lebenszeichen so lange -> Scan gilt als abgestuerzt


def read_status():
    try:
        st = json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"running": False}
    if st.get("running"):
        age = (dt.datetime.now() - dt.datetime.fromisoformat(st["updated"])).total_seconds()
        if age > STALE_SECONDS:
            st["running"] = False
            st["stale"] = True
    return st


def write_status(**kw):
    kw["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    try:
        STATUS.write_text(json.dumps(kw, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def load_config():
    return json.loads((BASE / "config.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- HTTP

def http(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=HEADERS)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001
            if attempt == 2 or getattr(e, "code", None) == 404:  # 404 = Inserat schon offline
                raise
            log(f"Fehler {e!r}, neuer Versuch ...")
            time.sleep(5 * (attempt + 1))


def search_page(cfg, page):
    params = {
        "searchType": "region",
        "geocodes": cfg["geocodes"],
        "realestatetype": cfg["realestatetype"],
        "pagenumber": page,
        "pagesize": PAGESIZE,
        "sorting": "-firstactivation",
    }
    if cfg.get("price_max"):
        params["price"] = f"-{cfg['price_max']}"
        params["pricetype"] = "rentpermonth"
    if cfg.get("rooms_min"):
        params["numberofrooms"] = f"{cfg['rooms_min']}-"
    if cfg.get("sqm_min"):
        params["livingspace"] = f"{cfg['sqm_min']}-"
    url = f"{API}/search/list?" + urllib.parse.urlencode(params, safe="/")
    return http("POST", url, {"supportedResultListTypes": [], "userData": {}})


def expose(expose_id):
    return http("GET", f"{API}/expose/{expose_id}")


# ---------------------------------------------------------------- Parsing

def num(text):
    """'1.234,56 €' -> 1234.56"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    m = re.search(r"\d[\d.,]*", str(text))
    if not m:
        return None
    t = m.group(0).rstrip(".,")
    if "," in t:                                   # deutsch: 1.234,56 / 45,15
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", t):    # 1.421 / 1.234.567 = Tausenderpunkte
        t = t.replace(".", "")
    # sonst Dezimalpunkt: 45.15 / 99.36
    try:
        return float(t)
    except ValueError:
        return None


def walk(obj, path=""):
    """Alle (pfad, schluessel, wert) rekursiv - fuer robuste Extraktion."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield path, k, v
            yield from walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield path, str(i), v
            yield from walk(v, f"{path}[{i}]")


def result_items(page_json):
    items = []
    for entry in page_json.get("resultListItems", []) or []:
        if entry.get("type") == "EXPOSE_RESULT" and entry.get("item"):
            items.append(entry["item"])
    return items


def parse_search_item(item):
    rec = {"id": str(item.get("id")), "title": item.get("title")}
    addr = item.get("address") or {}
    rec["address"] = addr.get("line") if isinstance(addr, dict) else str(addr)
    rec["cold_rent"] = rec["sqm"] = rec["rooms"] = None
    for a in item.get("attributes", []) or []:
        val = str(a.get("value", ""))
        label = str(a.get("label", "")).lower()
        if "€" in val and rec["cold_rent"] is None:
            rec["cold_rent"] = num(val)
        elif "m²" in val or "wohnfl" in label:
            rec["sqm"] = num(val)
        elif "zi" in val.lower() or "zimmer" in label:
            rec["rooms"] = num(val)
    rec["private"] = rec["lat"] = rec["lon"] = rec["quarter"] = None
    for _, k, v in walk(item):
        kl = k.lower()
        if "private" in kl and isinstance(v, bool):
            rec["private"] = v
        elif kl in ("lat", "latitude") and isinstance(v, (int, float)):
            rec["lat"] = v
        elif kl in ("lon", "lng", "longitude") and isinstance(v, (int, float)):
            rec["lon"] = v
        elif kl == "quarter" and isinstance(v, str) and v:
            rec["quarter"] = v
    if isinstance(item.get("isPrivate"), bool):
        rec["private"] = item["isPrivate"]
    pw = item.get("paywallListing") or {}
    rec["paywall"] = int(bool(pw.get("active")))
    rec["paywall_until"] = pw.get("earlyAccessExpiresAt")
    rec["listing_type"] = item.get("listingType")
    rec["energy_class"] = item.get("energyEfficiencyClass")
    rec["zip"], rec["district"] = split_address(rec["address"])
    if rec["district"] and not rec["quarter"]:
        rec["quarter"] = rec["district"]
    return rec


def is_swap(title, realtor=None):
    """Wohnungstausch-Angebote (nur gegen eigene Wohnung) - keine echten Mietangebote."""
    t = f"{title or ''} {realtor or ''}".lower()
    return bool(re.search(r"tauschwohnung|wohnungstausch|\btausch", t))


def split_address(line):
    """'Musterstr. 1, 40477 Düsseldorf, Pempelfort' -> ('40477', 'Pempelfort')"""
    if not line:
        return None, None
    z = re.search(r"\b(4\d{4})\b", line)
    parts = [p.strip() for p in line.split(",") if p.strip()]
    district = None
    if parts:
        last = re.sub(r"\s*\(.*?\)", "", parts[-1]).strip()
        if not re.search(r"\d{5}", last) and "düsseldorf" not in last.lower():
            district = last
        elif len(parts) >= 2 and "düsseldorf" in last.lower():
            district = None
    return (z.group(1) if z else None), district


NUMERIC_LABEL_FIELDS = {"cold_rent", "warm_rent", "service_charge", "heating_costs", "deposit", "sqm", "rooms", "year_built"}
FEATURES = {"obj_balcony": "Balkon/Terrasse", "obj_hasKitchen": "Einbauküche", "obj_lift": "Aufzug",
            "obj_cellar": "Keller", "obj_garden": "Garten", "obj_barrierFree": "barrierefrei",
            "obj_newlyConst": "Neubau", "obj_assistedLiving": "betreutes Wohnen"}

# Mindestmietdauer im Beschreibungstext ("Mindestmietzeit 2 Jahre", "24 Monate Kündigungsverzicht" ...)
MIN_RENT = re.compile(r"mindest[\s-]*(?:miet|vertrags|lauf)\w*|k(?:ü|ue)ndigungs(?:verzicht|ausschlu(?:ss|ß))"
                      r"|ausschluss des (?:ordentlichen )?k(?:ü|ue)ndigungsrechts"
                      r"|verzicht auf (?:das|die) (?:ordentliche )?k(?:ü|ue)ndigung", re.I)


def has_min_rent(data):
    for s in data.get("sections") or []:
        if s.get("type") != "TEXT_AREA":
            continue
        t = s.get("text") or ""
        for m in MIN_RENT.finditer(t):
            # "keine Mindestmietdauer", "ohne Kündigungsverzicht", "Mindestmietdauer: keine" zaehlen nicht
            if re.search(r"(?:kein\w*|ohne)\s+$", t[max(0, m.start() - 12):m.start()], re.I):
                continue
            if re.match(r"\s*:?\s*(?:keine?|nein|entf(?:ä|ae)llt|-)(?:\W|$)", t[m.end():m.end() + 14], re.I):
                continue
            return True
    return False


def parse_expose(data):
    """Aus der Detailansicht alles Nuetzliche holen: erst strukturierte Parameter, dann Text-Labels."""
    out = {}
    ad = dict((data.get("tracking") or {}).get("parameters") or {})
    ad.update(data.get("adTargetingParameters") or {})
    simple = {"obj_baseRent": "cold_rent", "obj_totalRent": "warm_rent", "obj_serviceCharge": "service_charge",
              "obj_livingSpace": "sqm", "obj_noRooms": "rooms", "obj_yearConstructed": "year_built",
              "obj_regio4": "quarter", "obj_zipCode": "zip", "obj_energyEfficiencyClass": "energy_class"}
    numeric = {"cold_rent", "warm_rent", "service_charge", "sqm", "rooms", "year_built"}
    for k, f in simple.items():
        if ad.get(k) not in (None, "", "no_information"):
            if f in numeric:
                try:
                    out[f] = float(ad[k])
                except ValueError:
                    pass
            else:
                out[f] = ad[k]
    if ad.get("obj_floor") not in (None, ""):
        out["floor"] = ad["obj_floor"] + (f" von {ad['obj_numberOfFloors']}" if ad.get("obj_numberOfFloors") else "")
    if ad.get("obj_privateOffer") in ("true", "false"):
        out["private"] = ad["obj_privateOffer"] == "true"
    if ad.get("obj_highDemand") in ("true", "false"):
        out["high_demand"] = int(ad["obj_highDemand"] == "true")
    feats = [name for k, name in FEATURES.items() if ad.get(k) == "y"]
    if ad.get("obj_petsAllowed") in ("yes", "negotiable"):
        feats.append("Haustiere " + ("ja" if ad["obj_petsAllowed"] == "yes" else "n. V."))
    if has_min_rent(data):
        feats.append("Mindestmietdauer")
    if ad:
        out["features"] = json.dumps(feats, ensure_ascii=False)
    if out.get("quarter"):
        out["quarter"] = out["quarter"].replace("_", " ")
    label_map = {
        "kaltmiete": "cold_rent", "warmmiete": "warm_rent", "gesamtmiete": "warm_rent",
        "nebenkosten": "service_charge", "heizkosten": "heating_costs",
        "kaution": "deposit", "baujahr": "year_built", "etage": "floor",
        "bezugsfrei ab": "available_from", "wohnfläche": "sqm", "zimmer": "rooms",
        "provision": "commission", "energieeffizienzklasse": "energy_class",
        "objektzustand": "condition", "heizungsart": "heating",
    }
    for _, k, v in walk(data):
        if isinstance(v, dict) and "label" in v and ("value" in v or "text" in v):
            lab = str(v.get("label", "")).strip().rstrip(":").lower()
            val = v.get("value", v.get("text"))
            if lab.startswith("heizkosten in nebenkosten"):
                out["heating_included"] = str(val).strip().lower() in ("ja", "yes", "true")
                continue
            for key, field in label_map.items():
                if lab.startswith(key) and field not in out:
                    # "keine Angabe" o. ae. bei Zahlenfeldern ueberspringen, sonst blockiert es spaetere Labels
                    if field in NUMERIC_LABEL_FIELDS and not re.search(r"\d", str(val)):
                        continue
                    out[field] = val
                    if field == "warm_rent" and "zzgl" in str(val).lower() and "heiz" in str(val).lower():
                        out["warm_excl_heating"] = True
        kl = k.lower()
        if "private" in kl and isinstance(v, bool):
            out["private"] = v
        if isinstance(v, dict) and v.get("type") == "AGENTS_INFO" and v.get("company"):
            out.setdefault("realtor", v["company"])
        if isinstance(v, dict) and v.get("type") == "CONTACT":
            agent = (v.get("contactData") or {}).get("agent") or {}
            if agent.get("company"):
                out.setdefault("realtor", agent["company"])
        if kl in ("publishdate", "firstactivation", "creationdate") and isinstance(v, str):
            out.setdefault("published", v)
    # Kennzeichen "Privatanbieter" o.ae. irgendwo im Text
    # Privatvermieter ueber Portale wie ohne-makler.net sind de facto privat
    if out.get("realtor") and "ohne-makler" in out["realtor"].lower():
        out["private"] = True
        out["realtor"] = "ohne-makler.net (privat)"
    elif out.get("private"):
        out.pop("realtor", None)  # keine Namen von Privatpersonen speichern
    if "private" not in out:
        blob = json.dumps(data, ensure_ascii=False).lower()
        if "privatanbieter" in blob or "privater anbieter" in blob:
            out["private"] = True
        elif out.get("realtor"):
            out["private"] = False
    for f in ("cold_rent", "warm_rent", "service_charge", "heating_costs", "deposit", "sqm", "rooms"):
        if f in out:
            out[f] = num(out[f])
    # Warmmiete zusammensetzen, wenn ImmoScout sie nicht direkt nennt
    heat_inc = out.pop("heating_included", None)
    if out.pop("warm_excl_heating", False) and out.get("warm_rent") and out.get("heating_costs"):
        out["warm_rent"] += out["heating_costs"]
    if out.get("warm_rent") is None and out.get("cold_rent") and out.get("service_charge") is not None:
        if out.get("heating_costs") is not None:
            out["warm_rent"] = out["cold_rent"] + out["service_charge"] + out["heating_costs"]
        elif heat_inc:
            out["warm_rent"] = out["cold_rent"] + out["service_charge"]
    if "year_built" in out:
        y = num(out["year_built"])
        out["year_built"] = int(y) if y else None
    return out


# ---------------------------------------------------------------- DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
  id TEXT PRIMARY KEY,
  first_seen TEXT, last_seen TEXT, gone_since TEXT,
  title TEXT, address TEXT, zip TEXT, district TEXT,
  cold_rent REAL, warm_rent REAL, service_charge REAL, heating_costs REAL,
  deposit REAL, sqm REAL, rooms REAL, year_built INTEGER, floor TEXT,
  available_from TEXT, energy_class TEXT, condition TEXT, heating TEXT,
  commission TEXT, private INTEGER, realtor TEXT, published TEXT,
  details_fetched INTEGER DEFAULT 0,
  lat REAL, lon REAL, quarter TEXT,
  paywall INTEGER, paywall_until TEXT, listing_type TEXT, features TEXT, high_demand INTEGER,
  raw_search TEXT, raw_expose TEXT
);
CREATE TABLE IF NOT EXISTS notes (
  id TEXT PRIMARY KEY, star INTEGER DEFAULT 0, status TEXT, note TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS sightings (
  id TEXT, day TEXT, cold_rent REAL, PRIMARY KEY (id, day)
);
CREATE TABLE IF NOT EXISTS runs (
  day TEXT PRIMARY KEY, started TEXT, finished TEXT, total INTEGER,
  new INTEGER, gone INTEGER, complete INTEGER
);
"""


def db(path=None):
    con = sqlite3.connect(path or DB, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(listings)")}
    for c, t in (("lat", "REAL"), ("lon", "REAL"), ("quarter", "TEXT"), ("paywall", "INTEGER"),
                 ("paywall_until", "TEXT"), ("listing_type", "TEXT"), ("features", "TEXT"), ("high_demand", "INTEGER"),
                 ("missed", "INTEGER"), ("miss_day", "TEXT")):
        if c not in cols:
            con.execute(f"ALTER TABLE listings ADD COLUMN {c} {t}")
    return con


# ---------------------------------------------------------------- Befehle

def cmd_probe():
    cfg = load_config()
    dbg = BASE / "debug"
    dbg.mkdir(exist_ok=True)
    page = search_page(cfg, 1)
    (dbg / "search.json").write_text(json.dumps(page, indent=1, ensure_ascii=False), encoding="utf-8")
    items = result_items(page)
    print(f"Treffer gesamt laut API: {page.get('totalResults')}, auf Seite 1: {len(items)}")
    for it in items[:5]:
        print("  ", parse_search_item(it))
    if items:
        d = expose(items[0]["id"])
        (dbg / "expose.json").write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
        print("Details erstes Inserat:", parse_expose(d))
    print(f"Rohdaten in {dbg}")


def cmd_scan():
    st = read_status()
    if st.get("running"):
        log("Es laeuft bereits ein Scan - dieser Start wird uebersprungen.")
        return
    try:
        _scan()
    except Exception as e:  # noqa: BLE001
        log(f"Scan fehlgeschlagen: {e!r}")
        write_status(running=False, phase="Fehler", error=repr(e))
        raise


def _scan():
    cfg = load_config()
    con = db()
    today = dt.date.today().isoformat()
    started = dt.datetime.now().isoformat(timespec="seconds")
    write_status(running=True, phase="Suche", done=0, total=None, started=started)
    # Lauf sofort vermerken (complete=0), damit Oberflaeche & Statistik den Tag kennen
    con.execute("INSERT OR IGNORE INTO runs VALUES (?,?,?,?,?,?,?)", (today, started, None, 0, 0, 0, 0))
    con.commit()
    seen, new_ids = {}, []
    page_no, complete = 1, False
    try:
        while True:
            page = search_page(cfg, page_no)
            items = result_items(page)
            for it in items:
                rec = parse_search_item(it)
                if is_swap(rec["title"]):
                    continue
                rec["raw"] = json.dumps(it, ensure_ascii=False)
                seen[rec["id"]] = rec
            total = page.get("totalResults") or 0
            pages = page.get("numberOfPages") or -(-total // PAGESIZE)
            log(f"Seite {page_no}/{pages}: {len(items)} Inserate")
            write_status(running=True, phase="Suche", done=page_no, total=pages, started=started)
            if not items or page_no >= pages:
                complete = True
                break
            page_no += 1
            time.sleep(cfg.get("pause_seconds", 1.5))
    except Exception as e:  # noqa: BLE001
        log(f"Scan abgebrochen: {e!r} - {len(seen)} Inserate bis hierhin gespeichert")

    for lid, r in seen.items():
        exists = con.execute("SELECT 1 FROM listings WHERE id=?", (lid,)).fetchone()
        if exists:
            con.execute(
                "UPDATE listings SET last_seen=?, gone_since=NULL, missed=0, miss_day=NULL, cold_rent=COALESCE(?, cold_rent), "
                "lat=COALESCE(?, lat), lon=COALESCE(?, lon), quarter=COALESCE(quarter, ?), raw_search=? WHERE id=?",
                (today, r["cold_rent"], r["lat"], r["lon"], r["quarter"], r["raw"], lid))
        else:
            new_ids.append(lid)
            con.execute(
                """INSERT INTO listings (id, first_seen, last_seen, title, address, zip, district,
                   cold_rent, sqm, rooms, private, lat, lon, quarter, paywall, paywall_until,
                   listing_type, energy_class, raw_search)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (lid, today, today, r["title"], r["address"], r["zip"], r["district"],
                 r["cold_rent"], r["sqm"], r["rooms"], r["private"], r["lat"], r["lon"], r["quarter"],
                 r["paywall"], r["paywall_until"], r["listing_type"], r["energy_class"], r["raw"]))
        con.execute("INSERT OR REPLACE INTO sightings VALUES (?,?,?)", (lid, today, r["cold_rent"]))

    gone = 0
    if complete and seen:  # nur bei vollstaendigem Scan als "weg" markieren
        # Erst nach 2 vollstaendigen Scans ohne Treffer gilt ein Inserat als weg: waehrend eines Scans
        # verschieben sich die Seiten (Inserate verschwinden), dadurch kann eines einmal durchrutschen.
        for row in con.execute("SELECT id, missed, miss_day FROM listings WHERE gone_since IS NULL").fetchall():
            if row["id"] in seen:
                continue
            missed = (row["missed"] or 0) + 1
            miss_day = row["miss_day"] or today
            if missed >= 2:
                con.execute("UPDATE listings SET gone_since=?, missed=?, miss_day=? WHERE id=?",
                            (miss_day, missed, miss_day, row["id"]))
                gone += 1
            else:
                con.execute("UPDATE listings SET missed=?, miss_day=? WHERE id=?", (missed, miss_day, row["id"]))
    con.commit()

    if cfg.get("fetch_details", True):
        todo = [r["id"] for r in con.execute(
            "SELECT id FROM listings WHERE details_fetched=0 AND gone_since IS NULL")]
        log(f"Lade Details fuer {len(todo)} Inserate ...")
        for i, lid in enumerate(todo, 1):
            write_status(running=True, phase="Details", done=i - 1, total=len(todo), started=started)
            try:
                d = expose(lid)
            except Exception as e:  # noqa: BLE001
                log(f"Details {lid} fehlgeschlagen: {e!r}")
                continue
            p = parse_expose(d)
            cols = ["warm_rent", "service_charge", "heating_costs", "deposit", "year_built", "floor",
                    "available_from", "energy_class", "condition", "heating", "commission",
                    "private", "realtor", "published", "sqm", "rooms", "quarter", "features", "high_demand"]
            sets = ", ".join(f"{c}=COALESCE(?, {c})" for c in cols)
            con.execute(f"UPDATE listings SET {sets}, details_fetched=1, raw_expose=? WHERE id=?",
                        [str(p[c]) if c in ("floor", "available_from", "energy_class", "condition",
                                            "heating", "commission", "quarter") and p.get(c) is not None
                         else p.get(c) for c in cols] + [json.dumps(d, ensure_ascii=False), lid])
            if i % 20 == 0:
                con.commit()
            time.sleep(cfg.get("pause_seconds", 1.5))
        con.commit()

    # mehrere Scans pro Tag: neue/verschwundene aufsummieren, Bestand vom letzten Scan
    con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET "
                "finished=excluded.finished, total=excluded.total, new=runs.new+excluded.new, "
                "gone=runs.gone+excluded.gone, complete=MAX(runs.complete, excluded.complete)",
                (today, started, dt.datetime.now().isoformat(timespec="seconds"),
                 len(seen), len(new_ids), gone, int(complete)))
    con.commit()
    write_status(running=False, phase="Fertig", done=len(seen), total=len(seen), started=started)
    log(f"Fertig: {len(seen)} aktiv, {len(new_ids)} neu, {gone} verschwunden, vollstaendig={complete}")


def cmd_reparse():
    con = db()
    n = 0
    for row in con.execute("SELECT id, raw_search, raw_expose FROM listings").fetchall():
        sr = parse_search_item(json.loads(row["raw_search"])) if row["raw_search"] else {}
        p = parse_expose(json.loads(row["raw_expose"])) if row["raw_expose"] else {}
        pick = lambda f: p.get(f) if p.get(f) is not None else sr.get(f)  # noqa: E731
        con.execute("UPDATE listings SET sqm=?, rooms=?, cold_rent=COALESCE(?, cold_rent), warm_rent=?, "
                    "service_charge=?, heating_costs=?, deposit=?, realtor=?, private=COALESCE(?, private), "
                    "features=COALESCE(?, features), quarter=COALESCE(?, quarter), heating=COALESCE(?, heating) "
                    "WHERE id=?",
                    (pick("sqm"), pick("rooms"), sr.get("cold_rent"), p.get("warm_rent"), p.get("service_charge"),
                     p.get("heating_costs"), p.get("deposit"), p.get("realtor"), pick("private"), p.get("features"), p.get("quarter"),
                     p.get("heating"), row["id"]))
        n += 1
    swaps = [r["id"] for r in con.execute("SELECT id, title, realtor FROM listings") if is_swap(r["title"], r["realtor"])]
    for lid in swaps:
        con.execute("DELETE FROM listings WHERE id=?", (lid,))
        con.execute("DELETE FROM sightings WHERE id=?", (lid,))
    con.commit()
    log(f"{n} Inserate neu ausgewertet, {len(swaps)} Tauschwohnungen entfernt")


# ---------------------------------------------------------------- Bericht

def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def fmt(x, d=0, unit=""):
    if x is None:
        return "–"
    s = f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s + unit


def table(headers, rows):
    h = "".join(f"<th>{html.escape(str(c))}</th>" for c in headers)
    b = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{h}</tr>{b}</table>"


def cmd_report():
    cfg = load_config()
    con = db()
    rows = [dict(r) for r in con.execute("SELECT * FROM listings")]
    want = [d.lower() for d in cfg.get("report_districts", [])]
    if want:
        rows = [r for r in rows if r["district"] and any(w in r["district"].lower() for w in want)]
    today = dt.date.today()
    first_run = con.execute("SELECT MIN(day) FROM runs").fetchone()[0]

    for r in rows:
        r["eur_sqm"] = r["cold_rent"] / r["sqm"] if r["cold_rent"] and r["sqm"] else None
        end = dt.date.fromisoformat(r["gone_since"]) if r["gone_since"] else today
        r["days_online"] = (end - dt.date.fromisoformat(r["first_seen"])).days
        # Inserate, die schon beim ersten Scan da waren, haben unbekannten Start
        r["censored"] = r["first_seen"] == first_run
        prices = [s[0] for s in con.execute(
            "SELECT cold_rent FROM sightings WHERE id=? AND cold_rent IS NOT NULL ORDER BY day", (r["id"],))]
        r["price_drop"] = len(prices) > 1 and prices[-1] < prices[0]

    active = [r for r in rows if not r["gone_since"]]
    gone = [r for r in rows if r["gone_since"] and not r["censored"]]

    def kind(r):
        return "privat" if r["private"] == 1 else ("Makler/Firma" if r["private"] == 0 else "unbekannt")

    parts = [f"<h1>Wohnungsmarkt Düsseldorf – Stand {today:%d.%m.%Y}</h1>",
             f"<p>Beobachtet seit {first_run}. Filter Stadtteile: {html.escape(', '.join(cfg.get('report_districts') or ['alle']))}</p>"]

    parts.append("<h2>Überblick</h2>" + table(
        ["", "Wert"],
        [["Aktive Inserate", len(active)],
         ["Insgesamt erfasst", len(rows)],
         ["Vom Markt verschwunden (mit bekanntem Start)", len(gone)],
         ["Median Kaltmiete €/m² (aktiv)", fmt(med([r["eur_sqm"] for r in active]), 2, " €")],
         ["Median Kaltmiete (aktiv)", fmt(med([r["cold_rent"] for r in active]), 0, " €")],
         ["Median Tage online bis weg", fmt(med([r["days_online"] for r in gone]), 0)],
         ["Anteil privat (wo bekannt)",
          fmt(100 * sum(r["private"] == 1 for r in rows) / max(1, sum(r["private"] is not None for r in rows)), 0, " %")],
         ["Inserate mit Preissenkung", sum(r["price_drop"] for r in rows)]]))

    # Stadtteile
    by = {}
    for r in rows:
        by.setdefault(r["district"] or r["zip"] or "?", []).append(r)
    drows = []
    for name, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        g = [r for r in rs if r["gone_since"] and not r["censored"]]
        drows.append([name, len(rs), sum(not r["gone_since"] for r in rs),
                      fmt(med([r["eur_sqm"] for r in rs]), 2, " €"),
                      fmt(med([r["warm_rent"] for r in rs]), 0, " €"),
                      fmt(med([r["days_online"] for r in g]), 0),
                      fmt(100 * sum(r["private"] == 1 for r in rs) / max(1, sum(r["private"] is not None for r in rs)), 0, " %")])
    parts.append("<h2>Nach Stadtteil</h2>" + table(
        ["Stadtteil/PLZ", "erfasst", "aktiv", "Median €/m² kalt", "Median warm", "Median Tage bis weg", "Anteil privat"], drows))

    # Zimmer
    zrows = []
    for z in sorted({int(r["rooms"]) for r in rows if r["rooms"]}):
        rs = [r for r in rows if r["rooms"] and int(r["rooms"]) == z]
        g = [r for r in rs if r["gone_since"] and not r["censored"]]
        zrows.append([f"{z} Zi.", len(rs), fmt(med([r["sqm"] for r in rs]), 0, " m²"),
                      fmt(med([r["cold_rent"] for r in rs]), 0, " €"),
                      fmt(med([r["eur_sqm"] for r in rs]), 2, " €"),
                      fmt(med([r["days_online"] for r in g]), 0)])
    parts.append("<h2>Nach Zimmerzahl</h2>" + table(
        ["Zimmer", "erfasst", "Median Fläche", "Median kalt", "Median €/m²", "Median Tage bis weg"], zrows))

    # Privat vs Makler
    krows = []
    for k in ("privat", "Makler/Firma", "unbekannt"):
        rs = [r for r in rows if kind(r) == k]
        g = [r for r in rs if r["gone_since"] and not r["censored"]]
        krows.append([k, len(rs), fmt(med([r["eur_sqm"] for r in rs]), 2, " €"), fmt(med([r["days_online"] for r in g]), 0)])
    parts.append("<h2>Privat vs. Makler</h2>" + table(["Anbieter", "erfasst", "Median €/m²", "Median Tage bis weg"], krows))

    rc = {}
    for r in rows:
        if r["realtor"]:
            rc[r["realtor"]] = rc.get(r["realtor"], 0) + 1
    parts.append("<h2>Aktivste Anbieter</h2>" + table(
        ["Anbieter", "Inserate"], sorted(rc.items(), key=lambda kv: -kv[1])[:20]))

    # Neuzugaenge pro Woche
    wk = {}
    for r in rows:
        if not r["censored"]:
            y, w, _ = dt.date.fromisoformat(r["first_seen"]).isocalendar()
            wk[f"{y}-KW{w:02d}"] = wk.get(f"{y}-KW{w:02d}", 0) + 1
    parts.append("<h2>Neue Inserate pro Woche</h2>" + table(["Woche", "neu"], sorted(wk.items())))

    # Aktuelle Liste
    act = sorted(active, key=lambda r: r["first_seen"], reverse=True)
    parts.append("<h2>Aktive Inserate</h2>" + "<table><tr><th>seit</th><th>Tage</th><th>Stadtteil</th><th>Zi.</th>"
                 "<th>m²</th><th>kalt</th><th>warm</th><th>€/m²</th><th>Anbieter</th><th>Titel</th></tr>" + "".join(
        f"<tr><td>{r['first_seen']}</td><td>{r['days_online']}{'+' if r['censored'] else ''}</td>"
        f"<td>{html.escape(r['district'] or r['zip'] or '')}</td><td>{fmt(r['rooms'], 1)}</td><td>{fmt(r['sqm'])}</td>"
        f"<td>{fmt(r['cold_rent'])}</td><td>{fmt(r['warm_rent'])}</td><td>{fmt(r['eur_sqm'], 2)}</td>"
        f"<td>{html.escape(kind(r) if not r['realtor'] else r['realtor'])}</td>"
        f"<td><a href='https://www.immobilienscout24.de/expose/{r['id']}'>{html.escape(r['title'] or '')}</a></td></tr>"
        for r in act) + "</table>")

    parts.append("<p class='note'>„Tage bis weg“ zählt nur Inserate, deren Erscheinen wir beobachtet haben. "
                 "Inserate aus dem ersten Scan sind mit + markiert (tatsächliche Dauer unbekannt). "
                 "„Weg“ heißt offline genommen – meist vermietet, manchmal nur pausiert.</p>")

    css = ("body{font-family:system-ui,sans-serif;margin:2em;max-width:1400px;color:#222}"
           "table{border-collapse:collapse;margin:.5em 0 2em;font-size:14px}"
           "td,th{border-bottom:1px solid #ddd;padding:4px 10px;text-align:left}"
           "th{background:#f4f4f4}.note{color:#666;font-size:13px}")
    out = BASE / "report.html"
    out.write_text(f"<!doctype html><meta charset='utf-8'><title>Wohnungsmarkt</title><style>{css}</style>"
                   + "".join(parts), encoding="utf-8")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if cmd == "probe":
        cmd_probe()
    elif cmd == "scan":
        cmd_scan()
    elif cmd == "report":
        cmd_report()
    elif cmd == "reparse":
        cmd_reparse()
    elif cmd == "serve":
        import server
        server.main(sys.argv[2:])
    elif cmd == "daily":
        cmd_scan()
        cmd_report()
    else:
        print(__doc__)
