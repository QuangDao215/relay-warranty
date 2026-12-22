# Relay rehearsal results

Mina leads service at Larkspur Label Systems, a fictional maker of X100 and X200 warehouse label printers. She investigates disputes and approves the automatic rule used to check whether customers filed on time.

**Repair request C101.** An X200 printer stops pulling labels through properly. Its owner asks for a warranty repair 14 months after purchase. The original software rule (v1) allows only 12 months, so staff say the warranty expired two months ago. The owner registered right away and asks for a second look.

Larkspur’s registration policy (bulletin B-17) gives X200 owners two years from purchase if they register within 30 days. This customer registered on day 12. The request came with ten months left.

**The test.** Mina saved a note for that case, then separately approved a corrected rule (v2) for future checks. Relay recorded her approval as CH-01. The rehearsal used 12 synthetic cases to compare drafts and three more (C201–C203) to check the approved rule in separate chats. Neither approval nor testing rewrote the original denial.

Both live walkthroughs used gpt-4.1-mini. Each started with a clean database and the original rule. The first began with the case number and included a server restart after approval. The second began without a case number, which Relay requested before opening the record.

## Ten-minute demonstration

| Time | Action | Evidence |
|---|---|---|
| 0–3 min | Ask why C101 was denied. Open a tool call and save the finding as a case note. | [C101](case.png) was filed after the automatic v1 deadline. B-17 and registration on day 12 support the longer term. Staff can use the note to reconsider this denial. |
| 3–6 min | Propose 24 months for every X200. Compare day 30 with day 31. Test the suggested revision. | The broad draft creates errors on C104 and C105. The [revised draft](ready.png) corrects three decisions and extends two other deadlines. |
| 6–8 min | Approve the tested rule and start separate chats for C201 and C202. | [C201’s trace](detail-C201.png) shows the same facts under both versions and a link to approval record CH-01. [C202](C202.png) misses the cutoff. |
| 8–10 min | Check C203, then open Run history and return to C101. | [C203](review-retry.png) asks for dated proof. The [history drawer](history.png) shows a needs-review outcome. The saved investigation still shows the original denial and the rule used at the time. |

## Recorded investigations

Each run is one attempt to answer a question. The table shows server time in seconds for each investigation. It excludes draft interpretation, testing against past claims, browser interaction and presentation time.

| Claim | Rule | Run 1 | Run 2 | Calls each | Observed outcome in both |
|---|---|---:|---:|---:|---|
| C101 | v1 | 10.466 | 9.090 | 6 | The automatic deadline was 10 Apr 2026. The extension moved it to 10 Apr 2027, making the filing timely. |
| C201 | v2 | 9.154 | 9.053 | 6 | Registered on day 20. Within term through 15 Jun 2027. |
| C202 | v2 | 8.335 | 8.686 | 6 | Registered on day 35. Outside term after 15 Jun 2026. |
| C203 | v2 | 10.669 | 9.828 | 7 | Registry unavailable. Needs review. Deadline unknown. |

All eight investigations passed the evidence checks. Six produced a verified filing decision and two required human review. Across 50 tool calls there were no tool errors or verifier revisions. A registry outage is a valid observation. The second walkthrough also has a zero-tool clarification. A separate [C203 retry](retry-filter.png) after restart took 11.789 seconds and seven calls, retained the previous attempt and again required evidence.

**Regression results** came from the fixed 12 historical claims. The original rule matched 9, the broad proposal matched 10, and the approved revision matched all 12. The three cases reserved for verification did not count toward these scores.

**Failure checks** used the [scripted browser suite](../../tests/browser.cjs) with real local tools and a temporary database. It interrupted a lookup, timed out after a completed tool, injected a bad deadline, failed a save before writing, and dropped acknowledgements after saving and activating. It also checked keyboard focus, reload and [narrow-screen history](history-phone.png). These browser checks and the small live sample do not establish human usability or accuracy on new customer data.
