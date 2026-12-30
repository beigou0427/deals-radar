#!/usr/bin/env python3
"""deals verify — aligned to the real deals.json schema {updated_at, items[]}.

Staging implementation (2026-12-29), per deals-schema-align-20261229.md.
Stdlib only. Exit 0 = PASS (warnings allowed), exit 1 = BLOCKED.

Hard blocks:
  - root not an object / items missing, not a list, or empty
  - root updated_at missing/unparseable, or older than 48h vs --now
  - item id missing/empty or duplicated
  - item url missing/empty or scheme not http/https
  - item deal_price empty
  - item filter_pass empty
  - item expires_at present but unparseable or already expired
    (date-only expires_at is valid through end of that date, in --now's tz)
  - item scratch_card=true without a non-empty affiliate_link

Warnings (counted in warn_counts, never block):
  - expiry_unverifiable: expires_at missing (expiry not checked for that item)
  - checked_at_missing / checked_at_stale_gt_48h
  - title_url_duplicate: same title+url pair seen again

Explicitly NOT checked (reported in not_checked, never implied as passed):
  - spec_truth: deal_price is a descriptive string; price/spec truth is
    verified at production time by clicking through, not by this gate.
  - per_item_freshness: items carry no per-item updated_at; only the root
    updated_at freshness is gated.
"""
import json
import sys
from datetime import datetime, time, timedelta, timezone
from urllib.parse import urlparse

NOT_CHECKED = ["spec_truth", "per_item_freshness"]
ROOT_MAX_AGE = timedelta(hours=48)


