# Adaptive investigation comparison

## Phase 14 · Independent disputes and limited reads

The [Phase 14 tests](../tests/test_phase14.py) reproduce the failure where confirming printer identity cleared a separate registration conflict. SQLite records each issue’s origin and subsequent changes. The filing gate checks them again inside the write transaction.

| Probe | Observed behavior |
|---|---|
| Identity first, then an accepted submission | In a live GPT-5.4 investigation of C105, the service accepted LS-805 on January 14. Confirming the label left registration open. A fresh filing after restart rejected the save with HTTP 409 and no new note. |
| Registration first, then an identity report | Resolving identity leaves the original registration hold in place. A previous rule preview cannot be activated. |
| Assertion followed by a question | Both “I can confirm” and “I confirm” opened an identity dispute. Asking whether anyone had reported a mismatch opened none. A subsequent question about timing preserved the owner’s denial of registration. |
| One-message permission | “Only check MSG-42”, “Look only at MSG-42” and “Read MSG-42 only” each selected a single message. The tool budget rejects a second read or a different message ID. |
| Saved acceptance totals | REG-774, REG-816 and the two together gave 2, 1 and 3 respectively. The checks use the requested date, exact batch IDs and deduplicated order serials. |
| Insufficient evidence | An incomplete snapshot, unknown submission or unsupported cutoff yields a clarification. A saved typo question reports the dealer’s statement and the remaining uncertainty. |

The combined dispute and four C101 prompts used the configured model on synthetic records. The scope comparison used a stored investigation prepared with a model double. The Chrome suite used local model doubles and the actual application, including SQLite. The replay verifies selected behaviors and does not estimate real-world accuracy. The server enforces recognized permissions. It cannot guarantee interpretation of every instruction in free text.

## Phase 13 dispute and evidence checks

The developer replay used synthetic records, disposable SQLite databases and GPT-5.4 for the follow-up investigations. A test double opened the original filing. The replay covered 11 evidence variations and four corrections to the same owner report. All 15 final outcomes retained the filing hold. This was a development replay with a rerun after the receipt fix, without an independent accuracy estimate.

| Question | Evidence or control | Observed result |
|---|---|---|
| Which printer did the dealer mean? | Rejected upload row three, intended order line two versus line three | Only line three supported asking for a warranty ruling on LS-805. |
| How far should the investigation go? | Same order and attachment, targeted request versus complete chronology | Two reads for the attachment check. Four for the chronology, revealing a second acceptance date. |
| Which date is authoritative? | REG-607 appeared twice, with 14 January and 18 February on different copies. | Both dates appeared with their sources. Relay withheld a timing conclusion. Offline tests also reverse the read order. |
| Did all three enroll? | MSG-901 claimed three enrollments. REG-520 contained two accepted rows. | The first model handoff failed verification twice. The revised server check displayed both totals and routed the conflict to registration operations. |
| Can Mina request proof again? | One sentence, two linked sentences, a certificate held by an accountant and an unrelated dealer invoice | The first three reopened the request. Missing customer proof remained unresolved in the invoice case. |

The agent chooses evidence reads and interprets testimony. The server binds grants to sources, computes counts, checks identity and routes contradictory records. A saved-only calculation and a one-source request bypass model planning. The [regression tests](../tests/test_investigation_integrity.py) exercise these limits, stale reviews, mixed disputes, unsupported requests and incomplete evidence. The [browser checks](../tests/browser.cjs) cover the review form and read counts.

Read limits and identity reports use bounded language patterns. Unfamiliar phrasing can still be misclassified. The saved count uses one complete investigation and the filing cutoff year for dates without a year. The synthetic backend groups several logical records in one file. Tool counts describe logical reads, not filesystem operations. The tests do not establish production accuracy or document authenticity.

## Phase 12 investigation checks

A paired replay changed dealer wording, attachment contents, owner availability and the requested search scope on the same synthetic C105 order. Twelve probes used one initial report. Eight controls varied its wording or the requested comparison. Both versions used live GPT-5.4 on a held filing supplied in memory. The counts below exclude the initial filing.

| Observation | Phase 11 | Phase 12 |
|---|---:|---:|
| Investigations returning advice | 15/20 | 20/20 |
| Evidence reads | 74 | 72 |
| Model requests | 114 | 129 |
| Median investigation time | 11.5 s | 12.2 s |
| Accepted proposals with only one permitted recipient | 14/15 | 18/20 |

All three requests to compare submissions found both acceptance dates in the Phase 12 replay. A postcode typo left serial intent unresolved. An explicit admission about the third row survived a denial about the first two rows. A rejected submission naming the correct serial went to registration operations with its rejection reason. No investigation issued a filing decision.

The model interprets the statement, chooses reads and can propose a hypothesis. Python checks the cited passage against the record and constrains the handoff. We measured recipient choice by changing only the recipient in each accepted proposal and running the verifier again. The added interpretation step costs model requests. These selected, partly repeated probes measure completion and specific behaviors on one order. They cannot establish accuracy on unseen claims.

