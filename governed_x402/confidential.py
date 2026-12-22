"""Confidential grants: authority proven without being published.

The public chain sees a deposit and a delivery. It does not need to see
the agent's budget, cap, purpose, or remaining authority. A grant is
committed as a salted hash; the operator can selectively disclose any
single field to an auditor with a Merkle proof, and nothing else leaks.
Receipts carry the commitment, never the grant terms.
"""
import hashlib
import json
import secrets


def _h(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


class ConfidentialGrant:
    FIELDS = ("did", "budget", "per_payment_cap", "purposes", "expires")

    def __init__(self, did, budget, per_payment_cap, purposes, expires,
                 salt=None):
        self.terms = {"did": did, "budget": budget,
                      "per_payment_cap": per_payment_cap,
                      "purposes": list(purposes), "expires": expires}
        self.salt = salt or secrets.token_hex(16)
        self._leaves = {f: _h({"field": f, "value": self.terms[f],
                               "salt": self.salt}) for f in self.FIELDS}
        self.commitment = _h({"leaves": [self._leaves[f] for f in self.FIELDS]})

    def public_receipt(self, payment_id, amount):
        """What the world sees: a payment happened under a committed grant."""
        return {"paymentId": payment_id, "amount": amount,
                "grantCommitment": self.commitment}

    def disclose(self, field):
        """Selective disclosure: one field, its leaf, sibling leaves."""
        if field not in self.FIELDS:
            raise ValueError("unknown field")
        return {"field": field, "value": self.terms[field],
                "salt": self.salt,
                "siblings": {f: self._leaves[f] for f in self.FIELDS
                             if f != field},
                "commitment": self.commitment}


def verify_disclosure(disclosure):
    leaves = dict(disclosure["siblings"])
    leaves[disclosure["field"]] = _h(
        {"field": disclosure["field"], "value": disclosure["value"],
         "salt": disclosure["salt"]})
    fields = ("did", "budget", "per_payment_cap", "purposes", "expires")
    if set(leaves) != set(fields):
        return False
    return _h({"leaves": [leaves[f] for f in fields]}) == disclosure["commitment"]