def parse_dt(value, fallback_tz, date_only_end_of_day=False):
    """Parse an ISO date or datetime. Return aware datetime or None.

    Date-only values resolve to end-of-day (23:59:59) in fallback_tz,
    matching expiry semantics: an offer expiring 2026-12-29 is still
    valid during 2026-12-29.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            day = datetime.strptime(text, "%Y-%m-%d").date()
            end = time(23, 59, 59) if date_only_end_of_day else time(0, 0, 0)
            return datetime.combine(day, end, tzinfo=fallback_tz)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=fallback_tz)
    return dt


def non_empty(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return True
    return False


def verify(data, now):
    errors = []
    warn_counts = {
        "expiry_unverifiable": 0,
        "checked_at_missing": 0,
        "checked_at_stale_gt_48h": 0,
        "title_url_duplicate": 0,
        "checked_at_invalid": 0,
    }

    def err(code, index=None, item_id=None, detail=""):
        errors.append(
            {"code": code, "index": index, "id": item_id, "detail": detail}
        )

    if not isinstance(data, dict):
        err("root_must_be_object", detail=f"got {type(data).__name__}")
        return errors, warn_counts, 0

    root_updated = parse_dt(data.get("updated_at"), now.tzinfo)
    if root_updated is None:
        err("root_updated_at_missing_or_invalid",
            detail=repr(data.get("updated_at")))
    elif root_updated - now > timedelta(minutes=10):
        err("root_updated_at_in_future",
            detail=f"updated_at={data.get('updated_at')} now={now.isoformat()}")
    elif now - root_updated > ROOT_MAX_AGE:
        err("root_updated_at_stale_gt_48h",
            detail=f"updated_at={data.get('updated_at')} now={now.isoformat()}")

    items = data.get("items")
    if not isinstance(items, list):
        err("items_missing_or_not_array", detail=f"got {type(items).__name__}")
        return errors, warn_counts, 0
    if not items:
        err("empty_items")
        return errors, warn_counts, 0

    seen_ids = {}
    seen_title_url = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            err("item_must_be_object", index=index,
                detail=f"got {type(item).__name__}")
            continue

        item_id = item.get("id")
        if isinstance(item_id, str):
            item_id = item_id.strip()
        if not isinstance(item_id, str) or not item_id:
            err("id_missing_or_empty", index=index)
            item_id = None
        elif item_id in seen_ids:
            err("id_duplicate", index=index, item_id=item_id,
                detail=f"first seen at index {seen_ids[item_id]}")
        else:
            seen_ids[item_id] = index

        url = item.get("url")
        if not isinstance(url, str) or not url.strip():
            err("url_missing_or_empty", index=index, item_id=item_id)
            url = None
        else:
            parsed_url = urlparse(url.strip())
            if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
                err("url_invalid_scheme_or_host", index=index, item_id=item_id,
                    detail=url.strip()[:80])

        if not non_empty(item.get("deal_price")):
            err("deal_price_missing_or_empty", index=index, item_id=item_id)

        filter_pass = item.get("filter_pass")
        if (not isinstance(filter_pass, str) or not filter_pass.strip()
                or filter_pass.strip().lower() in
                ("false", "no", "fail", "failed", "0", "none", "null",
                 "否", "未通過", "不通過")):
            err("filter_pass_missing_or_invalid", index=index, item_id=item_id,
                detail=repr(filter_pass)[:80])

        expires_raw = item.get("expires_at")
        if expires_raw is None or (isinstance(expires_raw, str)
                                   and not expires_raw.strip()):
            warn_counts["expiry_unverifiable"] += 1
        else:
            expires = parse_dt(expires_raw, now.tzinfo, date_only_end_of_day=True)
            if expires is None:
                err("expires_at_invalid", index=index, item_id=item_id,
                    detail=repr(expires_raw))
            elif expires < now:
                err("expires_at_expired", index=index, item_id=item_id,
                    detail=f"expires_at={expires_raw} now={now.isoformat()}")

        scratch = item.get("scratch_card")
        if scratch is not None and not isinstance(scratch, bool):
            err("scratch_card_must_be_boolean", index=index, item_id=item_id,
                detail=repr(scratch)[:80])
        elif scratch is True:
            affiliate = item.get("affiliate_link")
            parsed_aff = (urlparse(affiliate.strip())
                          if isinstance(affiliate, str) and affiliate.strip()
                          else None)
            if (parsed_aff is None
                    or parsed_aff.scheme not in ("http", "https")
                    or not parsed_aff.netloc):
                err("scratch_card_without_affiliate_link",
                    index=index, item_id=item_id)

        checked_raw = item.get("checked_at")
        if checked_raw is None or (isinstance(checked_raw, str)
                                   and not checked_raw.strip()):
            warn_counts["checked_at_missing"] += 1
        else:
            checked = parse_dt(checked_raw, now.tzinfo)
            if checked is None:
                warn_counts["checked_at_invalid"] += 1
            elif now - checked > ROOT_MAX_AGE:
                warn_counts["checked_at_stale_gt_48h"] += 1

        title = item.get("title")
        if isinstance(title, str) and title.strip() and isinstance(url, str) and url.strip():
            key = (title.strip(), url.strip())
            if key in seen_title_url:
                warn_counts["title_url_duplicate"] += 1
            else:
                seen_title_url.add(key)

    return errors, warn_counts, len(items)


def main(argv):
    now = None
    path = None
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == "--now" and i + 1 < len(argv):
            now = parse_dt(argv[i + 1], timezone.utc)
            if now is None:
                print(json.dumps({"status": "BLOCKED", "errors": [
                    {"code": "now_unparseable", "detail": argv[i + 1]}]}))
                return 1
            i += 2
        elif arg.startswith("--now="):
            now = parse_dt(arg[len("--now="):], timezone.utc)
            if now is None:
                print(json.dumps({"status": "BLOCKED", "errors": [
                    {"code": "now_unparseable", "detail": arg}]}))
                return 1
            i += 1
        elif path is None:
            path = arg
            i += 1
        else:
            print(json.dumps({"status": "BLOCKED", "errors": [
                {"code": "unexpected_argument", "detail": arg}]}))
            return 1

    if path is None:
        print(json.dumps({"status": "BLOCKED", "errors": [
            {"code": "usage", "detail": "verify.py [--now ISO8601] <deals.json>"}]}))
        return 1
    if now is None:
        now = datetime.now(timezone.utc).astimezone()

    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        print(json.dumps({
            "status": "BLOCKED",
            "input": path,
            "now": now.isoformat(),
            "errors": [{"code": "input_unreadable_or_invalid_json",
                        "detail": str(exc)}],
            "warn_counts": {},
            "not_checked": NOT_CHECKED,
        }, ensure_ascii=False, indent=2))
        return 1

    errors, warn_counts, item_count = verify(data, now)
    status = "BLOCKED" if errors else "PASS"
    print(json.dumps({
        "status": status,
        "input": path,
        "now": now.isoformat(),
        "item_count": item_count,
        "error_count": len(errors),
        "errors": errors,
        "warn_counts": warn_counts,
        "not_checked": NOT_CHECKED,
    }, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
