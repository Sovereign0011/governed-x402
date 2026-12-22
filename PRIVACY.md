# Privacy design: what is hidden, what is revealed, trust assumptions

Governed x402 is agent-executed intents with spending limits. The agent
expresses an outcome, pay this exact amount for this resource, and the
execution details stay private until settlement.

## Hidden

- The agent's budget, per-payment cap, purpose, expiry, and remaining
  authority. Grants commit as salted hashes; receipts carry the
  commitment only. Selective disclosure proves one field to an auditor
  without revealing the rest (`governed_x402.confidential`, tested).
- Routing, counterparties, and intermediate steps. NEAR Intents solvers
  compete off the public path; the buyer sees one quote and one
  single-use deposit address, the seller sees exact delivery.
- The relationship between payments. Each payment uses a fresh
  single-use deposit address and its own idempotency key; grant terms
  never appear on chain, so payments cannot be clustered by authority.

## Revealed

- The deposit transfer on the origin chain and the delivery on the
  destination chain, amounts included. This layer does not shield
  on-chain amounts and does not claim to.
- The seller's price, asset, network, and pay-to address in the x402
  challenge, by design: the seller is offering a public price.
- Audit receipts to whoever the operator shares them with. Receipts are
  hash-chained and tamper-evident; sharing is the operator's choice.

## Trust assumptions

- Solvers and the NEAR Intents verifier settle or refund; a failed route
  refunds to the origin address. Solver trust is bounded by exact-output
  quotes: underpaying quotes are refused before any deposit.
- The facilitator confirms delivery before the resource runs and cannot
  divert funds; amount and pay-to are checked against the challenge.
- The operator key signs receipts (HMAC in the prototype, operator key
  in production). Grant enforcement is local and deterministic; no model
  sits in the approval decision.
- Unknown settlement state blocks new approvals until reconciled against
  the chain. Silence is never treated as success.

## Verified live

Dec 22, 2026, dry quotes against the real 1Click API, no funds moved:
pay 0.50763 USDC on Arbitrum, receive exactly 0.5 USDC on Base, 29s
estimate; pay 0.50817 USDT on BNB Chain, receive exactly 0.5 USDC on
Base, 39s estimate.
