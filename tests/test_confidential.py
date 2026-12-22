import sys
sys.path.insert(0, ".")
from governed_x402.confidential import ConfidentialGrant, verify_disclosure

g = ConfidentialGrant("did:example:a", 5.0, 1.0, ["api-data"], 9999999999,
                      salt="test-salt")
passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name)


receipt = g.public_receipt("pay_1", 0.5)
check("receipt hides budget", "budget" not in str(receipt))
check("receipt hides purpose", "api-data" not in str(receipt))
check("receipt carries commitment", receipt["grantCommitment"] == g.commitment)
d = g.disclose("per_payment_cap")
check("disclosure verifies", verify_disclosure(d))
check("disclosure hides budget value", d["value"] == 1.0 and
      "5.0" not in str(d["siblings"]))
tampered = dict(d, value=100.0)
check("tampered disclosure fails", not verify_disclosure(tampered))
other = ConfidentialGrant("did:example:a", 5.0, 1.0, ["api-data"],
                          9999999999)
check("random salt changes commitment", other.commitment != g.commitment)
print(f"{passed}/{passed + failed} passed")
sys.exit(1 if failed else 0)
