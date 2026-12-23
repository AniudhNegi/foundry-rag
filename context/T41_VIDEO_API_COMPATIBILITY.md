# T41 Video Indexer ARM API compatibility

During the bounded synthetic staging run at frozen source `a3e2f6a`,
PDF/text/audio/image sources reached Ready, while the video source stayed
queued with a redacted `provider_rejected` failure and no active publication.
A read-only exact-version check established that the video upload intent
checkpoint existed but no provider video receipt was present. The worker
records the create-only intent before token acquisition and upload, so this
does not establish whether a provider accepted any video.

The deployed token adapter used `2024-04-01`. The registered Video Indexer
account API versions did not advertise that stable version (only
`2024-04-01-preview`), while `2025-04-01` is advertised and documented for
[Generate Access Token](https://learn.microsoft.com/en-us/rest/api/videoindexer/generate/access-token?view=rest-videoindexer-2025-04-01).
The account template already uses `2025-04-01`. This correction pins the token
request and provider provenance to that stable revision. The actual earlier
HTTP status/body was not captured; this is a confirmed API mismatch, not a
claim that the provider returned any particular status or accepted a video.

The source/checkpoint identity and create-only intent behavior are unchanged.
An existing intent without a receipt still blocks a repeat upload or token
request; investigate the exact provider record through authorized read-only
access before considering any separately approved recovery. Tests with mock
provider responses do not establish live video ingestion or staging sign-off.
