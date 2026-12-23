# T33: Video evidence on the source timeline

- Bounded video windows keep scene, keyframe OCR and narration distinct. Absolute
  source offsets are computed from validated window-relative offsets. The visual
  citation identifies its actual decoded frame, not the requested seek time.
  A narrator citation has an interval but never a frame. Track identity and frame
  survive Search serialization, the answer API and the protected citation preview.
- The two extractor tracks checkpoint independently on source bytes, version,
  policy, processing settings and window. Create-only, version-pinned Blob
  checkpoints remain an available adapter; this change does not deploy it.
  The restart test exits a child worker after persisting completed tracks, then
  verifies its replacement skips those tracks and produces the same evidence.
- The opt-in Apple AVFoundation/Vision frame extractor and already-installed
  SpeechAnalyzer model work offline. Neither copies data to a hosted API.
  Repeated single-frame OCR never claims a text label persisted beyond its frame.
  Compatible macOS SDK and installed en-US SpeechTranscriber assets are required.
- On the Mac, the manifest-pinned video produced both expected visual frame
  checks in the labeled windows (including a pixel-level highlight check) and
  the expected narrated answer in its labeled window. The local benchmark file,
  exact benchmark answers, raw transcripts and frame images are not committed.
  Public tests use generated fixtures and egress-free adapters.
- Scope: verified local extraction, recovery and synthetic retrieval/citations.
  The web preview shows quoted evidence and the exact frame or narration time,
  not playable video. No hosted video worker, Azure Video Indexer, Azure
  deployment or live end-to-end retrieval has been validated. The full
  state-aware benchmark evaluation is T34.
