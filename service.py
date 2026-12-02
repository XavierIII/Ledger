"""Run one bounded-context HTTP service per process."""
import json
import os
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from extraction import cents, extract

PORT = dict(contracts=8511, orders=8512, invoices=8513)
BASE = int(os.getenv("PORT_OFFSET", "0"))
DATA = Path(os.getenv("DATA_DIR", "data"))
ROLE = ""


class Conflict(Exception):
    pass


class Missing(Exception):
    pass


@contextmanager
def transaction():
    con = sqlite3.connect(DATA / (ROLE + ".sqlite"), timeout=15)
    try:
        con.row_factory = sqlite3.Row
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()
    finally:
        con.close()


def call(service, path, body=None):
    request = Request(f"http://127.0.0.1:{PORT[service]+BASE}/{path}",
                      data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=10) as response:
            return json.load(response)
    except HTTPError as error:
        message = json.load(error)["error"]
        if error.code == 404:
            raise Missing(message) from error
        if error.code == 409:
            raise Conflict(message) from error
        raise


SCHEMA = {
    "contracts": ["CREATE TABLE IF NOT EXISTS terms(id TEXT PRIMARY KEY,vendor TEXT,bps INTEGER)"],
    "orders": ["CREATE TABLE IF NOT EXISTS po(id TEXT PRIMARY KEY,contract TEXT,cap INTEGER)",
               "CREATE TABLE IF NOT EXISTS booking(po TEXT,vendor TEXT,invoice TEXT,gross INTEGER,job TEXT UNIQUE,PRIMARY KEY(vendor,invoice))"],
    "invoices": ["CREATE TABLE IF NOT EXISTS job(id TEXT PRIMARY KEY,document TEXT,status TEXT,details TEXT,attempts INTEGER DEFAULT 0,due REAL DEFAULT 0)",
                 "CREATE TABLE IF NOT EXISTS event(job TEXT,status TEXT,at REAL)",
                 "CREATE TABLE IF NOT EXISTS feedback(job TEXT,note TEXT,at REAL)"]
}


def string(body, key):
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing {key}")
    return value.strip()


def integer(body, key, low, high):
    value = body.get(key)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Invalid {key}")
    return value


def row(db, query, args):
    item = db.execute(query, args).fetchone()
    if item is None:
        raise Missing("Record missing")
    return dict(item)


def transition(db, jid, status, details):
    db.execute("UPDATE job SET status=?,details=?,attempts=0,due=0 WHERE id=?",
               (status, json.dumps(details), jid))
    db.execute("INSERT INTO event VALUES(?,?,?)", (jid, status, time.time()))


