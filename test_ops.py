from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from example import prepare
from ops import Conflict, Ledger, make_server, seed


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "ops.sqlite3"
        self.db = Ledger(self.file)
        self.run_id = self.db.start("Indexer", "Read the sample manifest")

    def test_restart_preserves_snapshot_and_exact_payload(self):
        proposal = {"ids": ["A", "B"]}
        gate = self.db.request(self.run_id, proposal)
        proposal["ids"].clear()
        later = Ledger(self.file)
        later.decide(self.run_id, gate, "approved")
        self.assertEqual(later.claim(self.run_id, gate), {"ids":["A", "B"]})
        later.finish(self.run_id)
        self.assertEqual(later.snapshot(self.run_id)[0]["state"], "completed")

    def test_rejection_blocks_claim_and_finish(self):
        gate = self.db.request(self.run_id, {"action":"notify"})
        self.db.decide(self.run_id, gate, "rejected")
        with self.assertRaises(Conflict):
            self.db.claim(self.run_id, gate)
        with self.assertRaises(Conflict):
            self.db.finish(self.run_id)

    def test_stale_review_cannot_approve_changed_request(self):
        gate = self.db.request(self.run_id, {"batch":"first"})
        self.db.decide(self.run_id, gate, "approved")
        self.db.claim(self.run_id, gate)
        newer = self.db.request(self.run_id, {"batch":"second"})
        self.assertNotEqual(gate, newer)
        with self.assertRaises(Conflict):
            self.db.decide(self.run_id, gate, "approved")
        self.assertEqual(self.db.snapshot(self.run_id)[0]["state"], "waiting")

    def test_competing_workers_claim_once(self):
        gate = self.db.request(self.run_id, {"batch":"A"})
        self.db.decide(self.run_id, gate, "approved")

        def try_claim(i):
            try:
                return self.db.claim(self.run_id if i else " " + self.run_id, gate)
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(try_claim, range(10)))
        self.assertEqual(results.count({"batch":"A"}), 1)
        self.assertEqual(results.count(None), 9)

    def test_invalid_transitions_do_not_add_events(self):
        self.db.step(self.run_id, "Read records", 10)
        gate = self.db.request(self.run_id, {"action":"review"})
        with self.assertRaises(Conflict):
            self.db.step(self.run_id, "Skipped", 10)
        with self.assertRaises(Conflict):
            self.db.claim(self.run_id, gate)
        self.db.fail(self.run_id, "Worker timed out")
        with self.assertRaises(Conflict):
            self.db.decide(self.run_id, gate, "approved")
        row = self.db.snapshot(self.run_id)[0]
        self.assertEqual(row["tokens"], 10)
        self.assertEqual([x["kind"] for x in row["events"]], ["started","step","requested","failed"])

    def test_invalid_inputs(self):
        for value in [True, -1, 3.14]:
            with self.assertRaises(ValueError):
                self.db.step(self.run_id, "Invalid", value)
        for action in [{}, {"data":"a"*9000}, {"number":float("inf")}]:
            with self.assertRaises(ValueError):
                self.db.request(self.run_id, action)

    def test_local_fanout(self):
        run, gate = prepare(self.db)
        self.db.decide(run, gate, "approved")
        claim = self.db.claim(run, gate)
        self.assertEqual(claim["missing"], ["B"])
        for source in claim["source_runs"]:
            self.assertEqual(self.db.snapshot(source)[0]["state"], "completed")

    def test_loopback_console_uses_exact_origin_and_one_decision(self):
        seed(self.db)
        server = make_server(self.db, 0)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:" + str(server.server_port)

        def request(method, path, payload=None, **headers):
            c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                c.request(method, path, json.dumps(payload) if payload else None,
                          {"Content-Type":"application/json", **headers})
                res = c.getresponse()
                return res.status, res.read()
            finally:
                c.close()

        self.assertEqual(request("GET", "/ops.py")[0], 404)
        self.assertEqual(request("GET", "/api/runs", Host="other.test")[0], 403)
        self.assertIn(b'data-mode="local"', request("GET","/")[1])
        row = json.loads(request("GET", "/api/runs")[1])[0]
        path = "/api/decisions"
        payload = {"id":row["id"],"gate":row["gate"],"decision":"approved"}
        self.assertEqual(request("POST", path, payload)[0], 403)
        self.assertEqual(request("POST", path, payload, Origin="https://other.test")[0], 403)
        self.assertEqual(request("POST", path, payload, Origin=base)[0], 200)
        self.assertEqual(request("POST", path, payload, Origin=base)[0], 409)


if __name__ == "__main__":
    unittest.main()
