# SPDX-License-Identifier: GPL-3.0-or-later
"""Durable local undo records, separate from the remote book library.

What: The history store: proposed change sets, their state and the
      rules for reading, undoing and deleting them.
When: Every preview writes a record; apply, undo and the history
      pages read or change them.
How:  One JSON file per record in a local directory, written
      atomically and guarded by a file lock across processes.
Where: metadata_tools/shared; each tool keeps its own journal.
"""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile
from uuid import UUID, uuid4


DELETABLE_STATES = ("applied", "undone", "failed", "partial")


class Journal:
    # What: File-based history store: one JSON file per record.
    # What: Remembers the directory; records live in files.
    def __init__(self, directory):
        self.directory = Path(directory)

    # What: The file for a record id; only UUIDs are valid.
    def _path(self, record_id):
        if str(UUID(record_id)) != record_id:
            raise ValueError("Invalid history record")
        return self.directory / (record_id + ".json")

    @contextmanager
    # What: Cross-process lock for all journal changes.
    def locked(self):
        """Serialize rule changes and native addon writes across processes."""
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.directory / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    # What: Saves a record under its own id.
    def write(self, record):
        self._write(self._path(record["id"]), record)

    # What: Atomic write: full file first, then replace.
    def _write(self, path, data):
        """Write a complete JSON file before replacing the previous record."""
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".pending-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(data, file, ensure_ascii=False, sort_keys=True)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, path)
            descriptor = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    # What: Stores a preview and drops this actor's older ones.
    def propose(self, plan, actor):
        """Save exactly the values the administrator will confirm later."""
        from datetime import datetime, timezone

        record = {"id": str(uuid4()), "actor": str(actor), "plan": plan,
                  "created": datetime.now(timezone.utc).isoformat(), "state": "proposed"}
        with self.locked():
            self.write(record)
            # Keep only the latest unconfirmed preview, not abandoned change sets.
            for path in self._records():
                if path.stem == record["id"]:
                    continue
                try:
                    previous = self.read(path.stem)
                    if (previous["actor"] == record["actor"] and previous["state"] == "proposed"
                            and previous["plan"]["library"] == plan["library"]):
                        path.unlink(missing_ok=True)
                except (OSError, ValueError, KeyError):
                    continue
        return record

    # What: Loads a record and checks the id matches.
    def read(self, record_id):
        with self._path(record_id).open(encoding="utf-8") as file:
            record = json.load(file)
        if record.get("id") != record_id:
            raise ValueError("Invalid history record")
        return record

    # What: All record files, ignoring unrelated JSON.
    def _records(self):
        return (path for path in self.directory.glob("*.json") if path.name != "value-map.json")

    # What: Ownership and book-access check for one record.
    def _visible(self, record, library, actor, existing, visible):
        """Use the same ownership and book-access checks for history actions."""
        plan = record["plan"]
        affected = set(map(int, plan["books"]))
        if "groups" in plan:
            affected.update(b for value in plan["entities"].values() for b in value["books"])
        else:
            affected.update(plan.get("target_books", []))
        return (record["actor"] == str(actor) and plan["library"] == library
                and (affected & existing) <= visible)

    # What: Removes one completed record after the checks.
    def delete(self, record_id, library, actor, existing, visible):
        """Caller holds locked(); remove only a completed history record."""
        record = self.read(record_id)
        if not self._visible(record, library, actor, existing, visible):
            raise ValueError("History record is not accessible")
        if record["state"] not in DELETABLE_STATES:
            raise ValueError("History record cannot be deleted in its current state")
        self._path(record_id).unlink()

    # What: Removes all completed records the actor may see.
    def delete_all(self, library, actor, existing, visible):
        """Caller holds locked(); clear completed accessible records, including older entries."""
        deleted = 0
        for path in self._records():
            try:
                record = self.read(path.stem)
                if record["state"] not in DELETABLE_STATES:
                    continue
                if not self._visible(record, library, actor, existing, visible):
                    continue
            except (FileNotFoundError, ValueError, KeyError, TypeError):
                continue
            path.unlink()
            deleted += 1
        return deleted

    # What: The newest visible records, capped at thirty.
    def list(self, library, actor, existing, visible):
        """Keep results for deleted books, but never show restricted books."""
        if not self.directory.is_dir():
            return []
        records = []
        for path in self._records():
            try:
                record = self.read(path.stem)
                if record["state"] != "proposed" and self._visible(record, library, actor, existing, visible):
                    records.append(record)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(records, key=lambda record: record["created"], reverse=True)[:30]
