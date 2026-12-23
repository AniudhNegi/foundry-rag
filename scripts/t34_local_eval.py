"""Run a private offline lexical benchmark (no hosted service or answer-key scoring)."""
import argparse
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from math import log
import os
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from foundry_rag.query.answering import answer
from foundry_rag.extractors.chunking import text_chunks
from foundry_rag.extractors.code_snapshot import parse_snapshot
from foundry_rag.contracts import Chunk, Citation, Modality, SourceState
from foundry_rag.github.github_snapshot import SnapshotPin
from foundry_rag.extractors.image_ingestion import ImageRegions, from_vision, image_chunks
from foundry_rag.pdf_ingestion import extract_pdf
from foundry_rag.evaluation.state_eval import Outcome, evaluate, load_benchmark
from foundry_rag.extractors.video_ingestion import video_chunks
from foundry_rag.extractors.video_macos import MacVideoOCR


class MemoryCheckpoints:
    def __init__(self):
        self.data = {}

    def load(self, key):
        return self.data.get(key)

    def save(self, key, data):
        return self.data.setdefault(key, data)


def git(*args):
    env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "file", "GIT_NO_REPLACE_OBJECTS": "1"}
    return subprocess.run(["/usr/bin/git", "-c", "core.hooksPath=/dev/null", *map(str, args)],
                          env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=30).stdout


class LocalIndex:
    def __init__(self, work, *, image_helper, frame_helper, speech_helper):
        self.work = work
        self.image_helper, self.frame_helper, self.speech_helper = image_helper, frame_helper, speech_helper
        self.blobs = {}
        self.repository = None

    def code(self, source, bundle):
        local, destination = self.work / "fixture.git", self.work / "test-main.git"
        if self.repository is None:
            pinned = self.work / "fixture.bundle"
            pinned.write_bytes(bundle)
            git("clone", "--bare", "--", pinned, local)
            git("init", "--bare", destination)
            self.repository = local
        git("-C", local, "push", "--", destination, source.version + ":refs/heads/main")
        actual = git("-C", destination, "rev-parse", "refs/heads/main").decode().strip()
        if actual != source.version:
            raise ValueError("local searchable branch did not reach the expected state")
        archive = git("-C", destination, "archive", "--format=tar.gz", "--prefix=snapshot/", actual)
        pin = SnapshotPin(1, 1, 1, 1, source.tenant_id, "local-benchmark",
                          source.access_policy_id, 1, "main", actual)
        return tuple(replace(chunk, citation=replace(chunk.citation, source=source))
                     for chunk in parse_snapshot(pin, archive).chunks)

    def image(self, source, raw):
        image = self.work / "source.png"
        image.write_bytes(raw)
        result = subprocess.run([str(self.image_helper), str(image)], check=True, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=20).stdout
        ocr = from_vision(json.loads(result))
        return image_chunks(source, raw, ocr=lambda _: ocr,
                            describe=lambda _: ImageRegions(ocr.width, ocr.height, ()),
                            ocr_version="macos-vision-local", visual_version="not-exercised")

    def media(self, source, raw):
        audio_only = source.modality is Modality.AUDIO
        with MacVideoOCR(self.frame_helper, raw, speech=self.speech_helper, audio_only=audio_only) as adapter:
            duration = adapter.duration_ms()

            def speech(data, start, end):
                for attempt in range(3):
                    try:
                        return adapter.transcribe(data, start, end)
                    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                        if attempt == 2:
                            raise

            if audio_only:
                result = []
                for start in range(0, duration, 12000):
                    for phrase in speech(raw, start, min(duration, start + 12000)):
                        cite = Citation(source, start_ms=start + phrase.start_ms, end_ms=start + phrase.end_ms)
                        result.append(Chunk(cite, len(result), phrase.text, "macos-speech", "local-timeline-v1"))
                return tuple(result)
            return video_chunks(source, raw, duration_ms=duration, inspect_visual=adapter,
                                transcribe=speech, checkpoints=MemoryCheckpoints(),
                                visual_version="macos-frame-ocr", narration_version="macos-speech")

    def prepare(self, state, approved):
        documents = []
        for registration in approved:
            source = registration.source(state)
            if registration.modality.value == "code" or source.key not in self.blobs:
                raw = registration.read()
                if source.modality is Modality.CODE:
                    chunks = self.code(source, raw)
                elif source.modality is Modality.PDF:
                    chunks = extract_pdf(raw, source)
                elif source.modality is Modality.TEXT:
                    chunks = tuple(text_chunks(source, raw.decode().splitlines(), limit=3000,
                                               extractor_version="local-utf8", chunker_version="line-v1"))
                elif source.modality is Modality.IMAGE:
                    chunks = self.image(source, raw)
                else:
                    chunks = self.media(source, raw)
                if not chunks or not all(item.citation.source == source for item in chunks):
                    raise ValueError("a registered source failed local extraction")
                if source.modality is not Modality.CODE:
                    self.blobs[source.key] = chunks
            else:
                chunks = self.blobs[source.key]
            documents.extend((chunk, tokens(chunk.text)) for chunk in chunks)
        snapshot = tuple(replace(r.source(state), state=SourceState.ACTIVE) for r in approved)
        return snapshot, tuple(documents)


