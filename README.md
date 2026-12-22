# Relay · Warranty claim review

**Which claims can Relay close, and which ones need a human decision?**

You’re **Mina**, service lead at Larkspur, a fictional label printer manufacturer. Relay reviews 15 claims, checks whether customers requested service in time and investigates conflicting records. Closing a filing review never authorizes a repair.

The team’s original rule (**v1**) allows 12 months from purchase. It misses bulletin **B-17**, which gives X200 printers 24 months from purchase if registered on days 0–30 inclusive. Saving one decision leaves the team rule unchanged.

[One-page product brief](output/pdf/Relay-product-brief.pdf) · [Illustrated manual](output/pdf/Relay-architecture.pdf)

**Contents** · [Setup](#setup) · [Main capabilities](#main-capabilities) · [System architecture](#system-architecture) · [Edge cases](#edge-cases) · [Future work](#future-work) · [Performance](#performance) · [Tests](#tests)

## Setup

From the repository root, set up Python 3.12 with [uv](https://docs.astral.sh/uv/).

```sh
uv sync --locked
```

**Live agent.** Copy [.env.example](.env.example) to `.env` and set `OPENAI_API_KEY`. The default model is `gpt-5.4`. Prompts and evidence go to OpenAI and use API credits. Use synthetic data only.

```sh
uv run --locked python -m relay.demo
```

Open [Relay](http://127.0.0.1:8041). Each launch starts fresh. **New chat** keeps decisions and rules. **Reset demo** clears the workspace after confirmation. To resume later, use the `--resume` command printed at startup.

**Without a key.** Open the [recorded walkthrough](examples/recorded-walkthrough.html) locally or run `uv run --locked python -m relay` to compare three rules on 12 historical claims.

## Main capabilities

| Your task | What to try | What to look for |
|---|---|---|
| Delegate the queue | “Resolve what you can and show me what needs my attention.” | Open **Claims** to inspect routine closures and exceptions. |
| Investigate one claim | “Why was C101 denied?” → **View investigation** | Follow the plan, tools, evidence and verified deadline. |
| Close one review | **Save recommendation** | Your decision applies only to that claim. |
| Change the team rule | **Propose team rule** → **Preview impact** | Inspect new errors before approval. **Recheck all claims** preserves saved human decisions. |
| Reconcile records | **View sources** → check the serial and acceptance date | You authorize a simulated registry correction. Relay verifies the update before closing. |
| Check policy or memory | “Does day 30 qualify?” or “Did we resolve C105?” | Inspect the cited policy or saved decision in **Run history**. |

## System architecture

[FastAPI](relay/web/app.py) routes requests to [queue planning](relay/agent/delegation.py), [policy lookup](relay/agent/knowledge.py), [decision history](relay/web/claims.py) or an investigation. [SQLite](relay/store.py) retains decisions and approvals across chats.

In the **single-claim investigation** below, GPT-5.4 chooses each tool based on earlier results. Python enforces scope, computes deadlines and [verifies the answer](relay/agent/verify.py).

[![Single-claim investigation using the Python harness, model, evidence tools and verifier](docs/relay-system.svg)](docs/relay-system.svg)

[Full-size diagram](docs/relay-system.svg) · [Filing checks](relay/agent/run.py) · [Evidence search](relay/investigation/run.py) · [Registry correction](relay/agent/reconcile.py) · [Rule approval](relay/review/workflow.py)

## Edge cases

The [rule replay](relay/review/replay.py) tests 12 historical claims (C101–C112) against a fixed snapshot. Three more claims (C201–C203) stay outside the replay.

| Case | What makes it difficult | How Relay handles it |
|---|---|---|
| **C101** · Disputed denial | The owner filed after 14 months. The original rule allows 12. | Registration on day 12 qualifies for B-17. Mina can close this review while v1 remains active. |
| **C102 and C104** · Registration cutoff | Both owners registered about a month after purchase. | Day 30 qualifies for 24 months. Day 31 leaves the standard 12 months. |
| **C103 and C107** · Filing deadline | Both printers qualify for 24 months under v2. | C103 was filed on the final day and qualifies. C107 was filed one day late. |
| **C104 and C105** · Misleading replay score | Extending every X200 improves the score from 9/12 to 10/12. | [Two new errors](output/approval-browser/blocked.png) block approval. Restoring the registration condition yields 12/12. |
| **C105** · Missing registry entry | The replay has no registration. A later investigation finds a dated acceptance for the exact serial. | With Mina’s approval, Relay requests a simulated correction, verifies the updated record and closes the filing. The original replay stays intact. |
| **C203** · Registry outage | The filing falls between the two possible deadlines. Registration status is unknown. | Relay leaves the review open and requests dated proof or a retry. |

## Future work

- **Conversation quality.** Test compound questions and follow-ups with service leads. Measure how often they need to rephrase.
- **Independent verification.** Check deadlines against expert-labeled examples to catch errors shared by the calculator and verifier.
- **Registry integration.** Replace the simulator with an authenticated service. Track pending corrections and handle delayed or duplicate replies.

## Performance

One GPT-5.4 rehearsal recorded **25 runs and 56 tool calls**. Median server time was **4.8 s** across 20 runs using tools. C105 took three runs, excluding human review.

| Filing check | Evidence search | Correction and recheck |
|---:|---:|---:|
| 10.4 s | 11.3 s | 12.0 s |

Compound questions can require rephrasing. Production latency and accuracy remain unmeasured. [Earlier evaluations](evaluation/README.md)

## Tests

**Offline.** Run `uv run --locked python -m pytest -q` for filing, delegation, evidence, memory, reconciliation and approval checks.

**Live.** This optional [C105 test](tests/test_investigation_live.py) uses API credits to check three different evidence histories.

```sh
RELAY_LIVE=openai uv run --locked python -m pytest -q tests/test_investigation_live.py::test_live_dispute
```
