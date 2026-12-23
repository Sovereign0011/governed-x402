# Governed x402

Cross-chain agent payments under scoped authority. Your agent can now pay
from any chain it holds through the x402 near-intents method. This package
decides whether it was allowed to, and proves it after.

The payment rails move money. Nothing in the x402 lane governs the spender:
per-agent budgets, per-payment caps, purpose-locked grants that only narrow,
owner or collective approval above a threshold, unknown settlement state
blocking new approvals until reconciled against the chain, idempotency that
survives retries, and hash-chained audit receipts a third party can verify
offline. That is this package, self-hosted, no vendor lock, standard
library only.

## Run the demo

    python3 demo.py

Mock transport, no network, no funds. An agent holding USDC on Arbitrum
buys an API call priced in USDC on Base under a $5 grant with a $1
per-payment cap. An over-cap spend is refused before any deposit exists.

## Pieces

- `governed_x402.x402_near` — seller challenge (PAYMENT-REQUIRED),
  NEAR Intents 1Click exact-output quote, single-use deposit address,
  facilitator verify/settle/serve. Delivery is confirmed before the paid
  resource runs. Dry quotes are unpayable, underpaying quotes refused,
  duplicates refused.
- `governed_x402.api2` — agent identity (DID), grants that only narrow,
  propose/check/approve with no model in the decision, signed receipts,
  hash-chained audit, 1.5% toll recorded per billable event.
- `governed_x402.governor` — the join. Grant approval first, deposit
  second, resource only after confirmed delivery. Pending settlement marks
  the proposal unknown and blocks the grant until reconciled. Refunded
  delivery returns the budget.

## Tests

    python3 tests/test_x402_near.py   # 25 checks
    python3 tests/test_api2.py        # 31 checks
    python3 tests/test_governor.py    # 7 checks
    python3 tests/test_confidential.py # 7 checks

70 checks, run twice, zero errors.

## Confidential authority

The chain sees a deposit and a delivery. It does not see the agent's
budget, cap, purpose, or remaining authority. Grants commit as salted
hashes; receipts carry the commitment only; an auditor gets selective
disclosure of one field with a proof, and nothing else leaks.
`governed_x402.confidential` implements it, tested.

## Status and limits

Prototype implementing the Dec 16, 2026 merged x402 near-intents upfront
method shape ahead of the official SDK. Recheck wire fields against the
merged specification before real money. This code never holds funds and
never signs; the operator wallet signs the deposit and solvers deliver.
NEAR Intents has no testnet, so first live use starts tiny with caps on.
Demo receipts use HMAC; production signing is the operator's key.

Live dry quote verified Dec 22, 2026 against the real 1Click API:
pay 0.50763 USDC on Arbitrum, receive exactly 0.5 USDC on Base,
29 second estimate, no deposit address on a dry quote, no funds moved.

## License and commercial use

Open core under Apache 2.0: this repository is the proof and the
doorway. Attribution notices (LICENSE, NOTICE) must be kept in any
redistribution, and the names Governed x402, SOVERYN ARCH, and MAI CRIB
are not licensed as trademarks or endorsement. The earning layer —
hosted facilitator operation, production signing and persistence,
conformance certification, settlement operations, support, and future
versions beyond the published open core — is commercial, behind a
written agreement. See COMMERCIAL.md and PRICING.md. Built by
Johnathon Lewis Vasquez-Berg, SOVERYN ARCH, Tomball, Texas.
