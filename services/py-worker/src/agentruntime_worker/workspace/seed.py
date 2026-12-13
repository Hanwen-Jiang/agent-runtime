"""Materialize an exact, deployment-approved initial tree without a writable VM.

The offline builder supplies a real Git index and pins the public file names,
SHA-256 digests and Git tree. No tenant data is cached. Only the initial commit
and reflog depend on the caller and the creation time.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import zlib
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class SeedTemplate:
    files: dict[str, str]
    tree: str
    index: bytes

    @classmethod
    def load(cls, raw: str) -> SeedTemplate | None:
        if not raw:
            return None
        try:
            if len(raw) > 16_384:
                raise ValueError
            doc = json.loads(raw)
            files, tree = doc["files"], doc["tree"]
            if doc["version"] != 1 or not isinstance(files, dict) or not 1 <= len(files) <= 8:
                raise ValueError
            if not re.fullmatch(r"[0-9a-f]{40}", tree) or any(
                not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,126}", path) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                for path, digest in files.items()
            ):
                raise ValueError
            index = base64.b64decode(doc["index"], validate=True)
            # Git index v2, including its object-format checksum. SHA-1 is used
            # only for Git compatibility. File identity is checked with SHA-256.
            header = b"DIRC\0\0\0\2" + len(files).to_bytes(4, "big")
            if not index.startswith(header) or hashlib.sha1(index[:-20]).digest() != index[-20:]:
                raise ValueError
            # A valid index from a different release can have the same count
            # and a valid checksum. Verify the v2 entries against the pinned
            # tree, not just the outer checksum. No extended flags or subtrees.
            offset = len(header)
            entries = bytearray()
            for name in sorted(files):
                path = name.encode("ascii")
                entry = index[offset : offset + 63 + len(path)]
                if entry[24:28] != (0o100644).to_bytes(4, "big") or entry[60:] != len(path).to_bytes(2, "big") + path + b"\0":
                    raise ValueError
                entries.extend(b"100644 " + path + b"\0" + entry[40:60])
                offset += (len(entry) + 7) & ~7
            if hashlib.sha1(f"tree {len(entries)}\0".encode() + entries).hexdigest() != tree:
                raise ValueError
            cached_tree = f"\0{len(files)} 0\n".encode() + bytes.fromhex(tree)
            if index[offset:-20] not in (b"", b"TREE" + len(cached_tree).to_bytes(4, "big") + cached_tree):
                raise ValueError
            return cls(files, tree, index)
        except (KeyError, TypeError, ValueError):
            logging.getLogger(__name__).warning("Invalid workspace seed, using sandbox initialization")
            return None

    def matches(self, files: list[tuple[str, str]], author: tuple[str, str]) -> bool:
        if len(files) != len(self.files) or any(re.fullmatch(r"[a-zA-Z0-9_.@+-]+", s) is None for s in author):
            return False
        return sum(len(value) for _, value in files) <= 65536 and all(
            self.files.get(path) == hashlib.sha256(value.encode()).hexdigest() for path, value in files
        )

    def materialize(self, files: list[tuple[str, str]], author: tuple[str, str], created: str) -> tuple[dict[str, bytes], str] | None:
        content = {path: value.encode() for path, value in files}
        if sum(map(len, content.values())) > 65536:
            return None
        result = dict(content)

        def add_object(kind: str, data: bytes) -> str:
            raw = f"{kind} {len(data)}\0".encode() + data
            oid = hashlib.sha1(raw).hexdigest()
            result[f".git/objects/{oid[:2]}/{oid[2:]}"] = zlib.compress(raw)
            return oid

        # Only flat, non-executable public files are eligible. Check the tree
        # against git write-tree before publishing any objects.
        tree = b"".join(
            b"100644 " + path.encode() + b"\0" + bytes.fromhex(add_object("blob", data)) for path, data in sorted(content.items())
        )
        if add_object("tree", tree) != self.tree:
            return None
        timestamp = int(datetime.fromisoformat(created).timestamp())
        identity = f"{author[0]} <{author[1]}> {timestamp} +0000"
        commit = f"tree {self.tree}\nauthor {identity}\ncommitter {identity}\n\nInitial commit\n"
        head = add_object("commit", commit.encode())
        result[".git/HEAD"] = b"ref: refs/heads/main\n"
        result[".git/refs/heads/main"] = f"{head}\n".encode()
        result[".git/index"] = self.index
        result[".git/config"] = b"[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n\tlogallrefupdates = true\n"
        result[".git/COMMIT_EDITMSG"] = b"Initial commit\n"
        log = f"{'0' * 40} {head} {identity}\tcommit (initial): Initial commit\n".encode()
        result[".git/logs/HEAD"] = result[".git/logs/refs/heads/main"] = log
        return result, head
