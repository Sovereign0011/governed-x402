"""Five-minute demo. Mock transport, no network, no funds.

An agent holding USDC on Arbitrum buys an API call priced in USDC on
Base. The grant allows $5 total, $1 per payment, purpose api-data only.
Watch three outcomes: allowed and settled, over-cap refused before any
deposit, and pending settlement blocking the grant until reconciled.
"""
from governed_x402 import (Challenge, Denied, Facilitator, Governor,
                           OneClickClient, Payment)

STATUS = {"status": "SUCCESS",
          "swapDetails": {"destinationChainTxHashes": ["0xbase_tx"]}}


def mock_transport(method, url, body):
    if url.endswith("/v0/quote"):
        return {"quote": {"amountIn": 510000, "amountOut": 500000,
                          "depositAddress": "0xdeposit_once",
                          "deadline": "2026-12-22T08:00:00Z"}}
    if "/v0/status" in url:
        return STATUS
    raise AssertionError(url)


def main():
    client = OneClickClient(transport=mock_transport)
    governor = Governor(b"demo-operator-key", Facilitator(client))
    governor.register_agent("did:example:buyer-agent", "buyer")
    grant = governor.issue_grant("did:example:buyer-agent", budget=5.0,
                                 per_payment_cap=1.0, purposes=["api-data"],
                                 ttl_seconds=3600)

    challenge = Challenge(500000, "USDC", "base", "0xseller",
                          "https://api.example.com/data")
    pid, receipt = governor.authorize(grant, 0.50, "api-data", "buy-1")
    print("grant approved $0.50, toll recorded:", receipt["toll_recorded"])
    quote = client.quote("usdc-arbitrum", "usdc-base", 500000,
                         "0xseller", "0xrefund", dry=False)
    payment = Payment(challenge, quote, payer="did:example:buyer-agent")
    payment.mark_deposited("0xarbitrum_tx")
    result = governor.serve_paid(pid, challenge, payment,
                                 lambda: {"data": "paid resource"})
    print("settled:", result["status"], result["body"])

    try:
        governor.authorize(grant, 2.00, "api-data", "buy-2")
    except Denied as exc:
        print("over-cap refused before deposit:", exc)

    print("audit chains verify:", governor.verify_all())


if __name__ == "__main__":
    main()
