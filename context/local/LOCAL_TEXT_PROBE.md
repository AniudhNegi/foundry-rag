# Local exact-line citations

Run the note probe on an explicitly selected local UTF-8 file:

```sh
PYTHONPATH=src python3 -m foundry_rag.text_probe /path/to/note.txt --match 'Station:'
```

The local command scans bounded text chunks for a case-insensitive literal
marker. One matching physical line yields a verbatim quote, a one-based
inclusive line range and an evidence ID. Blank lines and CRLF are counted.
Missing, repeated or denied evidence yields abstention and a nonzero exit.
The answer and preview paths recheck the selected source version and policy.
No client-supplied preview path or model call is involved.

This is an offline exact-line check, not natural-language or vector search.
It checks one locally selected note at a time. Production callers must use
server-authorized sources and immutable versions rather than local paths.
Do not commit private notes, benchmark labels or probe output.
