"""Audit one project ledger, reserve a quoted maximum, or settle one receipt."""
from __future__ import annotations

import argparse
from decimal import Decimal, MAX_PREC, localcontext
import json
from pathlib import Path
import re
import sys
from typing import Optional


REQUEST = {"id", "category", "purpose", "max"}
RECEIPT = {"id", "actual", "receipt"}


def _fields(row: dict, required: set, optional: Optional[set] = None) -> None:
    if not isinstance(row, dict) or not required <= row.keys() <= required | (optional or set()):
        raise ValueError(f"Expected {sorted(required)}, optional {sorted(optional or set())}")


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"Invalid or missing {label}")
    return value


def _amount(value: object) -> Optional[Decimal]:
    if value is None:
        return None
    if type(value) not in (str, int) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", str(value)):
        raise ValueError("Use nonnegative decimal strings or integers, null if unknown")
    return Decimal(str(value))


def _fmt(value: Optional[Decimal]) -> Optional[str]:
    return None if value is None else format(value, "f")


def _unique(seen: set, value: object, label: str) -> str:
    key = _text(value, label)
    if key in seen:
        raise ValueError(f"Duplicate {label}: {key}")
    seen.add(key)
    return key


def _evaluate(data: dict, request: Optional[dict]) -> dict:
    _fields(data, {"unit", "categories", "entries"}, {"total"})
    unit = _text(data["unit"], "unit")
    categories, entries = data["categories"], data["entries"]
    if not isinstance(categories, dict) or not isinstance(entries, list):
        raise ValueError("Expected categories object and entries array")
    if request is not None:
        _fields(request, REQUEST)
        entries = entries + [request]

    failed, pending, inflight = [], [], []
    groups = {key: [] for key in categories}
    ids, receipts = set(), set()
    for row in entries:
        _fields(row, REQUEST, {"actual", "receipt"})
        key = _text(row["category"], "category")
        _unique(ids, row["id"], "id")
        _text(row["purpose"], "purpose")
        if row.get("receipt") is not None:
            _unique(receipts, row["receipt"], "receipt")
        if key not in groups:
            raise ValueError(f"Unapproved category: {key}")
        groups[key].append(row)

    summary = {}
    if not categories:
        pending.append("No category approvals recorded")
    # Replay every entry in chronological order for the optional shared ceiling.
    if "total" in data:
        if "__total__" in groups:
            raise ValueError("Reserved category: __total__")
        groups["__total__"] = entries
    for key, group in groups.items():
        _text(key, "category")
        policy = data["total"] if key == "__total__" and "total" in data else categories[key]
        _fields(policy, {"limit", "approval"})
        limit = _amount(policy["limit"])
        approval = policy["approval"]
        if group or not entries:
            if approval is False:
                failed.append(f"{key}: authorization denied")
            elif approval is None or approval == "":
                pending.append(f"{key}: missing approval")
            else:
                _text(approval, "approval reference")
            if limit is None:
                pending.append(f"{key}: unknown limit")

        paid = reserved = Decimal(0)
        unknown = False
        for row in group:
            label = f"{key}/{row['id']}"
            maximum = _amount(row["max"])
            if maximum is None:
                pending.append(f"{label}: unknown maximum")
            elif limit is not None and paid + reserved + maximum > limit:
                failed.append(f"{label}: {paid} + {reserved} + {maximum} exceeds {limit}")

            actual = _amount(row.get("actual"))
            if actual is None:
                if "actual" in row or "receipt" in row:
                    pending.append(f"{label}: unknown charge, reconcile first")
                if maximum is None:
                    unknown = True
                else:
                    reserved += maximum
                if key != "__total__" or "total" not in data:
                    inflight.append(row["id"])
            else:
                if not row.get("receipt"):
                    pending.append(f"{label}: missing receipt")
                if maximum is not None and actual > maximum:
                    failed.append(f"{label}: charge {actual} exceeds reservation {maximum}")
                paid += actual
            if limit is not None and paid + reserved > limit:
                failed.append(f"{label}: committed {paid + reserved} exceeds {limit}")

        summary[key] = {
            "limit": _fmt(limit), "paid": _fmt(paid),
            "reserved": None if unknown else _fmt(reserved),
            "remaining": None if unknown or limit is None else _fmt(limit - paid - reserved),
        }
    # A known reservation reduces available credit, but is not a final receipt.
    if request is None and inflight:
        pending.append("Unsettled: " + ", ".join(inflight))
    status = "FAIL" if failed else "NOT_CHECKED" if pending else "PASS"
    total = summary.pop("__total__") if "total" in data else None
    return {"status": status, "unit": unit, "categories": summary, "total": total,
            "inflight": inflight, "issues": failed + pending}


def _report(data: dict, request: Optional[dict]) -> dict:
    try:
        # Only exact additions and subtractions, including long decimal quotes.
        with localcontext() as ctx:
            ctx.prec = MAX_PREC
            return _evaluate(data, request)
    except ValueError as exc:
        return {"status": "FAIL", "issues": [str(exc)], "categories": {}, "inflight": []}


def audit(data: dict) -> dict:
    return _report(data, None)


def preflight(data: dict, request: dict) -> dict:
    return _report(data, request if request is not None else {})


def settle(data: dict, receipt: dict) -> dict:
    """Return a new ledger. Retain real overcharges so the next audit blocks them."""
    _fields(receipt, RECEIPT)
    _text(receipt["id"], "id")
    _text(receipt["receipt"], "receipt")
    if _amount(receipt["actual"]) is None:
        raise ValueError("Unknown charge: keep reservation until confirmed")
    _evaluate(data, None)
    entries = list(data["entries"])
    for i, row in enumerate(entries):
        if row["id"] == receipt["id"]:
            if row.get("actual") is not None:
                raise ValueError("Already settled")
            if row.get("receipt") is not None and row["receipt"] != receipt["receipt"]:
                raise ValueError("Receipt does not match reservation")
            entries[i] = {**row, **receipt}
            updated = {**data, "entries": entries}
            _evaluate(updated, None)
            return updated
    raise ValueError("No matching reservation")


def _read(path: Path) -> dict:
    def unique_keys(pairs: list) -> dict:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return result

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--preflight", type=Path, metavar="REQUEST")
    action.add_argument("--settle", type=Path, metavar="RECEIPT")
    parser.add_argument("--record", type=Path, metavar="NEW_LEDGER")
    args = parser.parse_args()
    if args.settle and not args.record:
        parser.error("--settle requires --record")
    if args.record and not (args.preflight or args.settle):
        parser.error("--record requires --preflight or --settle")
    try:
        data = _read(args.ledger)
        if args.preflight:
            request = _read(args.preflight)
            report = preflight(data, request)
            if report["status"] == "PASS":
                data["entries"].append(request)
        else:
            if args.settle:
                data = settle(data, _read(args.settle))
            report = audit(data)
        if args.record and (args.settle or report["status"] == "PASS"):
            with args.record.open("x", encoding="utf-8") as output:
                json.dump(data, output, ensure_ascii=False, indent=2)
                output.write("\n")
            report["record"] = str(args.record)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
