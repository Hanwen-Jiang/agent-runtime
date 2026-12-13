"""Temporary local exercise of the same failure stages as a cold session copy."""

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from agentruntime_core.dev.object_store import LocalDiskObjectStore
from agentruntime_core.errors import TransientError
from tests.sandbox_service_support import RUNNING
from tests.test_workspace_operations import Op, Setup


async def run(base):
    s = Setup(base, mode="archive")
    original = (
        await s.run(Op.WORKSPACE_OPERATION_CREATE, workspace="source", files=[dict(path="demo.py", content="x=1\n")])
    )["workspace"]
    results = []
    for mode in ("manifest", "head", "put", "persistent"):
        inp = s.inp(Op.WORKSPACE_OPERATION_CREATE, workspace=mode, from_workspace_id="source")
        get0, put0, list0 = LocalDiskObjectStore.get, LocalDiskObjectStore.put, LocalDiskObjectStore.list

        async def get(self, key):
            if mode in ("manifest", "persistent") or (mode == "head" and "/blobs/" in key):
                raise TransientError("object_store_unavailable", "injected")
            return await get0(self, key)

        async def put(self, key, *args, **kw):
            if mode == "put":
                raise TransientError("object_store_unavailable", "injected")
            return await put0(self, key, *args, **kw)

        async def unavailable(*args, **kw):
            raise TransientError("object_store_unavailable", "injected")

        calls = []
        rec = None
        for attempt in range(3 if mode == "persistent" else 2):
            with (
                patch.object(LocalDiskObjectStore, "get", get if attempt == 0 or mode == "persistent" else get0),
                patch.object(LocalDiskObjectStore, "put", put if attempt == 0 else put0),
                patch.object(
                    LocalDiskObjectStore, "list", unavailable if attempt == 0 or mode == "persistent" else list0
                ),
            ):
                try:
                    result = await s.ops.run(inp)
                    calls.append(result.error.code if result.HasField("error") else "ok")
                except TransientError as e:
                    calls.append(e.code)
            if attempt == 0:
                rec = await s.archiver.get("t1", mode)
        final = await s.archiver.get("t1", mode)
        results.append(
            dict(
                stage=mode,
                attempts=calls,
                after_error=rec.state if rec else "absent",
                final=final.state if final else "absent",
                head_matches=final.head == original["head"] if final else False,
            )
        )
    dup = await s.error(Op.WORKSPACE_OPERATION_CREATE, workspace="source", from_workspace_id="head")
    results.append(
        dict(existing_id=dup.code, source_unchanged=(await s.archiver.get("t1", "source")).head == original["head"])
    )
    await s.broker.aclose()
    return results


with tempfile.TemporaryDirectory() as root:
    try:
        print(json.dumps(asyncio.run(run(Path(root))), indent=2))
    finally:
        while RUNNING:
            RUNNING.pop().stop()