def dispatch(path, body):
    import re
    parts = path.strip("/").split("/")
    if parts == ["health"]:
        return {"service": ROLE}
    name = {"contracts": "terms", "orders": "po", "invoices": "job"}[ROLE]
    if parts[0] != name or len(parts) not in (2, 3):
        raise Missing("Unknown route")
    jid = parts[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", jid):
        raise ValueError("Invalid identifier")
    action = parts[2] if len(parts) == 3 else ""
    if body is not None and ROLE == "orders" and not action:
        contract = string(body, "contract")
        call("contracts", "terms/" + contract)
    with transaction() as db:
        if body is None and not action:
            result = row(db, f"SELECT * FROM {name} WHERE id=?", (jid,))
            if ROLE == "invoices":
                result["details"] = json.loads(result["details"])
                result["history"] = [dict(r) for r in db.execute(
                    "SELECT status,at FROM event WHERE job=? ORDER BY rowid", (jid,))]
            return result
        if body is None:
            raise Missing("Unknown route")
        if not action:
            if ROLE == "contracts":
                values = (jid, string(body,"vendor"), integer(body,"bps",0,10000))
            elif ROLE == "orders":
                values = (jid, contract, integer(body,"cap",1,10**14))
            else:
                document = string(body, "document")
                existing = db.execute("SELECT document FROM job WHERE id=?", (jid,)).fetchone()
                if existing:
                    if existing[0] != document:
                        raise Conflict("Submission key already used")
                    return {"id": jid}
                db.execute("INSERT INTO job(id,document) VALUES(?,?)", (jid,document))
                transition(db,jid,"queued",{})
                return {"id": jid}
            db.execute(f"INSERT INTO {name} VALUES(?,?,?)",values)
            return {"id": jid}
        if ROLE == "orders" and action == "book":
            po = row(db,"SELECT * FROM po WHERE id=?", (jid,))
            gross = integer(body,"gross",1,10**14)
            job = string(body,"job")
            values = (jid,string(body,"vendor").casefold(),string(body,"invoice").casefold(),gross,job)
            prior = db.execute("SELECT * FROM booking WHERE job=?", (job,)).fetchone()
            if prior and tuple(prior) == values:
                return {"booked": True}
            used = db.execute("SELECT COALESCE(SUM(gross),0) FROM booking WHERE po=?", (jid,)).fetchone()[0]
            if used + gross > po["cap"]:
                raise Conflict("Invoice exceeds remaining purchase order balance")
            try:
                db.execute("INSERT INTO booking VALUES(?,?,?,?,?)",values)
            except sqlite3.IntegrityError as exc:
                raise Conflict("Invoice already booked") from exc
            return {"booked": True}
        if ROLE == "invoices":
            job = row(db,"SELECT * FROM job WHERE id=?", (jid,))
            if action == "feedback":
                db.execute("INSERT INTO feedback VALUES(?,?,?)",(jid,string(body,"note"),time.time()))
                return {"saved": True}
            if action == "approve" and job["status"] in ("booking","approved"):
                return {"status": job["status"]}
            if action in ("approve","reject") and job["status"] == "review":
                details = json.loads(job["details"])
                details["reviewer"] = string(body,"reviewer")
                status = "booking" if action == "approve" else "rejected"
                transition(db,jid,status,details)
                return {"status":status}
            raise Conflict("Action unavailable in current state")
        raise Missing("Unknown route")


def evaluate(job):
    fields = extract(job["document"], os.getenv("EXTRACTOR","local"))
    details = {"fields":fields}
    try:
        if set(fields) != {"invoice","po","vendor","gross"}:
            raise ValueError("Required fields missing or ambiguous")
        v = {k:item["value"] for k,item in fields.items()}
        import re
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",v["po"]):
            raise ValueError("Invalid purchase order identifier")
        po = call("orders","po/"+v["po"])
        terms = call("contracts","terms/"+po["contract"])
        if v["vendor"].casefold() != terms["vendor"].casefold():
            raise ValueError("Vendor differs from contract")
        gross = cents(v["gross"])
        if gross > po["cap"]:
            raise ValueError("Gross exceeds purchase order")
        held = (gross*terms["bps"]+5000)//10000
        details.update(gross=gross, retained=held, payable=gross-held, contract=terms["id"])
        return "review",details
    except (ValueError, Missing) as exc:
        details["reason"] = str(exc)
        return "exception",details


def worker():
    while True:
        with transaction() as db:
            job = db.execute("SELECT * FROM job WHERE status IN ('queued','booking') AND due<=? ORDER BY rowid LIMIT 1",(time.time(),)).fetchone()
        if not job:
            time.sleep(.15)
            continue
        details = json.loads(job["details"])
        try:
            if job["status"] == "queued":
                status, details = evaluate(job)
            else:
                fields = details["fields"]
                call("orders","po/"+fields["po"]["value"]+"/book",
                     dict(job=job["id"],gross=details["gross"],vendor=fields["vendor"]["value"],
                          invoice=fields["invoice"]["value"]))
                status = "approved"
        except (Conflict, Missing) as exc:
            status = "exception"
            details["reason"] = str(exc)
        except Exception as exc:
            attempts = job["attempts"]+1
            if attempts < 5 or job["status"] == "booking":
                with transaction() as db:
                    db.execute("UPDATE job SET attempts=?,due=? WHERE id=?",
                        (attempts,time.time()+2**min(6,attempts),job["id"]))
                continue
            status = "exception"
            details["reason"] = "Extraction unavailable: "+type(exc).__name__
        with transaction() as db:
            transition(db,job["id"],status,details)


class Handler(BaseHTTPRequestHandler):
    def handle_request(self):
        try:
            body = None
            if self.command == "POST":
                length = int(self.headers.get("Content-Length","0"))
                if not 1 <= length <= 120000:
                    raise ValueError("Invalid body size")
                body = json.loads(self.rfile.read(length))
                if not isinstance(body,dict):
                    raise ValueError("Expected JSON object")
            result = dispatch(self.path,body)
            code = 200
        except Exception as exc:
            code = (400 if isinstance(exc,ValueError) else 404 if isinstance(exc,Missing)
                    else 409 if isinstance(exc,(Conflict,sqlite3.IntegrityError)) else 503)
            result = {"error":str(exc)}
        data = json.dumps(result).encode()
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    do_GET = do_POST = handle_request

if __name__ == "__main__":
    ROLE = sys.argv[1]
    DATA.mkdir(parents=True,exist_ok=True)
    with transaction() as db:
        for statement in SCHEMA[ROLE]:
            db.execute(statement)
    server = ThreadingHTTPServer(("127.0.0.1",PORT[ROLE]+BASE),Handler)
    if ROLE == "invoices":
        threading.Thread(target=worker,daemon=True).start()
    server.serve_forever()
