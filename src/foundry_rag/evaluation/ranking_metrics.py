"""Target-level retrieval metrics over ranked, authorized citation coordinates."""
from collections import Counter
from dataclasses import dataclass
from math import isfinite, log2

from ..contracts import Modality, Citation


def _pair(values, minimum, *, fractional=False):
    return (isinstance(values, (list, tuple)) and len(values) == 2
            and all((type(n) is int or (fractional and type(n) is float)) and isfinite(n)
                    and n >= minimum for n in values)
            and (values[0] < values[1] if fractional else values[0] <= values[1]))


@dataclass(frozen=True)
class Target:
    source: str
    locator: dict
    track: str | None = None

    def __post_init__(self):
        if not isinstance(self.source, str) or not self.source or not isinstance(self.locator, dict):
            raise ValueError("invalid evidence target")
        fields = set(self.locator)
        x = self.locator
        if fields == {"page"}:
            valid = type(x["page"]) is int and x["page"] > 0
        elif fields in ({"lines"}, {"path", "lines", "commit"}):
            valid = _pair(x["lines"], 1)
            if "path" in fields:
                valid = (valid and isinstance(x["path"], str) and bool(x["path"])
                         and isinstance(x["commit"], str) and len(x["commit"]) in (40, 64)
                         and all(c in "0123456789abcdef" for c in x["commit"]))
        elif fields == {"bbox_xyxy"}:
            box = x["bbox_xyxy"]
            valid = (isinstance(box, (list, tuple)) and len(box) == 4
                     and _pair((box[0], box[2]), 0) and _pair((box[1], box[3]), 0)
                     and box[0] < box[2] and box[1] < box[3])
        elif fields == {"seconds"}:
            valid = _pair(x["seconds"], 0, fractional=True)
        else:
            valid = False
        if not valid or (self.track is not None and (
                fields != {"seconds"} or self.track not in ("visual", "narration"))):
            raise ValueError("invalid target coordinates")

    def matches(self, cite):
        if not isinstance(cite, Citation) or cite.source.source_id != self.source:
            return False
        loc = self.locator
        if "page" in loc:
            return cite.source.modality is Modality.PDF and cite.page == loc["page"]
        if "lines" in loc:
            modality = Modality.CODE if "path" in loc else Modality.TEXT
            return (cite.source.modality is modality and cite.path == loc.get("path")
                    and cite.commit == loc.get("commit") and cite.line_start <= loc["lines"][1]
                    and cite.line_end >= loc["lines"][0])
        if "bbox_xyxy" in loc:
            if cite.source.modality is not Modality.IMAGE or cite.image_width is None:
                return False
            left, top, right, bottom = loc["bbox_xyxy"]
            x0, y0, x1, y1 = cite.box
            center_x, center_y = (x0 + x1) * cite.image_width / 2, (y0 + y1) * cite.image_height / 2
            return left <= center_x < right and top <= center_y < bottom
        start, end = loc["seconds"]
        if self.track == "visual":
            return cite.video_track in ("scene", "ocr") and start * 1000 <= cite.frame_ms < end * 1000
        if self.track == "narration" and cite.video_track != "narration":
            return False
        return (cite.source.modality in (Modality.AUDIO, Modality.VIDEO)
                and cite.start_ms < end * 1000 and cite.end_ms > start * 1000)


def score(targets, ranked, *, k):
    """One gain per target; duplicate hits occupy rank but never earn extra gain."""
    if type(k) is not int or not 1 <= k <= 64 or not isinstance(targets, (tuple, list)) or len(targets) > 32:
        raise ValueError("invalid cutoff or relevance targets")
    if not targets:
        return None
    if not all(isinstance(t, Target) for t in targets):
        raise ValueError("expected target coordinates")
    unique = []
    for target in targets:
        if target not in unique:
            unique.append(target)
    owners, candidates, gains, seen = {}, {}, [], set()

    def augment(rank, visited):
        for j in candidates[rank]:
            if j in visited:
                continue
            visited.add(j)
            old = owners.get(j)
            if old is None or augment(old, visited):
                owners[j] = rank
                return True
        return False

    for rank, chunk in enumerate(ranked[:k], 1):
        if chunk.key in seen:
            continue
        seen.add(chunk.key)
        candidates[rank] = tuple(j for j, target in enumerate(unique) if target.matches(chunk.citation))
        if augment(rank, set()):
            gains.append(rank)
    dcg = sum(1 / log2(rank + 1) for rank in gains)
    ideal = sum(1 / log2(rank + 1) for rank in range(1, 1 + min(k, len(unique))))
    return {"recall": len(gains) / len(unique), "mrr": 1 / gains[0] if gains else 0.0,
            "ndcg": dcg / ideal, "targets": len(unique), "gains_at": gains}


def aggregate(evidence_rows, *, variants, cutoff):
    """Macro-average answerable cases only, with denominators and before/after deltas."""
    scores = {name: Counter() for name in variants}
    seen, excluded = set(), 0
    samples = []
    if (not variants or len(set(variants)) != len(variants) or type(cutoff) is not int
            or not 1 <= cutoff <= 64):
        raise ValueError("expected distinct ranking variants and a matched cutoff")
    for case_id, targets, rankings in evidence_rows:
        if case_id in seen or set(rankings) != set(variants):
            raise ValueError("ranking case or variant is missing/duplicated")
        seen.add(case_id)
        row = {"id": case_id, "scores": {}}
        if not targets:
            excluded += 1
        for variant in variants:
            ranked = rankings[variant]
            result = score(targets, ranked, k=cutoff)
            row["scores"][variant] = result
            if result is not None:
                scores[variant].update({m: result[m] for m in ("recall", "mrr", "ndcg")})
        samples.append(row)
    denominator = len(seen) - excluded
    metrics = ("recall", "mrr", "ndcg")
    averages = {name: {m: sums[m] / denominator if denominator else None for m in metrics}
                for name, sums in scores.items()}
    deltas = ({m: averages["reranked"][m] - averages["fused"][m] for m in metrics}
              if denominator and {"fused", "reranked"} <= averages.keys() else None)
    return {"k": cutoff, "denominator": denominator, "excluded_abstentions": excluded,
            "averages": averages, "reranked_minus_fused": deltas, "cases": samples}
