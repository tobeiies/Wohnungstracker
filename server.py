"""Lokale Web-Oberflaeche fuer den Wohnungstracker (nur Python-Standardbibliothek)."""
import bisect
import datetime as dt
import gzip
import ipaddress
import json
import re
import threading
import unicodedata
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import tracker

BASE = Path(__file__).resolve().parent
UI = BASE / "ui" / "index.html"
PROFILES = BASE / "suchprofile.json"


GEO_BR = BASE / "geo_br.csv"   # brasilianische IP-Bereiche, erzeugt von pi/geoip-update.sh


class CountryRanges:
    """IP-Bereiche eines Landes aus einer DB-IP-CSV (start,ende,land); Neu-Einlesen bei Dateiaenderung."""

    def __init__(self, path):
        self.path, self.mtime, self.ranges = path, None, {4: ([], []), 6: ([], [])}

    def _load(self):
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return
        if mtime == self.mtime:
            return
        rows = {4: [], 6: []}
        for line in self.path.read_text(encoding="ascii", errors="ignore").splitlines():
            parts = line.split(",")
            if len(parts) < 2:
                continue
            try:
                a, b = ipaddress.ip_address(parts[0]), ipaddress.ip_address(parts[1])
            except ValueError:
                continue
            rows[a.version].append((int(a), int(b)))
        for v in rows:
            rows[v].sort()
        self.ranges = {v: ([s for s, _ in r], [e for _, e in r]) for v, r in rows.items()}
        self.mtime = mtime

    def contains(self, ip):
        self._load()
        try:
            addr = ipaddress.ip_address(ip.strip().strip("[]"))
        except ValueError:
            return False
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        starts, ends = self.ranges[addr.version]
        i = bisect.bisect_right(starts, int(addr)) - 1
        return i >= 0 and int(addr) <= ends[i]


BRAZIL = CountryRanges(GEO_BR)


def load_profiles():
    if PROFILES.exists():
        return json.loads(PROFILES.read_text(encoding="utf-8"))
    return []

# Duesseldorfer Stadtbezirke -> Stadtteile (amtliche Gliederung, 50 Stadtteile)
BEZIRKE = {
    "Bezirk 1": ["Altstadt", "Carlstadt", "Derendorf", "Golzheim", "Pempelfort", "Stadtmitte"],
    "Bezirk 2": ["Düsseltal", "Flingern-Nord", "Flingern-Süd"],
    "Bezirk 3": ["Bilk", "Flehe", "Friedrichstadt", "Hafen", "Hamm", "Oberbilk", "Unterbilk", "Volmerswerth"],
    "Bezirk 4": ["Heerdt", "Lörick", "Niederkassel", "Oberkassel"],
    "Bezirk 5": ["Angermund", "Kaiserswerth", "Kalkum", "Lohausen", "Stockum", "Wittlaer"],
    "Bezirk 6": ["Lichtenbroich", "Mörsenbroich", "Rath", "Unterrath"],
    "Bezirk 7": ["Gerresheim", "Grafenberg", "Hubbelrath", "Knittkuhl", "Ludenberg"],
    "Bezirk 8": ["Eller", "Lierenfeld", "Unterbach", "Vennhausen"],
    "Bezirk 9": ["Benrath", "Hassels", "Himmelgeist", "Holthausen", "Itter", "Reisholz", "Urdenbach", "Wersten"],
    "Bezirk 10": ["Garath", "Hellerhof"],
}


def norm(s):
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", s)


# laengste Namen zuerst, damit "Unterbilk" nicht als "Bilk" erkannt wird
STADTTEILE = sorted(
    ((norm(st), st, bz) for bz, sts in BEZIRKE.items() for st in sts),
    key=lambda t: -len(t[0]))


def locate(*texts):
    for t in texts:
        if not t:
            continue
        for part in str(t).split(","):
            n = norm(part)
            for key, st, bz in STADTTEILE:
                if n == key:
                    return st, bz
    for t in texts:  # zweiter Durchgang: Teilstring (z.B. "Flingern Nord")
        n = norm(t or "")
        for key, st, bz in STADTTEILE:
            if key in n and key != "hafen" and key != "rath" and key != "hamm":
                return st, bz
    return None, None


LIST_COLS = ("id, first_seen, last_seen, gone_since, title, address, zip, district, quarter, "
             "cold_rent, warm_rent, service_charge, deposit, sqm, rooms, year_built, floor, "
             "available_from, energy_class, private, realtor, commission, lat, lon, paywall, features, high_demand")


PEOPLE = ("Tobias", "Tessa")


