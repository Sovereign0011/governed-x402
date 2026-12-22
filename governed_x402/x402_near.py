"""x402 + NEAR Intents SDK prototype (SOVERYN ARCH, Dec 22 2026).

Implements the merged Dec 16 2026 x402 near-intents upfront method shape:
seller lists an exact-scheme payment entry, buyer agent quotes through the
NEAR Intents 1Click API, pays a single-use deposit address on its origin
chain, solvers deliver the seller's exact asset, facilitator confirms
delivery before the resource executes.

Local prototype: transport is injectable, dry quotes by default, no keys,
no funds move here. Live use needs mai's explicit go, a funded wallet he
signs from, and caps. Toll 1.5% recorded, never collected by this SDK.
"""
import base64
import hashlib
import json
import time
import urllib.request
import uuid

ONECLICK_BASE = "https://1click.chaindefuser.com"
TOLL_RATE = 0.015
STATUSES = ("PENDING_DEPOSIT", "KNOWN_DEPOSIT_TX", "PROCESSING",
            "SUCCESS", "INCOMPLETE_DEPOSIT", "REFUNDED", "FAILED")


class SdkError(Exception):
    pass


def _hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


class AuditLog:
    """Hash-chained append-only audit, tamper evident."""

    def __init__(self):
        self.entries = []

    def add(self, kind, data):
        prev = self.entries[-1]["hash"] if self.entries else "0" * 64
        entry = {"seq": len(self.entries), "kind": kind, "data": data,
                 "prev": prev, "ts": time.time()}
        entry["hash"] = _hash({k: entry[k] for k in
                                ("seq", "kind", "data", "prev", "ts")})
        self.entries.append(entry)
        return entry

    def verify(self):
        prev = "0" * 64
        for e in self.entries:
            if e["prev"] != prev:
                return False
            if e["hash"] != _hash({k: e[k] for k in
                                    ("seq", "kind", "data", "prev", "ts")}):
                return False
            prev = e["hash"]
        return True


class Challenge:
    """x402 PAYMENT-REQUIRED challenge, exact scheme, near-intents method."""

    def __init__(self, amount, asset, network, pay_to, resource,
                 max_timeout_seconds=600, extra=None):
        if int(amount) <= 0:
            raise SdkError("amount must be positive atomic units")
        self.scheme = "exact"
        self.method = "near-intents"
        self.amount = str(int(amount))
        self.asset = asset
        self.network = network
        self.pay_to = pay_to
        self.resource = resource
        self.max_timeout_seconds = int(max_timeout_seconds)
        self.extra = extra or {}

    def accepts_entry(self):
        return {"scheme": self.scheme, "method": self.method,
                "amount": self.amount, "asset": self.asset,
                "network": self.network, "payTo": self.pay_to,
                "maxTimeoutSeconds": self.max_timeout_seconds,
                "extra": self.extra}

    def header(self):
        body = {"x402Version": 2, "resource": self.resource,
                "accepts": [self.accepts_entry()]}
        return base64.b64encode(json.dumps(body).encode()).decode()

    @classmethod
    def parse_header(cls, header, resource=None):
        try:
            body = json.loads(base64.b64decode(header))
        except Exception as exc:
            raise SdkError("unreadable PAYMENT-REQUIRED header") from exc
        entries = [e for e in body.get("accepts", [])
                   if e.get("scheme") == "exact"
                   and e.get("method") == "near-intents"]
        if not entries:
            raise SdkError("no near-intents exact entry in challenge")
        e = entries[0]
        return cls(e["amount"], e["asset"], e["network"], e["payTo"],
                   resource or body.get("resource", ""),
                   e.get("maxTimeoutSeconds", 600), e.get("extra"))