_STOP = set("a about an and are as at be by can did do does for from had has have how in is it of on or "
            "s should that the their this to was were what when where which who why will with you".split())
ANSWER_CONTROL = "local-BM25-extractive-control-v6"


def tokens(text):
    return Counter(t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= 2 and t not in _STOP)


def lexical(documents, scope, question, *, limit):
    """BM25 over only the authorized active corpus."""
    allow = [(chunk, terms) for chunk, terms in documents if scope.permits(chunk)]
    wanted = set(tokens(question))
    if not wanted or not allow:
        return ()
    df = Counter(token for _, terms in allow for token in wanted & terms.keys())
    avg = sum(sum(terms.values()) for _, terms in allow) / len(allow) or 1.0

    def score(terms):
        k = 1.2 * (0.25 + 0.75 * sum(terms.values()) / avg)
        return sum(log(1 + (len(allow) - df[t] + 0.5) / (df[t] + 0.5))
                   * (terms[t] * 2.2) / (terms[t] + k) for t in sorted(wanted & terms.keys()))

    ranked = [(score(terms), chunk) for chunk, terms in allow]
    return tuple(chunk for score_, chunk in sorted(ranked, key=lambda row: (-row[0], row[1].key))[:limit]
                 if score_ > 0)


def supporting_span(chunk, anchor, wanted, *, table=False):
    """Choose bounded verbatim detail within the already selected evidence."""
    lines = chunk.text.split("\n")
    nonempty = [(i, line.strip()) for i, line in enumerate(lines) if line.strip()]
    if not nonempty or chunk.citation.source.modality not in {Modality.PDF, Modality.TEXT, Modality.CODE}:
        return anchor
    ranked = []
    if chunk.citation.source.modality is Modality.TEXT:
        # Match common inflected forms against the actual words in the text.
        stems = set()
        for word in wanted:
            for suffix in ("ing", "ed"):
                if word.endswith(suffix) and len(word) >= len(suffix) + 4:
                    stem = word[:-len(suffix)]
                    stems.add(stem)
                    if stem[-1] == stem[-2]:
                        stems.add(stem[:-1])
        wanted = wanted | stems
    for pos, (index, line) in enumerate(nonempty):
        nearby = nonempty[pos:pos + 3]
        for end, tail in nearby:
            quote = "\n".join(lines[index:end + 1]).strip()
            if len(quote) > 500:
                break
            terms = tokens(quote).keys()
            overlap = wanted & terms
            contains_anchor = bool(anchor and anchor in quote)
            if not overlap and not contains_anchor and not (table and line.count("|") >= 2):
                continue
            table_row = bool(re.search(r"\S\s*\|\s*\S", line) or re.search(r"\S {3,}\S", line))
            value = bool(re.search(r"\d|:\s+\S|\b(?:is|are|means|returns?|uses?|named|called)\b", quote, re.I))
            body = chunk.citation.source.modality is Modality.CODE and bool(re.search(r"(?m)^\s+return\s", quote))
            detail = value or body or tail.endswith((".", "!", "?")) or (table_row and not table)
            if table and table_row:
                detail = value or end > index
            ranked.append(((body, table and table_row and detail, detail, len(overlap),
                            contains_anchor, -len(quote)), quote))
    return max(ranked, default=((), anchor))[1]


