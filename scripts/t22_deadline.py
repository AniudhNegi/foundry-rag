"""Fail closed on the synthetic T22 run's absolute UTC deadlines."""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys


SUBSCRIPTION = "9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9"
GROUP = "rag_foundry_test"
CLEANUP_AFTER = timedelta(hours=2, minutes=45)
EXPIRE_AFTER = timedelta(hours=4)


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("an aware UTC timestamp is required")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class Run:
    run_id: str
    stack: str
    subscription: str
    resource_group: str
    started: str
    cleanup: str
    expires: str
    watch_id: str
    watch_at: str

    @classmethod
    def new(cls, run_id, started, watch_id, watch_at, *,
            cleanup_after=CLEANUP_AFTER, expire_after=EXPIRE_AFTER):
        started, watch_at = utc(started), utc(watch_at)
        if (not isinstance(cleanup_after, timedelta) or not isinstance(expire_after, timedelta)
                or not timedelta(0) < cleanup_after < expire_after <= EXPIRE_AFTER
                or cleanup_after > CLEANUP_AFTER):
            raise ValueError("run windows must fit within the approved maximum")
        cleanup, expires = started + cleanup_after, started + expire_after
        if not re.fullmatch(r"[a-z0-9]{6,12}", run_id):
            raise ValueError("invalid synthetic run ID")
        if (not re.fullmatch(r"[a-f0-9]{32}", watch_id)
                or not started < watch_at <= cleanup):
            raise ValueError("a teardown wake must be scheduled no later than the cleanup boundary")
        return cls(run_id, f"fdrt22-{run_id}", SUBSCRIPTION, GROUP,
                   started.isoformat(), cleanup.isoformat(), expires.isoformat(),
                   watch_id, watch_at.isoformat())

    @classmethod
    def from_record(cls, value):
        record = cls(**value)
        begun = utc(record.started)
        expected = cls.new(record.run_id, record.started, record.watch_id, record.watch_at,
                           cleanup_after=utc(record.cleanup) - begun,
                           expire_after=utc(record.expires) - begun)
        if expected != record:
            raise ValueError("run scope or deadlines do not match the policy")
        return record

    @classmethod
    def read(cls, path):
        return cls.from_record(json.loads(Path(path).read_text()))

    def write_once(self, path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(asdict(self), stream)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())

    def phase(self, now):
        now = utc(now)
        if now < utc(self.started):
            return "cleanup-clock-rollback"
        if now >= utc(self.expires):
            return "overdue-cleanup"
        if now >= utc(self.cleanup):
            return "cleanup"
        return "test"

    def verify_stack(self, evidence):
        expected = f"/subscriptions/{self.subscription}/resourceGroups/{self.resource_group}" \
                   f"/providers/Microsoft.Resources/deploymentStacks/{self.stack}"
        tags = evidence.get("tags") or {}
        if (evidence.get("id", "").lower() != expected.lower()
                or tags.get("smokeRun") != self.run_id
                or tags.get("purpose") != "foundry-rag-synthetic-t22"
                or tags.get("expiresUtc") != self.expires):
            raise ValueError("stack is not the recorded synthetic run")

    def cleanup_command(self, evidence, expected_ids, now):
        if self.phase(now) == "test":
            raise ValueError("scheduled teardown is not due")
        self.verify_stack(evidence)
        rows = evidence.get("properties", evidence).get("resources")
        if not isinstance(rows, list) or not rows:
            raise ValueError("managed resource inventory is missing")
        actual = {row["id"].casefold() for row in rows}
        if not actual or actual != {value.casefold() for value in expected_ids}:
            raise ValueError("managed resources differ from the reviewed deployment inventory")
        return ["az", "stack", "group", "delete", "--subscription", self.subscription,
                "--resource-group", self.resource_group, "--name", self.stack,
                "--action-on-unmanage", "deleteResources", "--yes", "--only-show-errors"]


def main():
    if len(sys.argv) != 3 or sys.argv[1] != "status":
        sys.exit("usage: python scripts/t22_deadline.py status /path/to/verified-run.json")
    record = Run.read(sys.argv[2])
    print(json.dumps({"phase": record.phase(datetime.now(timezone.utc)),
                      "cleanupAt": record.cleanup, "hardDeadline": record.expires}))


if __name__ == "__main__":
    main()