class HttpTransport:
    """Live 1Click transport. A named User-Agent is required: the API
    refuses the default Python agent with 403 (verified Dec 22, 2026)."""

    def __call__(self, method, url, body=None):
        data = json.dumps(body).encode() if body else None
        req = urllib.request.Request(
            url, data=data, method=method,
            headers={"Content-Type": "application/json",
                     "User-Agent": "governed-x402/0.1"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())


class OneClickClient:
    """NEAR Intents 1Click quote/status client. Transport injectable.

    transport(method, url, body) -> dict. Default transport refuses live
    calls: this prototype never touches the network or funds on its own.
    """

    def __init__(self, transport=None, api_key=None):
        self.transport = transport
        self.api_key = api_key

    def _call(self, method, path, body=None):
        if self.transport is None:
            raise SdkError("no transport: live 1Click calls need mai's go")
        return self.transport(method, ONECLICK_BASE + path, body)

    def tokens(self):
        return self._call("GET", "/v0/tokens")

    def quote(self, origin_asset, destination_asset, amount_out,
              recipient, refund_to, dry=True, slippage_bps=100,
              deadline=None):
        """EXACT_OUTPUT quote: deliver exactly amount_out to recipient."""
        body = {
            "dry": bool(dry),
            "swapType": "EXACT_OUTPUT",
            "slippageTolerance": int(slippage_bps),
            "originAsset": origin_asset,
            "depositType": "ORIGIN_CHAIN",
            "destinationAsset": destination_asset,
            "amount": str(int(amount_out)),
            "recipient": recipient,
            "recipientType": "DESTINATION_CHAIN",
            "refundTo": refund_to,
            "refundType": "ORIGIN_CHAIN",
            "deadline": deadline or _iso(time.time() + 600),
        }
        resp = self._call("POST", "/v0/quote", body)
        q = resp.get("quote") or {}
        if int(q.get("amountOut", 0)) < int(amount_out):
            raise SdkError("quote delivers less than the exact amount")
        if not dry and not q.get("depositAddress"):
            raise SdkError("committed quote missing depositAddress: send nothing")
        return Quote(body, q)

    def submit_deposit(self, tx_hash, deposit_address):
        return self._call("POST", "/v0/deposit/submit",
                          {"txHash": tx_hash, "depositAddress": deposit_address})

    def status(self, deposit_address):
        resp = self._call("GET", "/v0/status?depositAddress=" + deposit_address)
        st = resp.get("status")
        if st not in STATUSES:
            raise SdkError("unknown swap status: %r" % (st,))
        return resp


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


class Quote:
    def __init__(self, request, quote):
        self.request = request
        self.amount_in = int(quote.get("amountIn", 0))
        self.amount_out = int(quote.get("amountOut", 0))
        self.deposit_address = quote.get("depositAddress")
        self.deposit_memo = quote.get("depositMemo")
        self.deadline = quote.get("deadline")
        self.time_estimate = quote.get("timeEstimate")
        self.correlation_id = quote.get("correlationId")
        self.dry = bool(request.get("dry"))

    def fee_over_exact(self):
        return self.amount_in - self.amount_out


class Payment:
    """One buyer payment: quote -> deposit -> delivery -> receipt."""

    def __init__(self, challenge, quote, payer, idempotency_key=None):
        if quote.amount_out < int(challenge.amount):
            raise SdkError("quote underpays the challenge")
        if quote.dry:
            raise SdkError("dry quote cannot be paid: commit first")
        self.id = "pay_" + uuid.uuid4().hex[:16]
        self.challenge = challenge
        self.quote = quote
        self.payer = payer
        self.idempotency_key = idempotency_key or self.id
        self.state = "QUOTED"
        self.deposit_tx = None
        self.receipt = None
        self.toll_recorded = round(int(challenge.amount) * TOLL_RATE, 6)

    def mark_deposited(self, tx_hash):
        if self.state != "QUOTED":
            raise SdkError("deposit already recorded or payment closed")
        if not tx_hash:
            raise SdkError("deposit needs the origin-chain tx hash")
        self.deposit_tx = tx_hash
        self.state = "DEPOSITED"
        return self.state

    def apply_status(self, status_resp):
        st = status_resp.get("status")
        if st == "SUCCESS":
            self.state = "SETTLED"
            details = status_resp.get("swapDetails") or {}
            self.receipt = {
                "paymentId": self.id,
                "amount": self.challenge.amount,
                "asset": self.challenge.asset,
                "network": self.challenge.network,
                "payTo": self.challenge.pay_to,
                "depositAddress": self.quote.deposit_address,
                "depositTx": self.deposit_tx,
                "destinationTxHashes":
                    details.get("destinationChainTxHashes", []),
                "tollRecorded": self.toll_recorded,
                "tollCollected": 0,
            }
        elif st in ("REFUNDED", "FAILED"):
            self.state = st
        elif st == "INCOMPLETE_DEPOSIT":
            self.state = "INCOMPLETE_DEPOSIT"
        elif st in ("KNOWN_DEPOSIT_TX", "PROCESSING", "PENDING_DEPOSIT"):
            if self.state == "QUOTED":
                self.state = "DEPOSITED"
        else:
            raise SdkError("unknown status %r" % (st,))
        return self.state

    def payment_signature_header(self):
        """x402 PAYMENT-SIGNATURE payload the buyer retries with."""
        body = {"x402Version": 2, "scheme": "exact", "method": "near-intents",
                "paymentId": self.id,
                "depositAddress": self.quote.deposit_address,
                "depositTx": self.deposit_tx,
                "amount": self.challenge.amount,
                "asset": self.challenge.asset,
                "network": self.challenge.network,
                "payTo": self.challenge.pay_to,
                "payer": self.payer,
                "idempotencyKey": self.idempotency_key}
        return base64.b64encode(json.dumps(body).encode()).decode()


class Facilitator:
    """Seller-side verify/settle. Delivery confirmed before resource runs."""

    def __init__(self, client, max_amount=None):
        self.client = client
        self.max_amount = int(max_amount) if max_amount else None
        self.audit = AuditLog()
        self.seen_keys = {}
        self.settled = {}

    def verify(self, challenge, payment):
        if payment.challenge.amount != challenge.amount:
            return {"isValid": False, "reason": "amount mismatch"}
        if payment.challenge.pay_to != challenge.pay_to:
            return {"isValid": False, "reason": "payTo mismatch"}
        if self.max_amount and int(challenge.amount) > self.max_amount:
            return {"isValid": False, "reason": "over facilitator cap"}
        if payment.idempotency_key in self.settled:
            return {"isValid": False, "reason": "already settled: duplicate"}
        if not payment.deposit_tx:
            return {"isValid": False, "reason": "no deposit recorded"}
        self.audit.add("verify", {"payment": payment.id})
        return {"isValid": True, "reason": None}

    def settle(self, challenge, payment):
        check = self.verify(challenge, payment)
        if not check["isValid"]:
            self.audit.add("settle_refused",
                           {"payment": payment.id, "reason": check["reason"]})
            return {"success": False, "reason": check["reason"]}
        resp = self.client.status(payment.quote.deposit_address)
        state = payment.apply_status(resp)
        self.audit.add("settle_poll", {"payment": payment.id, "state": state})
        if state == "SETTLED":
            self.settled[payment.idempotency_key] = payment.receipt
            self.audit.add("settled", {"payment": payment.id})
            return {"success": True, "receipt": payment.receipt}
        if state in ("REFUNDED", "FAILED", "INCOMPLETE_DEPOSIT"):
            return {"success": False, "reason": state.lower()}
        return {"success": False, "reason": "pending", "state": state}

    def serve(self, challenge, payment, handler):
        """Run handler only after confirmed delivery. Unknown blocks."""
        result = self.settle(challenge, payment)
        if not result["success"]:
            return {"status": 402, "reason": result["reason"]}
        return {"status": 200, "body": handler(),
                "receipt": result["receipt"]}
