"""Google Sheets → Expenses sync (secure OAuth per integration playbook).

Design
------
* 3-legged OAuth (user connects their own Google account). Credentials read from
  env (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET); the flow goes live once set.
* Tokens stored encrypted (Fernet, key derived from JWT_SECRET) in `google_tokens`.
* A sheet config (spreadsheet id, tab, header flag, column order) lives in
  `sheet_configs`.
* Sync reads the whole tab and reconciles it into `expenses`:
    - external_id = "{spreadsheet_id}:{tab}:{row_number}"  -> stable per row
    - row_hash    = content hash -> detects EDITED rows
    - rows missing from the sheet on a later sync are soft-deleted (is_deleted)
  This gives idempotent re-sync, duplicate protection (unique partial index on
  source_system+external_id) and clear edit/delete handling.
* Every run writes a `sync_logs` entry (created/updated/deleted/failed counts).
"""
import os
import base64
import hashlib
import secrets
import asyncio
import warnings
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Body
from fastapi.responses import RedirectResponse
from cryptography.fernet import Fernet
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials

from database import db, now_iso
from auth import get_current_user

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
    "openid",
]
REQUIRED_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"

DEFAULT_COLUMNS = ["date", "category", "description", "vendor", "amount"]

oauth_router = APIRouter(prefix="/oauth/sheets", tags=["google-sheets-oauth"])
sheets_router = APIRouter(prefix="/sheets", tags=["google-sheets"])


# --------------------------------------------------------------------------- #
# config / helpers
# --------------------------------------------------------------------------- #
def _client_id() -> str:
    return os.environ.get("GOOGLE_CLIENT_ID", "")


def _client_secret() -> str:
    return os.environ.get("GOOGLE_CLIENT_SECRET", "")


def _redirect_uri() -> str:
    return os.environ["FRONTEND_URL"].rstrip("/") + "/api/oauth/sheets/callback"


def is_configured() -> bool:
    return bool(_client_id() and _client_secret())


def _fernet() -> Fernet:
    raw = hashlib.sha256(os.environ["JWT_SECRET"].encode()).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def _enc(value: str) -> str:
    if value is None:
        return None
    return _fernet().encrypt(value.encode()).decode()


def _dec(value: str) -> str:
    if value is None:
        return None
    return _fernet().decrypt(value.encode()).decode()


