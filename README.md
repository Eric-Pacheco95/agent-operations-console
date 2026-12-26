# Agent Operations Console

[Explore the interactive console](https://eric-pacheco95.github.io/agent-operations-console/) · [Python API](ops.py) · [Worker example](example.py) · [Tests](test_ops.py)

An agent has prepared an action. A reviewer needs to see the exact payload before a worker can proceed. This console records progress, shows pending work and lets one worker claim the approved snapshot.

[![Agent runs with a proposed action, approval controls and recent activity.](preview.png)](https://eric-pacheco95.github.io/agent-operations-console/)

## Quick start

Requires Python 3.10+ with SQLite. No packages, accounts or model keys are required. Use the command that launches Python 3 on your machine.

```sh
git clone https://github.com/Eric-Pacheco95/agent-operations-console.git
cd agent-operations-console
python ops.py --demo
```

Open [the console](http://127.0.0.1:8765/). Inspect a proposal and approve or reject it. This mode has sample records in a temporary database. Stop with Ctrl+C. The hosted page runs a separate, browser-only simulation.

## Run a complete approval cycle

1. In one terminal, run `python ops.py --db runs.sqlite3`.
2. In a second terminal in the same directory, run `python example.py --db runs.sqlite3`. Two workers check fictional manifests in parallel. The reconciler requests approval for a draft about a missing report.
3. In the console, review the proposed JSON. Choose **Approve action** or **Reject**.
4. Run the resume command printed by the example. An approved run prints the frozen payload and completes. A rejected, stale or already claimed action cannot proceed.

The example never sends a message. Use `--port 9000` to change the console port if needed. Use an absolute path for the database when the worker starts from another folder.

## Connect your own agent

Copy [ops.py](ops.py) into your Python project or add this checkout to your import path. Keep the adjacent HTML, CSS and JavaScript files with the server. The worker only needs the Python module and a shared local database.

```python
from ops import Ledger

ledger = Ledger("runs.sqlite3")
run = ledger.start("Inventory agent", "Prepare a low-stock summary")
ledger.step(run, "Checked 34 items", tokens=215)
gate = ledger.request(run, {"action": "prepare_report", "items": ["SKU-17"]})
print(run, gate)  # persist these two IDs with the job
```

Pause the job until review. When resuming, load the saved run and gate IDs. Use the returned action as the source of truth.

```python
from ops import Conflict

try:
    action = ledger.claim(run, gate)
except Conflict:
    print("No matching unclaimed approval. Check the current state.")
else:
    print(action)  # replace with your own allowlisted handler
    ledger.finish(run, "Prepared the approved report")
```

Call `ledger.fail(run, message)` to mark an active run failed. Use `ledger.snapshot(run)` to read a specific run. The dashboard polls every 2.5 seconds and shows up to 100 runs, pending first, with the latest 50 events per run. Token counts come from incremental values supplied by your workers.

## State transitions

```mermaid
stateDiagram-v2
    [*] --> Running: start
    Running --> Waiting: request snapshot
    Waiting --> Approved: approve exact gate
    Waiting --> Rejected: reject
    Approved --> Running: claim once
    Running --> Completed: finish
    Running --> Failed: fail
    Waiting --> Failed: fail
    Approved --> Failed: fail
```

SQLite transactions serialize conflicting decisions. Each request gets a fresh gate ID and a JSON snapshot of up to 8 KiB. The worker must explicitly claim it. Changes to the original Python object cannot alter what was approved. The action history records the decision and claim. The active payload is cleared after claim, so this ledger is unsuitable as a full audit archive.

## Limits and verification

This is a single-machine tool for trusted workers. It binds to IPv4 loopback and checks the browser origin on decisions. Any process with database access can change the ledger. Do not expose it as a shared service or rely on it to constrain untrusted code. Store no secrets or sensitive content in tasks, events or proposals.

Only one claim can succeed. If a worker crashes after claiming an action, reconcile the external result before issuing a fresh request. Make external effects idempotent. A local claim cannot guarantee a remote action occurs exactly once.

```sh
python -m unittest -v
```

The tests cover restart recovery, concurrent claims, stale approvals, rejection, invalid transitions, loopback requests and the two-worker example.

## License

[MIT](LICENSE) © 2026 Eric Pacheco.
