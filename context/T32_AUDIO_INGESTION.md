# T32 audio ingestion and playback

Local engineering acceptance, no Azure Speech call or audio upload.

- Audio is restricted to bounded mono 16 kHz PCM WAV. Segments are capped
  at 12 seconds, and local phrase positions compound with the segment's
  source offset. The last partial sample window remains bounded by the
  immutable source. Text, per-source evidence and total audio preview
  sizes are limited before publication.
- A checkpoint key binds tenant/source, policy, exact bytes, segment
  window and transcription version. The private Blob adapter uses
  create-only writes and reads an exact Blob version with ETag and digest.
  Retries skip a completed segment; a concurrent first-writer result is
  authoritative only after its original window and key are validated.
- The optional explicitly configured Azure Speech fast transcription
  client uses Entra authentication and bounded multipart WAV requests.
  Its wire shape and relative phrase timestamps were tested through a
  mock transport, not against a hosted provider.
- The query API provides only a same-origin, per-citation audio path after
  checking access to the active source. A second authorized request returns
  the exact bounded PCM clip as WAV; revocation during a preview suppresses
  it. The browser displays an audio player and source timestamps.

Generated local acceptance returns **Copper Lantern**, opens the exact
playable samples, and demonstrates segment retry with no duplicate chunks.
The actual local H017 fixture was digest-verified and its requested window
was checked sample-for-sample (0 to 4.481 s, milliseconds rounded outward).
That verifies the clip, not recognition of the actual recording. Live
Speech accuracy, host credentials, and browser deployment remain separate
release gates.