def _client_config() -> dict:
    return {
        "web": {
            "client_id": _client_id(),
            "client_secret": _client_secret(),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }


def _extract_spreadsheet_id(url_or_id: str) -> str:
    if "/spreadsheets/d/" in url_or_id:
        part = url_or_id.split("/spreadsheets/d/")[1]
        return part.split("/")[0]
    return url_or_id.strip()


async def ensure_indexes():
    await db.expenses.create_index(
        [("source_system", 1), ("external_id", 1)],
        unique=True,
        partialFilterExpression={"source_system": "google_sheets"},
    )
    await db.oauth_states.create_index("created_at", expireAfterSeconds=600)


# --------------------------------------------------------------------------- #
# token storage
# --------------------------------------------------------------------------- #
async def _save_tokens(user_id: str, creds: Credentials, email: str | None):
    expires = creds.expiry
    if expires and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    await db.google_tokens.update_one(
        {"user_id": user_id},
        {"$set": {
            "user_id": user_id,
            "access_token": _enc(creds.token),
            "refresh_token": _enc(creds.refresh_token) if creds.refresh_token else None,
            "expires_at": expires.isoformat() if expires else None,
            "token_uri": creds.token_uri,
            "email": email,
            "updated_at": now_iso(),
        }},
        upsert=True,
    )


async def _get_creds(user_id: str) -> Credentials:
    token = await db.google_tokens.find_one({"user_id": user_id})
    if not token:
        raise HTTPException(status_code=400, detail="Google account not connected")
    creds = Credentials(
        token=_dec(token["access_token"]),
        refresh_token=_dec(token["refresh_token"]) if token.get("refresh_token") else None,
        token_uri=token.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=_client_id(),
        client_secret=_client_secret(),
        scopes=SCOPES,
    )
    expires_at = token.get("expires_at")
    expired = True
    if expires_at:
        exp = datetime.fromisoformat(expires_at)
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        expired = datetime.now(timezone.utc) >= exp
    if expired and creds.refresh_token:
        await asyncio.to_thread(creds.refresh, GoogleRequest())
        await _save_tokens(user_id, creds, token.get("email"))
    return creds


# --------------------------------------------------------------------------- #
# OAuth flow
# --------------------------------------------------------------------------- #
@oauth_router.get("/login")
async def sheets_login(user=Depends(get_current_user)):
    if not is_configured():
        raise HTTPException(status_code=400,
                            detail="Google OAuth not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.")
    flow = Flow.from_client_config(_client_config(), scopes=SCOPES, redirect_uri=_redirect_uri())
    url, state = flow.authorization_url(access_type="offline", prompt="consent",
                                        include_granted_scopes="true")
    await db.oauth_states.insert_one({
        "state": state, "user_id": user["id"],
        "created_at": datetime.now(timezone.utc),
    })
    return RedirectResponse(url)


@oauth_router.get("/callback")
async def sheets_callback(state: str, code: str = None, error: str = None):
    frontend = os.environ["FRONTEND_URL"].rstrip("/")
    if error:
        return RedirectResponse(f"{frontend}/?sheets=error")
    st = await db.oauth_states.find_one({"state": state})
    if not st:
        return RedirectResponse(f"{frontend}/?sheets=error")
    user_id = st["user_id"]
    await db.oauth_states.delete_one({"state": state})

    flow = Flow.from_client_config(_client_config(), scopes=SCOPES, redirect_uri=_redirect_uri())
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            await asyncio.to_thread(flow.fetch_token, code=code)
    except Exception as e:
        logger.error(f"Google token exchange failed: {e}")
        return RedirectResponse(f"{frontend}/?sheets=error")

    creds = flow.credentials
    granted = set(creds.scopes or [])
    if REQUIRED_SCOPE not in granted:
        return RedirectResponse(f"{frontend}/?sheets=scope_error")

    email = None
    try:
        oauth2 = build("oauth2", "v2", credentials=creds)
        info = await asyncio.to_thread(lambda: oauth2.userinfo().get().execute())
        email = info.get("email")
    except Exception:
        pass

    await _save_tokens(user_id, creds, email)
    return RedirectResponse(f"{frontend}/?sheets=connected")


# --------------------------------------------------------------------------- #
# sheet config + status
# --------------------------------------------------------------------------- #
@sheets_router.get("/status")
async def sheets_status(user=Depends(get_current_user)):
    token = await db.google_tokens.find_one({"user_id": user["id"]})
    config = await db.sheet_configs.find_one({"user_id": user["id"]}, {"_id": 0})
    last_log = await db.sync_logs.find_one(
        {"source_system": "google_sheets"}, sort=[("_id", -1)])
    if last_log:
        last_log["id"] = str(last_log.pop("_id"))
    active = await db.expenses.count_documents(
        {"source_system": "google_sheets", "is_deleted": {"$ne": True}})
    deleted = await db.expenses.count_documents(
        {"source_system": "google_sheets", "is_deleted": True})
    return {
        "configured": is_configured(),
        "connected": bool(token),
        "email": token.get("email") if token else None,
        "config": config,
        "last_sync": last_log,
        "synced_active": active,
        "synced_deleted": deleted,
        "default_columns": DEFAULT_COLUMNS,
    }


@sheets_router.post("/config")
async def save_config(payload: dict = Body(...), user=Depends(get_current_user)):
    spreadsheet_id = _extract_spreadsheet_id(payload.get("spreadsheet_url", ""))
    if not spreadsheet_id:
        raise HTTPException(status_code=400, detail="A valid spreadsheet URL or ID is required")
    columns = payload.get("columns") or DEFAULT_COLUMNS
    if "amount" not in columns:
        raise HTTPException(status_code=400, detail="Column mapping must include 'amount'")
    doc = {
        "user_id": user["id"],
        "spreadsheet_id": spreadsheet_id,
        "spreadsheet_url": payload.get("spreadsheet_url", ""),
        "tab_name": payload.get("tab_name") or "Sheet1",
        "has_header": bool(payload.get("has_header", True)),
        "columns": columns,
        "updated_at": now_iso(),
    }
    await db.sheet_configs.update_one({"user_id": user["id"]}, {"$set": doc}, upsert=True)
    return {"ok": True, "config": {k: v for k, v in doc.items() if k != "user_id"}}


@sheets_router.post("/disconnect")
async def disconnect(user=Depends(get_current_user)):
    await db.google_tokens.delete_one({"user_id": user["id"]})
    return {"ok": True}


@sheets_router.get("/logs")
async def sheet_logs(user=Depends(get_current_user)):
    logs = await db.sync_logs.find({"source_system": "google_sheets"}).sort("_id", -1).to_list(20)
    for l in logs:
        l["id"] = str(l.pop("_id"))
    return logs


# --------------------------------------------------------------------------- #
# sync
# --------------------------------------------------------------------------- #
def _cell(row, idx):
    return row[idx].strip() if idx < len(row) and row[idx] is not None else ""


def _parse_amount(raw: str) -> float:
    if not raw:
        return 0.0
    cleaned = raw.replace("₹", "").replace("Rs.", "").replace("Rs", "").replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def _row_hash(values: list) -> str:
    return hashlib.sha256("|".join(values).encode()).hexdigest()


@sheets_router.post("/sync")
async def run_sync(user=Depends(get_current_user)):
    if not is_configured():
        raise HTTPException(status_code=400, detail="Google OAuth not configured")
    cfg = await db.sheet_configs.find_one({"user_id": user["id"]})
    if not cfg:
        raise HTTPException(status_code=400, detail="No sheet configured. Save a sheet config first.")

    spreadsheet_id = cfg["spreadsheet_id"]
    tab = cfg["tab_name"]
    columns = cfg.get("columns", DEFAULT_COLUMNS)
    has_header = cfg.get("has_header", True)

    prior = await db.expenses.count_documents({"source_system": "google_sheets"})
    sync_type = "incremental" if prior > 0 else "full"
    started = now_iso()
    started_dt = datetime.now(timezone.utc)

    creds = await _get_creds(user["id"])
    try:
        service = build("sheets", "v4", credentials=creds)
        result = await asyncio.to_thread(
            lambda: service.spreadsheets().values().get(
                spreadsheetId=spreadsheet_id, range=tab).execute())
        rows = result.get("values", [])
    except Exception as e:
        logger.error(f"Sheet read failed: {e}")
        await db.sync_logs.insert_one({
            "source_system": "google_sheets", "sync_type": sync_type, "entity": "expenses",
            "status": "failed", "records_fetched": 0, "records_created": 0,
            "records_updated": 0, "records_deleted": 0, "records_failed": 0,
            "started_at": started, "finished_at": now_iso(),
            "error_message": str(e)[:300], "triggered_by": user["email"], "created_at": now_iso(),
        })
        raise HTTPException(status_code=400, detail=f"Failed to read sheet: {e}")

    if has_header and rows:
        rows = rows[1:]
    start_row = 2 if has_header else 1

    prefix = f"{spreadsheet_id}:{tab}:"
    created = updated = deleted = failed = 0
    seen_ids = []

    for i, row in enumerate(rows):
        row_number = start_row + i
        ext_id = f"{prefix}{row_number}"
        try:
            values = [_cell(row, idx) for idx in range(len(columns))]
            data = {columns[idx]: values[idx] for idx in range(len(columns))}
            amount = _parse_amount(data.get("amount", ""))
            desc = data.get("description", "")
            # skip blank rows
            if amount == 0.0 and not desc and not data.get("vendor", ""):
                continue
            seen_ids.append(ext_id)
            rhash = _row_hash(values)
            fields = {
                "source_system": "google_sheets",
                "external_id": ext_id,
                "category": (data.get("category") or "other").lower() or "other",
                "description": desc or None,
                "vendor": data.get("vendor") or None,
                "amount": amount,
                "expense_date": data.get("date") or None,
                "is_recurring": False,
                "recurrence": None,
                "created_by": user["id"],
                "is_deleted": False,
                "sheet_row": row_number,
                "row_hash": rhash,
                "last_synced_at": now_iso(),
                "updated_at": now_iso(),
            }
            existing = await db.expenses.find_one(
                {"source_system": "google_sheets", "external_id": ext_id})
            if not existing:
                fields["created_at"] = now_iso()
                await db.expenses.insert_one(fields)
                created += 1
            elif existing.get("row_hash") != rhash or existing.get("is_deleted"):
                await db.expenses.update_one({"_id": existing["_id"]}, {"$set": fields})
                updated += 1
        except Exception as e:
            logger.error(f"Row {row_number} failed: {e}")
            failed += 1

    # soft-delete rows no longer present in the sheet
    to_delete = db.expenses.find({
        "source_system": "google_sheets",
        "external_id": {"$regex": f"^{prefix}", "$nin": seen_ids},
        "is_deleted": {"$ne": True},
    })
    async for doc in to_delete:
        await db.expenses.update_one(
            {"_id": doc["_id"]},
            {"$set": {"is_deleted": True, "deleted_at": now_iso(), "updated_at": now_iso()}})
        deleted += 1

    finished = now_iso()
    duration_ms = int((datetime.now(timezone.utc) - started_dt).total_seconds() * 1000)
    log = {
        "source_system": "google_sheets", "sync_type": sync_type, "entity": "expenses",
        "status": "success" if failed == 0 else "partial",
        "records_fetched": len(seen_ids), "records_created": created,
        "records_updated": updated, "records_deleted": deleted, "records_failed": failed,
        "started_at": started, "finished_at": finished, "duration_ms": duration_ms,
        "cursor": finished, "error_message": None, "triggered_by": user["email"],
        "created_at": now_iso(),
    }
    await db.sync_logs.insert_one(log)
    return {"ok": True, "sync_type": sync_type, "created": created, "updated": updated,
            "deleted": deleted, "failed": failed, "fetched": len(seen_ids)}