class App:
    def __init__(self, db_path):
        self.db_path = db_path
        self.lock = threading.Lock()
        self.scan_running = False
        self.expose_cache = {}  # id -> (zeitpunkt, daten); spart wiederholte Abrufe bei ImmoScout

    def con(self):
        con = tracker.db(self.db_path)
        # Inserate, deren Details schon einmal geoeffnet wurden ("gelesen")
        con.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, seen_at TEXT)")
        # Chat zwischen Tobias und Tessa; listing_json = Momentaufnahme des geschickten Inserats
        con.execute("CREATE TABLE IF NOT EXISTS chat (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, author TEXT, "
                    "text TEXT, listing_id TEXT, listing_json TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS chat_read (person TEXT PRIMARY KEY, last_id INTEGER)")
        return con

    def chat(self, since=0):
        con = self.con()
        msgs = [dict(r) for r in con.execute("SELECT * FROM chat WHERE id>? ORDER BY id", (since,))]
        read = {r["person"]: r["last_id"] for r in con.execute("SELECT * FROM chat_read")}
        con.close()
        for m in msgs:
            js = m.pop("listing_json")
            m["listing"] = json.loads(js) if js else None
        return {"messages": msgs, "read": read}

    def listing_snapshot(self, lid):
        """Kurzinfo zu einem Inserat fuer die Chat-Karte (auch fuer Inserate ausserhalb des Trackers)."""
        con = self.con()
        r = con.execute("SELECT title, address, quarter, district, rooms, sqm, cold_rent, warm_rent "
                        "FROM listings WHERE id=?", (lid,)).fetchone()
        con.close()
        snap = dict(r) if r else {}
        if r:
            st, _ = locate(r["quarter"], r["district"], r["address"])
            snap["stadtteil"] = st or r["quarter"] or r["district"]
        ex = self.live_expose(lid)  # meist schon im Cache, weil das Exposé gerade offen war
        if not ex.get("error"):
            li = ex["listing"]
            for k in ("title", "address", "stadtteil", "rooms", "sqm", "cold_rent", "warm_rent"):
                if snap.get(k) is None:
                    snap[k] = li.get(k)
            if ex["pictures"]:
                snap["picture"] = ex["pictures"][0]["src"]
        snap = {k: snap.get(k) for k in ("title", "address", "stadtteil", "rooms", "sqm", "cold_rent", "warm_rent", "picture")}
        return snap if snap["title"] else None

    def post_chat(self, body):
        author, text = body.get("author"), str(body.get("text") or "").strip()[:4000]
        lid = str(body.get("listing_id") or "")
        if author not in PEOPLE:
            return None
        if lid and not re.fullmatch(r"\d{5,12}", lid):
            return None
        snap = self.listing_snapshot(lid) if lid else None
        if not text and not lid:
            return None
        con = self.con()
        cur = con.execute("INSERT INTO chat (at, author, text, listing_id, listing_json) VALUES (?,?,?,?,?)",
                          (dt.datetime.now().isoformat(timespec="seconds"), author, text, lid or None,
                           json.dumps(snap, ensure_ascii=False) if snap else None))
        con.commit()
        con.close()
        return cur.lastrowid

    def chat_read(self, person, last_id):
        if person not in PEOPLE:
            return
        con = self.con()
        con.execute("INSERT INTO chat_read (person, last_id) VALUES (?,?) ON CONFLICT(person) DO UPDATE "
                    "SET last_id=MAX(last_id, excluded.last_id)", (person, int(last_id)))
        con.commit()
        con.close()

    def mark_seen(self, lid):
        con = self.con()
        con.execute("INSERT OR IGNORE INTO seen (id, seen_at) VALUES (?, ?)",
                    (lid, dt.datetime.now().isoformat(timespec="seconds")))
        con.commit()
        con.close()

    def listings(self):
        con = self.con()
        notes = {r["id"]: dict(r) for r in con.execute("SELECT * FROM notes")}
        seen = {r[0] for r in con.execute("SELECT id FROM seen")}
        first_run = con.execute("SELECT MIN(day) FROM runs").fetchone()[0]
        prices = {}
        for r in con.execute("SELECT id, day, cold_rent FROM sightings WHERE cold_rent IS NOT NULL ORDER BY day"):
            prices.setdefault(r["id"], []).append(r["cold_rent"])
        out = []
        for r in con.execute(f"SELECT {LIST_COLS} FROM listings"):
            d = dict(r)
            if tracker.is_swap(d["title"], d["realtor"]):
                continue
            st, bz = locate(d["quarter"], d["district"], d["address"])
            d["stadtteil"], d["bezirk"] = st or d["quarter"] or d["district"], bz
            d["censored"] = d["first_seen"] == first_run
            p = prices.get(d["id"], [])
            d["first_price"] = p[0] if p else None
            n = notes.get(d["id"], {})
            d["star"], d["my_status"], d["note"] = n.get("star", 0), n.get("status"), n.get("note")
            d["seen"] = 1 if d["id"] in seen else 0
            out.append(d)
        runs = [dict(r) for r in con.execute("SELECT * FROM runs ORDER BY day")]
        con.close()
        return {"listings": out, "runs": runs, "first_run": first_run,
                "today": dt.date.today().isoformat(), "bezirke": BEZIRKE,
                "gebiete": tracker.load_config().get("gebiete", {}), "profiles": load_profiles(),
                "demo": self.db_path.name.startswith("demo"), "scan_running": self.scan_state()["running"],
                "scan": self.scan_state()}

    def detail(self, lid):
        con = self.con()
        r = con.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()
        if not r:
            return None
        d = {k: r[k] for k in r.keys() if not k.startswith("raw_")}
        d["history"] = [dict(x) for x in con.execute(
            "SELECT day, cold_rent FROM sightings WHERE id=? ORDER BY day", (lid,))]
        con.close()
        return d

    def live_expose(self, lid):
        """Exposé live von ImmoScout24 laden: Fotos, Beschreibungstexte, Eckdaten.
        Fuer Inserate, die nicht im Tracker sind, zusaetzlich ein Listen-Objekt wie bei /api/listings."""
        hit = self.expose_cache.get(lid)
        if hit and hit[0] > dt.datetime.now() - dt.timedelta(minutes=15):
            return hit[1]
        try:
            data = tracker.expose(lid)
        except Exception as e:  # noqa: BLE001
            return {"error": "nicht gefunden" if getattr(e, "code", None) == 404 else "ImmoScout24 nicht erreichbar"}
        p = tracker.parse_expose(data)
        sec = {}
        for s in data.get("sections") or []:
            sec.setdefault(s.get("type"), []).append(s)
        first = lambda t: (sec.get(t) or [{}])[0]  # noqa: E731
        mp = first("MAP")
        loc = mp.get("location") or {}
        pictures = [{"src": m.get("previewImageUrl"), "full": m.get("fullImageUrl") or m.get("previewImageUrl"),
                     "caption": m.get("caption") or ""}
                    for m in first("MEDIA").get("media") or [] if m.get("type") == "PICTURE" and m.get("previewImageUrl")]
        texts = [{"title": s.get("title") or "", "text": s.get("text")}
                 for s in sec.get("TEXT_AREA", []) if s.get("text")]
        address = ", ".join(x for x in (mp.get("addressLine1"), mp.get("addressLine2")) if x)
        st, bz = locate(p.get("quarter"), mp.get("addressLine2"), address)
        con = self.con()
        in_tracker = con.execute("SELECT 1 FROM listings WHERE id=?", (lid,)).fetchone() is not None
        n = con.execute("SELECT * FROM notes WHERE id=?", (lid,)).fetchone()
        con.close()
        priv = p.get("private")
        listing = {
            "id": lid, "title": first("TITLE").get("title"), "address": address, "zip": p.get("zip"),
            "quarter": p.get("quarter"), "stadtteil": st or p.get("quarter"), "bezirk": bz,
            "cold_rent": p.get("cold_rent"), "warm_rent": p.get("warm_rent"), "service_charge": p.get("service_charge"),
            "deposit": p.get("deposit"), "sqm": p.get("sqm"), "rooms": p.get("rooms"),
            "available_from": p.get("available_from"), "private": None if priv is None else int(bool(priv)),
            "realtor": p.get("realtor"), "lat": loc.get("lat"), "lon": loc.get("lng"),
            "features": p.get("features"), "high_demand": p.get("high_demand"),
            "first_seen": None, "last_seen": None, "gone_since": None, "first_price": None,
            "star": n["star"] if n else 0, "my_status": n["status"] if n else None, "note": n["note"] if n else None,
            "seen": 1,
        }
        out = {"id": lid, "in_tracker": in_tracker, "pictures": pictures, "texts": texts,
               "detail": p, "listing": listing}
        self.expose_cache[lid] = (dt.datetime.now(), out)
        return out

    def save_note(self, lid, body):
        con = self.con()
        con.execute(
            "INSERT INTO notes (id, star, status, note, updated) VALUES (?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET star=excluded.star, status=excluded.status, "
            "note=excluded.note, updated=excluded.updated",
            (lid, int(bool(body.get("star"))), body.get("status") or None, body.get("note") or None,
             dt.datetime.now().isoformat(timespec="seconds")))
        con.commit()
        con.close()

    def scan_state(self):
        if self.db_path != tracker.DB:
            return {"running": False}
        st = tracker.read_status()
        st["running"] = bool(st.get("running") or self.scan_running)
        return st

    def start_scan(self):
        if self.scan_state()["running"] or self.db_path != tracker.DB:
            return False

        def run():
            self.scan_running = True
            try:
                tracker.cmd_scan()
            except Exception as e:  # noqa: BLE001
                tracker.log(f"Scan aus Oberflaeche fehlgeschlagen: {e!r}")
            finally:
                self.scan_running = False
        threading.Thread(target=run, daemon=True).start()
        return True


