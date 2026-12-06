import re
from typing import Any

_STMTTRN_RE = re.compile(r"<STMTTRN>(.*?)</STMTTRN>", re.IGNORECASE | re.DOTALL)


def _extract_ofx_tag(block: str, tag: str) -> str:
    xml_match = re.search(rf"<{tag}>([^<\r\n]+)</{tag}>", block, re.IGNORECASE)
    if xml_match:
        return xml_match.group(1).strip()
    sgml_match = re.search(rf"<{tag}>([^\r\n<]+)", block, re.IGNORECASE)
    return sgml_match.group(1).strip() if sgml_match else ""


def _normalize_ofx_date(raw_date: str) -> str:
    digits = re.sub(r"[^0-9]", "", raw_date)
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return "2026-11-15"


def parse_ofx_qbo_feed(raw_text: str) -> list[dict[str, Any]]:
    """Parse OFX/QBO `<STMTTRN>` transaction blocks into normalized ledger dicts."""
    blocks = _STMTTRN_RE.findall(raw_text)
    if not blocks and "<STMTTRN>" in raw_text.upper():
        parts = re.split(r"<STMTTRN>", raw_text, flags=re.IGNORECASE)[1:]
        blocks = [p.split("<", 1)[0] if "</STMTTRN>" not in p.upper() else p for p in parts]

    items: list[dict[str, Any]] = []
    for block in blocks:
        amt_raw = _extract_ofx_tag(block, "TRNAMT")
        if not amt_raw:
            continue
        try:
            signed_amt = float(amt_raw)
        except ValueError:
            continue
        if signed_amt == 0:
            continue

        trntype = _extract_ofx_tag(block, "TRNTYPE").upper()
        dtposted = _normalize_ofx_date(_extract_ofx_tag(block, "DTPOSTED"))
        fitid = _extract_ofx_tag(block, "FITID")
        name = _extract_ofx_tag(block, "NAME") or _extract_ofx_tag(block, "PAYEE")
        memo = _extract_ofx_tag(block, "MEMO")
        vendor = (name or memo or "Unknown Bank Payee").strip()[:160]
        desc_parts = [p for p in (memo, f"[FITID:{fitid}]" if fitid else "") if p]
        tx_type = "income" if signed_amt > 0 or trntype in {"CREDIT", "DEP"} else "expense"
        items.append(
            {
                "external_id": fitid or None,
                "tx_date": dtposted,
                "vendor": vendor,
                "description": " ".join(desc_parts)[:500],
                "amount": round(abs(signed_amt), 2),
                "tx_type": tx_type,
            }
        )
    return items


def parse_plaid_sync_payload(transactions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize Plaid `/transactions/sync` objects into ledger transaction dicts."""
    items: list[dict[str, Any]] = []
    for raw in transactions:
        amt_raw = raw.get("amount")
        if amt_raw is None:
            continue
        try:
            signed_amt = float(amt_raw)
        except (TypeError, ValueError):
            continue
        if signed_amt == 0:
            continue

        tx_id = str(raw.get("transaction_id") or "").strip()
        tx_date = str(raw.get("date") or raw.get("authorized_date") or "2026-11-15").strip()[:16]
        vendor = str(
            raw.get("merchant_name") or raw.get("name") or "Unknown Plaid Merchant"
        ).strip()[:160]
        pfc = raw.get("personal_finance_category") or {}
        primary_cat = str(pfc.get("primary") or "") if isinstance(pfc, dict) else ""
        base_name = str(raw.get("name") or "").strip()
        desc_parts = [
            p
            for p in (
                base_name,
                f"Category:{primary_cat}" if primary_cat else "",
                f"[PLAID:{tx_id}]" if tx_id else "",
            )
            if p
        ]
        # In Plaid API, positive amounts are money leaving the account (expense).
        tx_type = "income" if signed_amt < 0 else "expense"
        items.append(
            {
                "external_id": tx_id or None,
                "tx_date": tx_date,
                "vendor": vendor,
                "description": " ".join(desc_parts)[:500],
                "amount": round(abs(signed_amt), 2),
                "tx_type": tx_type,
            }
        )
    return items
