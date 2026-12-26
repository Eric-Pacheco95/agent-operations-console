"""Fan out two local checks, then gate a draft on their combined results."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json

from ops import Conflict, Ledger


def prepare(ledger):
    first = ledger.start("Report index", "Read the export manifest")
    second = ledger.start("Receipt index", "Read the delivery list")

    def read(run, entries):
        ledger.step(run, f"Indexed {len(entries)} sample IDs")
        ledger.finish(run)
        return set(entries)

    with ThreadPoolExecutor(max_workers=2) as pool:
        expected = pool.submit(read, first, ["A", "B", "C"])
        observed = pool.submit(read, second, ["A", "C"])
    run = ledger.start("Reconciler", "Review the missing report list")
    missing = sorted(expected.result() - observed.result())
    ledger.step(run, f"Compared both sources. Missing reports: {len(missing)}")
    gate = ledger.request(run, {"action":"prepare_followup", "missing":missing,
                                "source_runs":[first, second]})
    return run, gate


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="runs.sqlite3")
    parser.add_argument("--resume", nargs=2, metavar=("RUN", "GATE"))
    args = parser.parse_args()
    ledger = Ledger(args.db)
    if not args.resume:
        run, gate = prepare(ledger)
        print("Open the console and review the proposed action.")
        print(f"After approval, run the same command with --resume {run} {gate}")
    else:
        run, gate = args.resume
        try:
            action = ledger.claim(run, gate)
        except (Conflict, KeyError):
            raise SystemExit("No unclaimed approval for this run and gate.")
        print(json.dumps(action, indent=2))
        ledger.finish(run, "Printed the approved draft locally")
