# T18 local publication and replay

The publisher writes deterministic IDs through an injected index, checks every result and then verifies observed IDs against the full version manifest. It requests a compare-and-swap activation only after verification. The publication adapter must recheck authorization, expected revision and the target's current eligibility atomically. Retrieval must use that authoritative pointer, not whichever Search records are visible. Failed or late jobs must not change it.

Synthetic tests fail an individual write, preserve the old pointer, and repair the missing rows on replay. They also reject embedding dimension mismatch and denied publication. Live Foundry embedding, Search per-document results, consistency timing and durable Cosmos compare-and-swap are still pending; the ports do not claim to provide those guarantees by themselves.
