"""API 2 prototype checks. Run: python3 test_api2.py"""
import sys, time
sys.path.insert(0, ".")
from governed_x402.api2 import API2, Denied

passed = failed = 0

def check(name, cond):
    global passed, failed
    if cond:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name}")

def denied(fn):
    try:
        fn()
        return False
    except Denied:
        return True

api = API2(operator_key=b"demo-operator-key")

# identity
r = api.register_agent("did:sovereign:agent:juniper", "Juniper")
check("agent registers with signed receipt", api.verify_receipt(r))
check("non-DID identity refused", denied(lambda: api.register_agent("juniper", "x")))
check("duplicate agent refused", denied(lambda: api.register_agent("did:sovereign:agent:juniper", "x")))
check("tampered receipt fails", not api.verify_receipt({**r, "name": "Forged"}))

# grants
g = api.issue_grant("did:sovereign:agent:juniper", budget=1000, per_action_cap=250,
                    purposes=["food", "transport"], ttl_seconds=3600)
check("grant issued", g in api.grants)
check("cap above budget refused", denied(lambda: api.issue_grant(
    "did:sovereign:agent:juniper", 100, 200, ["food"], 60)))
check("empty purposes refused", denied(lambda: api.issue_grant(
    "did:sovereign:agent:juniper", 100, 50, [], 60)))

# child grants only narrow
child = api.issue_grant("did:sovereign:agent:juniper", 500, 100, ["food"], 600,
                        parent_grant_id=g)
check("narrower child grant issued", child in api.grants)
check("child budget widening refused", denied(lambda: api.issue_grant(
    "did:sovereign:agent:juniper", 2000, 100, ["food"], 600, parent_grant_id=g)))
check("child cap widening refused", denied(lambda: api.issue_grant(
    "did:sovereign:agent:juniper", 500, 300, ["food"], 600, parent_grant_id=g)))
check("child purpose widening refused", denied(lambda: api.issue_grant(
    "did:sovereign:agent:juniper", 500, 100, ["food", "rent"], 600, parent_grant_id=g)))
check("child expiry widening refused", denied(lambda: api.issue_grant(
    "did:sovereign:agent:juniper", 500, 100, ["food"], 7200, parent_grant_id=g)))

# propose / approve happy path + toll recorded, not collected
p1 = api.propose(g, 200, "food", idempotency_key="k1")
check("duplicate proposal returns same id", api.propose(g, 200, "food", "k1") == p1)
receipt = api.approve(p1, approver="mai")
check("approval receipt verifies", api.verify_receipt(receipt))
check("toll recorded at 1.5%, not collected",
      api.toll_ledger[-1]["toll"] == 3.0 and api.toll_ledger[-1]["collected"] is False)
check("budget spent tracked", api.grants[g]["spent"] == 200)
check("re-approve refused", denied(lambda: api.approve(p1, "mai")))

# gate refusals
p_cap = api.propose(g, 300, "food", "k2")
check("over-cap denied at gate", denied(lambda: api.approve(p_cap, "mai")))
p_purpose = api.propose(g, 50, "rent", "k3")
check("purpose outside grant denied", denied(lambda: api.approve(p_purpose, "mai")))
p_budget = api.propose(g, 250, "food", "k4")
api.approve(p_budget, "mai")
p_over = api.propose(g, 250, "food", "k5")
api.approve(p_over, "mai")  # spent now 700
p_over2 = api.propose(g, 250, "food", "k6")
api.approve(p_over2, "mai")  # spent now 950
p_last = api.propose(g, 100, "food", "k7")
check("over remaining budget denied", denied(lambda: api.approve(p_last, "mai")))

# DAO gate at 100,000
api.register_agent("did:sovereign:agent:treasury", "Treasury")
big = api.issue_grant("did:sovereign:agent:treasury", 500_000, 500_000,
                      ["release"], 3600)
p_big = api.propose(big, 100_000, "release", "k8")
check("100k without collective approval refused",
      denied(lambda: api.approve(p_big, "mai")))
api.approve(p_big, "dao", collective=True)
check("100k with collective approval passes", api.proposals[p_big]["state"] == "approved")

# unknown state blocks, reconcile resolves
p_u = api.propose(big, 500, "release", "k9")
api.approve(p_u, "mai")
api.mark_unknown(p_u)
p_blocked = api.propose(big, 500, "release", "k10")
ok, reason = api.check(p_blocked)
check("unknown state blocks new approval", not ok and "unknown" in reason)
api.reconcile(p_u, settled=False)
check("reconcile not-settled refunds budget",
      api.grants[big]["spent"] == 100_000)
ok, _ = api.check(p_blocked)
check("approval unblocked after reconcile", ok)

# expiry, revoke, kill switch
short = api.issue_grant("did:sovereign:agent:juniper", 100, 50, ["food"], 0)
time.sleep(0.01)
p_exp = api.propose(short, 10, "food", "k11")
check("expired grant denied", denied(lambda: api.approve(p_exp, "mai")))
api.revoke_grant(child)
p_rev = api.propose(child, 10, "food", "k12")
check("revoked grant denied", denied(lambda: api.approve(p_rev, "mai")))
api.kill_agent("did:sovereign:agent:juniper")
p_kill = api.propose(g, 10, "food", "k13")
check("killed agent denied", denied(lambda: api.approve(p_kill, "mai")))
check("killed agent gets no new grant", denied(lambda: api.issue_grant(
    "did:sovereign:agent:juniper", 10, 5, ["food"], 60)))

# audit chain
check("audit hash chain verifies", api.verify_audit())
api.audit[0]["data"]["name"] = "Forged"
check("tampered audit detected", not api.verify_audit())

# concurrency: fifty requests, one allowance, reserve before delivery.
# A check that reads the budget without holding it lets every request
# run while only a few settle. Approval must reserve atomically.
import threading
for trial in range(5):
    cap_api = API2(operator_key=b"demo-operator-key")
    cap_api.register_agent("did:sovereign:agent:racer", "Racer")
    cap_grant = cap_api.issue_grant("did:sovereign:agent:racer", 4, 1,
                                    ["api"], 3600)
    cap_props = [cap_api.propose(cap_grant, 1, "api", f"race-{trial}-{i}")
                 for i in range(50)]
    approved = []
    def race(pid):
        try:
            cap_api.approve(pid, "mai")
            approved.append(pid)
        except Denied:
            pass
    threads = [threading.Thread(target=race, args=(pid,))
               for pid in cap_props]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(f"50 concurrent requests, 4-unit allowance, exactly 4 approved "
          f"(trial {trial})",
          len(approved) == 4
          and cap_api.grants[cap_grant]["spent"] == 4.0
          and cap_api.verify_audit())

print(f"\n{passed} passed, {failed} failed")
raise SystemExit(1 if failed else 0)
