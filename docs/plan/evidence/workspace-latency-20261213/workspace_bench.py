"""Run from agent-runtime with its venv and tests/e2e on PYTHONPATH.
Only a local dev stack, a temporary DB schema and a generated Git remote are used.
"""

from __future__ import annotations

import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

from e2e_support.business_db import psql
from e2e_support.devstack import DevStack, run_script
from test_workspace_api import Api, git


def sample(stack: DevStack, number: int, remote: Path) -> dict:
    tenant = f"bench{number:02}"
    api = Api(stack.task_api, stack.token(tenant, "bench"))
    data = {}

    def measure(name, method, **args):
        start = time.perf_counter()
        value = api.ok(method, args)
        data[name] = round((time.perf_counter() - start) * 1000, 2)
        return value

    ws = {"workspaceId": "baseline", "layout": "WORKSPACE_LAYOUT_MULTI"}
    created = measure("empty_ms", "CreateWorkspace", **ws)
    data["initial_snapshot"] = bool(created["workspace"].get("snapshotId"))
    measure("empty_list_ms", "ListRepos", workspaceId="baseline")
    repo = {"name": "app", "path": "app", "url": remote.as_uri(), "access": "REPO_ACCESS_WRITE"}
    attached = measure("attach_ms", "AttachRepo", workspaceId="baseline", repo=repo)
    listed = measure("list_ms", "ListRepos", workspaceId="baseline")
    data["repo_equal"] = listed.get("repos") == [attached["repo"]]
    copied = measure(
        "session_ms", "CreateWorkspace", workspaceId="session", fromWorkspaceId="baseline", layout=ws["layout"]
    )
    data["copied"] = copied["workspace"].get("repos") == listed.get("repos")
    root = measure(
        "sample_ms", "CreateWorkspace", workspaceId="sample", files=[{"path": "README.md", "content": "demo\n"}]
    )
    clone = measure("sample_session_ms", "CreateWorkspace", workspaceId="draft", fromWorkspaceId="sample")
    data["head_equal"] = bool(root["workspace"].get("head")) and root["workspace"]["head"] == clone["workspace"].get(
        "head"
    )
    data["content_equal"] = api.ok("ReadFile", {"workspaceId": "draft", "path": "README.md"}).get("content") == "demo\n"
    if "AR_RELATIONAL_DSN" in stack.business_db.env():
        dsn = stack.business_db.env()["AR_RELATIONAL_DSN"]
        data["leases"] = int(
            psql(
                dsn,
                "BEGIN READ ONLY; SET LOCAL agentruntime.tenant_id = '"
                + tenant
                + "'; SELECT count(*) FROM sandbox_envs; COMMIT;",
            ).strip()
        )
    return data


def run(tmp: Path, count: int):
    seed = tmp / "seed"
    git("init", "--quiet", "-b", "main", str(seed))
    (seed / "README.md").write_text("demo\n")
    git("add", "-A", cwd=seed)
    git("-c", "user.name=Benchmark", "-c", "user.email=bench@example.com", "commit", "-qm", "seed", cwd=seed)
    remote = tmp / "remote.git"
    git("clone", "-q", "--bare", str(seed), str(remote))
    root = tmp / "stack"
    stack = None
    try:
        stack = DevStack.up(
            root,
            "--provider",
            "mock",
            "--decisions",
            "stub",
            "--sandbox",
            "local",
            "--workspace",
            "archive",
            "--allow-local-remotes",
        )
        print("dev stack ready", file=sys.stderr, flush=True)
        rows = []
        for index in range(count):
            row = sample(stack, index, remote)
            rows.append(row)
            print(index, row, file=sys.stderr, flush=True)
        return {
            "trials": rows,
            "p50_ms": {k: round(statistics.median(r[k] for r in rows), 2) for k in rows[0] if k.endswith("_ms")},
        }
    finally:
        if stack:
            stack.down()
        else:
            run_script("down", "--root", str(root))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="workspace-bench-") as d:
        result = run(Path(d), int(sys.argv[1]) if len(sys.argv) > 1 else 10)
        print(json.dumps(result, indent=2))