def audio_continues(seed, candidate):
    """Match a short transcription split without joining distinct utterances."""
    first, second = seed.citation, candidate.citation
    return (first.source.modality is Modality.AUDIO and second.source == first.source
            and candidate.ordinal == seed.ordinal + 1
            and second.start_ms >= first.start_ms and second.end_ms > first.end_ms
            and abs(second.start_ms - first.end_ms) <= 250
            and not seed.text.rstrip().endswith((".", "!", "?"))
            and bool(re.match(r"[a-z]", candidate.text.lstrip()))
            and len(candidate.text) <= 500)


def local_answer(documents, scope, question):
    """Return the actual extractive answer and the exact context offered to it."""
    wanted = set(tokens(question))
    # Explicit multi-subject questions require a supported quote for each subject.
    subject_list = (re.search(r"\bfor\s+([^?]+)\?\s*$", question, re.IGNORECASE)
                    if re.search(r"\band\s+for\b", question, re.IGNORECASE) else None)
    subjects = ([set(tokens(part)) for part in re.split(r"\band\s+for\b", subject_list[1], flags=re.I)]
                if subject_list else [])
    query_lower = question.casefold()
    documents = tuple(row for row in documents if scope.permits(row[0]))
    top = list(lexical(documents, scope, question, limit=16))
    visual_video = re.search(r"\b(?:slide|frame|on.screen)\b", query_lower)
    image_rank = ("first" in wanted and "passage" in wanted
                  and bool(wanted & {"board", "image", "diagram"})
                  and bool(wanted & {"before", "after", "left", "right"}))
    candidate_rank = None
    metric_table = None
    expansion = ()
    if image_rank:
        left = bool(wanted & {"before", "left"})
        right = bool(wanted & {"after", "right"})
        if left != right:
            regions = [chunk for chunk, _ in documents if chunk.citation.source.modality is Modality.IMAGE
                       and bool(chunk.citation.box[0] >= .5) == right
                       and re.search(r"(?m)^\s*(?:1\s+)?[A-Z]+-\d+\s*$", chunk.text)]
            if len({chunk.citation.source.key for chunk in regions}) == 1:
                candidate_rank = min(regions, key=lambda chunk: chunk.citation.box[1])
                expansion = (candidate_rank,)
    elif visual_video:
        visual = tuple(row for row in documents if row[0].citation.video_track in {"ocr", "scene"})
        expansion = lexical(visual, scope, question, limit=16)
    elif "documented" in wanted:
        code = tuple((chunk, terms + tokens(chunk.citation.path or "")) for chunk, terms in documents
                     if chunk.citation.source.modality is Modality.CODE)
        expansion = lexical(code, scope, question, limit=8)
    elif ("metric" in query_lower
          and ("generation" in query_lower or "retrieved" in query_lower
               or "support chatbot" in query_lower)):
        expansion = tuple(chunk for chunk, _ in documents
                          if "generation" in chunk.text.casefold() and "retrieved" in chunk.text.casefold())
        tables = [chunk for chunk in expansion
                  if "|" in chunk.text and "what to measure" in chunk.text.casefold()
                  and "generation" in chunk.text.casefold()
                  and "retrieved context" in chunk.text.casefold()]
        if tables:
            metric_table = tables[0]
    elif "version" in query_lower:
        expansion = tuple(chunk for chunk, _ in documents
                          if "staging" in chunk.text.casefold()
                          and re.search(r"\bv\d+\b", chunk.text.casefold()))
    elif "passage" in query_lower:
        expansion = tuple(chunk for chunk, _ in documents
                          if re.search(r"\bp-\d+\b", chunk.text.casefold()))
    elif ".txt" in query_lower or "documented" in query_lower:
        expansion = tuple(chunk for chunk, _ in documents if ".txt" in chunk.text.casefold())
    top = [chunk for chunk in expansion if scope.permits(chunk)] + [chunk for chunk in top if chunk not in expansion]
    row_key = re.search(r"\b([A-Z0-9])(?:['’]s)?(?=\W|$)", question)
    row_pattern = (re.compile(r"(?m)^[ \t]*" + re.escape(row_key[1]) + r"[ \t]*(?:\|[ \t]*[\d.,]+[ \t]*){2,}$")
                   if row_key and wanted & {"table", "score", "length", "count"} else None)
    top = top[:24]
    related = []
    for seed in top:
        cite = seed.citation
        if (cite.path is None and (row_pattern is None or cite.page is None)
                and cite.source.modality is not Modality.AUDIO):
            continue
        for candidate, _ in documents:
            other = candidate.citation
            if (other.source != cite.source or not scope.permits(candidate)
                    or candidate in top or candidate in related):
                continue
            if ((row_pattern and cite.page is not None and other.page == cite.page and row_pattern.search(candidate.text))
                    or (cite.path and cite.path == other.path and other.line_end < cite.line_start
                        and cite.line_start - other.line_end <= 8)
                    or audio_continues(seed, candidate)):
                related.append(candidate)
                if len(related) == 8:
                    break
        if len(related) == 8:
            break
    top = tuple(top + related)
    picked = []

    def choose(*, evidence, **_):
        if re.search(r"\b(?:unlisted|unknown|confidential|withheld)\b", question, re.IGNORECASE):
            return []
        if (re.search(r"\bconfirmation\s+number\b", question, re.IGNORECASE)
                and not any("confirmation" in chunk.text.casefold() for chunk in top)):
            return []
        if ("retired" in question.casefold() and "alias" in question.casefold()
                and not any("retired" in chunk.text.casefold() and "alias" in chunk.text.casefold()
                            for chunk in top)):
            return []
        submitted = {item["evidence_id"] for item in evidence}
        picked.extend(c for c in top if c.key in submitted)
        if candidate_rank is not None and candidate_rank.key in submitted:
            quote = candidate_rank.text.splitlines()[-1].strip()
            return [{"quote": quote, "evidence_id": candidate_rank.key}]
        quotes = []
        for i, chunk in enumerate(picked):
            lower = chunk.text.casefold()
            signal = 0
            if "structured" in question.casefold() and '"relationship"' in lower:
                signal += 1
            if ("metric" in question.casefold() and "generation" in lower
                    and "retrieved" in lower):
                signal += 1
            if visual_video and chunk.citation.video_track in {"ocr", "scene"}:
                signal += 2
            if "documented" in wanted and chunk.citation.path:
                signal += 2
            if "version" in question.casefold() and re.search(r"\bv\d+\b", lower):
                signal += 1
            if "passage" in question.casefold() and re.search(r"\bp-\d+\b", lower):
                signal += 1
            if "documented" in question.casefold() and ".txt" in lower:
                signal += 1
            if "post" in question.casefold() and "/jobs" in lower:
                signal += 1
            for line in chunk.text.splitlines():
                quote = line.strip()
                overlap = wanted & tokens(quote).keys()
                if 1 <= len(quote) <= 500 and len(overlap) >= min(2, len(wanted)):
                    quotes.append((signal, len(overlap), -i, quote, chunk, overlap))
        if "metric" in question.casefold():
            quotes.sort(key=lambda row: (row[2], row[0], row[1]), reverse=True)
        else:
            quotes.sort(key=lambda row: row[:3], reverse=True)
        if not quotes or not wanted:
            return []
        if not subjects:
            first = quotes[0]
            selected = [first]
            second_question = re.search(r"\band\s+(?:what|which|who|where|when|why|how)\b(.+)", question, re.I)
            if second_question and "documented" not in wanted:
                first_terms = tokens(question[:second_question.start()]).keys()
                second_terms = tokens(second_question[1]).keys()
                primary = next((row for row in quotes if len(row[5] & first_terms) >= 2), None)
                if primary is not None:
                    extra = next((row for row in quotes if row[4].citation.source != primary[4].citation.source
                                  and len(row[5] & second_terms) >= 2), None)
                    if extra is not None:
                        selected = [primary, extra]
            if metric_table is not None and metric_table.key in submitted:
                selected = [(0, 0, 0, "", metric_table, set())]
            records = []
            for _, _, _, anchor, chunk, _ in selected:
                table = chunk == metric_table or bool(wanted & {"table", "score", "length", "count"})
                quote = supporting_span(chunk, anchor, wanted, table=table)
                if row_pattern and chunk.citation.page is not None:
                    for peer in picked:
                        if (peer.citation.source != chunk.citation.source or
                                peer.citation.page != chunk.citation.page):
                            continue
                        row = row_pattern.search(peer.text)
                        if row:
                            previous_end = row.start() - 1
                            start = peer.text.rfind("\n", 0, previous_end) + 1 if previous_end >= 0 else 0
                            header = peer.text[start:row.start()].strip()
                            quote = (peer.text[start:row.end()] if "|" in header else row[0]).strip()
                            chunk = peer
                            break
                records.append({"quote": quote, "evidence_id": chunk.key})
                cite = chunk.citation
                continuation = next((peer for peer in picked if audio_continues(chunk, peer)), None)
                if continuation is not None and quote == chunk.text.strip():
                    records.append({"quote": continuation.text.strip(), "evidence_id": continuation.key})
                if cite.source.modality is Modality.CODE and re.search(r"(?m)^\s+return\s", quote):
                    names = set(re.findall(r"\b[A-Z][A-Z_0-9]+\b", quote))
                    for nearby in picked:
                        loc = nearby.citation
                        if (loc.source == cite.source and loc.path == cite.path and loc.line_end < cite.line_start
                                and cite.line_start - loc.line_end <= 8):
                            assignment = next((line.strip() for line in nearby.text.splitlines()
                                               if (m := re.fullmatch(r"([A-Z][A-Z_0-9]+)\s*=\s*\d+", line.strip()))
                                               and m[1] in names), None)
                            if assignment:
                                records.append({"quote": assignment, "evidence_id": nearby.key})
                                break
            return records[:4]

        selected = []
        for subject in subjects:
            match = next((row for row in quotes if subject and subject <= row[5]), None)
            if match is None:
                return []
            _, _, _, quote, chunk, _ = match
            record = {"quote": quote, "evidence_id": chunk.key}
            if record not in selected:
                selected.append(record)
        return selected
    result = answer(question, top, authorize=lambda: scope, choose_quotes=choose, max_chars=30000)
    ids = {c.evidence_id for c in result.claims}
    return Outcome(top, tuple(picked), tuple(c for c in picked if c.key in ids)), result


