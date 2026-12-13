"""Build a public, flat initial-file template for archive-mode workspace creation.

Run at release time on a trusted sample directory. The Worker never executes Git
on the host. No repository, user identity, source text or local path is exported.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


def prepare(source: Path) -> dict:
    paths = sorted(source.iterdir(), key=lambda p: p.name)
    if not 1 <= len(paths) <= 8:
        raise ValueError("expected one to eight small, public files")
    if any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,126}", p.name) or p.is_symlink() or not p.is_file() for p in paths):
        raise ValueError("only plain files at the root are supported")
    if sum(p.stat().st_size for p in paths) > 64 * 1024:
        raise ValueError("sample exceeds 64 KiB")
    with tempfile.TemporaryDirectory() as tmp:
        # Avoid user Git settings, hooks, template files and host-specific stat data.
        env = {"PATH": os.environ["PATH"], "HOME": tmp, "GIT_CONFIG_NOSYSTEM": "1", "GIT_INDEX_VERSION": "2"}

        def git(*args: str, data: bytes = b"") -> str:
            return subprocess.run(["git", *args], cwd=tmp, env=env, input=data, stdout=subprocess.PIPE, check=True).stdout.decode().strip()

        git("init", "--quiet", "--template=", "--object-format=sha1", "-b", "main")
        files = {}
        for p in paths:
            content = p.read_bytes()
            content.decode("utf-8")
            files[p.name] = hashlib.sha256(content).hexdigest()
            oid = git("hash-object", "-w", "--stdin", data=content)
            git("update-index", "--add", "--cacheinfo", f"100644,{oid},{p.name}")
        tree = git("write-tree")
        index = (Path(tmp) / ".git" / "index").read_bytes()
        return {"version": 1, "files": files, "tree": tree, "index": base64.b64encode(index).decode("ascii")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    print(json.dumps(prepare(parser.parse_args().source), sort_keys=True, separators=(",", ":")))
