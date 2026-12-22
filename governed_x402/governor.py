"""Governed x402: authority checked before payment, proof after.

Wraps an x402 near-intents payment in a scoped grant. The grant decides
whether the agent may spend at all: budget, per-payment cap, purpose,
expiry, kill switch, and unknown-state blocking. The facilitator then
confirms cross-chain delivery before the paid resource runs. Every step
lands in hash-chained audit logs with signed receipts.

This layer never holds funds and never signs. The operator's wallet
signs the deposit; solvers deliver; this code governs and proves.
"""
from .api2 import API2, Denied
from .x402_near import Facilitator


class Governor:
    def __init__(self, operator_key: bytes, facilitator: Facilitator):
        self.api2 = API2(operator_key)
        self.facilitator = facilitator
        self._proposal_by_payment = {}

    def register_agent(self, did, name):
        return self.api2.register_agent(did, name)

    def issue_grant(self, did, budget, per_payment_cap, purposes,
                    ttl_seconds, parent_grant_id=None):
        return self.api2.issue_grant(did, budget, per_payment_cap, purposes,
                                     ttl_seconds, parent_grant_id)

    def authorize(self, grant_id, amount_usd, purpose, idempotency_key,
                  approver="operator", collective=False):
        """Propose and approve one spend. Denied raises before any deposit."""
        pid = self.api2.propose(grant_id, amount_usd, purpose, idempotency_key)
        if self.api2.proposals[pid]["state"] == "approved":
            return pid, None  # idempotent replay: same proposal, no second spend
        receipt = self.api2.approve(pid, approver, collective=collective)
        return pid, receipt

    def serve_paid(self, proposal_id, challenge, payment, handler):
        """Run handler only after grant approval AND confirmed delivery.

        Pending or unknown settlement marks the proposal unknown, which
        blocks every new approval on the grant until reconciled against
        the chain. Refunded or failed delivery returns the budget.
        """
        proposal = self.api2.proposals.get(proposal_id)
        if proposal is None:
            raise Denied("unknown proposal")
        if proposal["state"] != "approved":
            raise Denied("proposal is %s, not approved" % proposal["state"])
        self._proposal_by_payment[payment.id] = proposal_id
        result = self.facilitator.serve(challenge, payment, handler)
        if result["status"] == 200:
            proposal["state"] = "settled"
            self.api2._log("payment.settled",
                           {"proposal": proposal_id, "payment": payment.id})
            result["approval_proposal"] = proposal_id
            return result
        reason = result.get("reason", "")
        if reason in ("refunded", "failed", "incomplete_deposit"):
            self.api2.mark_unknown(proposal_id)
            self.api2.reconcile(proposal_id, settled=False)
            result["budget_returned"] = True
            return result
        # Pending or unverifiable: unknown blocks the grant until reconciled.
        self.api2.mark_unknown(proposal_id)
        result["unknown_blocks_grant"] = True
        return result

    def reconcile(self, proposal_id, settled):
        return self.api2.reconcile(proposal_id, settled)

    def verify_all(self):
        return self.api2.verify_audit() and self.facilitator.audit.verify()