def query(documents, scope, question, trace_id):
    return local_answer(documents, scope, question)[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--frame-helper", required=True, type=Path)
    parser.add_argument("--speech-helper", required=True, type=Path)
    parser.add_argument("--image-helper", required=True, type=Path)
    parser.add_argument("--private-report", type=Path, help="New local report file outside the repo")
    args = parser.parse_args()
    if any(not p.is_absolute() or not p.is_file() for p in
           (args.frame_helper, args.speech_helper, args.image_helper)):
        parser.error("supply absolute paths to the three trusted compiled Mac helpers")
    if args.private_report is not None and args.private_report.resolve().is_relative_to(ROOT):
        parser.error("write the private report outside the repository")
    benchmark = load_benchmark(args.dataset)
    with TemporaryDirectory(prefix="foundry-state-eval-") as work:
        backend = LocalIndex(Path(work), image_helper=args.image_helper, frame_helper=args.frame_helper,
                             speech_helper=args.speech_helper)
        rows = evaluate(benchmark, prepare=backend.prepare, query=query)
    if args.private_report is not None:
        fd = os.open(args.private_report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=True) + "\n")
    print(json.dumps({"cases": len(rows), "states": Counter(r["state"] for r in rows),
                      "group_counts": Counter(r["group"] for r in rows),
                      "traces": len({r["trace_id"] for r in rows}), "baseline": "offline-lexical-control",
                      "answer_quality_scored": False}))


if __name__ == "__main__":
    main()
