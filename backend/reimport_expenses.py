"""One-time clean re-import of the authoritative ShineClub expense sheets.

The expenses collection had duplicate imports from several prior uploads. This
resets it to the single authoritative workbook (company money + partner register)
and stores orig_category so the classification service works. Undated partner
"startup" expenses get an estimated date within the stated April/May 2026 window
so they respect date ranges (flagged date_estimated=true).
"""
import asyncio
import os
import re
from datetime import datetime

import openpyxl
from motor.motor_asyncio import AsyncIOMotorClient

FILE = os.path.join(os.path.dirname(__file__), "data", "shineclub_expenses.xlsx")
ESTIMATED_STARTUP_DATE = "2026-05-01"  # startup expenses "probably april/may 2026"

# keyword display category (mirrors expenses._KEYWORDS, deterministic)
_KEYWORDS = [
    (["shiprocket", "shipping recharge", "courier", "delivery", "logistics", "awb", "rto"], "Shipping & Logistics"),
    (["facebook", "meta ad", "instagram", "insta", "google ads", "promo", "advert"], "Marketing & Advertising"),
    (["stock", "piece", "peice", "towel", "inventory", "raw material"], "Inventory / Raw Material"),
    (["packaging", "box", "mailer", "pouch", "bubble", "tape"], "Packaging"),
    (["shopify", "gemini", "software", "subscription", "saas", "canva", "domain"], "Software & Subscriptions"),
    (["mouse", "printer", "mic", "asset", "laptop", "camera", "tripod", "equipment"], "Equipment / Assets"),
    (["salary", "freelanc", "video edit", "naman", "lakshay", "editor", "designer"], "Salaries / Freelancers"),
    (["bank", "pnb", "payment fee", "gateway fee"], "Banking / Payment Fees"),
    (["petrol", "fuel", "travel", "uber", "ola", "cab", "diesel"], "Travel & Fuel"),
    (["gst", "legal", "account", "documentation", "compliance", "registration"], "Legal / Accounting / GST"),
    (["sim", "mobile", "phone", "internet", "wifi", "recharge sim"], "Communication"),
    (["sample", "r&d", "prototype"], "Samples / R&D"),
]


def kw_cat(desc):
    d = (desc or "").lower()
    for keys, cat in _KEYWORDS:
        if any(k in d for k in keys):
            return cat
    return "Miscellaneous"


def money(v):
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^0-9.]", "", str(v))
    return float(s) if s else 0.0


def now_iso():
    return datetime.utcnow().isoformat()


async def main():
    c = AsyncIOMotorClient(os.environ["MONGO_URL"])
    db = c[os.environ["DB_NAME"]]

    wb = openpyxl.load_workbook(FILE, data_only=True)
    docs = []

    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        title = ws.title.lower()
        if "company money" in title or "expenses from company" in title:
            # Date | Category(item) | Amount | Notes
            for r in rows[1:]:
                if r[0] is None and r[1] is None:
                    continue
                item, amt = r[1], money(r[2])
                if not item or amt == 0:
                    continue
                d = r[0]
                date = d.date().isoformat() if isinstance(d, datetime) else None
                docs.append({
                    "description": str(item).strip(), "amount": amt,
                    "source_type": "company_account", "paid_by": None,
                    "date": date, "date_estimated": False,
                    "notes": (str(r[3]).strip() if r[3] else None),
                    "orig_category": None,  # company sheet category == item text
                    "category": kw_cat(item), "ai_category": kw_cat(item),
                    "source_file": "shineclub_expenses.xlsx", "imported": True,
                    "created_at": now_iso(), "updated_at": now_iso(),
                })
        else:
            # partner register: header at row idx 3 -> Date|Ref|Description|Category|PaidBy|Hamza|Abdullah|Total|Notes
            for r in rows[4:]:
                desc, cat, paid = r[2], r[3], r[4]
                ham, abd, total = money(r[5]), money(r[6]), money(r[7])
                notes = r[8] if len(r) > 8 else None
                if not desc:
                    continue
                d0 = r[0]
                date = d0.date().isoformat() if isinstance(d0, datetime) else ESTIMATED_STARTUP_DATE
                estimated = not isinstance(d0, datetime)
                splits = []
                if ham > 0:
                    splits.append(("Hamza", ham))
                if abd > 0:
                    splits.append(("Abdullah", abd))
                if not splits and total > 0:
                    splits.append((str(paid).strip() if paid else None, total))
                for pb, amt in splits:
                    docs.append({
                        "description": str(desc).strip(), "amount": amt,
                        "source_type": "partner_personal", "paid_by": pb,
                        "date": date, "date_estimated": estimated,
                        "notes": (str(notes).strip() if notes else None),
                        "orig_category": (str(cat).strip() if cat else None),
                        "category": kw_cat(desc), "ai_category": kw_cat(desc),
                        "source_file": "shineclub_expenses.xlsx", "imported": True,
                        "created_at": now_iso(), "updated_at": now_iso(),
                    })

    deleted = (await db.expenses.delete_many({})).deleted_count
    await db.duplicate_dismissals.delete_many({})
    res = await db.expenses.insert_many(docs)
    print(f"deleted {deleted} old expenses; inserted {len(res.inserted_ids)} clean rows")

    # summary via the authoritative classifier
    import expense_classification as exp_cls
    for label, q in [("company", {"source_type": "company_account"}),
                     ("partner", {"source_type": "partner_personal"}),
                     ("ALL", {})]:
        agg = await exp_cls.compute_operating(db, None, None) if not q else None
        got = await db.expenses.find(q).to_list(10000)
        from collections import defaultdict
        b = defaultdict(float)
        for x in got:
            b[exp_cls.bucket_of(x)] += x.get("amount") or 0
        print(f"{label}: operating Rs {round(b['operating'],2)} | "
              f"inventory {round(b['inventory'],2)} shipping {round(b['shipping'],2)} "
              f"meta {round(b['meta'],2)} transfer {round(b['transfer'],2)}")


if __name__ == "__main__":
    asyncio.run(main())
