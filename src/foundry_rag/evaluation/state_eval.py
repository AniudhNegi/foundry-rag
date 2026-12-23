"""Isolated two-state benchmark: only manifest inputs reach the index."""
from dataclasses import dataclass, replace, fields
from hashlib import sha256
import json
from pathlib import Path
import re
from time import perf_counter
from uuid import uuid4

from ..contracts import Chunk, Modality, SourceState, SourceVersion
from ..query.retrieval import Scope

_TYPES = {".pdf": Modality.PDF, ".txt": Modality.TEXT, ".png": Modality.IMAGE,
          ".wav": Modality.AUDIO, ".mp4": Modality.VIDEO, ".bundle": Modality.CODE}
_NAME = re.compile(r"[A-Za-z0-9_.-]{1,180}")
_GIT = re.compile(r"[0-9a-f]{40}")
_HASH = re.compile(r"[0-9a-f]{64}")
_GROUPS = frozenset({"field", "supervisors"})
_STATES = ("baseline", "updated")
_TENANT = "local-eval"
_MAX_SOURCE = 64 * 1024 * 1024


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate benchmark JSON key")
        obj[key] = value
    return obj


def _read(path, bound):
    with path.open("rb") as version:
        data = version.read(bound + 1)
    if not 1 <= len(data) <= bound:
        raise ValueError("local benchmark input exceeded its size budget")
    return data


def _path(root, relative):
    path = root / relative
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("benchmark inputs must be regular files under the dataset")
    return path


@dataclass(frozen=True)
class Registered:
    name: str
    path: Path
    checksum: str
    groups: frozenset
    modality: Modality
    baseline: str | None = None
    updated: str | None = None

    def source(self, state):
        if state not in _STATES:
            raise ValueError("unknown repository state")
        version = getattr(self, state) if self.modality is Modality.CODE else self.checksum
        return SourceVersion(_TENANT, self.name, version, "groups:" + "+".join(sorted(self.groups)), self.modality)

    def read(self):
        data = _read(self.path, _MAX_SOURCE)
        if sha256(data).hexdigest() != self.checksum:
            raise ValueError("benchmark source did not match its registered hash")
        return data


@dataclass(frozen=True)
class Case:
    case_id: str
    question: str
    group: str
    state: str


@dataclass(frozen=True)
class Benchmark:
    version: str
    sources: tuple[Registered, ...]
    cases: tuple[Case, ...]


def load_benchmark(directory, *, case_count=29):
    """Read only gold row identity, query, group and state; never expose the labels to a backend."""
    root = Path(directory).resolve(strict=True)
    manifest = json.loads(_read(_path(root, "manifest.json"), 128 * 1024), object_pairs_hook=_unique)
    if (not isinstance(manifest, dict) or set(manifest) != {"version", "synthetic", "sources"}
            or not isinstance(manifest["version"], str) or not _NAME.fullmatch(manifest["version"])
            or type(manifest["synthetic"]) is not bool or not isinstance(manifest["sources"], dict)
            or not 1 <= len(manifest["sources"]) <= 24):
        raise ValueError("invalid benchmark manifest")
    registered = []
    for name, row in manifest["sources"].items():
        if not _NAME.fullmatch(name) or name in (".", "..") or not isinstance(row, dict):
            raise ValueError("invalid registered source")
        relative, checksum, groups = (row.get(k) for k in ("path", "sha256", "allowed_groups"))
        if (not isinstance(relative, str) or not isinstance(checksum, str) or not _HASH.fullmatch(checksum)
                or not isinstance(groups, list) or not groups or any(type(g) is not str or g not in _GROUPS for g in groups)
                or len(groups) != len(set(groups))):
            raise ValueError("invalid source registration")
        modality = _TYPES.get(Path(relative).suffix)
        base, updated = row.get("baseline"), row.get("updated")
        if modality is Modality.CODE:
            if (relative != "github/" + name + ".bundle" or row.get("branch") != "main"
                    or any(not isinstance(sha, str) or not _GIT.fullmatch(sha) for sha in (base, updated))
                    or base == updated):
                raise ValueError("invalid two-state code source")
        elif (modality is None or relative != "blobs/" + name or base is not None or updated is not None
              or "branch" in row):
            raise ValueError("source is not an allowlisted blob")
        allowed_fields = {"path", "sha256", "allowed_groups", "provenance"}
        if modality is Modality.CODE:
            allowed_fields |= {"baseline", "updated", "branch"}
        if row.keys() - allowed_fields:
            raise ValueError("unknown source registration fields")
        registered.append(Registered(name, _path(root, relative), checksum, frozenset(groups),
                                     modality, base, updated))
    if sum(r.modality is Modality.CODE for r in registered) != 1:
        raise ValueError("expected exactly one two-state repository")
    lines = _read(_path(root, "evaluation/questions.jsonl"), 256 * 1024).splitlines()
    if len(lines) != case_count or case_count < 2:
        raise ValueError("unexpected benchmark case count")
    cases = []
    for line in lines:
        row = json.loads(line, object_pairs_hook=_unique)
        required = {"id", "question", "group", "repository_state"}
        if (not isinstance(row, dict) or not required <= row.keys()
                or not isinstance(row["id"], str) or not _NAME.fullmatch(row["id"])
                or not isinstance(row["question"], str) or not 1 <= len(row["question"].strip()) <= 2000
                or row["group"] not in _GROUPS or row["repository_state"] not in _STATES):
            raise ValueError("invalid benchmark query row")
        row["question"].encode("utf-8")
        cases.append(Case(row["id"], row["question"], row["group"], row["repository_state"]))
    if len({c.case_id for c in cases}) != case_count or sum(c.state == "baseline" for c in cases) != 1:
        raise ValueError("cases need unique IDs and exactly one baseline")
    return Benchmark(manifest["version"], tuple(registered), tuple(cases))