def make_handler(app):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            # komprimieren spart v.a. bei /api/listings (~1,8 MB -> ~0,2 MB) – wichtig fuers CDN64-Volumen
            if len(data) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                data = gzip.compress(data, compresslevel=5)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def client_ip(self):
            ip = self.client_address[0]
            # hinter Caddy kommt alles von localhost; die echte Adresse steht dann in X-Forwarded-For
            if ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                fwd = self.headers.get("X-Forwarded-For")
                if fwd:
                    ip = fwd.split(",")[-1].strip()
                # ueber CDN64 (IPv4-Besucher von wohnungstracker.ipv64.de) steht in X-Forwarded-For nur der
                # ipv64-Server; die echte Adresse schickt ipv64 in X-Real-IP (Caddy reicht sie unveraendert durch)
                real = (self.headers.get("X-Real-IP") or "").strip()
                if real and "ipv64" in (self.headers.get("Host") or ""):
                    try:
                        ipaddress.ip_address(real)
                        ip = real
                    except ValueError:
                        pass
            return ip

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                page = UI.read_bytes()
                if BRAZIL.contains(self.client_ip()):  # Zugriff aus Brasilien -> pinkes Theme
                    page = page.replace(b'<html lang="de">', b'<html lang="de" class="pink">', 1)
                return self.send(200, page, "text/html; charset=utf-8")
            if self.path == "/api/listings":
                return self.send(200, app.listings())
            u = urllib.parse.urlsplit(self.path)
            if u.path == "/druck":  # Druckansicht (Doppelseite pro Wohnung)
                return self.send(200, (UI.parent / "druck.html").read_bytes(), "text/html; charset=utf-8")
            if u.path == "/api/chat":
                since = urllib.parse.parse_qs(u.query).get("since", ["0"])[0]
                return self.send(200, app.chat(int(since) if since.isdigit() else 0))
            m = re.fullmatch(r"/api/listing/(\w+)", self.path)
            if m:
                d = app.detail(m.group(1))
                return self.send(200 if d else 404, d or {"error": "nicht gefunden"})
            m = re.fullmatch(r"/api/expose/(\d{5,12})", self.path)
            if m:
                d = app.live_expose(m.group(1))
                return self.send(404 if d.get("error") else 200, d)
            self.send(404, {"error": "nicht gefunden"})

        def do_POST(self):
            # nur Anfragen von der eigenen Seite annehmen
            origin = self.headers.get("Origin")
            if origin and origin.split("://", 1)[-1] != (self.headers.get("Host") or ""):
                return self.send(403, {"error": "verboten"})
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            m = re.fullmatch(r"/api/note/(\w+)", self.path)
            if m:
                app.save_note(m.group(1), body)
                return self.send(200, {"ok": True})
            m = re.fullmatch(r"/api/seen/(\w+)", self.path)
            if m:
                app.mark_seen(m.group(1))
                return self.send(200, {"ok": True})
            if self.path == "/api/chat":
                mid = app.post_chat(body)
                return self.send(200 if mid else 400, {"id": mid} if mid else {"error": "ungültige Nachricht"})
            if self.path == "/api/chat/read":
                last = body.get("last_id")
                if isinstance(last, int):
                    app.chat_read(body.get("person"), last)
                return self.send(200, {"ok": True})
            if self.path == "/api/profiles":
                if not isinstance(body, list):
                    return self.send(400, {"error": "Liste erwartet"})
                PROFILES.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
                return self.send(200, {"ok": True})
            if self.path == "/api/scan":
                return self.send(200, {"started": app.start_scan()})
            self.send(404, {"error": "nicht gefunden"})
    return H


def main(argv):
    db_path = tracker.DB
    port = 8765
    if "--demo" in argv:
        db_path = BASE / "demo.db"
    if "--port" in argv:
        port = int(argv[argv.index("--port") + 1])
    host = argv[argv.index("--host") + 1] if "--host" in argv else "127.0.0.1"  # 0.0.0.0 = im Heimnetz erreichbar
    app = App(db_path)
    srv = ThreadingHTTPServer((host, port), make_handler(app))
    url = f"http://localhost:{port}"
    print(f"Oberflaeche laeuft auf {url}  (Daten: {db_path.name}) - beenden mit Strg+C")
    if "--no-browser" not in argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
