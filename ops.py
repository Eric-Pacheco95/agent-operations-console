"""Small, local approval ledger for Python agents. No third-party packages."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4


class Conflict(Exception):
    """The run or requested action has changed since it was read."""


def _text(value, limit=240):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("Expected a nonempty bounded string")
    return value.strip()


def _time():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Ledger:
    """Use one instance per process or share across threads. Each call owns its transaction."""

    def __init__(self, file):
        self.file = str(file)
        if self.file == ":memory:":
            raise ValueError("Use a durable path or a temporary file")
        with closing(self._open()) as db:
            db.executescript("""
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY, agent TEXT, task TEXT, state TEXT, tokens INTEGER,
                updated TEXT, gate TEXT UNIQUE, proposal TEXT
              );
              CREATE TABLE IF NOT EXISTS events(
                seq INTEGER PRIMARY KEY, run_id TEXT, at TEXT, kind TEXT, note TEXT
              );
              CREATE INDEX IF NOT EXISTS history ON events(run_id,seq);
            """)

    def _open(self):
        db = sqlite3.connect(self.file, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _append(db, run, kind, note):
        db.execute("INSERT INTO events(run_id,at,kind,note) VALUES(?,?,?,?)",
                   (run, _time(), kind, note))

    def start(self, agent, task):
        run = uuid4().hex
        with closing(self._open()) as db, db:
            db.execute("INSERT INTO runs VALUES(?,?,?,'running',0,?,NULL,NULL)",
                       (run, _text(agent, 80), _text(task), _time()))
            self._append(db, run, "started", "Run started")
        return run

    def _advance(self, run, allowed, target, kind, note, *, tokens=0, match=None,
                 new_gate=None, proposal=None):
        if type(tokens) is not int or not 0 <= tokens <= 1_000_000_000:
            raise ValueError("Tokens must be a nonnegative integer")
        run = _text(run, 80)
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone()
            if row is None:
                raise KeyError("Unknown run")
            if row["state"] not in allowed or (match is not None and row["gate"] != match):
                raise Conflict("Run changed. Refresh before acting.")
            db.execute("UPDATE runs SET state=?,updated=?,tokens=tokens+?,gate=?,proposal=? WHERE id=?",
                       (target, _time(), tokens, new_gate, proposal, run))
            self._append(db, run, kind, _text(note, 1000))
            return json.loads(row["proposal"]) if row["proposal"] else None

    def step(self, run, note, tokens=0):
        """Report incremental token use, not a cumulative total."""
        self._advance(run, {"running"}, "running", "step", note, tokens=tokens)

    def request(self, run, proposal):
        """Freeze a JSON object for review. Never include secrets in this object."""
        if not isinstance(proposal, dict) or not proposal:
            raise ValueError("Supply a nonempty action object")
        encoded = json.dumps(proposal, ensure_ascii=False, sort_keys=True, allow_nan=False)
        if len(encoded.encode("utf8")) > 8192:
            raise ValueError("Action exceeds 8 KiB")
        gate = uuid4().hex
        self._advance(run, {"running"}, "waiting", "requested", "Review requested",
                      new_gate=gate, proposal=encoded)
        return gate

    def decide(self, run, gate, decision):
        """Compare and set using the exact gate the reviewer saw."""
        if decision not in ("approved", "rejected"):
            raise ValueError("Expected approved or rejected")
        run, gate = _text(run, 80), _text(gate, 80)
        # Keep the original snapshot attached until the worker claims it.
        with closing(self._open()) as db, db:
            row = db.execute("UPDATE runs SET state=?,updated=? WHERE id=? AND gate=? AND state='waiting'",
                             (decision, _time(), run, gate))
            if row.rowcount != 1:
                raise Conflict("Decision is stale or already recorded")
            self._append(db, run, decision, "Reviewer " + decision + " the action")

    def claim(self, run, gate):
        """Return the frozen action to one worker only. Never executes it."""
        return self._advance(run, {"approved"}, "running", "claimed", "Approved action claimed",
                             match=_text(gate, 80))

    def finish(self, run, message="Run complete"):
        self._advance(run, {"running"}, "completed", "completed", message)

    def fail(self, run, message):
        self._advance(run, {"running", "waiting", "approved"}, "failed", "failed", message)

    def snapshot(self, run=None):
        """Newest 100 runs, waiting first. Each carries its latest 50 events."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN")
            rows = (db.execute("SELECT * FROM runs WHERE id=?", (_text(run, 80),))
                    if run is not None else db.execute(
                        "SELECT * FROM runs ORDER BY state='waiting' DESC, updated DESC,rowid DESC LIMIT 100"))
            output = []
            for row in rows:
                item = dict(row)
                item["proposal"] = json.loads(item["proposal"]) if item["proposal"] else None
                events = db.execute("SELECT at,kind,note FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 50",
                                    (item["id"],))
                item["events"] = [dict(e) for e in events][::-1]
                output.append(item)
            return output


def seed(ledger):
    """Create sample runs only in an isolated demo database."""
    first = ledger.start("Inventory", "Compare warehouse counts")
    ledger.step(first, "Matched 84 inventory records", 814)
    ledger.finish(first)
    second = ledger.start("Report writer", "Prepare the daily summary")
    ledger.step(second, "Read yesterday’s activity log", 425)
    pending = ledger.start("Delivery review", "Share the reconciliation report")
    ledger.step(pending, "Compared 18 reports with receipt IDs", 1240)
    ledger.step(pending, "Prepared a two-line update", 310)
    ledger.request(pending, {"action":"draft_update", "audience":"Operations",
                             "message":"All 18 reports have matching receipts."})


def make_server(ledger, port=8765):
    assets = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
              "/styles.css": ("styles.css", "text/css")}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_body(self, status, body, mime="application/json"):
            payload = body.encode("utf8") if isinstance(body, str) else json.dumps(body).encode("utf8")
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(payload)

        def allowed(self, write=False):
            host = "127.0.0.1:" + str(self.server.server_port)
            origin = self.headers.get("Origin")
            return self.headers.get("Host") == host and (
                (not write and origin is None) or origin == "http://" + host)

        def do_GET(self):
            if not self.allowed():
                return self.send_body(403, {})
            if self.path == "/api/runs":
                return self.send_body(200, ledger.snapshot())
            if self.path not in assets:
                return self.send_body(404, {})
            name, mime = assets[self.path]
            body = Path(__file__).with_name(name).read_text(encoding="utf8")
            if name == "index.html":
                body = body.replace('data-mode="demo"', 'data-mode="local"')
            return self.send_body(200, body, mime)

        def do_POST(self):
            if not self.allowed(write=True):
                return self.send_body(403, {})
            if self.path != "/api/decisions":
                return self.send_body(404, {})
            if self.headers.get_content_type() != "application/json":
                return self.send_body(415, {})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2048:
                    return self.send_body(413, {})
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected an object")
                ledger.decide(data["id"], data["gate"], data["decision"])
                self.send_body(200, {"saved":True})
            except Conflict:
                self.send_body(409, {"error":"Decision already handled or stale"})
            except (KeyError, TypeError, ValueError):
                self.send_body(400, {"error":"Invalid decision"})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(ledger, port):
    with make_server(ledger, port) as server:
        print(f"Open http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--db", default="runs.sqlite3")
    mode.add_argument("--demo", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.demo:
        with TemporaryDirectory() as folder:
            demo = Ledger(Path(folder) / "sample.sqlite3")
            seed(demo)
            serve(demo, args.port)
    else:
        serve(Ledger(args.db), args.port)