@dataclass(frozen=True)
class Outcome:
    retrieved: tuple[Chunk, ...]
    model_context: tuple[Chunk, ...]
    cited: tuple[Chunk, ...]


def _coordinate(chunk):
    loc = chunk.citation
    return {"evidence_id": chunk.key, "source": loc.source.source_id, "version": loc.source.version,
            "locator": {f.name: value for f in fields(loc) if f.name != "source"
                        and (value := getattr(loc, f.name)) is not None}}


def evaluate(benchmark, *, prepare, query):
    """Apply a state once, then run its cases with a server-owned caller scope.

    prepare returns the exact active SourceVersion records and an opaque index
    handle. Neither indexing nor querying receives a case reference answer or locator.
    query reports the evidence actually retrieved, sent to the model and cited.
    """
    report = []
    for state in _STATES:
        expected = {r.source(state).source_id: (r, replace(r.source(state), state=SourceState.ACTIVE))
                    for r in benchmark.sources}
        snapshot, handle = prepare(state, benchmark.sources)
        if (not isinstance(snapshot, tuple) or len(snapshot) != len(expected)
                or set(snapshot) != {source for _, source in expected.values()}):
            raise ValueError("evaluation index is not the exact registered snapshot")
        for case in (c for c in benchmark.cases if c.state == state):
            scope = Scope(_TENANT, tuple(s for r, s in expected.values() if case.group in r.groups))
            trace = uuid4().hex
            start = perf_counter()
            result = query(handle, scope, case.question, trace)
            if not isinstance(result, Outcome):
                raise ValueError("benchmark backend did not return evidence traces")
            for lane in (result.retrieved, result.model_context, result.cited):
                if (not isinstance(lane, tuple) or len(lane) > 64
                        or not all(scope.permits(chunk) for chunk in lane)):
                    raise ValueError("benchmark backend leaked unauthorized or stale evidence")
            if (not set(result.model_context) <= set(result.retrieved)
                    or not set(result.cited) <= set(result.model_context)):
                raise ValueError("benchmark backend reported inconsistent evidence traces")
            report.append({"id": case.case_id, "trace_id": trace, "dataset_version": benchmark.version,
                           "state": case.state, "group": case.group,
                           "latency_ms": round((perf_counter() - start) * 1000, 2),
                           "retrieved": [_coordinate(c) for c in result.retrieved],
                           "model_context": [_coordinate(c) for c in result.model_context],
                           "citations": [_coordinate(c) for c in result.cited],
                           "action": "answer" if result.cited else "abstain"})
    return report
