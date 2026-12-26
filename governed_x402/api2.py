"""API 2 — the agent API layer of SOVERYN ARCH.

API 1 is the bank side: ledger, pockets, settlement routes.
API 2 is the agent side: identity, scoped grants that only narrow,
propose/check/approve, signed receipts, hash-chained audit.

API 2 never holds funds and never settles money. Settlement stays
underneath it, in API 1. Local prototype, standard library only.
Demo HMAC receipts; production signing is the operator's key.
"""
import hashlib
import hmac
import json
import threading
import time
import uuid

TOLL_RATE = 0.015  # 1.5% strict per billable event, recorded, never collected here
DAO_GATE = 100_000  # releases at or above this need collective approval


class Denied(Exception):
    pass


def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


class API2:
    def __init__(self, operator_key: bytes):
        self._key = operator_key
        self.agents = {}       # did -> {name, killed}
        self.grants = {}       # grant_id -> grant
        self.proposals = {}    # proposal_id -> proposal
        self.audit = []        # hash-chained entries
        self.toll_ledger = []  # recorded tolls, never collected in API 2
        # One lock around every state change. Check-and-reserve in
        # approve() must be atomic: fifty concurrent requests against
        # one allowance must not all read the same untouched budget
        # and all run while only a few settle. Reserve before
        # delivery, under the lock, or the cap is a suggestion.
        self._lock = threading.RLock()

    # ---------- audit ----------
    def _log(self, event, data):
        prev = self.audit[-1]["hash"] if self.audit else "0" * 64
        entry = {"seq": len(self.audit), "ts": time.time(), "event": event,
                 "data": data, "prev": prev}
        entry["hash"] = hashlib.sha256(_canon(entry)).hexdigest()
        self.audit.append(entry)
        return entry

    def verify_audit(self):
        prev = "0" * 64
        for e in self.audit:
            body = {k: e[k] for k in ("seq", "ts", "event", "data", "prev")}
            if e["prev"] != prev:
                return False
            if hashlib.sha256(_canon(body)).hexdigest() != e["hash"]:
                return False
            prev = e["hash"]
        return True

    def _receipt(self, payload):
        sig = hmac.new(self._key, _canon(payload), hashlib.sha256).hexdigest()
        return {**payload, "sig": sig}

    def verify_receipt(self, receipt):
        payload = {k: v for k, v in receipt.items() if k != "sig"}
        expect = hmac.new(self._key, _canon(payload), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expect, receipt.get("sig", ""))

    # ---------- identity ----------
    def _register_agent_locked(self, did, name):
        if not did.startswith("did:"):
            raise Denied("agent identity must be a DID")
        if did in self.agents:
            raise Denied("agent already registered")
        self.agents[did] = {"name": name, "killed": False}
        self._log("agent.registered", {"did": did, "name": name})
        return self._receipt({"type": "agent", "did": did, "name": name})

    def _kill_agent_locked(self, did):
        self._agent(did)["killed"] = True
        self._log("agent.killed", {"did": did})

    def _agent(self, did):
        if did not in self.agents:
            raise Denied("unknown agent")
        return self.agents[did]

    # ---------- grants: authority only narrows ----------
    def _issue_grant_locked(self, did, budget, per_action_cap, purposes, ttl_seconds,
                    parent_grant_id=None):
        agent = self._agent(did)
        if agent["killed"]:
            raise Denied("agent is killed")
        if budget <= 0 or per_action_cap <= 0 or per_action_cap > budget:
            raise Denied("invalid budget or cap")
        if not purposes:
            raise Denied("grant must name at least one purpose")
        if parent_grant_id is not None:
            parent = self.grants.get(parent_grant_id)
            if parent is None:
                raise Denied("unknown parent grant")
            # A child grant may only narrow its parent, never widen it.
            if budget > parent["budget"] - parent["spent"]:
                raise Denied("child budget exceeds parent remainder")
            if per_action_cap > parent["per_action_cap"]:
                raise Denied("child cap exceeds parent cap")
            if not set(purposes) <= set(parent["purposes"]):
                raise Denied("child purposes exceed parent purposes")
            if time.time() + ttl_seconds > parent["expires"]:
                raise Denied("child expiry exceeds parent expiry")
        gid = "grant_" + uuid.uuid4().hex[:16]
        self.grants[gid] = {
            "id": gid, "did": did, "budget": budget, "spent": 0.0,
            "per_action_cap": per_action_cap, "purposes": list(purposes),
            "expires": time.time() + ttl_seconds, "parent": parent_grant_id,
            "revoked": False,
        }
        self._log("grant.issued", {"grant": gid, "did": did, "budget": budget,
                                   "cap": per_action_cap, "purposes": list(purposes)})
        return gid

    def _revoke_grant_locked(self, grant_id):
        g = self.grants.get(grant_id)
        if g is None:
            raise Denied("unknown grant")
        g["revoked"] = True
        self._log("grant.revoked", {"grant": grant_id})

    # ---------- propose / check / approve ----------
    def _propose_locked(self, grant_id, amount, purpose, idempotency_key):
        g = self.grants.get(grant_id)
        if g is None:
            raise Denied("unknown grant")
        # Duplicate refusal: same key returns the same proposal, never a second one.
        for p in self.proposals.values():
            if p["idempotency_key"] == idempotency_key:
                return p["id"]
        pid = "prop_" + uuid.uuid4().hex[:16]
        self.proposals[pid] = {
            "id": pid, "grant": grant_id, "did": g["did"], "amount": amount,
            "purpose": purpose, "idempotency_key": idempotency_key,
            "state": "proposed",  # proposed -> approved -> settled | unknown | denied
        }
        self._log("action.proposed", {"proposal": pid, "amount": amount,
                                      "purpose": purpose})
        return pid

    def check(self, proposal_id):
        """The gate. Returns (ok, reason). No LLM in this decision."""
        p = self.proposals.get(proposal_id)
        if p is None:
            return False, "unknown proposal"
        g = self.grants[p["grant"]]
        agent = self.agents[p["did"]]
        if agent["killed"]:
            return False, "agent killed"
        if g["revoked"]:
            return False, "grant revoked"
        if time.time() > g["expires"]:
            return False, "grant expired"
        if p["purpose"] not in g["purposes"]:
            return False, "purpose not in grant"
        if p["amount"] <= 0:
            return False, "amount must be positive"
        if p["amount"] > g["per_action_cap"]:
            return False, "amount exceeds per-action cap"
        if g["spent"] + p["amount"] > g["budget"]:
            return False, "amount exceeds remaining budget"
        # Unknown state blocks re-sends: an unresolved proposal on this
        # grant stops new approvals until it is reconciled.
        for other in self.proposals.values():
            if (other["grant"] == p["grant"] and other["id"] != p["id"]
                    and other["state"] == "unknown"):
                return False, "unresolved unknown-state proposal blocks approval"
        return True, "within grant"

    def _approve_locked(self, proposal_id, approver, collective=False):
        p = self.proposals.get(proposal_id)
        if p is None:
            raise Denied("unknown proposal")
        if p["state"] != "proposed":
            raise Denied(f"proposal is {p['state']}, not proposed")
        ok, reason = self.check(proposal_id)
        if not ok:
            p["state"] = "denied"
            self._log("action.denied", {"proposal": proposal_id, "reason": reason})
            raise Denied(reason)
        if p["amount"] >= DAO_GATE and not collective:
            raise Denied("amount at or above 100000 needs collective approval")
        g = self.grants[p["grant"]]
        g["spent"] += p["amount"]
        p["state"] = "approved"
        toll = round(p["amount"] * TOLL_RATE, 6)
        self.toll_ledger.append({"proposal": proposal_id, "amount": p["amount"],
                                 "toll": toll, "collected": False})
        self._log("action.approved", {"proposal": proposal_id, "approver": approver,
                                      "amount": p["amount"], "toll_recorded": toll})
        return self._receipt({"type": "approval", "proposal": proposal_id,
                              "did": p["did"], "amount": p["amount"],
                              "purpose": p["purpose"], "approver": approver,
                              "toll_recorded": toll})

    def _mark_unknown_locked(self, proposal_id):
        """Settlement outcome not confirmed. Blocks further approvals."""
        p = self.proposals[proposal_id]
        p["state"] = "unknown"
        self._log("action.unknown", {"proposal": proposal_id})

    def _reconcile_locked(self, proposal_id, settled: bool):
        """External anchor resolves an unknown. Refund budget if not settled."""
        p = self.proposals[proposal_id]
        if p["state"] != "unknown":
            raise Denied("only unknown proposals reconcile")
        if settled:
            p["state"] = "settled"
        else:
            p["state"] = "denied"
            self.grants[p["grant"]]["spent"] -= p["amount"]
        self._log("action.reconciled", {"proposal": proposal_id, "settled": settled})
        return p["state"]

    # ---------- locked public surface ----------
    # Every state change runs under one lock so check-and-reserve is
    # atomic under concurrency. Reads (check, verify_*) stay lock-free
    # snapshots; approve re-checks inside the lock before reserving.
    def register_agent(self, did, name):
        with self._lock:
            return self._register_agent_locked(did, name)

    def kill_agent(self, did):
        with self._lock:
            return self._kill_agent_locked(did)

    def issue_grant(self, did, budget, per_action_cap, purposes, ttl_seconds,
                    parent_grant_id=None):
        with self._lock:
            return self._issue_grant_locked(did, budget, per_action_cap,
                                            purposes, ttl_seconds,
                                            parent_grant_id)

    def revoke_grant(self, grant_id):
        with self._lock:
            return self._revoke_grant_locked(grant_id)

    def propose(self, grant_id, amount, purpose, idempotency_key):
        with self._lock:
            return self._propose_locked(grant_id, amount, purpose,
                                        idempotency_key)

    def approve(self, proposal_id, approver, collective=False):
        with self._lock:
            return self._approve_locked(proposal_id, approver, collective)

    def mark_unknown(self, proposal_id):
        with self._lock:
            return self._mark_unknown_locked(proposal_id)

    def reconcile(self, proposal_id, settled: bool):
        with self._lock:
            return self._reconcile_locked(proposal_id, settled)
