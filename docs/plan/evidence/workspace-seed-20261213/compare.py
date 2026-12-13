"""Run the public files through the local archive sandbox and a disposable PostgreSQL schema."""

import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from agentruntime_core.errors import TransientError
from agentruntime_core.providers.relational_store import Migration
from agentruntime_core.tenancy import TenantContext
from agentruntime_worker.sandbox.store import relational_store
from agentruntime_worker.workspace import async_results, timing
from agentruntime_worker.workspace.archive import WorkspaceArchiver
from agentruntime_worker.workspace.seed import SeedTemplate
from e2e_support.business_db import BusinessDb
from google.protobuf import json_format
from tests.sandbox_service_support import RUNNING
from tests.service_setup import Setup
from tests.test_workspace_operations import Op


async def run(tmp, db, sample):
    dsn = db.env()["AR_RELATIONAL_DSN"]
    setup = Setup(tmp, mode="archive", env={"AR_RELATIONAL_DSN": dsn})
    store = relational_store(dsn, setup.svc.data)
    archiver = WorkspaceArchiver(store, setup.objects)
    setup.broker.archiver = archiver
    seed = SeedTemplate.load(os.environ["AR_WORKSPACE_SEED"])
    files = [dict(path=p.name, content=p.read_text()) for p in sorted(sample.glob("*.py"))]
    args = dict(files=files, author_name="seed-check", author_email="seed-check@ws-example.coding.local")

    async def count(owner):
        async with store.bind(TenantContext(tenant_id=owner)).transaction(read_only=True) as tx:
            row = await tx.query_one("SELECT count(*) AS n FROM sandbox_envs WHERE workspace_id = 'base'")
            return row["n"]

    try:
        # This component run has no task-service. The sandbox checks for a task's
        # optional personal config even for operations not associated with a Task.
        await store.migrate(
            [
                Migration(
                    1,
                    "empty_task_lookup",
                    ("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, outcome TEXT NOT NULL DEFAULT '')",),
                )
            ]
        )
        await archiver.migrate()
        await store.migrate(
            [
                Migration(
                    212,
                    "workspace_async_operations",
                    (
                        "CREATE TABLE workspace_operations (operation_id TEXT PRIMARY KEY, requested_by TEXT NOT NULL, workspace_id TEXT NOT NULL, input_digest TEXT NOT NULL, response_type TEXT NOT NULL, result TEXT NOT NULL DEFAULT '')",
                    ),
                )
            ]
        )
        setup.ops.seed_template = seed
        inp = setup.inp(
            Op.WORKSPACE_OPERATION_CREATE, tenant="lost-response", workspace="base", __async_result=True, **args
        )
        scoped = store.bind(TenantContext(tenant_id="lost-response"))
        async with scoped.transaction() as tx:
            await tx.execute(
                "INSERT INTO workspace_operations (operation_id,requested_by,workspace_id,input_digest,response_type) VALUES ($1,$2,$3,$4,$5)",
                (inp.operation_id, inp.requested_by, inp.workspace_id, "local-input", "workspace"),
            )
        interrupted = TransientError("injected", "result writer unavailable")
        with patch.object(async_results, "save_in_transaction", side_effect=interrupted):
            try:
                await setup.ops.run(inp)
            except TransientError as e:
                assert e.code == "injected"
            else:
                raise AssertionError("result failure was not injected")
        assert (await archiver.get("lost-response", "base")).state == "deleted"
        assert await archiver.latest("lost-response", "base") is None and not await async_results.cached(setup.ops, inp)
        assert not (await archiver._bucket("lost-response").list(prefix="workspaces/base/")).items
        with patch.object(async_results, "save", side_effect=interrupted):
            try:
                await setup.ops.run(inp)
            except TransientError as e:
                assert e.code == "injected"
            else:
                raise AssertionError("acknowledgement failure was not injected")
        published = await archiver.get("lost-response", "base")
        assert published.state == "active" and published.head
        with patch.object(setup.ops, "_dispatch", side_effect=AssertionError("repeated mutation")):
            retried = await setup.ops.run(inp)
        assert json_format.MessageToDict(retried.result)["workspace"]["head"] == published.head
        async with scoped.transaction(read_only=True) as tx:
            saved = await tx.query_one(
                "SELECT count(*) AS n FROM workspace_snapshots WHERE workspace_id='base' AND deleted_at=''"
            )
        assert saved["n"] == 1
        recovery = dict(before_commit_rolled_back=True, after_commit_retry_cached=True, active_snapshots=saved["n"])
        data = []
        for i in range(10):
            for enabled in (False, True) if i % 2 == 0 else (True, False):
                setup.ops.seed_template = seed if enabled else None
                owner = f"seed-{i}-{int(enabled)}"
                t = time.perf_counter()
                with timing.metering() as m:
                    result = await setup.run(Op.WORKSPACE_OPERATION_CREATE, tenant=owner, workspace="base", **args)
                elapsed = round(1000 * (time.perf_counter() - t), 2)
                created = result["workspace"]
                leases = await count(owner)
                assert leases == int(not enabled) and bool(m.labels.get("workspace.initialization")) == enabled
                assert created["branch"] == "main" and created["head"]
                t = time.perf_counter()
                copy = (
                    await setup.run(
                        Op.WORKSPACE_OPERATION_CREATE, tenant=owner, workspace="copy", from_workspace_id="base"
                    )
                )["workspace"]
                copy_ms = round(1000 * (time.perf_counter() - t), 2)
                assert copy["head"] == created["head"] and copy["snapshot_id"] != created["snapshot_id"]
                for file in files:
                    read = await setup.run(
                        Op.WORKSPACE_OPERATION_READ_FILE, tenant=owner, workspace="copy", path=file["path"]
                    )
                    assert file["content"] == read["content"]
                data.append(
                    dict(
                        pair=i,
                        seed=enabled,
                        ms=elapsed,
                        copy_ms=copy_ms,
                        leases=leases,
                        files=created["files"],
                        bytes=int(created["size_bytes"]),
                        copy_matches=True,
                        contents_match=True,
                    )
                )
        setup.ops.seed_template = seed
        res = await asyncio.gather(
            *(
                setup.ops.run(setup.inp(Op.WORKSPACE_OPERATION_CREATE, tenant="parallel", workspace="same", **args))
                for _ in range(6)
            )
        )
        codes = [r.error.code if r.HasField("error") else "ok" for r in res]
        assert codes.count("ok") == 1 and len(await archiver.list_workspaces("parallel")) == 1, codes
        assert codes.count("workspace_exists") == 5, codes
        await setup.run(Op.WORKSPACE_OPERATION_DELETE, tenant="parallel", workspace="same")
        res = await asyncio.gather(
            *(
                setup.ops.run(setup.inp(Op.WORKSPACE_OPERATION_CREATE, tenant="parallel", workspace="same", **args))
                for _ in range(6)
            )
        )
        reclaimed = [r.error.code if r.HasField("error") else "ok" for r in res]
        assert reclaimed.count("ok") == 1 and reclaimed.count("workspace_exists") == 5, reclaimed
        async with store.bind(TenantContext(tenant_id="parallel")).transaction(read_only=True) as tx:
            snapshots = await tx.query_one(
                "SELECT count(*) AS n FROM workspace_snapshots WHERE workspace_id='same' AND deleted_at=''"
            )
            assert snapshots["n"] == 1
        return dict(
            rows=data,
            recovery=recovery,
            concurrent_results=codes,
            reclaimed_results=reclaimed,
            concurrent_snapshots=snapshots["n"],
            p50_ms={
                name: statistics.median(r["ms"] for r in data if r["seed"] == enabled)
                for name, enabled in (("baseline", False), ("seed", True))
            },
        )
    finally:
        await setup.broker.aclose()
        await store.aclose()


with tempfile.TemporaryDirectory(prefix="seed-pg-") as temp:
    db = BusinessDb()
    try:
        print(json.dumps(asyncio.run(run(Path(temp), db, Path(sys.argv[1]))), indent=2))
    finally:
        while RUNNING:
            RUNNING.pop().stop()
        db.drop()
