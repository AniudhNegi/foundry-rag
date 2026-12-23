# T36: Answer quality and access rubric

`extractive-access-v1` runs after generating the answer, with relevance labels
kept out of the index and answer path. The T34 local extractive answer runner
captures actual model-bound context separately from retrieved chunks and final
citations. The evaluate path fails closed if unauthorized or stale evidence
reaches the model context, even if the final output abstains. The independent
rubric also returns an explicit blocker when it is given such a trace.

Citation checks require the authorized exact evidence ID, source version,
coordinate and a quote present in that chunk. Coverage then compares only those
verified citations against the expected targets. Providing one source where
the answer requires two fails this check even if the other source was retrieved
or sent to the model. An answer to an expected abstention is a failure even if
its quote came from a genuine source.

The rubric separates these deterministic signals from semantic judgments.
An exact quote and a token-match to the reference do not prove correctness,
completeness, groundedness, or relevance. Answerable cases are marked
`needs_review` unless a trusted human/provider review against the exact
fingerprint is supplied. A review cannot clear an access, citation, or
abstention failure. This code does not invoke any external evaluator.
Production Foundry evaluator validation and human semantic sign-off are open.

`scripts/t36_local_answer_eval.py` runs the private dataset on the Mac with the
same trusted compiled helpers and local Git isolation as T34. It creates an
optional-workflow report only at a new private output path outside the checkout
(0600); no questions, quotes or answer keys appear in the report. Public tests
cover correct union of two sources, unauthorized model context despite
abstention, wrong source versions/coordinates, invented quotes, and bound
reviews. The measured local extractive control is not a production answer
model or a release sign-off.

## Observed local baseline

All 29 cases ran on the Mac with one baseline state and 28 updated. No
unauthorized retrieval or model context was observed in this run. Every
answerable-case citation was a verifiable quote, but complete expected target
coverage was not universal. The mixed-source case lacked one of its required
source citations and one expected abstention was missed. These local-control
failures are retained as quality findings rather than relabeled as passes.
No hosted or human semantic verdict was inferred. All 264 local tests passed.

## Candidate follow-up

The version 2 local control requires lexical support for each conjunction
clause and can return multiple distinct verbatim citations. This is a strict
diagnostic that may abstain on paraphrases or merge/split clauses incorrectly.
The generated public holdout tests assert 13 of 13 complete citation targets
by case, including the mixed-source case, two of two abstentions, and zero
access failures. The hosted prompt now asks for all required evidence and
abstention on partial support. After the model responds, the API rechecks
authorization for every submitted chunk, including context the model did not
cite. The original private benchmark and hosted semantic review remain open.
