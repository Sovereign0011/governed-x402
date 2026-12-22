import sys
sys.path.insert(0, ".")
from governed_x402 import (Challenge, Denied, Facilitator, Governor,
                           OneClickClient, Payment)

passed = failed = 0


def check(name, fn):
    global passed, failed
    try:
        fn()
        passed += 1
    except Exception as exc:
        failed += 1
        print("FAIL", name, exc)


def make(status):
    def transport(method, url, body):
        if url.endswith("/v0/quote"):
            return {"quote": {"amountIn": 510000, "amountOut": 500000,
                              "depositAddress": "0xdep"}}
        return {"status": status,
                "swapDetails": {"destinationChainTxHashes": ["0xd"]}}
    client = OneClickClient(transport=transport)
    gov = Governor(b"k", Facilitator(client))
    gov.register_agent("did:example:a", "a")
    grant = gov.issue_grant("did:example:a", 5.0, 1.0, ["api-data"], 3600)
    challenge = Challenge(500000, "USDC", "base", "0xseller", "r")
    quote = client.quote("o", "d", 500000, "0xseller", "0xr", dry=False)
    payment = Payment(challenge, quote, payer="did:example:a")
    payment.mark_deposited("0xtx")
    return gov, grant, challenge, payment


def t_settled_serves():
    gov, grant, ch, pay = make("SUCCESS")
    pid, _ = gov.authorize(grant, 0.5, "api-data", "k1")
    r = gov.serve_paid(pid, ch, pay, lambda: "data")
    assert r["status"] == 200 and r["body"] == "data"
    assert gov.api2.proposals[pid]["state"] == "settled"
    assert gov.verify_all()


def t_over_cap_denied():
    gov, grant, ch, pay = make("SUCCESS")
    try:
        gov.authorize(grant, 2.0, "api-data", "k2")
        assert False
    except Denied:
        pass


def t_wrong_purpose_denied():
    gov, grant, ch, pay = make("SUCCESS")
    try:
        gov.authorize(grant, 0.5, "gambling", "k3")
        assert False
    except Denied:
        pass


def t_pending_blocks_grant():
    gov, grant, ch, pay = make("PROCESSING")
    pid, _ = gov.authorize(grant, 0.5, "api-data", "k4")
    r = gov.serve_paid(pid, ch, pay, lambda: "data")
    assert r["status"] == 402 and r["unknown_blocks_grant"]
    try:
        gov.authorize(grant, 0.5, "api-data", "k5")
        assert False
    except Denied as exc:
        assert "unknown" in str(exc)
    gov.reconcile(pid, settled=True)
    pid2, _ = gov.authorize(grant, 0.5, "api-data", "k6")
    assert pid2


def t_refund_returns_budget():
    gov, grant, ch, pay = make("REFUNDED")
    pid, _ = gov.authorize(grant, 0.5, "api-data", "k7")
    r = gov.serve_paid(pid, ch, pay, lambda: "data")
    assert r["status"] == 402 and r["budget_returned"]
    assert gov.api2.grants[grant]["spent"] == 0.0


def t_idempotent_authorize():
    gov, grant, ch, pay = make("SUCCESS")
    pid1, _ = gov.authorize(grant, 0.5, "api-data", "same")
    pid2, receipt = gov.authorize(grant, 0.5, "api-data", "same")
    assert pid1 == pid2 and receipt is None
    assert gov.api2.grants[grant]["spent"] == 0.5


def t_unapproved_never_serves():
    gov, grant, ch, pay = make("SUCCESS")
    pid = gov.api2.propose(grant, 0.5, "api-data", "k8")
    try:
        gov.serve_paid(pid, ch, pay, lambda: "data")
        assert False
    except Denied:
        pass


for name, fn in list(globals().items()):
    if name.startswith("t_"):
        check(name, fn)
print(f"{passed}/{passed + failed} passed")
sys.exit(1 if failed else 0)
