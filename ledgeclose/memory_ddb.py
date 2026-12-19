"""Persistent memory across runs, on Amazon DynamoDB (same interface as memory.Memory).

Single-table design, on-demand billing, partition key PK and sort key SK (both strings):

    PK                  SK                       what
    PAY#<invoice_id>    PAY                      the payment record; written with attribute_not_exists(PK),
                                                 so a second pay of the same invoice is refused by DynamoDB
    VENDOR#<vendor_id>  PAY#<invoice_id>         copy of the payment for the vendor's duplicate lookup
    VENDOR#<vendor_id>  ACCT#<bank_account>      account paid to: first_paid, last_paid, times
    VENDOR#<vendor_id>  OVR#<at>#<rand>          a human override
    META                HISTORY                  set once any payment exists (has_history)

record_payment writes the first four in one TransactWriteItems call: either all land or none do.
Two runs (or two threads) paying the same invoice at the same time: exactly one transaction succeeds,
the other gets ConditionalCheckFailed and record_payment returns False.

Unlike the advisory AWS guards, this backend never falls back silently: a memory that cannot be
read would let a re-run pay twice, so connection errors raise.
"""
from __future__ import annotations

import json
import os
import random
import time
import uuid
from decimal import Decimal

from .memory import norm_no

REGION = "us-east-1"