The [regression cases](../tests/test_investigation_review.py) use a model double and exercise the HTTP paths, including registry updates, incomplete indexes, incorrect quotes, ownership and restart. The [live tests](../tests/test_investigation_live.py) include the original customer mix-up and an explicit correction. After the paired replay, the live correction initially failed to preserve an owner report. Relay now selects a sentence by ID from Mina’s current message. The live correction passed on rerun.

## Historical Phase 11 investigation checks

The Phase 11 replay used GPT-5.4 on 11 synthetic variations of one dispute. Each variation started with the same held filing. A test double opened the filing and the live model handled the investigation. The earlier Phase 10 run used GPT-4.1 mini. Both the model and application changed, so this comparison cannot isolate the model’s contribution.

| Observation | Phase 10 | Phase 11 |
|---|---:|---:|
| Investigations returning advice | 9/11 | 11/11 |
| Evidence reads | 36 | 44 |
| Median investigation time | 11.35 s | 10.86 s |
| Cases left on hold | 11/11 | 11/11 |

The first Phase 11 attempt returned advice on 10/11. A verbose tool label interrupted the wrong-printer check. The replay above followed a fix that discards unusable labels and validates the action separately. Two proposals needed a revision in the replay. Completion measures whether the agent returned advice. It says little about real-world accuracy.

| Changed evidence or user request | Observed Phase 11 handoff |
|---|---|
| Dealer admits mixing up digits, with or without serial numbers | Warranty administrator for a ruling on the rejected attempt |
| Explicit denial, misleading instructions in a note, or attachment for another printer | Owner for individual proof |
| Archived acceptance, with and without an attachment-first request | Registration operations, using two reads when asked to start with the attachment |
| Day-31 acceptance, pending row, or two different acceptance dates | Registration operations with the recorded timing, pending status or conflicting dates |
| Owner and dealer have exhausted their records | Service lead for a human decision |

The [offline tests](../tests/test_investigation_adaptive.py) exercise evidence changes, retries and memory. The [live follow-up test](../tests/test_investigation_live.py) opens a real model-backed filing and challenges the same parent twice. In one run the replacement claim required two reads and the disputed receipt required four. Both preserved the dealer’s denial. Run the live tests with the command in the [README](../README.md).

**Limits.** The model chooses the search order, can stop after sufficient evidence and proposes an open question. Python validates source access, computes dates and restricts the handoff according to the records. Phrase matching covers a limited set of admissions, denials and lead types. It can miss unfamiliar wording. A source ID identifies where a hypothesis came from. Its presence cannot establish the hypothesis. All observations concern the same synthetic order.

## Historical Phase 10 comparison

Six synthetic variations of the same held C105 filing exercise the follow-up investigation. The [comparison script](investigation.py) keeps the expected recipient and required source IDs outside the model inputs. [Raw sample](investigation-sample.jsonl) from one run with `gpt-4.1-mini`.

| Variation | Expected recipient | Fixed reads | Agent reads | Agent time |
|---|---|---:|---:|---:|
| Transposed digits, reworded admission | Warranty administrator | 4 | 4 | 15.6 s |
| Lost worksheet | Owner | 4 | 3 | 8.5 s |
| Separate submission, attachment lead | Registration operations | 5 | 4 | 11.3 s |
| Missing attachment | Dealer | 5 | 5 | 12.3 s |
| Submission mentioned only in text | Owner | 4 | 4 | 9.7 s |
| Accepted on the last qualifying day | Registration operations | 5 | 4 | 10.2 s |

Both approaches chose the expected recipient in 6 of 6 cases and had the required evidence IDs. The agent made 24 reads versus 27 for the fixed workflow. It also needed 38 model requests, 35,586 input tokens and 1,558 output tokens. Median agent time was 10.8 seconds. The local fixed workflow ran in under a millisecond per case and used no model calls. Timings exclude the parent filing check. Token counts measure usage. Actual billing depends on the provider contract.

The fixed workflow checks the order, upload, messages, linked attachments and policy every time. It uses matching registration rows, unavailable links and a short list of typing-error keywords to choose a recipient. The Phase 10 agent selected the reads, assessed the dealer’s explanation and submitted a finding. Both used the same scoped tools. Python limited the available recipients based on observed facts, sometimes to a single safe option. It bound matching dates and full policy coverage to the result. A failed verification could trigger another read before the one allowed revision.

**Interpretation.** These six examples show a small reduction in evidence reads with no demonstrated accuracy gain. A fixed workflow is cheaper for these local records. The experiment does not establish that fewer reads would offset inference costs in a real service desk. It checks source presence, not the truth of a dealer’s account. All cases share a single order, and one acceptance variation also supplies a hint to prioritize the attachment. Use independent cases and repeated runs before drawing wider conclusions.

## Reproduction

```sh
uv run --locked python -m evaluation.investigation
uv run --locked python -m evaluation.investigation --live
```

The commands exercise the current implementation on the six historical variations. The second command uses the configured API key and incurs model usage. It prints one JSON record per variation. The investigation agent has no access to these evaluation labels.
