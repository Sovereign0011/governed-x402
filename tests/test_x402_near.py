import base64
import json
import sys

sys.path.insert(0, ".")
from governed_x402.x402_near import (Challenge, Facilitator, OneClickClient, Payment,
                       SdkError)

PASS = 0
FAIL = 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("FAIL:", name)


def mock_transport(status="SUCCESS"):
    calls = []

    def transport(method, url, body=None):
        calls.append((method, url, body))
        if url.endswith("/v0/quote"):
            q = {"amountIn": 1012733, "amountOut": int(body["amount"]),
                 "timeEstimate": 22, "correlationId": "corr-1"}
            if not body["dry"]:
                q["depositAddress"] = "0xDepositAddressSingleUse"
                q["deadline"] = body["deadline"]
            return {"quote": q}
        if "/v0/status" in url:
            return {"status": status,
                    "swapDetails": {"destinationChainTxHashes": ["0xdest"]}}
        if url.endswith("/v0/deposit/submit"):
            return {"ok": True}
        if url.endswith("/v0/tokens"):
            return {"tokens": []}
        raise AssertionError(url)

    transport.calls = calls
    return transport


def make_payment(client, amount=1000000):
    ch = Challenge(amount, "nep141:base-usdc.omft.near", "eip155:8453",
                   "0xSeller", "/api/thing")
    quote = client.quote("nep141:arb-usdc.omft.near",
                         "nep141:base-usdc.omft.near", amount,
                         "0xSeller", "0xBuyer", dry=False)
    pay = Payment(ch, quote, "0xBuyer")
    pay.mark_deposited("0xdeposit")
    return ch, pay


# 1 challenge round trip
ch = Challenge(1000000, "usdc", "eip155:8453", "0xSeller", "/api")
back = Challenge.parse_header(ch.header())
check("challenge round trip", back.amount == "1000000"
      and back.pay_to == "0xSeller" and back.method == "near-intents")

# 2 non-positive amount refused
try:
    Challenge(0, "usdc", "n", "0xS", "/api")
    check("zero amount refused", False)
except SdkError:
    check("zero amount refused", True)

# 3 challenge without near-intents entry refused
bad = base64.b64encode(json.dumps(
    {"accepts": [{"scheme": "exact", "method": "eip3009"}]}).encode()).decode()
try:
    Challenge.parse_header(bad)
    check("foreign method refused", False)
except SdkError:
    check("foreign method refused", True)

# 4 dry quote carries no deposit address and cannot be paid
client = OneClickClient(mock_transport())
dry = client.quote("a", "b", 1000000, "0xSeller", "0xBuyer", dry=True)
check("dry quote no address", dry.deposit_address is None)
try:
    Payment(ch, dry, "0xBuyer")
    check("dry quote unpayable", False)
except SdkError:
    check("dry quote unpayable", True)

# 5 exact-output quote request shape
body = client.transport.calls[-1][2]
check("exact output shape", body["swapType"] == "EXACT_OUTPUT"
      and body["depositType"] == "ORIGIN_CHAIN"
      and body["recipientType"] == "DESTINATION_CHAIN"
      and body["refundType"] == "ORIGIN_CHAIN")

# 6 underpaying quote refused
def underpay(method, url, body=None):
    return {"quote": {"amountIn": 900000, "amountOut": 900000,
                      "depositAddress": "0xD"}}
try:
    OneClickClient(underpay).quote("a", "b", 1000000, "0xS", "0xB", dry=False)
    check("underpay quote refused", False)
except SdkError:
    check("underpay quote refused", True)

# 7 committed quote without deposit address refused
def noaddr(method, url, body=None):
    return {"quote": {"amountIn": 1010000, "amountOut": 1000000}}
try:
    OneClickClient(noaddr).quote("a", "b", 1000000, "0xS", "0xB", dry=False)
    check("missing address refused", False)
except SdkError:
    check("missing address refused", True)

# 8 no transport refuses live calls
try:
    OneClickClient().quote("a", "b", 1, "0xS", "0xB")
    check("no transport no live call", False)