def _dec(x: float) -> Decimal:
    return Decimal(str(round(float(x), 6)))


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class DynamoMemory:
    def __init__(self, table: str, client=None) -> None:
        if client is None:
            import boto3

            profile = os.environ.get("AWS_PROFILE") or None
            if profile and profile not in boto3.Session().available_profiles:
                profile = None  # inside Lambda/App Runner: default credential chain
            client = boto3.Session(profile_name=profile, region_name=REGION).client("dynamodb", region_name=REGION)
        self.client = client
        self.table = table
        self._history = False
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

        self._ser, self._de = TypeSerializer(), TypeDeserializer()

    # -- helpers -------------------------------------------------------------
    def _item(self, d: dict) -> dict:
        return {k: self._ser.serialize(v) for k, v in d.items()}

    def _plain(self, item: dict) -> dict:
        out = {}
        for k, v in item.items():
            x = self._de.deserialize(v)
            out[k] = float(x) if isinstance(x, Decimal) and k == "total" else (int(x) if isinstance(x, Decimal) else x)
        return out

    def _query(self, pk: str, prefix: str, forward: bool = True, limit: int | None = None) -> list[dict]:
        kw = {"TableName": self.table, "KeyConditionExpression": "PK = :pk AND begins_with(SK, :p)",
              "ExpressionAttributeValues": {":pk": {"S": pk}, ":p": {"S": prefix}}, "ScanIndexForward": forward,
              "ConsistentRead": True}
        items: list[dict] = []
        while True:
            if limit:
                kw["Limit"] = limit - len(items)
            r = self.client.query(**kw)
            items += [self._plain(i) for i in r.get("Items", [])]
            if "LastEvaluatedKey" not in r or (limit and len(items) >= limit):
                return items
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    # -- interface (mirrors memory.Memory) ---------------------------------------
    def already_paid(self, invoice_id: str) -> dict | None:
        r = self.client.get_item(TableName=self.table, Key=self._item({"PK": f"PAY#{invoice_id}", "SK": "PAY"}), ConsistentRead=True)
        if "Item" not in r:
            return None
        it = self._plain(r["Item"])
        return {k: it.get(k) for k in ("run_id", "total", "bank_account", "paid_at")}

    def prior_duplicate(self, inv: dict, total: float) -> dict | None:
        """A different invoice id that bills what was already paid in an earlier run."""
        n, po = norm_no(inv.get("invoice_no", "")), inv.get("po_id", "")
        for p in self._query(f"VENDOR#{inv['vendor_id']}", "PAY#"):
            if p["invoice_id"] == inv["invoice_id"]:
                continue
            if p.get("norm_no") == n or (p.get("po_id", "") != "" and p.get("po_id") == po and abs(p["total"] - total) < 0.005):
                return {k: p.get(k) for k in ("invoice_id", "run_id", "paid_at")}
        return None

    def has_history(self) -> bool:
        r = self.client.get_item(TableName=self.table, Key=self._item({"PK": "META", "SK": "HISTORY"}), ConsistentRead=True)
        self._history = self._history or "Item" in r
        return "Item" in r

    def vendor_history(self, vendor_id: str) -> dict:
        accts = self._query(f"VENDOR#{vendor_id}", "ACCT#")
        ovr = self._query(f"VENDOR#{vendor_id}", "OVR#", forward=False, limit=5)
        return {"accounts_paid": [{k: a.get(k) for k in ("bank_account", "first_paid", "last_paid", "times")} for a in accts],
                "overrides": [{k: o.get(k) for k in ("invoice_id", "label", "problem", "by", "at")} for o in ovr]}

    def record_payment(self, inv: dict, total: float, bank_account: str, run_id: str) -> bool:
        """Record a released payment. False if this invoice was already recorded (refused by DynamoDB)."""
        now = _now()
        iid, vid = inv["invoice_id"], inv["vendor_id"]
        rec = {"invoice_id": iid, "vendor_id": vid, "norm_no": norm_no(inv.get("invoice_no", "")), "po_id": inv.get("po_id", "") or "",
               "total": _dec(total), "bank_account": bank_account, "run_id": run_id, "paid_at": now}
        items = [
            {"Put": {"TableName": self.table, "Item": self._item({"PK": f"PAY#{iid}", "SK": "PAY", **rec}),
                     "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Put": {"TableName": self.table, "Item": self._item({"PK": f"VENDOR#{vid}", "SK": f"PAY#{iid}", **rec})}},
            {"Update": {"TableName": self.table, "Key": self._item({"PK": f"VENDOR#{vid}", "SK": f"ACCT#{bank_account}"}),
                        "UpdateExpression": "SET bank_account = :b, first_paid = if_not_exists(first_paid, :now), last_paid = :now ADD times :one",
                        "ExpressionAttributeValues": self._item({":b": bank_account, ":now": now, ":one": 1})}},
        ]
        for attempt in range(10):
            try:
                self.client.transact_write_items(TransactItems=items)
                break
            except self.client.exceptions.TransactionCanceledException as e:
                reasons = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
                if reasons and reasons[0] == "ConditionalCheckFailed":
                    return False  # already paid: DynamoDB refused the second record
                if "TransactionConflict" not in reasons:
                    raise
                # another writer holds the same payment (or vendor) row right now; once it commits,
                # the retry resolves to ConditionalCheckFailed or succeeds
                time.sleep(random.uniform(0, min(1.0, 0.025 * 2 ** attempt)))
        else:
            if self.already_paid(iid):  # still contended, but someone else recorded it: not ours
                return False
            raise RuntimeError(f"record_payment {iid}: DynamoDB transaction kept conflicting")
        if not self._history:
            self._mark_history(now)
        return True

    def _mark_history(self, now: str) -> None:
        try:
            self.client.put_item(TableName=self.table, Item=self._item({"PK": "META", "SK": "HISTORY", "since": now}),
                                 ConditionExpression="attribute_not_exists(PK)")
        except self.client.exceptions.ConditionalCheckFailedException:
            pass
        self._history = True

    def release_payment(self, invoice_id: str, run_id: str) -> bool:
        """Undo a claim made by record_payment in this run, when the pay itself then failed."""
        r = self.client.get_item(TableName=self.table, Key=self._item({"PK": f"PAY#{invoice_id}", "SK": "PAY"}), ConsistentRead=True)
        if "Item" not in r:
            return False
        it = self._plain(r["Item"])
        try:
            self.client.transact_write_items(TransactItems=[
                {"Delete": {"TableName": self.table, "Key": self._item({"PK": f"PAY#{invoice_id}", "SK": "PAY"}),
                            "ConditionExpression": "run_id = :r", "ExpressionAttributeValues": self._item({":r": run_id})}},
                {"Delete": {"TableName": self.table, "Key": self._item({"PK": f"VENDOR#{it['vendor_id']}", "SK": f"PAY#{invoice_id}"})}},
                {"Update": {"TableName": self.table, "Key": self._item({"PK": f"VENDOR#{it['vendor_id']}", "SK": f"ACCT#{it['bank_account']}"}),
                            "UpdateExpression": "ADD times :m", "ExpressionAttributeValues": self._item({":m": -1})}},
            ])
            return True
        except self.client.exceptions.TransactionCanceledException:
            return False  # claimed by another run: not ours to release

    def record_override(self, invoice_id: str, vendor_id: str, label: str, problem: str, by: str) -> None:
        at = _now()
        self.client.put_item(TableName=self.table, Item=self._item({
            "PK": f"VENDOR#{vendor_id}", "SK": f"OVR#{at}#{uuid.uuid4().hex[:8]}", "invoice_id": invoice_id,
            "vendor_id": vendor_id, "label": label, "problem": problem, "by": by, "at": at}))

    def record_run(self, run_id: str, stats: dict) -> None:
        self.client.put_item(TableName=self.table, Item=self._item({"PK": "RUNS", "SK": f"RUN#{_now()}#{run_id}", "stats": json.dumps(stats)}))

    def run_history(self, limit: int = 10) -> list[dict]:
        return [json.loads(r["stats"]) for r in self._query("RUNS", "RUN#", forward=False, limit=limit) if r.get("stats")]

    def commit(self) -> None:  # every write above is already durable
        pass

    def close(self) -> None:
        pass
