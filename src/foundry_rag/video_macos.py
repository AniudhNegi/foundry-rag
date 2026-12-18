"""Opt-in offline Apple Vision and Speech adapters; not a cloud worker."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .video_ingestion import Observation


class MacVideoOCR:
    """Call a trusted compiled AVFoundation/Vision helper on exact source bytes."""

    def __init__(self, executable, video, *, speech=None, audio_only=False):
        self.executable = Path(executable).resolve(strict=True)
        if not self.executable.is_file() or not isinstance(video, bytes) or not 1 <= len(video) <= 64 * 1024 ** 2:
            raise ValueError("expected a trusted helper and bounded immutable video")
        self.speech = Path(speech).resolve(strict=True) if speech is not None else None
        if self.speech is not None and not self.speech.is_file():
            raise ValueError("expected a trusted speech helper")
        self.video = video
        self.suffix = ".wav" if audio_only else ".mp4"
        self.temp = None

    def __enter__(self):
        if self.temp is not None:
            raise RuntimeError("video source already open")
        self.temp = TemporaryDirectory(prefix="foundry-video-")
        try:
            self.path = Path(self.temp.name) / ("source" + self.suffix)
            self.path.write_bytes(self.video)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        self.temp.cleanup()
        self.temp = None

    def duration_ms(self):
        if self.temp is None:
            raise ValueError("media source is not open")
        result = subprocess.run([str(self.executable), str(self.path), "--duration"],
                                check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=10).stdout.strip()
        if not result.isdigit() or not 1 <= len(result) <= 7 or not 1 <= int(result) <= 1_200_000:
            raise ValueError("invalid local media duration")
        return int(result)

    def _check_window(self, video, start, end):
        if (self.temp is None or video is not self.video or type(start) is not int
                or type(end) is not int or not 0 <= start < end <= 1_200_000 or end - start > 12000):
            raise ValueError("media request is outside the pinned local source")

    def __call__(self, video, start, end):
        self._check_window(video, start, end)
        # Sample one frame per two seconds; don't imply OCR carried across the full scene.
        requests = [min(ms + 500, end - 1) for ms in range(start, end, 2000)]
        data = subprocess.run([str(self.executable), str(self.path), *map(str, requests)],
                              check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=30).stdout
        if len(data) > 512 * 1024:
            raise ValueError("frame OCR exceeded output budget")
        rows = json.loads(data)
        if not isinstance(rows, list) or len(rows) != len(requests):
            raise ValueError("frame OCR returned the wrong number of frames")
        observations = []
        for request, row in zip(requests, rows, strict=True):
            if (not isinstance(row, dict) or set(row) != {"requested_ms", "frame_ms", "lines"}
                    or row["requested_ms"] != request or type(row["frame_ms"]) is not int
                    or not 0 <= request - row["frame_ms"] <= 500
                    or not isinstance(row["lines"], list) or len(row["lines"]) > 64
                    or any(not isinstance(line, str) or len(line) > 500 for line in row["lines"])):
                raise ValueError("frame OCR returned untrusted coordinates or text")
            if row["frame_ms"] < start or row["frame_ms"] >= end:
                continue
            offset = row["frame_ms"] - start
            text = "\n".join(line.strip() for line in row["lines"] if line.strip())[:1000]
            if text:
                observations.append(Observation("ocr", offset, offset + 1, text, offset))
        return observations


    def transcribe(self, video, start, end):
        self._check_window(video, start, end)
        if self.speech is None:
            raise ValueError("on-device speech helper is not configured")
        data = subprocess.run([str(self.speech), str(self.path), str(start), str(end)],
                              check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=45).stdout
        if len(data) > 128 * 1024:
            raise ValueError("narration exceeded output budget")
        rows = json.loads(data)
        if not isinstance(rows, list) or len(rows) > 32:
            raise ValueError("narration exceeded phrase count")
        result = []
        for row in rows:
            if not isinstance(row, dict) or row.keys() != {"start_ms", "end_ms", "text"}:
                raise ValueError("invalid local narration")
            phrase = Observation("narration", row["start_ms"], row["end_ms"], row["text"])
            if phrase.end_ms > end - start:
                raise ValueError("narration extends beyond its pinned local window")
            result.append(phrase)
        phrases = []
        for piece in sorted(set(result), key=lambda item: (item.start_ms, item.end_ms, item.text)):
            if phrases:
                prev = phrases[-1]
                if (0 <= piece.start_ms - prev.end_ms <= 400
                        and not prev.text.endswith((".", "!", "?"))
                        and len(prev.text) + len(piece.text) < 1000):
                    phrases[-1] = Observation("narration", prev.start_ms, piece.end_ms,
                                              prev.text + " " + piece.text)
                    continue
            phrases.append(piece)
        return phrases