except SdkError:
    check("no transport no live call", True)

# 9 happy path settle and serve
client = OneClickClient(mock_transport("SUCCESS"))
ch, pay = make_payment(client)
fac = Facilitator(client)
out = fac.serve(ch, pay, lambda: {"data": 42})
check("serve after delivery", out["status"] == 200 and out["body"] == {"data": 42})
check("receipt exact", out["receipt"]["amount"] == "1000000"
      and out["receipt"]["destinationTxHashes"] == ["0xdest"])
check("toll recorded not collected", out["receipt"]["tollRecorded"] == 15000.0
      and out["receipt"]["tollCollected"] == 0)

# 10 duplicate settle refused
again = fac.settle(ch, pay)
check("duplicate refused", again["success"] is False
      and "duplicate" in again["reason"])

# 11 pending does not serve
client = OneClickClient(mock_transport("PROCESSING"))
ch, pay = make_payment(client)
out = Facilitator(client).serve(ch, pay, lambda: {"data": 1})
check("pending blocks resource", out["status"] == 402
      and out["reason"] == "pending")

# 12 refunded does not serve
client = OneClickClient(mock_transport("REFUNDED"))
ch, pay = make_payment(client)
out = Facilitator(client).serve(ch, pay, lambda: {"data": 1})
check("refunded blocks resource", out["status"] == 402
      and out["reason"] == "refunded")

# 13 incomplete deposit does not serve
client = OneClickClient(mock_transport("INCOMPLETE_DEPOSIT"))
ch, pay = make_payment(client)
out = Facilitator(client).serve(ch, pay, lambda: {"data": 1})
check("incomplete blocks resource", out["status"] == 402)

# 14 amount mismatch refused
client = OneClickClient(mock_transport())
ch, pay = make_payment(client)
other = Challenge(2000000, "usdc", "eip155:8453", "0xSeller", "/api")
check("amount mismatch refused",
      Facilitator(client).verify(other, pay)["isValid"] is False)

# 15 payTo mismatch refused
other = Challenge(1000000, "usdc", "eip155:8453", "0xOther", "/api")
check("payto mismatch refused",
      Facilitator(client).verify(other, pay)["isValid"] is False)

# 16 cap enforced
check("cap enforced",
      Facilitator(client, max_amount=500000).verify(ch, pay)["isValid"] is False)

# 17 no deposit recorded refused
client = OneClickClient(mock_transport())
ch2 = Challenge(1000000, "usdc", "eip155:8453", "0xSeller", "/api")
q = client.quote("a", "b", 1000000, "0xSeller", "0xBuyer", dry=False)
pay2 = Payment(ch2, q, "0xBuyer")
check("no deposit refused",
      Facilitator(client).verify(ch2, pay2)["isValid"] is False)

# 18 double deposit refused
pay2.mark_deposited("0xa")
try:
    pay2.mark_deposited("0xb")
    check("double deposit refused", False)
except SdkError:
    check("double deposit refused", True)

# 19 payment signature header decodes with deposit proof
sig = json.loads(base64.b64decode(pay2.payment_signature_header()))
check("signature payload", sig["method"] == "near-intents"
      and sig["depositTx"] == "0xa" and sig["amount"] == "1000000")

# 20 audit chain verifies and detects tamper
client = OneClickClient(mock_transport("SUCCESS"))
ch, pay = make_payment(client)
fac = Facilitator(client)
fac.serve(ch, pay, lambda: "ok")
check("audit verifies", fac.audit.verify() is True)
fac.audit.entries[0]["data"]["payment"] = "tampered"
check("audit detects tamper", fac.audit.verify() is False)

# 21 unknown status refused
client = OneClickClient(mock_transport("WAT"))
try:
    client.status("0xD")
    check("unknown status refused", False)
except SdkError:
    check("unknown status refused", True)

print("%d/%d passed" % (PASS, PASS + FAIL))
sys.exit(1 if FAIL else 0)
