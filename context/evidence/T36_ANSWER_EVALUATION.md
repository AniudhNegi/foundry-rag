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

The version 2 control passed generated cases but abstained on all 29 original
cases. Version 3 restores partial keyword matching for ordinary questions.
Questions with an explicit trailing subject require a supported
quote per subject. The local control can quote multiple sources and can still
miss context or select a related line. The generated tests include complete
citations on 13 cases, two required abstentions, no access failures, and a
paraphrase that would fail an exact lexical match.

The final 29-case rerun returned authorized verbatim quotes on all 26
answerable cases and complete expected citations on 20. The mixed-source case
cited both required sources. All three negative cases abstained and no
unauthorized context was observed. The selector uses bounded evidence windows,
retrieval-term density and question-driven structural cues. It fails closed on
unsupported identifier questions. Six answerable cases still need citation
coordinate or retrieval improvements. Missing semantic review and incomplete
expected citation coverage block quality sign-off.

Version 4 improves complete citations from 20 to 22 of 26 by selecting
the ranked OCR region on the requested side of an image. It bounds the
candidate pool, prioritizes visual tracks for slide and frame questions,
and removes the metric answer term from retrieval and scoring. The original
run retained all 26 answerable responses, both mixed-case citations and all
three abstentions. No unauthorized context was observed. The generated
holdout and all 504 tests passed. A PDF table, two video frames and a
repository citation remain open.

## Five-modality semantic review

The offline rerun at candidate `9fb5f487` covered every expected citation
target in 23 of 23 in-scope answers, with three of three abstentions and zero
access blockers. The full historical suite covered 24 of 26 answerable citation
sets. All three video cases are deferred. Each of the 23 in-scope answer and
evidence fingerprints matched the preceding local benchmark.

Codex compared each returned quote and citation against its question and
reference. This diagnostic review rated 23 of 23 grounded in quoted source
text, 14 of 23 relevant, 9 of 23 correct with one ambiguous, and 9 of 23
complete. Eight passed all four dimensions. Several answers quoted a
heading, function signature or table header without giving the requested
value. One response gave the requested value but added an unrelated citation.
Another named multiple metrics without identifying which one met the question's
definition. The mixed-source answer cited both sources but omitted required
details from both.

The restricted per-case record binds the diagnostic ratings to fingerprints
from `extractive-access-v1`. It is an agent review. Formal human or hosted
provider adjudication remains open, and no diagnostic rating is submitted
as an authorized rubric verdict. T36 semantic acceptance remains open.

Version 5 keeps 23 of 23 current-scope citation sets, all three abstentions,
and zero access blockers. The historical suite still has 24 of 26 citation
sets. The local selector now quotes keyed table rows with their column labels
when present, selects bounded supporting spans, and cites nearby definitions
when a code body references a numeric constant. All quotes still pass the
existing authorization and provenance checks.

In the new fingerprint-bound Codex review, 17 of 23 answers passed all four
dimensions, up from 8 of 23. Groundedness was 23 of 23, relevance 21 of 23,
correctness 18 of 23 and completeness 17 of 23. Fourteen fingerprints changed.
The six remaining incomplete answers include missing PDF values or fields,
a text submission destination and a truncated spoken name. The mixed-source
answer still has that audio gap despite citing both sources. These results
describe the local extractive control. Formal adjudication and hosted model
validation remain open.

Version 6 completes the split spoken name and the mixed-source answer. It
selects the next short transcription span only for the same authorized
source version and adjacent audio interval, and cites each quote at its own
timestamp. Multi-source selection checks each question clause separately.
Three fingerprints changed from version 5, including two with changed quotes.

The new diagnostic review found 19 of 23 answers passed all four dimensions.
Groundedness was 23 of 23, relevance 21 of 23, correctness 20 of 23 and
completeness 19 of 23. Four remaining answers omit a PDF value or distinction,
a relationship endpoint, or a text submission destination. Citation coverage
remains 23 of 23 for the current scope and 24 of 26 for the historical suite.
All three abstentions passed, both required sources were cited in the
mixed-source case, and the rubric recorded zero access blockers.

The hosted prompt asks for all required evidence and abstention on partial
support. After the model responds, the API rechecks authorization for every
submitted chunk, including context the model did not cite. Version 3 changes
only the local evaluation control. Hosted semantic review remains open.
