import os
import re
import json
import socket
import shutil
import sqlite3
import hashlib
import secrets
import csv
import io
from datetime import datetime, timedelta
from typing import List
from fastapi import FastAPI, Request, Form, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

app = FastAPI(title="Cali Star ERP SaaS")
os.makedirs("static", exist_ok=True)
os.makedirs("static/logos", exist_ok=True)
os.makedirs("static/bills", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")
DB_NAME = "cali_star_saas.db"

ALLOWED_BUSINESS_TYPES = [
    "Retailer",
    "Wholesaler",
    "Distributor",
    "Manufacturer",
    "Services",
    "Cafe & Restaurant",
]

# --- BIKRAM SAMBAT (B.S.) <-> A.D. CALENDAR ENGINE (2075 - 2090 B.S.) ---
BS_CALENDAR = {
    2075: [31, 31, 32, 31, 31, 31, 30, 29, 30, 29, 30, 30],
    2076: [31, 32, 31, 32, 31, 30, 30, 30, 29, 29, 30, 30],
    2077: [31, 32, 31, 32, 31, 30, 30, 30, 29, 30, 29, 31],
    2078: [31, 31, 31, 32, 31, 31, 30, 29, 30, 29, 30, 30],
    2079: [31, 31, 32, 31, 31, 31, 30, 29, 30, 29, 30, 30],
    2080: [31, 32, 31, 32, 31, 30, 30, 30, 29, 29, 30, 30],
    2081: [31, 32, 31, 32, 31, 30, 30, 30, 29, 30, 29, 31],
    2082: [31, 31, 32, 31, 31, 31, 30, 29, 30, 29, 30, 30],
    2083: [31, 31, 32, 31, 31, 31, 30, 29, 30, 29, 30, 30],
    2084: [31, 32, 31, 32, 31, 30, 30, 30, 29, 29, 30, 30],
    2085: [31, 32, 31, 32, 31, 30, 30, 30, 29, 30, 29, 31],
    2086: [31, 31, 32, 31, 31, 31, 30, 29, 30, 29, 30, 30],
    2087: [31, 31, 32, 31, 31, 31, 30, 29, 30, 29, 30, 30],
    2088: [31, 32, 31, 32, 31, 30, 30, 30, 29, 29, 30, 30],
    2089: [31, 32, 31, 32, 31, 30, 30, 30, 29, 30, 29, 31],
    2090: [31, 31, 32, 31, 31, 31, 30, 29, 30, 29, 30, 30],
}
BS_MONTH_NAMES = [
    "Baishakh", "Jestha", "Ashadh", "Shrawan", "Bhadra", "Ashwin",
    "Kartik", "Mangsir", "Poush", "Magh", "Falgun", "Chaitra"
]
BS_REF_AD = datetime(2018, 4, 14).date()

def ad_to_bs(ad_str: str) -> str:
    try:
        ad_dt = datetime.strptime(ad_str.strip()[:10], "%Y-%m-%d").date()
        diff = (ad_dt - BS_REF_AD).days
        if diff < 0:
            return ad_str
        for y in sorted(BS_CALENDAR.keys()):
            for m_idx, dim in enumerate(BS_CALENDAR[y]):
                if diff < dim:
                    return f"{y:04d}-{m_idx + 1:02d}-{diff + 1:02d}"
                diff -= dim
        return ad_str
    except Exception:
        return ad_str

def bs_to_ad(bs_str: str) -> str:
    try:
        parts = bs_str.strip().replace("/", "-").split("-")
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        if y not in BS_CALENDAR or not (1 <= m <= 12):
            return datetime.today().strftime("%Y-%m-%d")
        d = max(1, min(d, BS_CALENDAR[y][m - 1]))
        total_days = 0
        for yr in sorted(BS_CALENDAR.keys()):
            if yr < y:
                total_days += sum(BS_CALENDAR[yr])
            elif yr == y:
                total_days += sum(BS_CALENDAR[yr][:m - 1]) + (d - 1)
                break
        return (BS_REF_AD + timedelta(days=total_days)).strftime("%Y-%m-%d")
    except Exception:
        return datetime.today().strftime("%Y-%m-%d")

def resolve_dates(date_ad: str, date_bs: str, date_mode: str = "BOTH"):
    date_ad = (date_ad or "").strip()
    date_bs = (date_bs or "").strip().replace("/", "-")
    if date_mode == "BS" and date_bs:
        final_ad = bs_to_ad(date_bs)
        final_bs = ad_to_bs(final_ad)
    elif date_ad:
        final_ad = date_ad
        final_bs = date_bs if date_bs else ad_to_bs(final_ad)
    elif date_bs:
        final_ad = bs_to_ad(date_bs)
        final_bs = ad_to_bs(final_ad)
    else:
        final_ad = datetime.today().strftime("%Y-%m-%d")
        final_bs = ad_to_bs(final_ad)
    return final_ad, final_bs

def sanitize_business_types(raw_types: List[str]) -> str:
    cleaned = []
    for bt in (raw_types or []):
        val = bt.strip()
        if val in ALLOWED_BUSINESS_TYPES and val not in cleaned:
            cleaned.append(val)
    return ", ".join(cleaned)

def default_flags_for_business(btypes_csv: str, tax_type: str):
    b_list = [b.strip() for b in (btypes_csv or "").split(",") if b.strip()]
    is_service_only = (b_list == ["Services"])
    is_cafe = ("Cafe & Restaurant" in b_list)
    is_vat = (tax_type.upper() == "VAT")
    return {
        "show_sales_vat": 1 if is_vat else 0,
        "show_purchase_vat": 1 if is_vat else 0,
        "show_tds": 1 if is_vat else 0,
        "show_pos": 1 if is_cafe else 0,
        "show_hscode": 0 if is_service_only else 1,
        "show_purchase_rate": 0 if is_service_only else 1,
        "show_stock": 0 if is_service_only else 1,
    }

def default_permissions_for_role(role_label: str):
    r = (role_label or "").strip()
    if "Owner" in r or "Admin" in r:
        return {"can_edit": 1, "can_delete": 1, "can_manage_users": 1, "can_view_reports": 1}
    if "Accountant" in r:
        return {"can_edit": 1, "can_delete": 1, "can_manage_users": 0, "can_view_reports": 1}
    if "Auditor" in r or "Read-Only" in r:
        return {"can_edit": 0, "can_delete": 0, "can_manage_users": 0, "can_view_reports": 1}
    return {"can_edit": 0, "can_delete": 0, "can_manage_users": 0, "can_view_reports": 0}

def enrich_user_perms(user: dict) -> dict:
    u = dict(user)
    perms_str = u.get("permissions") or "Owner / Full Access"
    is_main_admin = (u.get("role") == "client" and ("Owner" in perms_str or "Admin" in perms_str))
    u["is_main_admin"] = is_main_admin
    u["can_edit"] = 1 if is_main_admin else int(u.get("can_edit", 0) or 0)
    u["can_delete"] = 1 if is_main_admin else int(u.get("can_delete", 0) or 0)
    u["can_manage_users"] = 1 if is_main_admin else int(u.get("can_manage_users", 0) or 0)
    u["can_view_reports"] = 1 if (is_main_admin or "Accountant" in perms_str or "Auditor" in perms_str) else int(u.get("can_view_reports", 0) or 0)
    return u

def extract_bill_data_from_file(file_path: str, orig_filename: str) -> dict:
    raw_text = ""
    ocr_used = False
    try:
        import pytesseract
        from PIL import Image
        for win_path in [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ]:
            if os.path.exists(win_path):
                pytesseract.pytesseract.tesseract_cmd = win_path
                break
        if file_path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
            img = Image.open(file_path)
            raw_text = pytesseract.image_to_string(img)
            ocr_used = True
    except Exception:
        ocr_used = False

    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    party_name = ""
    pan_no = ""
    detected_date = ""
    has_vat = False
    items = []
    grand_total = 0.0

    pan_match = re.search(r"(?:PAN|VAT|TPIN)[^\d]{0,10}(\d{9})", raw_text, re.IGNORECASE)
    if not pan_match:
        pan_match = re.search(r"\b([36]\d{8})\b", raw_text)
    if pan_match:
        pan_no = pan_match.group(1)

    if re.search(r"\b(TAX\s*INVOICE|VAT\s*13|13\s*%|V\.A\.T)\b", raw_text, re.IGNORECASE):
        has_vat = True

    date_match = re.search(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", raw_text)
    if date_match:
        y, m, d = int(date_match.group(1)), int(date_match.group(2)), int(date_match.group(3))
        if 1 <= m <= 12 and 1 <= d <= 31:
            detected_date = f"{y:04d}-{m:02d}-{d:02d}"

    skip_words = ("tax invoice", "invoice", "pan bill", "bill", "receipt", "estimate", "date", "pan", "vat", "phone", "tel")
    for ln in lines[:6]:
        if len(ln) >= 3 and not any(sw in ln.lower() for sw in skip_words) and not re.match(r"^[\d\W]+$", ln):
            party_name = re.sub(r"[^A-Za-z0-9\s\.\-&,()]", "", ln).strip()
            if party_name:
                break

    item_skip = ("total", "subtotal", "sub total", "vat", "discount", "taxable", "grand", "net", "amount", "tender", "change", "balance")
    for ln in lines:
        low = ln.lower()
        if any(k in low for k in item_skip):
            nums = re.findall(r"[\d,]+(?:\.\d{1,2})?", ln)
            if nums and ("grand" in low or "total" in low or "net" in low):
                try:
                    val = float(nums[-1].replace(",", ""))
                    if val > grand_total:
                        grand_total = val
                except Exception:
                    pass
            continue

        m3 = re.match(r"^([A-Za-z][A-Za-z0-9\s\-\./()]{2,40}?)\s+(\d+(?:\.\d+)?)\s+([\d,]+(?:\.\d{1,2})?)\s+([\d,]+(?:\.\d{1,2})?)$", ln)
        if m3:
            try:
                desc = m3.group(1).strip()
                qty = float(m3.group(2))
                rate = float(m3.group(3).replace(",", ""))
                if qty > 0 and rate > 0:
                    items.append({"item_name": desc, "hs_code": "", "qty": qty, "rate": rate, "disc_pct": 0})
                    continue
            except Exception:
                pass

        m2 = re.match(r"^([A-Za-z][A-Za-z0-9\s\-\./()]{2,40}?)\s+([\d,]+(?:\.\d{1,2})?)$", ln)
        if m2:
            try:
                desc = m2.group(1).strip()
                amt = float(m2.group(2).replace(",", ""))
                if amt >= 10 and len(desc.split()) <= 6:
                    items.append({"item_name": desc, "hs_code": "", "qty": 1, "rate": amt, "disc_pct": 0})
            except Exception:
                pass

    if not items and grand_total > 0:
        base_est = round(grand_total / 1.13, 2) if has_vat else grand_total
        items.append({"item_name": f"Purchase Bill ({os.path.splitext(orig_filename)[0]})", "hs_code": "", "qty": 1, "rate": base_est, "disc_pct": 0})

    return {
        "ocr_used": ocr_used,
        "party_name": party_name,
        "pan_no": pan_no,
        "detected_date": detected_date,
        "has_vat": has_vat,
        "items": items[:15],
        "raw_preview": raw_text[:400]
    }

def hash_password(password: str, salt: str = None) -> str:
    if not salt:
        salt = secrets.token_hex(16)
    pw_hash = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000).hex()
    return f"{salt}${pw_hash}"

def verify_password(password: str, stored: str) -> bool:
    try:
        salt, pw_hash = stored.split("$")
        return hash_password(password, salt) == stored
    except Exception:
        return False

def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def get_bg_image():
    if os.path.exists("static"):
        for f in os.listdir("static"):
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                return f"/static/{f}"
    return ""

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS tenants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT NOT NULL,
            logo_url TEXT DEFAULT '',
            business_types TEXT DEFAULT '',
            tax_type TEXT DEFAULT 'VAT',
            show_vat INTEGER DEFAULT 1,
            show_sales_vat INTEGER DEFAULT 1,
            show_purchase_vat INTEGER DEFAULT 1,
            show_tds INTEGER DEFAULT 1,
            show_pos INTEGER DEFAULT 0,
            show_hscode INTEGER DEFAULT 1,
            show_purchase_rate INTEGER DEFAULT 1,
            show_stock INTEGER DEFAULT 1,
            show_item_meta INTEGER DEFAULT 1,
            billing_details TEXT DEFAULT '',
            onboarding_done INTEGER DEFAULT 0,
            pan TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            address TEXT DEFAULT '',
            plan_name TEXT DEFAULT '15-Day Trial',
            expiry_date TEXT NOT NULL,
            is_locked INTEGER DEFAULT 0,
            is_deleted INTEGER DEFAULT 0,
            deleted_at TEXT DEFAULT '',
            custom_warning TEXT DEFAULT '',
            created_at TEXT,
            fiscal_year TEXT DEFAULT '2082/83',
            date_mode TEXT DEFAULT 'BOTH',
            opening_cash REAL DEFAULT 0,
            opening_bank REAL DEFAULT 0,
            opening_capital REAL DEFAULT 0
        )
    """)

    t_cols = [r[1] for r in c.execute("PRAGMA table_info(tenants)").fetchall()]
    for col, col_def in [
        ("logo_url", "TEXT DEFAULT ''"),
        ("business_types", "TEXT DEFAULT ''"),
        ("tax_type", "TEXT DEFAULT 'VAT'"),
        ("show_vat", "INTEGER DEFAULT 1"),
        ("show_sales_vat", "INTEGER DEFAULT 1"),
        ("show_purchase_vat", "INTEGER DEFAULT 1"),
        ("show_tds", "INTEGER DEFAULT 1"),
        ("show_pos", "INTEGER DEFAULT 0"),
        ("show_hscode", "INTEGER DEFAULT 1"),
        ("show_purchase_rate", "INTEGER DEFAULT 1"),
        ("show_stock", "INTEGER DEFAULT 1"),
        ("show_item_meta", "INTEGER DEFAULT 1"),
        ("billing_details", "TEXT DEFAULT ''"),
        ("onboarding_done", "INTEGER DEFAULT 0"),
        ("is_deleted", "INTEGER DEFAULT 0"),
        ("deleted_at", "TEXT DEFAULT ''"),
        ("fiscal_year", "TEXT DEFAULT '2082/83'"),
        ("date_mode", "TEXT DEFAULT 'BOTH'"),
        ("opening_cash", "REAL DEFAULT 0"),
        ("opening_bank", "REAL DEFAULT 0"),
        ("opening_capital", "REAL DEFAULT 0"),
    ]:
        if col not in t_cols:
            c.execute(f"ALTER TABLE tenants ADD COLUMN {col} {col_def}")

    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER,
            active_tenant_id INTEGER,
            full_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT DEFAULT 'client',
            permissions TEXT DEFAULT 'Full Access',
            can_edit INTEGER DEFAULT 1,
            can_delete INTEGER DEFAULT 1,
            can_manage_users INTEGER DEFAULT 1,
            can_view_reports INTEGER DEFAULT 1,
            reset_otp TEXT,
            reset_expires TEXT
        )
    """)
    u_cols = [r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()]
    for col, col_def in [
        ("permissions", "TEXT DEFAULT 'Full Access'"),
        ("active_tenant_id", "INTEGER"),
        ("can_edit", "INTEGER DEFAULT 1"),
        ("can_delete", "INTEGER DEFAULT 1"),
        ("can_manage_users", "INTEGER DEFAULT 1"),
        ("can_view_reports", "INTEGER DEFAULT 1"),
    ]:
        if col not in u_cols:
            c.execute(f"ALTER TABLE users ADD COLUMN {col} {col_def}")

    c.execute("""
        CREATE TABLE IF NOT EXISTS user_tenants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            tenant_id INTEGER NOT NULL,
            role_label TEXT DEFAULT 'Owner',
            UNIQUE(user_id, tenant_id)
        )
    """)

    for u in c.execute("SELECT id, tenant_id, active_tenant_id FROM users WHERE tenant_id IS NOT NULL").fetchall():
        c.execute("INSERT OR IGNORE INTO user_tenants (user_id, tenant_id, role_label) VALUES (?, ?, 'Owner')", (u["id"], u["tenant_id"]))
        if not u["active_tenant_id"]:
            c.execute("UPDATE users SET active_tenant_id = ? WHERE id = ?", (u["tenant_id"], u["id"]))

    c.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS vendor_settings (
            id INTEGER PRIMARY KEY,
            vendor_name TEXT,
            vendor_phone TEXT,
            payment_info TEXT,
            default_trial_days INTEGER DEFAULT 15,
            app_version TEXT DEFAULT 'v3.2 Pro',
            pc_app_url TEXT DEFAULT '',
            mobile_app_note TEXT DEFAULT 'Open the Network URL in Chrome/Safari on your phone and tap Add to Home Screen.'
        )
    """)
    vs_cols = [r[1] for r in c.execute("PRAGMA table_info(vendor_settings)").fetchall()]
    for col, col_def in [
        ("app_version", "TEXT DEFAULT 'v3.2 Pro'"),
        ("pc_app_url", "TEXT DEFAULT ''"),
        ("mobile_app_note", "TEXT DEFAULT 'Open the Network URL in Chrome/Safari on your phone and tap Add to Home Screen.'"),
    ]:
        if col not in vs_cols:
            c.execute(f"ALTER TABLE vendor_settings ADD COLUMN {col} {col_def}")

    c.execute("""
        CREATE TABLE IF NOT EXISTS support_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_code TEXT DEFAULT '',
            tenant_id INTEGER NOT NULL,
            company_name TEXT,
            client_name TEXT DEFAULT '',
            client_phone TEXT DEFAULT '',
            user_email TEXT,
            category TEXT DEFAULT 'General',
            subject TEXT NOT NULL,
            message TEXT NOT NULL,
            reply TEXT DEFAULT '',
            status TEXT DEFAULT 'Open',
            created_at TEXT,
            replied_at TEXT
        )
    """)
    st_cols = [r[1] for r in c.execute("PRAGMA table_info(support_tickets)").fetchall()]
    for col, col_def in [
        ("ticket_code", "TEXT DEFAULT ''"),
        ("client_name", "TEXT DEFAULT ''"),
        ("client_phone", "TEXT DEFAULT ''"),
        ("category", "TEXT DEFAULT 'General'"),
    ]:
        if col not in st_cols:
            c.execute(f"ALTER TABLE support_tickets ADD COLUMN {col} {col_def}")

    for row in c.execute("SELECT id FROM support_tickets WHERE ticket_code IS NULL OR ticket_code = ''").fetchall():
        c.execute("UPDATE support_tickets SET ticket_code = ? WHERE id = ?", (f"TKT-{row['id']:04d}", row["id"]))

    c.execute("""
        CREATE TABLE IF NOT EXISTS app_ratings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER NOT NULL,
            company_name TEXT,
            user_email TEXT,
            stars INTEGER DEFAULT 5,
            comment TEXT DEFAULT '',
            created_at TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            party_type TEXT DEFAULT 'Customer',
            pan_no TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            address TEXT DEFAULT ''
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS product_categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT DEFAULT ''
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            item_kind TEXT DEFAULT 'Product',
            category_name TEXT DEFAULT 'General',
            hs_code TEXT DEFAULT '',
            purchase_price REAL DEFAULT 0,
            sales_price REAL DEFAULT 0,
            stock_qty INTEGER DEFAULT 0
        )
    """)
    p_cols = [r[1] for r in c.execute("PRAGMA table_info(products)").fetchall()]
    if "item_kind" not in p_cols:
        c.execute("ALTER TABLE products ADD COLUMN item_kind TEXT DEFAULT 'Product'")
    if "category_name" not in p_cols:
        c.execute("ALTER TABLE products ADD COLUMN category_name TEXT DEFAULT 'General'")
    if "purchase_price" not in p_cols:
        c.execute("ALTER TABLE products ADD COLUMN purchase_price REAL DEFAULT 0")

    c.execute("""
        CREATE TABLE IF NOT EXISTS production_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER NOT NULL,
            batch_no TEXT NOT NULL,
            date TEXT NOT NULL,
            date_bs TEXT DEFAULT '',
            finished_product_id INTEGER,
            finished_product_name TEXT NOT NULL,
            qty_produced REAL DEFAULT 1,
            raw_material_name TEXT DEFAULT '',
            raw_material_qty REAL DEFAULT 0,
            raw_material_cost REAL DEFAULT 0,
            freight_charge REAL DEFAULT 0,
            technician_charge REAL DEFAULT 0,
            making_charge REAL DEFAULT 0,
            other_charge REAL DEFAULT 0,
            total_cost REAL DEFAULT 0,
            unit_cost REAL DEFAULT 0,
            notes TEXT DEFAULT '',
            created_by TEXT DEFAULT '',
            created_at TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS payment_categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            account_type TEXT DEFAULT 'Expense',
            description TEXT DEFAULT ''
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS vouchers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER NOT NULL,
            voucher_no TEXT NOT NULL,
            voucher_type TEXT NOT NULL,
            date TEXT NOT NULL,
            date_bs TEXT DEFAULT '',
            party_name TEXT DEFAULT '',
            category_name TEXT DEFAULT '',
            payment_mode TEXT DEFAULT 'Cash/Bank',
            payment_status TEXT DEFAULT 'Paid',
            gross_subtotal REAL DEFAULT 0,
            discount_type TEXT DEFAULT 'amount',
            discount_value REAL DEFAULT 0,
            discount_amount REAL DEFAULT 0,
            subtotal REAL DEFAULT 0,
            vat_rate REAL DEFAULT 13,
            vat_amount REAL DEFAULT 0,
            tds_rate REAL DEFAULT 0,
            tds_amount REAL DEFAULT 0,
            grand_total REAL DEFAULT 0,
            net_amount REAL DEFAULT 0,
            bill_photo_url TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            created_by TEXT DEFAULT '',
            created_at TEXT
        )
    """)
    v_cols = [r[1] for r in c.execute("PRAGMA table_info(vouchers)").fetchall()]
    for col, col_def in [
        ("date_bs", "TEXT DEFAULT ''"),
        ("gross_subtotal", "REAL DEFAULT 0"),
        ("discount_type", "TEXT DEFAULT 'amount'"),
        ("discount_value", "REAL DEFAULT 0"),
        ("discount_amount", "REAL DEFAULT 0"),
        ("bill_photo_url", "TEXT DEFAULT ''"),
    ]:
        if col not in v_cols:
            c.execute(f"ALTER TABLE vouchers ADD COLUMN {col} {col_def}")

    c.execute("""
        CREATE TABLE IF NOT EXISTS voucher_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            voucher_id INTEGER NOT NULL,
            tenant_id INTEGER NOT NULL,
            item_name TEXT NOT NULL,
            hs_code TEXT DEFAULT '',
            qty REAL DEFAULT 1,
            rate REAL DEFAULT 0,
            disc_pct REAL DEFAULT 0,
            amount REAL DEFAULT 0
        )
    """)
    vi_cols = [r[1] for r in c.execute("PRAGMA table_info(voucher_items)").fetchall()]
    if "disc_pct" not in vi_cols:
        c.execute("ALTER TABLE voucher_items ADD COLUMN disc_pct REAL DEFAULT 0")

    c.execute("""
        CREATE TABLE IF NOT EXISTS journal_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            voucher_id INTEGER NOT NULL,
            tenant_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            date_bs TEXT DEFAULT '',
            voucher_no TEXT NOT NULL,
            account_name TEXT NOT NULL,
            account_group TEXT NOT NULL,
            debit REAL DEFAULT 0,
            credit REAL DEFAULT 0,
            narration TEXT DEFAULT ''
        )
    """)
    j_cols = [r[1] for r in c.execute("PRAGMA table_info(journal_lines)").fetchall()]
    if "date_bs" not in j_cols:
        c.execute("ALTER TABLE journal_lines ADD COLUMN date_bs TEXT DEFAULT ''")

    for row in c.execute("SELECT id, date FROM vouchers WHERE date_bs IS NULL OR date_bs = ''").fetchall():
        c.execute("UPDATE vouchers SET date_bs = ? WHERE id = ?", (ad_to_bs(row["date"]), row["id"]))
    c.execute("UPDATE vouchers SET gross_subtotal = subtotal WHERE gross_subtotal = 0 AND subtotal > 0")
    for row in c.execute("SELECT id, date FROM journal_lines WHERE date_bs IS NULL OR date_bs = ''").fetchall():
        c.execute("UPDATE journal_lines SET date_bs = ? WHERE id = ?", (ad_to_bs(row["date"]), row["id"]))

    c.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            user_email TEXT NOT NULL,
            action TEXT NOT NULL,
            voucher_no TEXT DEFAULT '-',
            details TEXT DEFAULT ''
        )
    """)

    if c.execute("SELECT COUNT(*) FROM vendor_settings").fetchone()[0] == 0:
        c.execute(
            "INSERT INTO vendor_settings (id, vendor_name, vendor_phone, payment_info, default_trial_days, app_version) VALUES (1, ?, ?, ?, 15, 'v3.2 Pro')",
            ("Global Link Nexus Pvt. Ltd.", "9800000000", "Fonepay / Global IME Bank (Sundhara Lalitpur)")
        )

    if c.execute("SELECT COUNT(*) FROM users WHERE role='vendor'").fetchone()[0] == 0:
        c.execute(
            "INSERT INTO users (tenant_id, full_name, email, password_hash, role) VALUES (NULL, ?, ?, ?, 'vendor')",
            ("Vendor Admin", "vendor@calistar.com", hash_password("admin123"))
        )

    if c.execute("SELECT COUNT(*) FROM users WHERE role='support'").fetchone()[0] == 0:
        c.execute(
            "INSERT INTO users (tenant_id, full_name, email, password_hash, role, permissions) VALUES (NULL, ?, ?, ?, 'support', 'Support Team')",
            ("Support Specialist", "support@calistar.com", hash_password("support123"))
        )

    conn.commit()
    conn.close()

init_db()

def seed_tenant_defaults(conn, tenant_id: int):
    c = conn.cursor()
    if c.execute("SELECT COUNT(*) FROM product_categories WHERE tenant_id=?", (tenant_id,)).fetchone()[0] == 0:
        for cat in ["General Goods", "Raw Materials", "Finished Goods", "Services", "Beverages & Food"]:
            c.execute("INSERT INTO product_categories (tenant_id, name, description) VALUES (?, ?, ?)", (tenant_id, cat, f"{cat} category"))
    if c.execute("SELECT COUNT(*) FROM payment_categories WHERE tenant_id=?", (tenant_id,)).fetchone()[0] == 0:
        for pcat in ["Salaries & Wages", "Office Rent", "Printing & Stationery", "Electricity & Water", "Internet & Phone", "Freight & Transport"]:
            c.execute("INSERT INTO payment_categories (tenant_id, name, account_type, description) VALUES (?, ?, 'Expense', ?)", (tenant_id, pcat, f"{pcat} ledger"))

def log_audit(conn, tenant_id: int, user_email: str, action: str, voucher_no: str, details: str):
    conn.execute(
        "INSERT INTO audit_logs (tenant_id, timestamp, user_email, action, voucher_no, details) VALUES (?, ?, ?, ?, ?, ?)",
        (tenant_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), user_email, action, voucher_no, details)
    )

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#0E3175"/><text x="16" y="22" font-size="18" font-family="Arial" font-weight="bold" fill="#34D399" text-anchor="middle">C</text></svg>'
    return Response(content=svg, media_type="image/svg+xml")

def get_current_user(request: Request):
    token = request.cookies.get("session_token")
    if not token:
        return None
    conn = get_db()
    row = conn.execute("""
        SELECT u.* FROM sessions s
        JOIN users u ON s.user_id = u.id
        WHERE s.token = ?
    """, (token,)).fetchone()
    conn.close()
    if not row:
        return None
    user = enrich_user_perms(dict(row))
    if user["role"] == "client":
        user["effective_tenant_id"] = user.get("active_tenant_id") or user.get("tenant_id")
    return user

def check_tenant_access(user: dict):
    tid = user.get("effective_tenant_id") or user.get("tenant_id")
    conn = get_db()
    row = conn.execute("SELECT * FROM tenants WHERE id = ?", (tid,)).fetchone()
    if not row:
        conn.close()
        return False, None, None, None
    tenant = dict(row)
    v_settings = dict(conn.execute("SELECT * FROM vendor_settings WHERE id = 1").fetchone())
    seed_tenant_defaults(conn, tenant["id"])
    conn.commit()
    conn.close()

    if tenant.get("is_deleted", 0) == 1:
        lock_info = {
            "company_name": tenant["company_name"],
            "expiry_date": tenant["expiry_date"],
            "is_deleted": True,
            "reason": f"This company account ({tenant['company_name']}) was marked as Deleted on {tenant.get('deleted_at') or 'record'}. Contact support if you wish to restore your data.",
            "vendor_name": v_settings["vendor_name"],
            "vendor_phone": v_settings["vendor_phone"],
            "payment_info": v_settings["payment_info"]
        }
        return False, tenant, None, lock_info

    today = datetime.today().date()
    exp_date = datetime.strptime(tenant["expiry_date"], "%Y-%m-%d").date()
    days_left = (exp_date - today).days

    if tenant["is_locked"] == 1 or days_left < 0:
        reason = (
            "Your account has been locked by the software vendor due to pending payment."
            if tenant["is_locked"] == 1
            else f"Your subscription expired on {tenant['expiry_date']}. Please renew to continue using your accounting data."
        )
        lock_info = {
            "company_name": tenant["company_name"],
            "expiry_date": tenant["expiry_date"],
            "is_deleted": False,
            "reason": reason,
            "vendor_name": v_settings["vendor_name"],
            "vendor_phone": v_settings["vendor_phone"],
            "payment_info": v_settings["payment_info"]
        }
        return False, tenant, None, lock_info

    warning_banner = None
    if tenant["custom_warning"] and tenant["custom_warning"].strip():
        warning_banner = {
            "text": f"{tenant['custom_warning']} (Expires: {tenant['expiry_date']})",
            "contact": v_settings["vendor_phone"]
        }
    elif days_left <= 7:
        warning_banner = {
            "text": f"{days_left} days remaining in your subscription (Expires {tenant['expiry_date']}). Please renew on time to avoid auto-lock.",
            "contact": v_settings["vendor_phone"]
        }

    return True, tenant, warning_banner, None

def get_tenant_summary(tenant: dict):
    tid = tenant["id"]
    date_mode = tenant.get("date_mode") or "BOTH"
    conn = get_db()
    c = conn.cursor()

    sales = c.execute("SELECT COALESCE(SUM(grand_total), 0) FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Sales Entry', 'Tax Invoice', 'PAN Invoice')", (tid,)).fetchone()[0]
    credit_notes = c.execute("SELECT COALESCE(SUM(grand_total), 0) FROM vouchers WHERE tenant_id=? AND voucher_type='Credit Note'", (tid,)).fetchone()[0]
    purchase = c.execute("SELECT COALESCE(SUM(grand_total), 0) FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Purchase Entry', 'Expense')", (tid,)).fetchone()[0]
    debit_notes = c.execute("SELECT COALESCE(SUM(grand_total), 0) FROM vouchers WHERE tenant_id=? AND voucher_type='Debit Note'", (tid,)).fetchone()[0]
    other_income = c.execute("SELECT COALESCE(SUM(grand_total), 0) FROM vouchers WHERE tenant_id=? AND voucher_type='Other Income'", (tid,)).fetchone()[0]

    cash_dr = c.execute("SELECT COALESCE(SUM(debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Cash & Bank'", (tid,)).fetchone()[0]
    cash_cr = c.execute("SELECT COALESCE(SUM(credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Cash & Bank'", (tid,)).fetchone()[0]
    opening_cb = (tenant.get("opening_cash") or 0) + (tenant.get("opening_bank") or 0)
    net_balance = opening_cb + cash_dr - cash_cr

    top_receivables = []
    for r in c.execute("""
        SELECT REPLACE(account_name, 'Accounts Receivable - ', '') AS party,
               ROUND(SUM(debit - credit), 2) AS due
        FROM journal_lines
        WHERE tenant_id=? AND account_name LIKE 'Accounts Receivable - %'
        GROUP BY account_name
        HAVING due > 0.01
        ORDER BY due DESC
        LIMIT 5
    """, (tid,)).fetchall():
        top_receivables.append({"name": r["party"], "amount": float(r["due"])})

    top_payables = []
    for r in c.execute("""
        SELECT REPLACE(account_name, 'Accounts Payable - ', '') AS party,
               ROUND(SUM(credit - debit), 2) AS due
        FROM journal_lines
        WHERE tenant_id=? AND account_name LIKE 'Accounts Payable - %'
        GROUP BY account_name
        HAVING due > 0.01
        ORDER BY due DESC
        LIMIT 5
    """, (tid,)).fetchall():
        top_payables.append({"name": r["party"], "amount": float(r["due"])})

    receivables = sum(x["amount"] for x in top_receivables)
    payables = sum(x["amount"] for x in top_payables)

    sales_vat = c.execute("SELECT COALESCE(SUM(credit - debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Output VAT Payable (13%)'", (tid,)).fetchone()[0]
    purchase_vat = c.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Input VAT Receivable (13%)'", (tid,)).fetchone()[0]

    month_map = {}
    for v in c.execute("SELECT date, date_bs, voucher_type, grand_total FROM vouchers WHERE tenant_id=?", (tid,)).fetchall():
        d_bs = v["date_bs"] or ad_to_bs(v["date"])
        if date_mode == "AD":
            ym = (v["date"] or "")[:7]
            label = ym
        else:
            ym = d_bs[:7]
            try:
                parts = ym.split("-")
                m_name = BS_MONTH_NAMES[int(parts[1]) - 1]
                label = f"{m_name} {parts[0]}"
            except Exception:
                label = ym
        if not ym:
            continue
        if ym not in month_map:
            month_map[ym] = {"ym": ym, "label": label, "sales": 0.0, "purchase": 0.0}
        vt = v["voucher_type"]
        amt = float(v["grand_total"] or 0)
        if vt in ("Sales Entry", "Tax Invoice", "PAN Invoice", "Other Income"):
            month_map[ym]["sales"] += amt
        elif vt == "Credit Note":
            month_map[ym]["sales"] -= amt
        elif vt in ("Purchase Entry", "Expense"):
            month_map[ym]["purchase"] += amt
        elif vt == "Debit Note":
            month_map[ym]["purchase"] -= amt

    monthly_performance = []
    for ym in sorted(month_map.keys(), reverse=True)[:6]:
        m = month_map[ym]
        s_val = max(0.0, round(m["sales"], 2))
        p_val = max(0.0, round(m["purchase"], 2))
        monthly_performance.append({
            "label": m["label"],
            "sales": s_val,
            "purchase": p_val,
            "net": round(s_val - p_val, 2)
        })
    monthly_performance.reverse()

    recent_tx = [dict(r) for r in c.execute("SELECT * FROM vouchers WHERE tenant_id=? ORDER BY id DESC LIMIT 8", (tid,)).fetchall()]
    for v in recent_tx:
        if not v.get("date_bs"):
            v["date_bs"] = ad_to_bs(v["date"])
        v["items"] = [dict(i) for i in c.execute("SELECT * FROM voucher_items WHERE voucher_id=?", (v["id"],)).fetchall()]
    conn.close()

    return {
        "sales": max(0.0, sales - credit_notes),
        "other_income": other_income,
        "purchase": max(0.0, purchase - debit_notes),
        "receipts": cash_dr,
        "payments": cash_cr,
        "receivables": receivables,
        "payables": payables,
        "top_receivables": top_receivables,
        "top_payables": top_payables,
        "monthly_performance": monthly_performance,
        "net_balance": net_balance,
        "sales_vat": sales_vat,
        "purchase_vat": purchase_vat
    }, recent_tx

def render_erp(request: Request, user: dict, tenant: dict, warning_banner, **kwargs):
    user = enrich_user_perms(user)
    parts = user["full_name"].strip().split()
    initials = (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()
    comp_parts = tenant["company_name"].strip().split()
    comp_initials = (comp_parts[0][0] + (comp_parts[-1][0] if len(comp_parts) > 1 else "")).upper()

    conn = get_db()
    my_companies = [dict(r) for r in conn.execute("""
        SELECT t.id, t.company_name, t.logo_url, t.pan, t.tax_type, t.expiry_date, t.business_types, ut.role_label
        FROM user_tenants ut
        JOIN tenants t ON ut.tenant_id = t.id
        WHERE ut.user_id = ? AND COALESCE(t.is_deleted, 0) = 0
        ORDER BY t.id ASC
    """, (user["id"],)).fetchall()]
    support_tickets = [dict(r) for r in conn.execute("SELECT * FROM support_tickets WHERE tenant_id=? ORDER BY id DESC LIMIT 15", (tenant["id"],)).fetchall()]
    v_settings = dict(conn.execute("SELECT * FROM vendor_settings WHERE id = 1").fetchone())
    conn.close()

    db_size_kb = round(os.path.getsize(DB_NAME) / 1024, 1) if os.path.exists(DB_NAME) else 0
    local_ip = get_local_ip()

    today_ad = datetime.today().strftime("%Y-%m-%d")
    today_bs = ad_to_bs(today_ad)
    btypes_str = tenant.get("business_types") or ""
    btypes_list = [b.strip() for b in btypes_str.split(",") if b.strip()]
    needs_onboarding = (tenant.get("onboarding_done", 0) == 0 or len(btypes_list) == 0)

    tax_type = (tenant.get("tax_type") or "VAT").upper()
    is_vat_reg = (tax_type == "VAT")
    show_sales_vat = bool(tenant.get("show_sales_vat", 1 if is_vat_reg else 0)) and is_vat_reg
    show_purchase_vat = bool(tenant.get("show_purchase_vat", 1 if is_vat_reg else 0)) and is_vat_reg
    show_tds = bool(tenant.get("show_tds", 1 if is_vat_reg else 0))
    show_pos = bool(tenant.get("show_pos", 1 if ("Cafe & Restaurant" in btypes_list) else 0))
    show_hscode = bool(tenant.get("show_hscode", 1))
    show_purchase_rate = bool(tenant.get("show_purchase_rate", 1))
    show_stock = bool(tenant.get("show_stock", 1))

    user_info = {**user, "initials": initials}
    company_info = {
        "id": tenant["id"],
        "name": tenant["company_name"],
        "initials": comp_initials,
        "logo_url": tenant.get("logo_url") or "",
        "business_types": btypes_str,
        "business_types_list": btypes_list,
        "is_cafe_restaurant": ("Cafe & Restaurant" in btypes_list),
        "is_service": ("Services" in btypes_list),
        "is_manufacturer": ("Manufacturer" in btypes_list),
        "tax_type": tax_type,
        "is_vat_reg": is_vat_reg,
        "show_sales_vat": show_sales_vat,
        "show_purchase_vat": show_purchase_vat,
        "show_vat": (show_sales_vat or show_purchase_vat),
        "show_tds": show_tds,
        "show_pos": show_pos,
        "show_hscode": show_hscode,
        "show_purchase_rate": show_purchase_rate,
        "show_stock": show_stock,
        "billing_details": tenant.get("billing_details") or "",
        "needs_onboarding": needs_onboarding,
        "pan": tenant.get("pan") or "",
        "phone": tenant.get("phone") or "",
        "address": tenant.get("address") or "",
        "plan_name": tenant.get("plan_name") or "Standard",
        "expiry_date": tenant["expiry_date"],
        "fiscal_year": tenant.get("fiscal_year") or "2082/83",
        "date_mode": tenant.get("date_mode") or "BOTH",
        "opening_cash": tenant.get("opening_cash") or 0,
        "opening_bank": tenant.get("opening_bank") or 0,
        "opening_capital": tenant.get("opening_capital") or 0,
    }
    app_meta = {
        "version": v_settings.get("app_version") or "v3.2 Pro",
        "vendor_name": v_settings.get("vendor_name") or "Global Link Nexus Pvt. Ltd.",
        "vendor_phone": v_settings.get("vendor_phone") or "9800000000",
        "pc_app_url": v_settings.get("pc_app_url") or "",
        "mobile_app_note": v_settings.get("mobile_app_note") or "",
        "lan_url": f"http://{local_ip}:8000",
        "db_size_kb": db_size_kb
    }
    context = {
        "request": request,
        "user": user_info,
        "company": company_info,
        "allowed_business_types": ALLOWED_BUSINESS_TYPES,
        "my_companies": my_companies,
        "support_tickets": support_tickets,
        "app_meta": app_meta,
        "warning_banner": warning_banner,
        "bg_image": get_bg_image(),
        "today": today_ad,
        "today_bs": today_bs,
        "bs_calendar": BS_CALENDAR,
        **kwargs
    }
    return templates.TemplateResponse(request=request, name="index.html", context=context)

# --- AUTHENTICATION ROUTES ---
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, msg: str = None, error: str = None):
    return templates.TemplateResponse(request=request, name="auth.html", context={
        "request": request, "mode": "login", "bg_image": get_bg_image(), "msg": msg, "error": error
    })

@app.post("/login")
def login_submit(request: Request, email: str = Form(...), password: str = Form(...)):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),)).fetchone()
    if not user or not verify_password(password, user["password_hash"]):
        conn.close()
        return templates.TemplateResponse(request=request, name="auth.html", context={
            "request": request, "mode": "login", "bg_image": get_bg_image(), "error": "Invalid email or password."
        })

    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, user["id"], str(datetime.now())))
    conn.commit()
    conn.close()

    target_url = "/vendor" if user["role"] in ("vendor", "support") else "/"
    resp = RedirectResponse(url=target_url, status_code=303)
    resp.set_cookie(key="session_token", value=token, httponly=True, max_age=86400 * 30)
    return resp

@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    return templates.TemplateResponse(request=request, name="auth.html", context={
        "request": request, "mode": "signup", "allowed_business_types": ALLOWED_BUSINESS_TYPES, "bg_image": get_bg_image()
    })

@app.post("/signup")
def signup_submit(
    request: Request,
    company_name: str = Form(...),
    full_name: str = Form(...),
    phone: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    business_types: List[str] = Form([]),
    tax_type: str = Form("VAT"),
    address: str = Form(""),
    pan: str = Form(""),
    billing_details: str = Form("")
):
    btypes_clean = sanitize_business_types(business_types)
    if not btypes_clean:
        return templates.TemplateResponse(request=request, name="auth.html", context={
            "request": request, "mode": "signup", "allowed_business_types": ALLOWED_BUSINESS_TYPES,
            "bg_image": get_bg_image(), "error": "Please select at least 1 Business Type."
        })

    tt_clean = "PAN" if tax_type.upper() == "PAN" else "VAT"
    flags = default_flags_for_business(btypes_clean, tt_clean)

    conn = get_db()
    c = conn.cursor()
    if c.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),)).fetchone():
        conn.close()
        return templates.TemplateResponse(request=request, name="auth.html", context={
            "request": request, "mode": "signup", "allowed_business_types": ALLOWED_BUSINESS_TYPES,
            "bg_image": get_bg_image(), "error": "This email is already registered."
        })

    trial_days = c.execute("SELECT default_trial_days FROM vendor_settings WHERE id = 1").fetchone()[0]
    exp_date = (datetime.today().date() + timedelta(days=trial_days)).strftime("%Y-%m-%d")

    c.execute("""
        INSERT INTO tenants (
            company_name, business_types, tax_type, show_vat, show_sales_vat, show_purchase_vat,
            show_tds, show_pos, show_hscode, show_purchase_rate, show_stock, show_item_meta,
            billing_details, onboarding_done, pan, phone, address, plan_name, expiry_date, created_at, date_mode
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, 'BOTH')
    """, (
        company_name.strip(), btypes_clean, tt_clean, flags["show_sales_vat"], flags["show_sales_vat"], flags["show_purchase_vat"],
        flags["show_tds"], flags["show_pos"], flags["show_hscode"], flags["show_purchase_rate"], flags["show_stock"], flags["show_stock"],
        billing_details.strip(), pan.strip(), phone.strip(), address.strip() or "Nepal",
        f"{trial_days}-Day Trial", exp_date, datetime.today().strftime("%Y-%m-%d")
    ))
    tenant_id = c.lastrowid
    seed_tenant_defaults(conn, tenant_id)

    c.execute("""
        INSERT INTO users (tenant_id, active_tenant_id, full_name, email, password_hash, role, permissions, can_edit, can_delete, can_manage_users, can_view_reports)
        VALUES (?, ?, ?, ?, ?, 'client', 'Owner / Full Access', 1, 1, 1, 1)
    """, (tenant_id, tenant_id, full_name.strip(), email.strip().lower(), hash_password(password)))
    user_id = c.lastrowid

    c.execute("INSERT INTO user_tenants (user_id, tenant_id, role_label) VALUES (?, ?, 'Owner')", (user_id, tenant_id))

    token = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, user_id, str(datetime.now())))
    conn.commit()
    conn.close()

    resp = RedirectResponse(url="/?msg=Welcome!+Your+business+workspace+is+ready.", status_code=303)
    resp.set_cookie(key="session_token", value=token, httponly=True, max_age=86400 * 30)
    return resp

@app.post("/onboarding/save")
def save_business_onboarding(
    request: Request,
    business_types: List[str] = Form([]),
    tax_type: str = Form("VAT"),
    address: str = Form(...),
    pan: str = Form(""),
    phone: str = Form(""),
    billing_details: str = Form("")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)

    btypes_clean = sanitize_business_types(business_types)
    if not btypes_clean:
        return RedirectResponse(url="/?error=Please+select+at+least+one+Business+Type.", status_code=303)

    tt_clean = "PAN" if tax_type.upper() == "PAN" else "VAT"
    flags = default_flags_for_business(btypes_clean, tt_clean)

    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("""
        UPDATE tenants
        SET business_types = ?, tax_type = ?, show_vat = ?, show_sales_vat = ?, show_purchase_vat = ?,
            show_tds = ?, show_pos = ?, show_hscode = ?, show_purchase_rate = ?, show_stock = ?, show_item_meta = ?,
            address = ?, pan = ?, phone = ?, billing_details = ?, onboarding_done = 1
        WHERE id = ?
    """, (
        btypes_clean, tt_clean, flags["show_sales_vat"], flags["show_sales_vat"], flags["show_purchase_vat"],
        flags["show_tds"], flags["show_pos"], flags["show_hscode"], flags["show_purchase_rate"], flags["show_stock"], flags["show_stock"],
        address.strip(), pan.strip(), phone.strip(), billing_details.strip(), tid
    ))
    log_audit(conn, tid, user["email"], "Completed Business Setup", "-", f"Types: {btypes_clean} ({tt_clean})")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/?msg=Business+profile+and+tax+settings+saved!", status_code=303)

@app.get("/forgot-password", response_class=HTMLResponse)
def forgot_page(request: Request):
    return templates.TemplateResponse(request=request, name="auth.html", context={
        "request": request, "mode": "forgot", "bg_image": get_bg_image()
    })

@app.post("/forgot-password", response_class=HTMLResponse)
def forgot_submit(request: Request, email: str = Form(...)):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),)).fetchone()
    if not user:
        conn.close()
        return templates.TemplateResponse(request=request, name="auth.html", context={
            "request": request, "mode": "forgot", "bg_image": get_bg_image(), "error": "No account found with that email."
        })

    otp = f"{secrets.randbelow(900000) + 100000}"
    expires = (datetime.now() + timedelta(minutes=15)).isoformat()
    conn.execute("UPDATE users SET reset_otp = ?, reset_expires = ? WHERE id = ?", (otp, expires, user["id"]))
    conn.commit()
    conn.close()

    return templates.TemplateResponse(request=request, name="auth.html", context={
        "request": request, "mode": "reset", "bg_image": get_bg_image(),
        "reset_email": email.strip(), "demo_otp": otp,
        "msg": "Verification code generated. Enter it below to set a new password."
    })

@app.post("/reset-password")
def reset_submit(request: Request, email: str = Form(...), otp: str = Form(...), new_password: str = Form(...)):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email.strip(),)).fetchone()
    if not user or user["reset_otp"] != otp.strip():
        conn.close()
        return templates.TemplateResponse(request=request, name="auth.html", context={
            "request": request, "mode": "reset", "bg_image": get_bg_image(),
            "reset_email": email, "error": "Invalid reset code. Please try again."
        })

    conn.execute(
        "UPDATE users SET password_hash = ?, reset_otp = NULL, reset_expires = NULL WHERE id = ?",
        (hash_password(new_password), user["id"])
    )
    conn.commit()
    conn.close()
    return RedirectResponse(url="/login?msg=Password+updated+successfully!+Please+sign+in.", status_code=303)

@app.get("/logout")
def logout(request: Request):
    token = request.cookies.get("session_token")
    if token:
        conn = get_db()
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
        conn.close()
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie("session_token")
    return resp

@app.post("/account/soft-delete")
def client_soft_delete_account(request: Request, confirm_text: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("is_main_admin"):
        return RedirectResponse(url="/configurations/organization?error=Only+Owner+/+Main+Admin+can+delete+company+account.", status_code=303)

    tid = user["effective_tenant_id"]
    if confirm_text.strip().upper() != "DELETE":
        return RedirectResponse(url="/configurations/organization?error=Please+type+DELETE+to+confirm+account+deletion.", status_code=303)

    conn = get_db()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    conn.execute("UPDATE tenants SET is_deleted = 1, deleted_at = ? WHERE id = ?", (now_str, tid))
    log_audit(conn, tid, user["email"], "Client Requested Account Deletion", "-", f"Marked Deleted on {now_str}")

    other = conn.execute("""
        SELECT t.id FROM user_tenants ut
        JOIN tenants t ON ut.tenant_id = t.id
        WHERE ut.user_id = ? AND t.id != ? AND COALESCE(t.is_deleted, 0) = 0
        LIMIT 1
    """, (user["id"], tid)).fetchone()

    if other:
        conn.execute("UPDATE users SET active_tenant_id = ? WHERE id = ?", (other["id"], user["id"]))
        conn.commit()
        conn.close()
        return RedirectResponse(url="/?msg=Company+account+marked+as+deleted.+Switched+to+your+other+company.", status_code=303)

    token = request.cookies.get("session_token")
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
    conn.commit()
    conn.close()
    resp = RedirectResponse(url="/login?msg=Your+account+has+been+marked+as+Deleted.", status_code=303)
    resp.delete_cookie("session_token")
    return resp

@app.post("/companies/create")
def create_second_company(
    request: Request,
    company_name: str = Form(...),
    business_types: List[str] = Form([]),
    tax_type: str = Form("VAT"),
    pan: str = Form(""),
    phone: str = Form(""),
    address: str = Form("Nepal"),
    billing_details: str = Form("")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)

    btypes_clean = sanitize_business_types(business_types) or "Retailer"
    tt_clean = "PAN" if tax_type.upper() == "PAN" else "VAT"
    flags = default_flags_for_business(btypes_clean, tt_clean)

    conn = get_db()
    c = conn.cursor()
    trial_days = c.execute("SELECT default_trial_days FROM vendor_settings WHERE id = 1").fetchone()[0]
    exp_date = (datetime.today().date() + timedelta(days=trial_days)).strftime("%Y-%m-%d")

    c.execute("""
        INSERT INTO tenants (
            company_name, business_types, tax_type, show_vat, show_sales_vat, show_purchase_vat,
            show_tds, show_pos, show_hscode, show_purchase_rate, show_stock, show_item_meta,
            billing_details, onboarding_done, pan, phone, address, plan_name, expiry_date, created_at, date_mode
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, 'BOTH')
    """, (
        company_name.strip(), btypes_clean, tt_clean, flags["show_sales_vat"], flags["show_sales_vat"], flags["show_purchase_vat"],
        flags["show_tds"], flags["show_pos"], flags["show_hscode"], flags["show_purchase_rate"], flags["show_stock"], flags["show_stock"],
        billing_details.strip(), pan.strip(), phone.strip(), address.strip(), f"{trial_days}-Day Trial", exp_date, datetime.today().strftime("%Y-%m-%d")
    ))
    new_tid = c.lastrowid
    seed_tenant_defaults(conn, new_tid)

    c.execute("INSERT INTO user_tenants (user_id, tenant_id, role_label) VALUES (?, ?, 'Owner')", (user["id"], new_tid))
    c.execute("UPDATE users SET active_tenant_id = ? WHERE id = ?", (new_tid, user["id"]))
    log_audit(conn, new_tid, user["email"], "Created Additional Company", "-", company_name.strip())
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/?msg=Switched+to+new+company:+{company_name.strip()}", status_code=303)

@app.get("/companies/switch/{target_tid}")
def switch_company(request: Request, target_tid: int):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db()
    link = conn.execute("""
        SELECT ut.id FROM user_tenants ut
        JOIN tenants t ON ut.tenant_id = t.id
        WHERE ut.user_id = ? AND ut.tenant_id = ? AND COALESCE(t.is_deleted, 0) = 0
    """, (user["id"], target_tid)).fetchone()
    if link:
        conn.execute("UPDATE users SET active_tenant_id = ? WHERE id = ?", (target_tid, user["id"]))
        conn.commit()
    conn.close()
    return RedirectResponse(url="/?msg=Company+workspace+switched", status_code=303)

@app.post("/companies/upload-logo")
async def upload_company_logo(request: Request, logo_file: UploadFile = File(...)):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)

    tid = user["effective_tenant_id"]
    ext = os.path.splitext(logo_file.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return RedirectResponse(url="/?error=Please+upload+a+valid+image+(PNG,+JPG,+WEBP)", status_code=303)

    safe_name = f"company_{tid}_{secrets.token_hex(4)}{ext}"
    save_path = os.path.join("static", "logos", safe_name)
    with open(save_path, "wb") as buffer:
        shutil.copyfileobj(logo_file.file, buffer)

    logo_url = f"/static/logos/{safe_name}"
    conn = get_db()
    conn.execute("UPDATE tenants SET logo_url = ? WHERE id = ?", (logo_url, tid))
    log_audit(conn, tid, user["email"], "Updated Company Logo", "-", safe_name)
    conn.commit()
    conn.close()
    return RedirectResponse(url="/?msg=Company+logo+updated+successfully", status_code=303)

@app.post("/options/support")
def submit_support_ticket(request: Request, category: str = Form("General"), subject: str = Form(...), message: str = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)

    tid = user["effective_tenant_id"]
    conn = get_db()
    c = conn.cursor()
    t_row = c.execute("SELECT company_name, phone FROM tenants WHERE id = ?", (tid,)).fetchone()
    c.execute("""
        INSERT INTO support_tickets (tenant_id, company_name, client_name, client_phone, user_email, category, subject, message, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Open', ?)
    """, (
        tid, t_row["company_name"], user["full_name"], t_row["phone"] or "",
        user["email"], category.strip(), subject.strip(), message.strip(),
        datetime.now().strftime("%Y-%m-%d %H:%M")
    ))
    new_id = c.lastrowid
    t_code = f"TKT-{new_id:04d}"
    c.execute("UPDATE support_tickets SET ticket_code = ? WHERE id = ?", (t_code, new_id))
    log_audit(conn, tid, user["email"], "Submitted Support Ticket", t_code, subject.strip())
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/?msg=Support+Ticket+{t_code}+sent+to+our+Support+Team!", status_code=303)

@app.post("/options/rate")
def submit_app_rating(request: Request, stars: int = Form(5), comment: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)

    tid = user["effective_tenant_id"]
    conn = get_db()
    comp = conn.execute("SELECT company_name FROM tenants WHERE id = ?", (tid,)).fetchone()["company_name"]
    conn.execute("""
        INSERT INTO app_ratings (tenant_id, company_name, user_email, stars, comment, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (tid, comp, user["email"], max(1, min(5, stars)), comment.strip(), datetime.now().strftime("%Y-%m-%d %H:%M")))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/?msg=Thank+you+for+rating+Cali+Star+ERP!", status_code=303)

@app.get("/options/backup-db")
def download_full_db_backup(request: Request):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not os.path.exists(DB_NAME):
        return RedirectResponse(url="/?error=Database+file+not+found", status_code=303)
    with open(DB_NAME, "rb") as f:
        data = f.read()
    fname = f"cali_star_backup_{datetime.today().strftime('%Y%m%d')}.db"
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename={fname}"}
    )

@app.get("/vendor", response_class=HTMLResponse)
def vendor_dashboard(request: Request, tenant_filter: int = None, status_filter: str = None, msg: str = None):
    user = get_current_user(request)
    if not user or user["role"] not in ("vendor", "support"):
        return RedirectResponse(url="/login", status_code=303)

    is_vendor_owner = (user["role"] == "vendor")
    conn = get_db()
    v_settings = dict(conn.execute("SELECT * FROM vendor_settings WHERE id = 1").fetchone())
    rows = conn.execute("""
        SELECT t.*, u.full_name AS owner_name, u.email AS owner_email,
               (SELECT COUNT(*) FROM vouchers v WHERE v.tenant_id = t.id) AS tx_count
        FROM tenants t
        LEFT JOIN users u ON u.tenant_id = t.id AND u.role = 'client'
        GROUP BY t.id
        ORDER BY t.id DESC
    """).fetchall()

    t_query = "SELECT * FROM support_tickets WHERE 1=1"
    t_params = []
    if tenant_filter:
        t_query += " AND tenant_id = ?"
        t_params.append(tenant_filter)
    if status_filter in ("Open", "Resolved"):
        t_query += " AND status = ?"
        t_params.append(status_filter)
    t_query += " ORDER BY CASE WHEN status='Open' THEN 0 ELSE 1 END, id DESC"
    tickets = [dict(r) for r in conn.execute(t_query, tuple(t_params)).fetchall()]

    client_ticket_counts = [dict(r) for r in conn.execute("""
        SELECT tenant_id, company_name,
               SUM(CASE WHEN status='Open' THEN 1 ELSE 0 END) AS open_cnt,
               COUNT(*) AS total_cnt
        FROM support_tickets
        GROUP BY tenant_id, company_name
        ORDER BY open_cnt DESC, company_name ASC
    """).fetchall()]

    ratings = [dict(r) for r in conn.execute("SELECT * FROM app_ratings ORDER BY id DESC LIMIT 20").fetchall()]
    support_staff = [dict(r) for r in conn.execute("SELECT id, full_name, email FROM users WHERE role='support' ORDER BY id ASC").fetchall()]
    open_tickets_count = conn.execute("SELECT COUNT(*) FROM support_tickets WHERE status='Open'").fetchone()[0]
    conn.close()

    today = datetime.today().date()
    tenants = []
    active_c = warn_c = lock_c = del_c = 0
    for r in rows:
        item = dict(r)
        exp = datetime.strptime(item["expiry_date"], "%Y-%m-%d").date()
        days_left = (exp - today).days
        item["days_left"] = days_left
        if item.get("is_deleted", 0) == 1:
            del_c += 1
        elif item["is_locked"] or days_left < 0:
            lock_c += 1
        elif days_left <= 7 or (item["custom_warning"] and item["custom_warning"].strip()):
            warn_c += 1
        else:
            active_c += 1
        tenants.append(item)

    summary = {
        "total_clients": len(tenants),
        "active_clients": active_c,
        "warning_clients": warn_c,
        "locked_clients": lock_c,
        "deleted_clients": del_c,
        "open_tickets": open_tickets_count
    }
    return templates.TemplateResponse(request=request, name="vendor.html", context={
        "request": request, "vendor_user": user, "is_vendor_owner": is_vendor_owner,
        "vendor_settings": v_settings, "tenants": tenants, "tickets": tickets,
        "client_ticket_counts": client_ticket_counts, "tenant_filter": tenant_filter,
        "status_filter": status_filter, "ratings": ratings, "support_staff": support_staff,
        "summary": summary, "msg": msg
    })

@app.post("/vendor/restore")
def vendor_restore_tenant(request: Request, tenant_id: int = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "vendor":
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    conn.execute("UPDATE tenants SET is_deleted = 0, deleted_at = '', is_locked = 0 WHERE id = ?", (tenant_id,))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/vendor?msg=Deleted+client+account+restored+successfully", status_code=303)

@app.post("/vendor/permanent-delete")
def vendor_permanent_delete_tenant(request: Request, tenant_id: int = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "vendor":
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    c = conn.cursor()
    for tbl in (
        "voucher_items", "journal_lines", "vouchers", "parties",
        "products", "product_categories", "payment_categories",
        "production_batches", "audit_logs", "support_tickets", "app_ratings", "user_tenants"
    ):
        c.execute(f"DELETE FROM {tbl} WHERE tenant_id = ?", (tenant_id,))
    c.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE tenant_id = ?)", (tenant_id,))
    c.execute("DELETE FROM users WHERE tenant_id = ?", (tenant_id,))
    c.execute("DELETE FROM tenants WHERE id = ?", (tenant_id,))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/vendor?msg=Client+record+permanently+deleted+from+database", status_code=303)

@app.post("/vendor/support/reply")
def vendor_support_reply(request: Request, ticket_id: int = Form(...), reply: str = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] not in ("vendor", "support"):
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    tk = conn.execute("SELECT ticket_code, company_name FROM support_tickets WHERE id = ?", (ticket_id,)).fetchone()
    conn.execute(
        "UPDATE support_tickets SET reply = ?, status = 'Resolved', replied_at = ? WHERE id = ?",
        (reply.strip(), datetime.now().strftime("%Y-%m-%d %H:%M"), ticket_id)
    )
    conn.commit()
    conn.close()
    label = f"{tk['ticket_code']} ({tk['company_name']})" if tk else "client"
    return RedirectResponse(url=f"/vendor?msg=Reply+sent+to+{label}", status_code=303)

@app.post("/vendor/app-sync")
def vendor_save_app_sync(request: Request, app_version: str = Form("v3.2 Pro"), pc_app_url: str = Form(""), mobile_app_note: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] not in ("vendor", "support"):
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    conn.execute("UPDATE vendor_settings SET app_version=?, pc_app_url=?, mobile_app_note=? WHERE id=1", (app_version.strip(), pc_app_url.strip(), mobile_app_note.strip()))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/vendor?msg=PC+and+Mobile+App+Sync+settings+updated", status_code=303)

@app.post("/vendor/support-staff/add")
def vendor_add_support_staff(request: Request, full_name: str = Form(...), email: str = Form(...), password: str = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "vendor":
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    if not conn.execute("SELECT id FROM users WHERE LOWER(email)=LOWER(?)", (email.strip(),)).fetchone():
        conn.execute("INSERT INTO users (tenant_id, full_name, email, password_hash, role, permissions) VALUES (NULL, ?, ?, ?, 'support', 'Support Team')", (full_name.strip(), email.strip().lower(), hash_password(password)))
        conn.commit()
    conn.close()
    return RedirectResponse(url="/vendor?msg=Support+Team+member+added", status_code=303)

@app.post("/vendor/extend")
def vendor_extend(request: Request, tenant_id: int = Form(...), days: int = Form(...), plan_name: str = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "vendor":
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    t = conn.execute("SELECT expiry_date FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
    base_date = max(datetime.today().date(), datetime.strptime(t["expiry_date"], "%Y-%m-%d").date())
    new_exp = (base_date + timedelta(days=days)).strftime("%Y-%m-%d")
    conn.execute("UPDATE tenants SET expiry_date = ?, plan_name = ?, is_locked = 0 WHERE id = ?", (new_exp, plan_name, tenant_id))
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/vendor?msg=Subscription+extended+to+{new_exp}", status_code=303)

@app.post("/vendor/set-date")
def vendor_set_date(request: Request, tenant_id: int = Form(...), expiry_date: str = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "vendor":
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    conn.execute("UPDATE tenants SET expiry_date = ?, is_locked = 0 WHERE id = ?", (expiry_date, tenant_id))
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/vendor?msg=Expiry+date+set+to+{expiry_date}", status_code=303)

@app.post("/vendor/warning")
def vendor_warning(request: Request, tenant_id: int = Form(...), custom_warning: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "vendor":
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    conn.execute("UPDATE tenants SET custom_warning = ? WHERE id = ?", (custom_warning.strip(), tenant_id))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/vendor?msg=Warning+message+updated", status_code=303)

@app.post("/vendor/toggle-lock")
def vendor_toggle_lock(request: Request, tenant_id: int = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] != "vendor":
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    curr = conn.execute("SELECT is_locked FROM tenants WHERE id = ?", (tenant_id,)).fetchone()[0]
    new_val = 0 if curr == 1 else 1
    conn.execute("UPDATE tenants SET is_locked = ? WHERE id = ?", (new_val, tenant_id))
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/vendor?msg=Client+account+{'Locked' if new_val == 1 else 'Unlocked'}", status_code=303)

@app.post("/vendor/settings")
def vendor_save_settings(request: Request, vendor_name: str = Form(...), vendor_phone: str = Form(...), payment_info: str = Form(...), default_trial_days: int = Form(15)):
    user = get_current_user(request)
    if not user or user["role"] != "vendor":
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    conn.execute("UPDATE vendor_settings SET vendor_name=?, vendor_phone=?, payment_info=?, default_trial_days=? WHERE id=1", (vendor_name.strip(), vendor_phone.strip(), payment_info.strip(), default_trial_days))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/vendor?msg=Vendor+settings+saved", status_code=303)

@app.post("/vendor/credentials")
def vendor_update_credentials(request: Request, email: str = Form(...), new_password: str = Form(...)):
    user = get_current_user(request)
    if not user or user["role"] not in ("vendor", "support"):
        return RedirectResponse(url="/login", status_code=303)
    conn = get_db()
    conn.execute("UPDATE users SET email = ?, password_hash = ? WHERE id = ?", (email.strip().lower(), hash_password(new_password), user["id"]))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/vendor?msg=Login+credentials+updated", status_code=303)

@app.post("/api/quick-party")
def api_quick_party(request: Request, name: str = Form(...), party_type: str = Form("Customer"), pan_no: str = Form(""), phone: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return JSONResponse({"ok": False}, status_code=401)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("INSERT INTO parties (tenant_id, name, party_type, pan_no, phone) VALUES (?, ?, ?, ?, ?)", (tid, name.strip(), party_type, pan_no.strip(), phone.strip()))
    log_audit(conn, tid, user["email"], "Quick Add Party", "-", f"Added {party_type}: {name.strip()}")
    conn.commit()
    conn.close()
    return JSONResponse({"ok": True, "name": name.strip(), "party_type": party_type})

@app.post("/api/quick-product")
def api_quick_product(
    request: Request,
    name: str = Form(...),
    category_name: str = Form("General"),
    hs_code: str = Form(""),
    purchase_price: float = Form(0),
    sales_price: float = Form(0),
    stock_qty: int = Form(0)
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return JSONResponse({"ok": False}, status_code=401)
    tid = user["effective_tenant_id"]
    cat_clean = (category_name or "General").strip() or "General"
    kind_clean = "Service" if "service" in cat_clean.lower() else "Product"
    p_rate = 0.0 if kind_clean == "Service" else round(max(0.0, float(purchase_price or 0)), 2)
    s_rate = round(max(0.0, float(sales_price or 0)), 2)
    s_qty = 0 if kind_clean == "Service" else max(0, int(round(float(stock_qty or 0))))
    hs_clean = "" if kind_clean == "Service" else (hs_code or "").strip()

    conn = get_db()
    conn.execute(
        "INSERT INTO products (tenant_id, name, item_kind, category_name, hs_code, purchase_price, sales_price, stock_qty) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (tid, name.strip(), kind_clean, cat_clean, hs_clean, p_rate, s_rate, s_qty)
    )
    log_audit(conn, tid, user["email"], "Quick Add Item", "-", f"Added: {name.strip()} [{cat_clean}]")
    conn.commit()
    conn.close()
    return JSONResponse({"ok": True, "name": name.strip(), "category_name": cat_clean, "hs_code": hs_clean, "purchase_price": p_rate, "sales_price": s_rate})

@app.post("/api/import-landing-save")
async def api_import_landing_save(request: Request):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    tid = user["effective_tenant_id"]
    payload = await request.json()
    items = payload.get("items") or []
    saved_cnt = 0
    conn = get_db()
    c = conn.cursor()
    for it in items:
        name = str(it.get("name", "")).strip()
        if not name:
            continue
        hs = str(it.get("hs_code", "")).strip()
        qty = max(0, int(round(float(it.get("qty", 0) or 0))))
        landing_cost = round(float(it.get("landing_cost", 0) or 0), 2)
        mrp = round(float(it.get("mrp", 0) or 0), 2)
        existing = c.execute("SELECT id FROM products WHERE tenant_id=? AND LOWER(name)=LOWER(?)", (tid, name)).fetchone()
        if existing:
            c.execute("UPDATE products SET stock_qty = stock_qty + ?, purchase_price = ?, sales_price = ?, hs_code = COALESCE(NULLIF(?, ''), hs_code) WHERE id=?", (qty, landing_cost, mrp, hs, existing["id"]))
        else:
            c.execute("INSERT INTO products (tenant_id, name, item_kind, category_name, hs_code, purchase_price, sales_price, stock_qty) VALUES (?, ?, 'Product', 'Imported Goods', ?, ?, ?, ?)", (tid, name, hs, landing_cost, mrp, qty))
        saved_cnt += 1
    if saved_cnt > 0:
        log_audit(conn, tid, user["email"], "Imported Landing Cost Items", "-", f"Saved/Updated {saved_cnt} imported items")
    conn.commit()
    conn.close()
    return JSONResponse({"ok": True, "saved": saved_cnt})

@app.post("/api/scan-bill")
async def api_scan_purchase_bill(request: Request, bill_file: UploadFile = File(...)):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)

    tid = user["effective_tenant_id"]
    ext = os.path.splitext(bill_file.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".pdf"):
        return JSONResponse({"ok": False, "error": "Please upload JPG, PNG, WEBP, or PDF bill."}, status_code=400)

    safe_name = f"bill_{tid}_{secrets.token_hex(5)}{ext}"
    save_path = os.path.join("static", "bills", safe_name)
    with open(save_path, "wb") as buffer:
        shutil.copyfileobj(bill_file.file, buffer)

    bill_url = f"/static/bills/{safe_name}"
    parsed = extract_bill_data_from_file(save_path, bill_file.filename)
    parsed["ok"] = True
    parsed["bill_photo_url"] = bill_url
    if parsed.get("detected_date"):
        parsed["detected_date_bs"] = ad_to_bs(parsed["detected_date"])
    return JSONResponse(parsed)

@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, msg: str = None, error: str = None):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if user["role"] in ("vendor", "support"):
        return RedirectResponse(url="/vendor", status_code=303)

    ok, tenant, warning_banner, lock_info = check_tenant_access(user)
    if not ok:
        return templates.TemplateResponse(request=request, name="auth.html", context={
            "request": request, "mode": "locked", "bg_image": get_bg_image(), "lock_info": lock_info
        })

    tid = tenant["id"]
    conn = get_db()
    parties = [dict(r) for r in conn.execute("SELECT * FROM parties WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    products = [dict(r) for r in conn.execute("SELECT * FROM products WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    payment_categories = [dict(r) for r in conn.execute("SELECT * FROM payment_categories WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    conn.close()

    stats, recent_tx = get_tenant_summary(tenant)
    return render_erp(
        request, user, tenant, warning_banner,
        section="dashboard", sub="dashboard", stats=stats, recent_tx=recent_tx,
        parties=parties, products=products, payment_categories=payment_categories,
        msg=msg, error=error
    )

@app.post("/cafe/one-click")
def cafe_one_click_record(
    request: Request,
    mode: str = Form("Sales"),
    product_id: int = Form(...),
    qty: float = Form(1.0),
    collected_amount: str = Form(""),
    party_name: str = Form("")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, _, _ = check_tenant_access(user)
    if not ok:
        return RedirectResponse(url="/", status_code=303)

    tid = tenant["id"]
    conn = get_db()
    c = conn.cursor()
    prod = c.execute("SELECT * FROM products WHERE id=? AND tenant_id=?", (product_id, tid)).fetchone()
    if not prod:
        conn.close()
        return RedirectResponse(url="/?error=Product+not+found.", status_code=303)

    qty_val = max(0.01, float(qty or 1.0))
    unit_rate = float(prod["sales_price"] or 0) if mode == "Sales" else float(prod["purchase_price"] or prod["sales_price"] or 0)
    gross_amt = round(unit_rate * qty_val, 2)

    raw_col = (collected_amount or "").strip()
    if raw_col != "":
        try:
            final_amt = max(0.0, round(float(raw_col), 2))
        except Exception:
            final_amt = gross_amt
    else:
        final_amt = gross_amt

    discount_amt = round(max(0.0, gross_amt - final_amt), 2)
    if final_amt > gross_amt:
        gross_amt = final_amt
        discount_amt = 0.0

    final_ad = datetime.today().strftime("%Y-%m-%d")
    final_bs = ad_to_bs(final_ad)
    party_clean = party_name.strip() or ("Walk-in Guest" if mode == "Sales" else "Local Supplier")

    if mode == "Sales":
        v_type, prefix = ("Tax Invoice" if bool(tenant.get("show_sales_vat", 1)) else "PAN Invoice"), "INV"
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Tax Invoice', 'PAN Invoice')", (tid,)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_status, gross_subtotal, discount_type, discount_value, discount_amount, subtotal, vat_rate, vat_amount, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'Paid', ?, 'amount', ?, ?, ?, 0, 0, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, gross_amt, discount_amt, discount_amt, final_amt, final_amt, final_amt, f"1-Click POS: {prod['name']} x{qty_val:g}", user["email"], str(datetime.now())))
        vid = c.lastrowid
        c.execute("INSERT INTO voucher_items (voucher_id, tenant_id, item_name, hs_code, qty, rate, amount) VALUES (?, ?, ?, ?, ?, ?, ?)", (vid, tid, prod["name"], prod["hs_code"] or "", qty_val, unit_rate, final_amt))
        if (prod["item_kind"] or "Product") != "Service":
            c.execute("UPDATE products SET stock_qty = MAX(0, stock_qty - ?) WHERE id=?", (int(round(qty_val)), prod["id"]))

        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, final_amt, f"POS Sales: {prod['name']}"))
        if discount_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Discount Allowed', 'Expense', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, discount_amt, f"POS Discount {vno}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Sales Revenue', 'Income', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, gross_amt, f"POS Sales {vno}"))
    else:
        v_type, prefix = "Purchase Entry", "PUR"
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_status, gross_subtotal, discount_type, discount_value, discount_amount, subtotal, vat_rate, vat_amount, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'Paid', ?, 'amount', ?, ?, ?, 0, 0, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, gross_amt, discount_amt, discount_amt, final_amt, final_amt, final_amt, f"1-Click Purchase: {prod['name']} x{qty_val:g}", user["email"], str(datetime.now())))
        vid = c.lastrowid
        c.execute("INSERT INTO voucher_items (voucher_id, tenant_id, item_name, hs_code, qty, rate, amount) VALUES (?, ?, ?, ?, ?, ?, ?)", (vid, tid, prod["name"], prod["hs_code"] or "", qty_val, unit_rate, final_amt))
        if (prod["item_kind"] or "Product") != "Service":
            c.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE id=?", (int(round(qty_val)), prod["id"]))

        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Purchases & Direct Cost', 'Expense', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, gross_amt, f"POS Purchase: {prod['name']}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, final_amt, f"POS Purchase {vno}"))
        if discount_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Discount Received', 'Income', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, discount_amt, f"POS Discount {vno}"))

    log_audit(conn, tid, user["email"], f"1-Click {mode}", vno, f"{prod['name']} x{qty_val:g} | Net NPR {final_amt:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/?msg=Saved+to+Day+Book:+{prod['name']}+({vno})+NPR+{final_amt:,.2f}", status_code=303)

@app.post("/dashboard/quick-entry")
def dashboard_quick_entry(
    request: Request,
    entry_type: str = Form(...),
    date: str = Form(""),
    date_bs: str = Form(""),
    party_name: str = Form(""),
    item_or_category: str = Form(""),
    amount: float = Form(...),
    payment_status: str = Form("Paid"),
    apply_vat: str = Form(None),
    notes: str = Form("")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, _, _ = check_tenant_access(user)
    if not ok:
        return RedirectResponse(url="/", status_code=303)

    if amount <= 0:
        return RedirectResponse(url="/?error=Amount+must+be+greater+than+0.", status_code=303)

    tid = tenant["id"]
    final_ad, final_bs = resolve_dates(date, date_bs, tenant.get("date_mode") or "BOTH")
    party_clean = party_name.strip() or "Walk-in / Cash Party"
    desc_clean = item_or_category.strip() or entry_type
    subtotal = round(float(amount), 2)

    conn = get_db()
    c = conn.cursor()

    if entry_type == "Sales":
        allow_vat = bool(tenant.get("show_sales_vat", 1)) and bool(apply_vat)
        v_type, prefix = ("Tax Invoice" if allow_vat else "PAN Invoice"), "INV"
        vat_amt = round(subtotal * 0.13, 2) if allow_vat else 0.0
        grand = round(subtotal + vat_amt, 2)
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Tax Invoice', 'PAN Invoice')", (tid,)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_status, gross_subtotal, subtotal, vat_rate, vat_amount, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, payment_status, subtotal, subtotal, 13.0 if allow_vat else 0.0, vat_amt, grand, grand, notes or desc_clean, user["email"], str(datetime.now())))
        vid = c.lastrowid
        c.execute("INSERT INTO voucher_items (voucher_id, tenant_id, item_name, qty, rate, amount) VALUES (?, ?, ?, 1, ?, ?)", (vid, tid, desc_clean, subtotal, subtotal))
        c.execute("UPDATE products SET stock_qty = MAX(0, stock_qty - 1) WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (tid, desc_clean))

        dr_acc = "Cash & Bank" if payment_status == "Paid" else f"Accounts Receivable - {party_clean}"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, dr_acc, grand, f"Quick Sales: {desc_clean}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Sales Revenue', 'Income', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, subtotal, f"Quick Sales {vno}"))
        if vat_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Output VAT Payable (13%)', 'Liability', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, vat_amt, f"VAT {vno}"))

    elif entry_type == "Purchase":
        allow_vat = bool(tenant.get("show_purchase_vat", 1)) and bool(apply_vat)
        v_type, prefix = "Purchase Entry", "PUR"
        vat_amt = round(subtotal * 0.13, 2) if allow_vat else 0.0
        grand = round(subtotal + vat_amt, 2)
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_status, gross_subtotal, subtotal, vat_rate, vat_amount, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, payment_status, subtotal, subtotal, 13.0 if allow_vat else 0.0, vat_amt, grand, grand, notes or desc_clean, user["email"], str(datetime.now())))
        vid = c.lastrowid
        c.execute("INSERT INTO voucher_items (voucher_id, tenant_id, item_name, qty, rate, amount) VALUES (?, ?, ?, 1, ?, ?)", (vid, tid, desc_clean, subtotal, subtotal))
        c.execute("UPDATE products SET stock_qty = stock_qty + 1 WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (tid, desc_clean))

        cr_acc = "Cash & Bank" if payment_status == "Paid" else f"Accounts Payable - {party_clean}"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Purchases & Direct Cost', 'Expense', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, subtotal, f"Quick Purchase: {desc_clean}"))
        if vat_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Input VAT Receivable (13%)', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, vat_amt, f"Input VAT {vno}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Liability', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, cr_acc, grand, f"Quick Purchase {vno}"))

    elif entry_type == "Payment In":
        v_type, prefix = "Customer Payment", "RCP"
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_status, gross_subtotal, subtotal, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'Paid', ?, ?, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, subtotal, subtotal, subtotal, subtotal, notes or desc_clean, user["email"], str(datetime.now())))
        vid = c.lastrowid
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, subtotal, f"Payment In from {party_clean}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, f"Accounts Receivable - {party_clean}", subtotal, f"Receipt {vno}"))

    elif entry_type == "Payment Out":
        v_type, prefix = "Supplier Payment", "PAY"
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_status, gross_subtotal, subtotal, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'Paid', ?, ?, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, subtotal, subtotal, subtotal, subtotal, notes or desc_clean, user["email"], str(datetime.now())))
        vid = c.lastrowid
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Liability', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, f"Accounts Payable - {party_clean}", subtotal, f"Payment Out to {party_clean}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, subtotal, f"Payment {vno}"))

    elif entry_type == "Expenses":
        allow_vat = bool(tenant.get("show_purchase_vat", 1)) and bool(apply_vat)
        v_type, prefix = "Expense", "EXP"
        vat_amt = round(subtotal * 0.13, 2) if allow_vat else 0.0
        grand = round(subtotal + vat_amt, 2)
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, category_name, payment_status, gross_subtotal, subtotal, vat_rate, vat_amount, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Paid', ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, desc_clean, subtotal, subtotal, 13.0 if allow_vat else 0.0, vat_amt, grand, grand, notes or desc_clean, user["email"], str(datetime.now())))
        vid = c.lastrowid
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Expense', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, f"Expense - {desc_clean}", subtotal, f"Quick Expense: {desc_clean}"))
        if vat_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Input VAT Receivable (13%)', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, vat_amt, f"Input VAT {vno}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, grand, f"Expense {vno}"))

    else:
        v_type, prefix = "Other Income", "INC"
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, category_name, payment_status, gross_subtotal, subtotal, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Paid', ?, ?, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, desc_clean, subtotal, subtotal, subtotal, subtotal, notes or desc_clean, user["email"], str(datetime.now())))
        vid = c.lastrowid
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, subtotal, f"Other Income: {desc_clean}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Other Income', 'Income', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, subtotal, f"{desc_clean} ({vno})"))

    log_audit(conn, tid, user["email"], f"Quick Entry ({entry_type})", vno, f"{desc_clean} - NPR {subtotal:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/?msg=Quick+{entry_type}+({vno})+Recorded+Successfully!", status_code=303)

@app.post("/tds/standalone/save")
def save_standalone_tds(
    request: Request,
    direction: str = Form(...),
    date: str = Form(""),
    date_bs: str = Form(""),
    party_name: str = Form(...),
    base_amount: float = Form(0.0),
    tds_rate: float = Form(0.0),
    tds_amount: float = Form(...),
    adjust_against: str = Form("party"),
    notes: str = Form(""),
    next_url: str = Form("/reports/ledger")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, _, _ = check_tenant_access(user)
    if not ok:
        return RedirectResponse(url="/", status_code=303)

    tid = tenant["id"]
    tds_amt = round(float(tds_amount or 0), 2)
    sep = "&" if "?" in next_url else "?"
    if tds_amt <= 0:
        return RedirectResponse(url=f"{next_url}{sep}error=TDS+amount+must+be+greater+than+0.", status_code=303)

    final_ad, final_bs = resolve_dates(date, date_bs, tenant.get("date_mode") or "BOTH")
    party_clean = party_name.strip()
    base_val = round(float(base_amount or 0), 2)
    rate_val = round(float(tds_rate or 0), 2)
    remark = notes.strip() or f"Standalone TDS Entry ({party_clean})"

    conn = get_db()
    c = conn.cursor()

    if direction == "receivable":
        v_type, prefix = "TDS Receivable Entry", "TDSR"
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"

        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_mode, payment_status, gross_subtotal, subtotal, vat_rate, vat_amount, tds_rate, tds_amount, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Settled', ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, "TDS Adjustment", base_val, base_val, rate_val, tds_amt, tds_amt, tds_amt, remark, user["email"], str(datetime.now())))
        vid = c.lastrowid

        cr_acc = f"Accounts Receivable - {party_clean}" if adjust_against == "party" else "Cash & Bank"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Receivable', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, tds_amt, f"TDS deducted by {party_clean} ({vno})"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, cr_acc, tds_amt, remark))
    else:
        v_type, prefix = "TDS Payable Entry", "TDSP"
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
        vno = f"{prefix}-{seq:04d}"

        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_mode, payment_status, gross_subtotal, subtotal, vat_rate, vat_amount, tds_rate, tds_amount, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Settled', ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?)
        """, (tid, vno, v_type, final_ad, final_bs, party_clean, "TDS Adjustment", base_val, base_val, rate_val, tds_amt, tds_amt, tds_amt, remark, user["email"], str(datetime.now())))
        vid = c.lastrowid

        dr_acc = f"Accounts Payable - {party_clean}" if adjust_against == "party" else "Cash & Bank"
        dr_grp = "Liability" if adjust_against == "party" else "Asset"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)", (vid, tid, final_ad, final_bs, vno, dr_acc, dr_grp, tds_amt, remark))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Payable', 'Liability', 0, ?, ?)", (vid, tid, final_ad, final_bs, vno, tds_amt, f"TDS withheld for {party_clean} ({vno})"))

    log_audit(conn, tid, user["email"], f"Created {v_type}", vno, f"Party: {party_clean}, TDS: NPR {tds_amt:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"{next_url}{sep}msg={v_type}+{vno}+(NPR+{tds_amt:,.2f})+Saved!", status_code=303)

@app.get("/parties", response_class=HTMLResponse)
def parties_page(request: Request, msg: str = None, error: str = None):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, warning_banner, lock_info = check_tenant_access(user)
    if not ok:
        return templates.TemplateResponse(request=request, name="auth.html", context={"request": request, "mode": "locked", "bg_image": get_bg_image(), "lock_info": lock_info})

    tid = tenant["id"]
    conn = get_db()
    parties = [dict(r) for r in conn.execute("SELECT * FROM parties WHERE tenant_id=? ORDER BY id DESC", (tid,)).fetchall()]
    conn.close()
    return render_erp(request, user, tenant, warning_banner, section="parties", sub="parties", parties=parties, msg=msg, error=error)

@app.post("/parties/add")
def add_party(request: Request, name: str = Form(...), party_type: str = Form("Customer"), pan_no: str = Form(""), phone: str = Form(""), address: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("INSERT INTO parties (tenant_id, name, party_type, pan_no, phone, address) VALUES (?, ?, ?, ?, ?, ?)", (tid, name.strip(), party_type, pan_no.strip(), phone.strip(), address.strip()))
    log_audit(conn, tid, user["email"], "Added Party", "-", f"{party_type}: {name.strip()}")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/parties?msg=Party+Added+Successfully", status_code=303)

@app.post("/parties/edit/{party_id}")
def edit_party(request: Request, party_id: int, name: str = Form(...), party_type: str = Form("Customer"), pan_no: str = Form(""), phone: str = Form(""), address: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_edit"):
        return RedirectResponse(url="/parties?error=You+do+not+have+Edit+permission.", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("UPDATE parties SET name=?, party_type=?, pan_no=?, phone=?, address=? WHERE id=? AND tenant_id=?", (name.strip(), party_type, pan_no.strip(), phone.strip(), address.strip(), party_id, tid))
    log_audit(conn, tid, user["email"], "Edited Party", f"PTY-{party_id}", name.strip())
    conn.commit()
    conn.close()
    return RedirectResponse(url="/parties?msg=Party+Updated+Successfully", status_code=303)

@app.post("/parties/delete/{party_id}")
def delete_party(request: Request, party_id: int):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_delete"):
        return RedirectResponse(url="/parties?error=You+do+not+have+Delete+permission.", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    p = conn.execute("SELECT name FROM parties WHERE id=? AND tenant_id=?", (party_id, tid)).fetchone()
    conn.execute("DELETE FROM parties WHERE id=? AND tenant_id=?", (party_id, tid))
    if p:
        log_audit(conn, tid, user["email"], "Deleted Party", f"PTY-{party_id}", p["name"])
    conn.commit()
    conn.close()
    return RedirectResponse(url="/parties?msg=Party+Deleted+Successfully", status_code=303)

def compute_voucher_totals(valid_items: list, disc_type: str, disc_value: float, apply_vat: bool, tds_rate: float):
    gross_subtotal = 0.0
    items_after_line_disc = 0.0
    processed_items = []

    for it in valid_items:
        iname = str(it["item_name"]).strip()
        hscode = str(it.get("hs_code", "")).strip()
        iqty = float(it["qty"])
        irate = float(it["rate"])
        dpct = max(0.0, min(100.0, float(it.get("disc_pct", 0) or 0)))

        line_gross = iqty * irate
        line_net = round(line_gross * (1.0 - dpct / 100.0), 2)
        gross_subtotal += line_gross
        items_after_line_disc += line_net
        processed_items.append({
            "item_name": iname, "hs_code": hscode, "qty": iqty, "rate": irate, "disc_pct": dpct, "amount": line_net
        })

    gross_subtotal = round(gross_subtotal, 2)
    items_after_line_disc = round(items_after_line_disc, 2)

    d_val = max(0.0, float(disc_value or 0))
    if disc_type == "percent":
        extra_disc = round(items_after_line_disc * (min(100.0, d_val) / 100.0), 2)
    else:
        extra_disc = round(d_val, 2)

    total_discount = round((gross_subtotal - items_after_line_disc) + extra_disc, 2)
    total_discount = max(0.0, min(gross_subtotal, total_discount))

    taxable_subtotal = round(gross_subtotal - total_discount, 2)
    vat_rate = 13.0 if apply_vat else 0.0
    vat_amount = round(taxable_subtotal * 0.13, 2) if apply_vat else 0.0
    tds_amount = round(taxable_subtotal * (max(0.0, tds_rate) / 100.0), 2)
    grand_total = round(taxable_subtotal + vat_amount, 2)
    net_amount = round(grand_total - tds_amount, 2)

    return processed_items, gross_subtotal, total_discount, taxable_subtotal, vat_rate, vat_amount, tds_amount, grand_total, net_amount

def revert_voucher_stock(c, tid: int, v_type: str, items_rows):
    for it in items_rows:
        iname = it["item_name"]
        iqty = float(it["qty"] or 0)
        if iqty <= 0:
            continue
        if v_type in ("Sales Entry", "Tax Invoice", "PAN Invoice"):
            c.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (int(round(iqty)), tid, iname))
        elif v_type == "Credit Note":
            c.execute("UPDATE products SET stock_qty = MAX(0, stock_qty - ?) WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (int(round(iqty)), tid, iname))
        elif v_type == "Purchase Entry":
            c.execute("UPDATE products SET stock_qty = MAX(0, stock_qty - ?) WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (int(round(iqty)), tid, iname))
        elif v_type == "Debit Note":
            c.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (int(round(iqty)), tid, iname))

@app.post("/vouchers/delete/{voucher_id}")
def delete_voucher_record(request: Request, voucher_id: int, redirect_to: str = Form("/")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    safe_red = redirect_to if redirect_to.startswith("/") else "/"
    sep = "&" if "?" in safe_red else "?"
    if not user.get("can_delete"):
        return RedirectResponse(url=f"{safe_red}{sep}error=You+do+not+have+Delete+permission.", status_code=303)

    tid = user["effective_tenant_id"]
    conn = get_db()
    c = conn.cursor()
    v = c.execute("SELECT * FROM vouchers WHERE id=? AND tenant_id=?", (voucher_id, tid)).fetchone()
    if not v:
        conn.close()
        return RedirectResponse(url=f"{safe_red}{sep}error=Voucher+not+found.", status_code=303)

    old_items = c.execute("SELECT * FROM voucher_items WHERE voucher_id=? AND tenant_id=?", (voucher_id, tid)).fetchall()
    revert_voucher_stock(c, tid, v["voucher_type"], old_items)

    c.execute("DELETE FROM voucher_items WHERE voucher_id=? AND tenant_id=?", (voucher_id, tid))
    c.execute("DELETE FROM journal_lines WHERE voucher_id=? AND tenant_id=?", (voucher_id, tid))
    c.execute("DELETE FROM vouchers WHERE id=? AND tenant_id=?", (voucher_id, tid))
    log_audit(conn, tid, user["email"], f"Deleted {v['voucher_type']}", v["voucher_no"], f"Party: {v['party_name']}, Net: NPR {v['net_amount']:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"{safe_red}{sep}msg=Voucher+{v['voucher_no']}+Deleted+Successfully", status_code=303)

@app.post("/vouchers/edit/{voucher_id}")
def edit_voucher_record(
    request: Request,
    voucher_id: int,
    date: str = Form(""),
    date_bs: str = Form(""),
    party_name: str = Form(...),
    payment_status: str = Form("Paid"),
    discount_amount: float = Form(0.0),
    vat_amount: float = Form(0.0),
    tds_amount: float = Form(0.0),
    net_amount: float = Form(...),
    notes: str = Form(""),
    redirect_to: str = Form("/")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    safe_red = redirect_to if redirect_to.startswith("/") else "/"
    sep = "&" if "?" in safe_red else "?"
    if not user.get("can_edit"):
        return RedirectResponse(url=f"{safe_red}{sep}error=You+do+not+have+Edit+permission.", status_code=303)

    tid = user["effective_tenant_id"]
    conn = get_db()
    c = conn.cursor()
    v = c.execute("SELECT * FROM vouchers WHERE id=? AND tenant_id=?", (voucher_id, tid)).fetchone()
    if not v:
        conn.close()
        return RedirectResponse(url=f"{safe_red}{sep}error=Voucher+not+found.", status_code=303)

    tenant = dict(conn.execute("SELECT * FROM tenants WHERE id=?", (tid,)).fetchone())
    final_ad, final_bs = resolve_dates(date, date_bs, tenant.get("date_mode") or "BOTH")
    disc_amt = round(max(0.0, float(discount_amount or 0)), 2)
    vat_amt = round(max(0.0, float(vat_amount or 0)), 2)
    tds_amt = round(max(0.0, float(tds_amount or 0)), 2)
    net_amt = round(max(0.0, float(net_amount or 0)), 2)
    grand_amt = round(net_amt + tds_amt, 2)
    sub_amt = round(max(0.0, grand_amt - vat_amt), 2)
    gross_amt = round(sub_amt + disc_amt, 2)
    p_clean = party_name.strip()

    c.execute("""
        UPDATE vouchers
        SET date=?, date_bs=?, party_name=?, payment_status=?, gross_subtotal=?, discount_amount=?,
            subtotal=?, vat_amount=?, tds_amount=?, grand_total=?, net_amount=?, notes=?
        WHERE id=? AND tenant_id=?
    """, (final_ad, final_bs, p_clean, payment_status, gross_amt, disc_amt, sub_amt, vat_amt, tds_amt, grand_amt, net_amt, notes.strip(), voucher_id, tid))

    c.execute("DELETE FROM journal_lines WHERE voucher_id=? AND tenant_id=?", (voucher_id, tid))
    vno = v["voucher_no"]
    vtype = v["voucher_type"]

    if vtype in ("Sales Entry", "Tax Invoice", "PAN Invoice"):
        dr_acc = "Cash & Bank" if payment_status == "Paid" else f"Accounts Receivable - {p_clean}"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Asset', ?, 0, ?)", (voucher_id, tid, final_ad, final_bs, vno, dr_acc, net_amt, f"Edited {vno} ({p_clean})"))
        if tds_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Receivable', 'Asset', ?, 0, ?)", (voucher_id, tid, final_ad, final_bs, vno, tds_amt, f"Edited TDS {vno}"))
        if disc_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Discount Allowed', 'Expense', ?, 0, ?)", (voucher_id, tid, final_ad, final_bs, vno, disc_amt, f"Edited Disc {vno}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Sales Revenue', 'Income', 0, ?, ?)", (voucher_id, tid, final_ad, final_bs, vno, gross_amt, f"Edited Sales {vno}"))
        if vat_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Output VAT Payable (13%)', 'Liability', 0, ?, ?)", (voucher_id, tid, final_ad, final_bs, vno, vat_amt, f"Edited VAT {vno}"))
    elif vtype in ("Purchase Entry", "Expense"):
        dr_acc = f"Expense - {v['category_name']}" if vtype == "Expense" and v["category_name"] else "Purchases & Direct Cost"
        cr_acc = "Cash & Bank" if payment_status == "Paid" else f"Accounts Payable - {p_clean}"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Expense', ?, 0, ?)", (voucher_id, tid, final_ad, final_bs, vno, dr_acc, gross_amt, f"Edited {vno} ({p_clean})"))
        if vat_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Input VAT Receivable (13%)', 'Asset', ?, 0, ?)", (voucher_id, tid, final_ad, final_bs, vno, vat_amt, f"Edited Input VAT {vno}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Liability', 0, ?, ?)", (voucher_id, tid, final_ad, final_bs, vno, cr_acc, net_amt, f"Edited {vno}"))
        if tds_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Payable', 'Liability', 0, ?, ?)", (voucher_id, tid, final_ad, final_bs, vno, tds_amt, f"Edited TDS {vno}"))
        if disc_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Discount Received', 'Income', 0, ?, ?)", (voucher_id, tid, final_ad, final_bs, vno, disc_amt, f"Edited Disc {vno}"))
    elif vtype == "Customer Payment":
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', ?, 0, ?)", (voucher_id, tid, final_ad, final_bs, vno, net_amt, f"Edited Receipt {vno}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Asset', 0, ?, ?)", (voucher_id, tid, final_ad, final_bs, vno, f"Accounts Receivable - {p_clean}", net_amt, f"Edited Receipt {vno}"))
    elif vtype == "Supplier Payment":
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Liability', ?, 0, ?)", (voucher_id, tid, final_ad, final_bs, vno, f"Accounts Payable - {p_clean}", net_amt, f"Edited Payment {vno}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', 0, ?, ?)", (voucher_id, tid, final_ad, final_bs, vno, net_amt, f"Edited Payment {vno}"))
    elif vtype == "Other Income":
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', ?, 0, ?)", (voucher_id, tid, final_ad, final_bs, vno, net_amt, f"Edited Income {vno}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Other Income', 'Income', 0, ?, ?)", (voucher_id, tid, final_ad, final_bs, vno, net_amt, f"Edited Income {vno}"))

    log_audit(conn, tid, user["email"], f"Edited {vtype}", vno, f"Party: {p_clean}, Net: NPR {net_amt:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"{safe_red}{sep}msg=Voucher+{vno}+Updated+Successfully", status_code=303)

SALES_SUB_MAP = {
    "quotation": ("Quotation", "QTN"),
    "entries": ("Sales Entry", "SAL"),
    "invoice": ("Tax Invoice", "INV"),
    "credit-note": ("Credit Note", "CRN"),
    "payments": ("Customer Payment", "RCP"),
    "tds": ("TDS Receivable Entry", "TDSR"),
}

@app.get("/sales", response_class=HTMLResponse)
def sales_default(request: Request):
    return RedirectResponse(url="/sales/invoice", status_code=303)

@app.get("/sales/{sub}", response_class=HTMLResponse)
def sales_subpage(request: Request, sub: str, msg: str = None, error: str = None, print_id: int = None):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, warning_banner, lock_info = check_tenant_access(user)
    if not ok:
        return templates.TemplateResponse(request=request, name="auth.html", context={"request": request, "mode": "locked", "bg_image": get_bg_image(), "lock_info": lock_info})

    if sub not in SALES_SUB_MAP:
        sub = "invoice"
    v_type, _ = SALES_SUB_MAP[sub]
    is_vat_reg = ((tenant.get("tax_type") or "VAT").upper() == "VAT")
    if sub == "invoice" and not (bool(tenant.get("show_sales_vat", 1)) and is_vat_reg):
        v_type = "PAN Invoice"
    tid = tenant["id"]

    conn = get_db()
    if sub == "invoice":
        v_rows = conn.execute("SELECT * FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Tax Invoice', 'PAN Invoice') ORDER BY id DESC", (tid,)).fetchall()
    else:
        v_rows = conn.execute("SELECT * FROM vouchers WHERE tenant_id=? AND voucher_type=? ORDER BY id DESC", (tid, v_type)).fetchall()

    vouchers = [dict(r) for r in v_rows]
    print_voucher = None
    for v in vouchers:
        if not v.get("date_bs"):
            v["date_bs"] = ad_to_bs(v["date"])
        v["items"] = [dict(i) for i in conn.execute("SELECT * FROM voucher_items WHERE voucher_id=?", (v["id"],)).fetchall()]
        if print_id and v["id"] == print_id:
            print_voucher = v

    parties = [dict(r) for r in conn.execute("SELECT * FROM parties WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    products = [dict(r) for r in conn.execute("SELECT * FROM products WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    product_categories = [dict(r) for r in conn.execute("SELECT * FROM product_categories WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    conn.close()

    return render_erp(
        request, user, tenant, warning_banner,
        section="sales", sub=sub, doc_title=v_type,
        vouchers=vouchers, print_voucher=print_voucher, parties=parties,
        products=products, product_categories=product_categories,
        msg=msg, error=error
    )

@app.post("/sales/{sub}/save")
def save_sales_doc(
    request: Request,
    sub: str,
    date: str = Form(""),
    date_bs: str = Form(""),
    party_name: str = Form(...),
    payment_status: str = Form("Paid"),
    payment_mode: str = Form("Cash/Bank"),
    discount_type: str = Form("amount"),
    discount_value: float = Form(0.0),
    apply_vat: str = Form(None),
    tds_rate: float = Form(0.0),
    notes: str = Form(""),
    items_json: str = Form("[]"),
    received_amount: float = Form(0.0),
    save_action: str = Form("save")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, _, _ = check_tenant_access(user)
    if not ok:
        return RedirectResponse(url="/", status_code=303)

    final_ad, final_bs = resolve_dates(date, date_bs, tenant.get("date_mode") or "BOTH")
    v_type, prefix = SALES_SUB_MAP.get(sub, ("Tax Invoice", "INV"))
    is_vat_reg = ((tenant.get("tax_type") or "VAT").upper() == "VAT")
    allow_vat = is_vat_reg and bool(tenant.get("show_sales_vat", 1)) and bool(apply_vat)
    if sub == "invoice" and not allow_vat:
        v_type = "PAN Invoice"

    tid = tenant["id"]
    conn = get_db()
    c = conn.cursor()
    if sub == "invoice":
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Tax Invoice', 'PAN Invoice')", (tid,)).fetchone()[0] + 1
    else:
        seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
    voucher_no = f"{prefix}-{seq:04d}"

    if sub == "payments":
        tds_amt = round(received_amount * (tds_rate / 100.0), 2)
        net_cash = round(received_amount - tds_amt, 2)
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_mode, payment_status, gross_subtotal, subtotal, vat_rate, vat_amount, tds_rate, tds_amount, grand_total, net_amount, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Paid', ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?)
        """, (tid, voucher_no, v_type, final_ad, final_bs, party_name.strip(), payment_mode, received_amount, received_amount, tds_rate, tds_amt, received_amount, net_cash, notes, user["email"], str(datetime.now())))
        vid = c.lastrowid

        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, net_cash, f"Payment received from {party_name}"))
        if tds_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Receivable', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, tds_amt, f"TDS deducted by {party_name}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, f"Accounts Receivable - {party_name.strip()}", received_amount, f"Receipt {voucher_no}"))

        log_audit(conn, tid, user["email"], f"Created {v_type}", voucher_no, f"Received NPR {received_amount:,.2f} from {party_name}")
        conn.commit()
        conn.close()
        extra = f"&print_id={vid}" if save_action == "save_print" else ""
        return RedirectResponse(url=f"/sales/{sub}?msg={v_type}+{voucher_no}+Saved{extra}", status_code=303)

    try:
        items = json.loads(items_json)
    except Exception:
        items = []

    valid_items = [i for i in items if str(i.get("item_name", "")).strip() and float(i.get("qty", 0)) > 0]
    if not valid_items:
        conn.close()
        return RedirectResponse(url=f"/sales/{sub}?error=Please+add+at+least+one+valid+item+row.", status_code=303)

    processed_items, gross_subtotal, total_discount, subtotal, vat_rate, vat_amount, tds_amount, grand_total, net_amount = compute_voucher_totals(
        valid_items, discount_type, discount_value, allow_vat, tds_rate
    )

    c.execute("""
        INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_mode, payment_status, gross_subtotal, discount_type, discount_value, discount_amount, subtotal, vat_rate, vat_amount, tds_rate, tds_amount, grand_total, net_amount, notes, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (tid, voucher_no, v_type, final_ad, final_bs, party_name.strip(), payment_mode, payment_status, gross_subtotal, discount_type, discount_value, total_discount, subtotal, vat_rate, vat_amount, tds_rate, tds_amount, grand_total, net_amount, notes, user["email"], str(datetime.now())))
    vid = c.lastrowid

    for it in processed_items:
        c.execute(
            "INSERT INTO voucher_items (voucher_id, tenant_id, item_name, hs_code, qty, rate, disc_pct, amount) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (vid, tid, it["item_name"], it["hs_code"], it["qty"], it["rate"], it["disc_pct"], it["amount"])
        )
        if sub in ("entries", "invoice"):
            c.execute("UPDATE products SET stock_qty = MAX(0, stock_qty - ?) WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (int(round(it["qty"])), tid, it["item_name"]))
        elif sub == "credit-note":
            c.execute("UPDATE products SET stock_qty = stock_qty + ? WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (int(round(it["qty"])), tid, it["item_name"]))

    if sub in ("entries", "invoice"):
        dr_account = "Cash & Bank" if payment_status == "Paid" else f"Accounts Receivable - {party_name.strip()}"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, dr_account, net_amount, f"{v_type} to {party_name}"))
        if tds_amount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Receivable', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, tds_amount, f"TDS on {voucher_no}"))
        if total_discount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Discount Allowed', 'Expense', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, total_discount, f"Discount on {voucher_no}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Sales Revenue', 'Income', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, gross_subtotal, f"{v_type} {voucher_no}"))
        if vat_amount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Output VAT Payable (13%)', 'Liability', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, vat_amount, f"13% VAT on {voucher_no}"))

    elif sub == "credit-note":
        cr_account = "Cash & Bank" if payment_status == "Paid" else f"Accounts Receivable - {party_name.strip()}"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Sales Return', 'Income', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, gross_subtotal, f"Credit Note {voucher_no}"))
        if vat_amount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Output VAT Payable (13%)', 'Liability', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, vat_amount, f"VAT reversal {voucher_no}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, cr_account, net_amount, f"Credit Note to {party_name}"))
        if tds_amount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Receivable', 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, tds_amount, f"TDS reversal {voucher_no}"))
        if total_discount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Discount Allowed', 'Expense', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, total_discount, f"Discount reversal {voucher_no}"))

    log_audit(conn, tid, user["email"], f"Created {v_type}", voucher_no, f"Party: {party_name}, Disc: {total_discount:,.2f}, Total: NPR {grand_total:,.2f}")
    conn.commit()
    conn.close()
    extra = f"&print_id={vid}" if save_action == "save_print" else ""
    return RedirectResponse(url=f"/sales/{sub}?msg={v_type}+{voucher_no}+Saved+Successfully{extra}", status_code=303)

PURCHASE_SUB_MAP = {
    "entries": ("Purchase Entry", "PUR"),
    "expenses": ("Expense", "EXP"),
    "payments": ("Supplier Payment", "PAY"),
    "debit-notes": ("Debit Note", "DBN"),
    "tds": ("TDS Payable Entry", "TDSP"),
}

@app.get("/purchase", response_class=HTMLResponse)
def purchase_default(request: Request):
    return RedirectResponse(url="/purchase/entries", status_code=303)

@app.get("/purchase/{sub}", response_class=HTMLResponse)
def purchase_subpage(request: Request, sub: str, msg: str = None, error: str = None, print_id: int = None):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, warning_banner, lock_info = check_tenant_access(user)
    if not ok:
        return templates.TemplateResponse(request=request, name="auth.html", context={"request": request, "mode": "locked", "bg_image": get_bg_image(), "lock_info": lock_info})

    if sub not in PURCHASE_SUB_MAP:
        sub = "entries"
    v_type, _ = PURCHASE_SUB_MAP[sub]
    tid = tenant["id"]

    conn = get_db()
    vouchers = [dict(r) for r in conn.execute("SELECT * FROM vouchers WHERE tenant_id=? AND voucher_type=? ORDER BY id DESC", (tid, v_type)).fetchall()]
    print_voucher = None
    for v in vouchers:
        if not v.get("date_bs"):
            v["date_bs"] = ad_to_bs(v["date"])
        v["items"] = [dict(i) for i in conn.execute("SELECT * FROM voucher_items WHERE voucher_id=?", (v["id"],)).fetchall()]
        if print_id and v["id"] == print_id:
            print_voucher = v

    parties = [dict(r) for r in conn.execute("SELECT * FROM parties WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    products = [dict(r) for r in conn.execute("SELECT * FROM products WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    product_categories = [dict(r) for r in conn.execute("SELECT * FROM product_categories WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    payment_categories = [dict(r) for r in conn.execute("SELECT * FROM payment_categories WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]
    conn.close()

    return render_erp(
        request, user, tenant, warning_banner,
        section="purchase", sub=sub, doc_title=v_type,
        vouchers=vouchers, print_voucher=print_voucher, parties=parties, products=products,
        product_categories=product_categories, payment_categories=payment_categories,
        msg=msg, error=error
    )

@app.post("/purchase/{sub}/save")
async def save_purchase_doc(
    request: Request,
    sub: str,
    date: str = Form(""),
    date_bs: str = Form(""),
    party_name: str = Form(...),
    category_name: str = Form("General Expense"),
    payment_status: str = Form("Paid"),
    payment_mode: str = Form("Cash/Bank"),
    discount_type: str = Form("amount"),
    discount_value: float = Form(0.0),
    apply_vat: str = Form(None),
    tds_rate: float = Form(0.0),
    notes: str = Form(""),
    items_json: str = Form("[]"),
    paid_amount: float = Form(0.0),
    bill_photo_url: str = Form(""),
    bill_photo_file: UploadFile = File(None),
    save_action: str = Form("save")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, _, _ = check_tenant_access(user)
    if not ok:
        return RedirectResponse(url="/", status_code=303)

    tid = tenant["id"]
    final_bill_url = (bill_photo_url or "").strip()
    if bill_photo_file and bill_photo_file.filename:
        ext = os.path.splitext(bill_photo_file.filename)[1].lower()
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".pdf"):
            safe_name = f"bill_{tid}_{secrets.token_hex(5)}{ext}"
            save_path = os.path.join("static", "bills", safe_name)
            with open(save_path, "wb") as buffer:
                shutil.copyfileobj(bill_photo_file.file, buffer)
            final_bill_url = f"/static/bills/{safe_name}"

    final_ad, final_bs = resolve_dates(date, date_bs, tenant.get("date_mode") or "BOTH")
    v_type, prefix = PURCHASE_SUB_MAP.get(sub, ("Purchase Entry", "PUR"))
    conn = get_db()
    c = conn.cursor()
    seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type=?", (tid, v_type)).fetchone()[0] + 1
    voucher_no = f"{prefix}-{seq:04d}"

    if sub == "payments":
        tds_amt = round(paid_amount * (tds_rate / 100.0), 2)
        net_cash = round(paid_amount - tds_amt, 2)
        c.execute("""
            INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, payment_mode, payment_status, gross_subtotal, subtotal, vat_rate, vat_amount, tds_rate, tds_amount, grand_total, net_amount, bill_photo_url, notes, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Paid', ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (tid, voucher_no, v_type, final_ad, final_bs, party_name.strip(), payment_mode, paid_amount, paid_amount, tds_rate, tds_amt, paid_amount, net_cash, final_bill_url, notes, user["email"], str(datetime.now())))
        vid = c.lastrowid

        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Liability', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, f"Accounts Payable - {party_name.strip()}", paid_amount, f"Payment to {party_name}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Cash & Bank', 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, net_cash, f"Paid {party_name}"))
        if tds_amt > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Payable', 'Liability', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, tds_amt, f"TDS withheld on {voucher_no}"))

        log_audit(conn, tid, user["email"], f"Created {v_type}", voucher_no, f"Paid NPR {paid_amount:,.2f} to {party_name}")
        conn.commit()
        conn.close()
        extra = f"&print_id={vid}" if save_action == "save_print" else ""
        return RedirectResponse(url=f"/purchase/{sub}?msg={v_type}+{voucher_no}+Saved{extra}", status_code=303)

    try:
        items = json.loads(items_json)
    except Exception:
        items = []

    valid_items = [i for i in items if str(i.get("item_name", "")).strip() and float(i.get("qty", 0)) > 0]
    if not valid_items:
        conn.close()
        return RedirectResponse(url=f"/purchase/{sub}?error=Please+add+at+least+one+valid+item+row.", status_code=303)

    is_vat_reg = ((tenant.get("tax_type") or "VAT").upper() == "VAT")
    allow_vat = is_vat_reg and bool(tenant.get("show_purchase_vat", 1)) and bool(apply_vat)
    processed_items, gross_subtotal, total_discount, subtotal, vat_rate, vat_amount, tds_amount, grand_total, net_amount = compute_voucher_totals(
        valid_items, discount_type, discount_value, allow_vat, tds_rate
    )

    c.execute("""
        INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, category_name, payment_mode, payment_status, gross_subtotal, discount_type, discount_value, discount_amount, subtotal, vat_rate, vat_amount, tds_rate, tds_amount, grand_total, net_amount, bill_photo_url, notes, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (tid, voucher_no, v_type, final_ad, final_bs, party_name.strip(), category_name, payment_mode, payment_status, gross_subtotal, discount_type, discount_value, total_discount, subtotal, vat_rate, vat_amount, tds_rate, tds_amount, grand_total, net_amount, final_bill_url, notes, user["email"], str(datetime.now())))
    vid = c.lastrowid

    for it in processed_items:
        c.execute(
            "INSERT INTO voucher_items (voucher_id, tenant_id, item_name, hs_code, qty, rate, disc_pct, amount) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (vid, tid, it["item_name"], it["hs_code"], it["qty"], it["rate"], it["disc_pct"], it["amount"])
        )
        if sub == "entries":
            c.execute("UPDATE products SET stock_qty = stock_qty + ?, purchase_price = ? WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (int(round(it["qty"])), it["rate"], tid, it["item_name"]))
        elif sub == "debit-notes":
            c.execute("UPDATE products SET stock_qty = MAX(0, stock_qty - ?) WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service' AND LOWER(name)=LOWER(?)", (int(round(it["qty"])), tid, it["item_name"]))

    if sub in ("entries", "expenses"):
        dr_acc = "Purchases & Direct Cost" if sub == "entries" else f"Expense - {category_name}"
        cr_acc = "Cash & Bank" if payment_status == "Paid" else f"Accounts Payable - {party_name.strip()}"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Expense', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, dr_acc, gross_subtotal, f"{v_type} from {party_name}"))
        if vat_amount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Input VAT Receivable (13%)', 'Asset', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, vat_amount, f"Input VAT {voucher_no}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Liability', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, cr_acc, net_amount, f"{v_type} {voucher_no}"))
        if tds_amount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Payable', 'Liability', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, tds_amount, f"TDS deducted on {voucher_no}"))
        if total_discount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Discount Received', 'Income', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, total_discount, f"Discount on {voucher_no}"))

    elif sub == "debit-notes":
        dr_acc = "Cash & Bank" if payment_status == "Paid" else f"Accounts Payable - {party_name.strip()}"
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, 'Liability', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, dr_acc, net_amount, f"Debit Note {voucher_no}"))
        if tds_amount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'TDS Payable', 'Liability', ?, 0, ?)", (vid, tid, final_ad, final_bs, voucher_no, tds_amount, f"TDS reversal {voucher_no}"))
        if total_discount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Discount Received', 'Income', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, total_discount, f"Discount reversal {voucher_no}"))
        c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Purchase Return', 'Expense', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, gross_subtotal, f"Purchase Return {voucher_no}"))
        if vat_amount > 0:
            c.execute("INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, 'Input VAT Receivable (13%)', 'Asset', 0, ?, ?)", (vid, tid, final_ad, final_bs, voucher_no, vat_amount, f"Input VAT reversal {voucher_no}"))

    log_audit(conn, tid, user["email"], f"Created {v_type}", voucher_no, f"Party: {party_name}, Disc: {total_discount:,.2f}, Total: NPR {grand_total:,.2f}")
    conn.commit()
    conn.close()
    extra = f"&print_id={vid}" if save_action == "save_print" else ""
    return RedirectResponse(url=f"/purchase/{sub}?msg={v_type}+{voucher_no}+Saved+Successfully{extra}", status_code=303)

@app.get("/accounting", response_class=HTMLResponse)
def accounting_default(request: Request):
    return RedirectResponse(url="/accounting/journal-voucher", status_code=303)

@app.get("/accounting/{sub}", response_class=HTMLResponse)
def accounting_subpage(request: Request, sub: str, msg: str = None, error: str = None):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, warning_banner, lock_info = check_tenant_access(user)
    if not ok:
        return templates.TemplateResponse(request=request, name="auth.html", context={"request": request, "mode": "locked", "bg_image": get_bg_image(), "lock_info": lock_info})

    if sub not in ("journal-voucher", "payment-category"):
        sub = "journal-voucher"
    tid = tenant["id"]
    conn = get_db()
    jvs = [dict(r) for r in conn.execute("SELECT * FROM vouchers WHERE tenant_id=? AND voucher_type='Journal Voucher' ORDER BY id DESC", (tid,)).fetchall()]
    for j in jvs:
        if not j.get("date_bs"):
            j["date_bs"] = ad_to_bs(j["date"])
        j["items"] = []
    payment_categories = [dict(r) for r in conn.execute("SELECT * FROM payment_categories WHERE tenant_id=? ORDER BY id DESC", (tid,)).fetchall()]
    conn.close()

    return render_erp(
        request, user, tenant, warning_banner,
        section="accounting", sub=sub, jvs=jvs, payment_categories=payment_categories, msg=msg, error=error
    )

@app.post("/accounting/journal-voucher/save")
def save_journal_voucher(request: Request, date: str = Form(""), date_bs: str = Form(""), notes: str = Form(""), jv_json: str = Form("[]")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, _, _ = check_tenant_access(user)
    if not ok:
        return RedirectResponse(url="/", status_code=303)
    tid = tenant["id"]
    final_ad, final_bs = resolve_dates(date, date_bs, tenant.get("date_mode") or "BOTH")

    try:
        lines = json.loads(jv_json)
    except Exception:
        lines = []

    valid = [l for l in lines if str(l.get("account", "")).strip() and (float(l.get("debit", 0)) > 0 or float(l.get("credit", 0)) > 0)]
    total_dr = round(sum(float(l.get("debit", 0)) for l in valid), 2)
    total_cr = round(sum(float(l.get("credit", 0)) for l in valid), 2)

    if not valid or total_dr != total_cr or total_dr == 0:
        return RedirectResponse(url="/accounting/journal-voucher?error=Debit+and+Credit+totals+must+be+equal+and+greater+than+0.", status_code=303)

    conn = get_db()
    c = conn.cursor()
    seq = c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type='Journal Voucher'", (tid,)).fetchone()[0] + 1
    voucher_no = f"JV-{seq:04d}"

    c.execute("""
        INSERT INTO vouchers (tenant_id, voucher_no, voucher_type, date, date_bs, party_name, gross_subtotal, subtotal, grand_total, net_amount, notes, created_by, created_at)
        VALUES (?, ?, 'Journal Voucher', ?, ?, 'Manual JV', ?, ?, ?, ?, ?, ?, ?)
    """, (tid, voucher_no, final_ad, final_bs, total_dr, total_dr, total_dr, total_dr, notes, user["email"], str(datetime.now())))
    vid = c.lastrowid

    for l in valid:
        c.execute(
            "INSERT INTO journal_lines (voucher_id, tenant_id, date, date_bs, voucher_no, account_name, account_group, debit, credit, narration) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (vid, tid, final_ad, final_bs, voucher_no, str(l["account"]).strip(), str(l.get("group", "General")), float(l.get("debit", 0)), float(l.get("credit", 0)), notes or f"JV {voucher_no}")
        )

    log_audit(conn, tid, user["email"], "Created Journal Voucher", voucher_no, f"Amount: NPR {total_dr:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/accounting/journal-voucher?msg=Journal+Voucher+{voucher_no}+Posted", status_code=303)

@app.post("/accounting/payment-category/add")
def add_payment_category(request: Request, name: str = Form(...), account_type: str = Form("Expense"), description: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("INSERT INTO payment_categories (tenant_id, name, account_type, description) VALUES (?, ?, ?, ?)", (tid, name.strip(), account_type, description.strip()))
    log_audit(conn, tid, user["email"], "Added Payment Category", "-", name.strip())
    conn.commit()
    conn.close()
    return RedirectResponse(url="/accounting/payment-category?msg=Category+Added", status_code=303)

@app.post("/accounting/payment-category/edit/{cat_id}")
def edit_payment_category(request: Request, cat_id: int, name: str = Form(...), account_type: str = Form("Expense"), description: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_edit"):
        return RedirectResponse(url="/accounting/payment-category?error=You+do+not+have+Edit+permission.", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("UPDATE payment_categories SET name=?, account_type=?, description=? WHERE id=? AND tenant_id=?", (name.strip(), account_type, description.strip(), cat_id, tid))
    log_audit(conn, tid, user["email"], "Edited Payment Category", f"PCAT-{cat_id}", name.strip())
    conn.commit()
    conn.close()
    return RedirectResponse(url="/accounting/payment-category?msg=Category+Updated", status_code=303)

@app.post("/accounting/payment-category/delete/{cat_id}")
def delete_payment_category(request: Request, cat_id: int):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_delete"):
        return RedirectResponse(url="/accounting/payment-category?error=You+do+not+have+Delete+permission.", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("DELETE FROM payment_categories WHERE id=? AND tenant_id=?", (cat_id, tid))
    log_audit(conn, tid, user["email"], "Deleted Payment Category", f"PCAT-{cat_id}", "")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/accounting/payment-category?msg=Category+Deleted", status_code=303)

@app.get("/inventory", response_class=HTMLResponse)
def inventory_default(request: Request):
    return RedirectResponse(url="/inventory/products", status_code=303)

@app.get("/inventory/{sub}", response_class=HTMLResponse)
def inventory_subpage(request: Request, sub: str, msg: str = None, error: str = None):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, warning_banner, lock_info = check_tenant_access(user)
    if not ok:
        return templates.TemplateResponse(request=request, name="auth.html", context={"request": request, "mode": "locked", "bg_image": get_bg_image(), "lock_info": lock_info})

    if sub not in ("products", "categories", "manufacturing"):
        sub = "products"
    tid = tenant["id"]
    conn = get_db()
    c = conn.cursor()

    product_categories = [dict(r) for r in c.execute("SELECT * FROM product_categories WHERE tenant_id=? ORDER BY name ASC, id DESC", (tid,)).fetchall()]
    raw_products = [dict(r) for r in c.execute("SELECT * FROM products WHERE tenant_id=? ORDER BY id DESC", (tid,)).fetchall()]

    item_meta_map = {}
    for p in raw_products:
        item_meta_map[p["name"].strip().lower()] = {
            "category": (p.get("category_name") or "General").strip() or "General",
            "buy_rate": float(p.get("purchase_price") or 0),
            "sell_rate": float(p.get("sales_price") or 0),
        }

    in_by_item = {}
    out_by_item = {}
    movement_rows = []

    for v in c.execute("SELECT id, voucher_no, voucher_type, date, date_bs, party_name FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Purchase Entry', 'Sales Entry', 'Tax Invoice', 'PAN Invoice') ORDER BY id DESC", (tid,)).fetchall():
        v_items = c.execute("SELECT item_name, hs_code, qty, rate, amount FROM voucher_items WHERE voucher_id=?", (v["id"],)).fetchall()
        is_pur = (v["voucher_type"] == "Purchase Entry")
        for vi in v_items:
            iname = (vi["item_name"] or "").strip()
            ikey = iname.lower()
            qty_v = float(vi["qty"] or 0)
            amt_v = float(vi["amount"] or 0)
            cat_n = item_meta_map.get(ikey, {}).get("category", "General")

            movement_rows.append({
                "direction": "IN" if is_pur else "OUT",
                "voucher_no": v["voucher_no"],
                "date": v["date"],
                "date_bs": v["date_bs"] or ad_to_bs(v["date"]),
                "party_name": v["party_name"],
                "item_name": iname,
                "category_name": cat_n,
                "qty": qty_v,
                "rate": float(vi["rate"] or 0),
                "amount": amt_v,
            })

            if is_pur:
                d = in_by_item.setdefault(ikey, {"qty": 0.0, "amount": 0.0, "category": cat_n})
                d["qty"] += qty_v
                d["amount"] += amt_v
            else:
                d = out_by_item.setdefault(ikey, {"qty": 0.0, "amount": 0.0, "category": cat_n})
                d["qty"] += qty_v
                d["amount"] += amt_v

    cat_book = {}
    for cat_r in product_categories:
        cname = cat_r["name"].strip()
        cat_book[cname] = {
            "category": cname,
            "opening_qty": 0.0, "opening_value": 0.0,
            "in_qty": 0.0, "in_value": 0.0,
            "out_qty": 0.0, "out_value": 0.0,
            "closing_qty": 0.0, "closing_value": 0.0,
            "profit_loss": 0.0
        }

    products = []
    tot_open_qty = tot_open_val = 0.0
    tot_in_qty = tot_in_val = 0.0
    tot_out_qty = tot_out_val = 0.0
    tot_close_qty = tot_close_val = 0.0
    tot_pnl = 0.0

    for p in raw_products:
        cname = (p.get("category_name") or "General").strip() or "General"
        if cname not in cat_book:
            cat_book[cname] = {
                "category": cname,
                "opening_qty": 0.0, "opening_value": 0.0,
                "in_qty": 0.0, "in_value": 0.0,
                "out_qty": 0.0, "out_value": 0.0,
                "closing_qty": 0.0, "closing_value": 0.0,
                "profit_loss": 0.0
            }

        # Note: p["stock_qty"] is kept synced as current remaining stock; opening_qty shows baseline + net change
        curr_q = float(p.get("stock_qty") or 0)
        buy_r = float(p.get("purchase_price") or 0)
        sell_r = float(p.get("sales_price") or 0)
        vat_13 = round(buy_r * 0.13, 2)
        total_incl_vat = round(buy_r + vat_13, 2)

        ikey = p["name"].strip().lower()
        in_q = in_by_item.get(ikey, {}).get("qty", 0.0)
        in_v = in_by_item.get(ikey, {}).get("amount", 0.0)
        out_q = out_by_item.get(ikey, {}).get("qty", 0.0)
        out_v = out_by_item.get(ikey, {}).get("amount", 0.0)

        # True opening qty before current year IN/OUT = current_stock - in_q + out_q
        open_q = max(0.0, round(curr_q - in_q + out_q, 2))
        open_val = round(open_q * buy_r, 2)
        rem_q = round(curr_q, 2)
        rem_val = round(rem_q * buy_r, 2)
        est_cogs_sold = round(out_q * buy_r, 2)
        item_pnl = round(out_v - est_cogs_sold, 2) if out_q > 0 else 0.0

        p["category_name"] = cname
        p["vat_13"] = vat_13
        p["total_incl_vat"] = total_incl_vat
        p["opening_qty_calc"] = open_q
        p["opening_value"] = open_val
        p["in_qty_calc"] = in_q
        p["in_value_calc"] = round(in_v, 2)
        p["out_qty_calc"] = out_q
        p["out_value_calc"] = round(out_v, 2)
        p["remaining_qty"] = rem_q
        p["remaining_value"] = rem_val
        p["profit_loss"] = item_pnl
        products.append(p)

        cb = cat_book[cname]
        cb["opening_qty"] += open_q
        cb["opening_value"] += open_val
        cb["in_qty"] += in_q
        cb["in_value"] += in_v
        cb["out_qty"] += out_q
        cb["out_value"] += out_v
        cb["closing_qty"] += rem_q
        cb["closing_value"] += rem_val
        cb["profit_loss"] += item_pnl

        tot_open_qty += open_q
        tot_open_val += open_val
        tot_in_qty += in_q
        tot_in_val += in_v
        tot_out_qty += out_q
        tot_out_val += out_v
        tot_close_qty += rem_q
        tot_close_val += rem_val
        tot_pnl += item_pnl

    stock_summary = {
        "opening_val": round(tot_open_val, 2),
        "opening_qty": int(round(tot_open_qty)),
        "in_val": round(tot_in_val, 2),
        "in_qty": int(round(tot_in_qty)),
        "out_val": round(tot_out_val, 2),
        "out_qty": int(round(tot_out_qty)),
        "closing_val": round(tot_close_val, 2),
        "closing_qty": int(round(tot_close_qty)),
        "profit_loss": round(tot_pnl, 2),
    }

    batches = [dict(r) for r in c.execute("SELECT * FROM production_batches WHERE tenant_id=? ORDER BY id DESC", (tid,)).fetchall()]
    for b in batches:
        if not b.get("date_bs"):
            b["date_bs"] = ad_to_bs(b["date"])
    conn.close()

    return render_erp(
        request, user, tenant, warning_banner,
        section="inventory", sub=sub, products=products,
        product_categories=product_categories, batches=batches,
        category_book=list(cat_book.values()), stock_summary=stock_summary,
        movement_rows=movement_rows, msg=msg, error=error
    )

@app.post("/inventory/products/add")
def add_inventory_product(
    request: Request,
    name: str = Form(...),
    category_name: str = Form("General"),
    hs_code: str = Form(""),
    purchase_price: float = Form(0),
    sales_price: float = Form(0),
    stock_qty: int = Form(0)
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    tid = user["effective_tenant_id"]
    cat_clean = (category_name or "General").strip() or "General"
    kind_clean = "Service" if "service" in cat_clean.lower() else "Product"
    p_rate = 0.0 if kind_clean == "Service" else round(max(0.0, float(purchase_price or 0)), 2)
    s_rate = round(max(0.0, float(sales_price or 0)), 2)
    s_qty = 0 if kind_clean == "Service" else max(0, int(round(float(stock_qty or 0))))
    hs_clean = "" if kind_clean == "Service" else (hs_code or "").strip()

    conn = get_db()
    conn.execute(
        "INSERT INTO products (tenant_id, name, item_kind, category_name, hs_code, purchase_price, sales_price, stock_qty) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (tid, name.strip(), kind_clean, cat_clean, hs_clean, p_rate, s_rate, s_qty)
    )
    log_audit(conn, tid, user["email"], "Added Stock Item", "-", f"{name.strip()} [{cat_clean}] Qty:{s_qty} Rate:{p_rate:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/inventory/products?msg=Stock+Item+Added+Successfully", status_code=303)

@app.post("/inventory/products/edit/{prod_id}")
def edit_inventory_product(
    request: Request,
    prod_id: int,
    name: str = Form(...),
    category_name: str = Form("General"),
    hs_code: str = Form(""),
    purchase_price: float = Form(0),
    sales_price: float = Form(0),
    stock_qty: int = Form(0)
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_edit"):
        return RedirectResponse(url="/inventory/products?error=You+do+not+have+Edit+permission.", status_code=303)

    tid = user["effective_tenant_id"]
    cat_clean = (category_name or "General").strip() or "General"
    kind_clean = "Service" if "service" in cat_clean.lower() else "Product"
    p_rate = 0.0 if kind_clean == "Service" else round(max(0.0, float(purchase_price or 0)), 2)
    s_rate = round(max(0.0, float(sales_price or 0)), 2)
    s_qty = 0 if kind_clean == "Service" else max(0, int(round(float(stock_qty or 0))))
    hs_clean = "" if kind_clean == "Service" else (hs_code or "").strip()

    conn = get_db()
    conn.execute(
        "UPDATE products SET name=?, item_kind=?, category_name=?, hs_code=?, purchase_price=?, sales_price=?, stock_qty=? WHERE id=? AND tenant_id=?",
        (name.strip(), kind_clean, cat_clean, hs_clean, p_rate, s_rate, s_qty, prod_id, tid)
    )
    log_audit(conn, tid, user["email"], "Edited Stock Item", f"ITM-{prod_id}", f"{name.strip()} [{cat_clean}] Qty:{s_qty}")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/inventory/products?msg=Stock+Item+Updated+Successfully", status_code=303)

@app.post("/inventory/products/delete/{prod_id}")
def delete_inventory_product(request: Request, prod_id: int):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_delete"):
        return RedirectResponse(url="/inventory/products?error=You+do+not+have+Delete+permission.", status_code=303)

    tid = user["effective_tenant_id"]
    conn = get_db()
    p = conn.execute("SELECT name FROM products WHERE id=? AND tenant_id=?", (prod_id, tid)).fetchone()
    conn.execute("DELETE FROM products WHERE id=? AND tenant_id=?", (prod_id, tid))
    if p:
        log_audit(conn, tid, user["email"], "Deleted Stock Item", f"ITM-{prod_id}", p["name"])
    conn.commit()
    conn.close()
    return RedirectResponse(url="/inventory/products?msg=Stock+Item+Deleted+Successfully", status_code=303)

@app.post("/inventory/manufacturing/save")
def save_manufacturing_batch(
    request: Request,
    date: str = Form(""),
    date_bs: str = Form(""),
    finished_product_name: str = Form(...),
    qty_produced: float = Form(1.0),
    final_cost: float = Form(0.0),
    sales_price: float = Form(0.0),
    notes: str = Form("")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, _, _ = check_tenant_access(user)
    if not ok:
        return RedirectResponse(url="/", status_code=303)

    tid = tenant["id"]
    qty_p = max(0.01, float(qty_produced or 1.0))
    unit_cost = round(max(0.0, float(final_cost or 0)), 2)
    total_cost = round(unit_cost * qty_p, 2)
    mrp_val = round(max(0.0, float(sales_price or 0)), 2)

    final_ad, final_bs = resolve_dates(date, date_bs, tenant.get("date_mode") or "BOTH")
    fin_name = finished_product_name.strip()

    conn = get_db()
    c = conn.cursor()
    seq = c.execute("SELECT COUNT(*) FROM production_batches WHERE tenant_id=?", (tid,)).fetchone()[0] + 1
    batch_no = f"MFG-{seq:04d}"

    existing = c.execute("SELECT id, sales_price FROM products WHERE tenant_id=? AND LOWER(name)=LOWER(?)", (tid, fin_name)).fetchone()
    if existing:
        fin_id = existing["id"]
        new_sp = mrp_val if mrp_val > 0 else float(existing["sales_price"] or 0)
        c.execute("UPDATE products SET stock_qty = stock_qty + ?, purchase_price = ?, sales_price = ?, item_kind = 'Product' WHERE id=?", (int(round(qty_p)), unit_cost, new_sp, fin_id))
    else:
        c.execute(
            "INSERT INTO products (tenant_id, name, item_kind, category_name, hs_code, purchase_price, sales_price, stock_qty) VALUES (?, ?, 'Product', 'Manufactured Goods', '', ?, ?, ?)",
            (tid, fin_name, unit_cost, mrp_val, int(round(qty_p)))
        )
        fin_id = c.lastrowid

    c.execute("""
        INSERT INTO production_batches (
            tenant_id, batch_no, date, date_bs, finished_product_id, finished_product_name, qty_produced,
            raw_material_name, raw_material_qty, raw_material_cost, freight_charge, technician_charge, making_charge, other_charge,
            total_cost, unit_cost, notes, created_by, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, '', 0, 0, 0, 0, 0, 0, ?, ?, ?, ?, ?)
    """, (
        tid, batch_no, final_ad, final_bs, fin_id, fin_name, qty_p,
        total_cost, unit_cost, notes.strip(), user["email"], str(datetime.now())
    ))

    log_audit(conn, tid, user["email"], "Manufactured Item Stock Added", batch_no, f"{fin_name} +{qty_p:g} | Final Cost NPR {unit_cost:,.2f} | MRP NPR {mrp_val:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/inventory/manufacturing?msg=Added+{qty_p:g}+to+Stock:+{fin_name}+(Final+Cost:+NPR+{unit_cost:,.2f})", status_code=303)

@app.post("/inventory/manufacturing/edit/{batch_id}")
def edit_manufacturing_batch(
    request: Request,
    batch_id: int,
    finished_product_name: str = Form(...),
    qty_produced: float = Form(1.0),
    final_cost: float = Form(0.0)
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_edit"):
        return RedirectResponse(url="/inventory/manufacturing?error=You+do+not+have+Edit+permission.", status_code=303)

    tid = user["effective_tenant_id"]
    qty_p = max(0.01, float(qty_produced or 1.0))
    unit_cost = round(max(0.0, float(final_cost or 0)), 2)
    total_cost = round(unit_cost * qty_p, 2)

    conn = get_db()
    b = conn.execute("SELECT batch_no FROM production_batches WHERE id=? AND tenant_id=?", (batch_id, tid)).fetchone()
    if b:
        conn.execute("""
            UPDATE production_batches
            SET finished_product_name=?, qty_produced=?, total_cost=?, unit_cost=?
            WHERE id=? AND tenant_id=?
        """, (finished_product_name.strip(), qty_p, total_cost, unit_cost, batch_id, tid))
        conn.execute("UPDATE products SET purchase_price=? WHERE tenant_id=? AND LOWER(name)=LOWER(?)", (unit_cost, tid, finished_product_name.strip()))
        log_audit(conn, tid, user["email"], "Edited Manufacturing Item", b["batch_no"], f"Final Cost: NPR {unit_cost:,.2f}")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/inventory/manufacturing?msg=Manufacturing+Item+Updated", status_code=303)

@app.post("/inventory/manufacturing/delete/{batch_id}")
def delete_manufacturing_batch(request: Request, batch_id: int):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_delete"):
        return RedirectResponse(url="/inventory/manufacturing?error=You+do+not+have+Delete+permission.", status_code=303)

    tid = user["effective_tenant_id"]
    conn = get_db()
    c = conn.cursor()
    b = c.execute("SELECT * FROM production_batches WHERE id=? AND tenant_id=?", (batch_id, tid)).fetchone()
    if b:
        c.execute("UPDATE products SET stock_qty = MAX(0, stock_qty - ?) WHERE tenant_id=? AND LOWER(name)=LOWER(?)", (int(round(float(b["qty_produced"] or 0))), tid, b["finished_product_name"]))
        c.execute("DELETE FROM production_batches WHERE id=? AND tenant_id=?", (batch_id, tid))
        log_audit(conn, tid, user["email"], "Deleted Manufacturing Item", b["batch_no"], b["finished_product_name"])
    conn.commit()
    conn.close()
    return RedirectResponse(url="/inventory/manufacturing?msg=Manufacturing+Item+Deleted", status_code=303)

@app.post("/inventory/categories/add")
def add_product_category(request: Request, name: str = Form(...), description: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("INSERT INTO product_categories (tenant_id, name, description) VALUES (?, ?, ?)", (tid, name.strip(), description.strip()))
    log_audit(conn, tid, user["email"], "Added Product Category", "-", name.strip())
    conn.commit()
    conn.close()
    return RedirectResponse(url="/inventory/categories?msg=Category+Added", status_code=303)

@app.post("/inventory/categories/edit/{cat_id}")
def edit_product_category(request: Request, cat_id: int, name: str = Form(...), description: str = Form("")):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_edit"):
        return RedirectResponse(url="/inventory/categories?error=You+do+not+have+Edit+permission.", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    old_cat = conn.execute("SELECT name FROM product_categories WHERE id=? AND tenant_id=?", (cat_id, tid)).fetchone()
    conn.execute("UPDATE product_categories SET name=?, description=? WHERE id=? AND tenant_id=?", (name.strip(), description.strip(), cat_id, tid))
    if old_cat:
        conn.execute("UPDATE products SET category_name=? WHERE tenant_id=? AND LOWER(category_name)=LOWER(?)", (name.strip(), tid, old_cat["name"]))
    log_audit(conn, tid, user["email"], "Edited Product Category", f"CAT-{cat_id}", name.strip())
    conn.commit()
    conn.close()
    return RedirectResponse(url="/inventory/categories?msg=Category+Updated", status_code=303)

@app.post("/inventory/categories/delete/{cat_id}")
def delete_product_category(request: Request, cat_id: int):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_delete"):
        return RedirectResponse(url="/inventory/categories?error=You+do+not+have+Delete+permission.", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("DELETE FROM product_categories WHERE id=? AND tenant_id=?", (cat_id, tid))
    log_audit(conn, tid, user["email"], "Deleted Product Category", f"CAT-{cat_id}", "")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/inventory/categories?msg=Category+Deleted", status_code=303)

def build_report_data(conn, tenant: dict, account: str = None, q: str = None, day_date: str = None):
    tid = tenant["id"]
    c = conn.cursor()

    parties = [dict(r) for r in c.execute("SELECT * FROM parties WHERE tenant_id=? ORDER BY name", (tid,)).fetchall()]

    today_ad = datetime.today().strftime("%Y-%m-%d")
    selected_day = day_date if day_date else today_ad
    if selected_day == "ALL":
        daybook_rows = [dict(r) for r in c.execute("SELECT * FROM vouchers WHERE tenant_id=? ORDER BY date DESC, id DESC", (tid,)).fetchall()]
    else:
        ad_target = bs_to_ad(selected_day) if len(selected_day) == 10 and int(selected_day[:4]) > 2050 else selected_day
        daybook_rows = [dict(r) for r in c.execute("SELECT * FROM vouchers WHERE tenant_id=? AND (date=? OR date_bs=?) ORDER BY id DESC", (tid, ad_target, selected_day)).fetchall()]

    db_in = db_out = 0.0
    for v in daybook_rows:
        if not v.get("date_bs"):
            v["date_bs"] = ad_to_bs(v["date"])
        v["items"] = [dict(i) for i in c.execute("SELECT * FROM voucher_items WHERE voucher_id=?", (v["id"],)).fetchall()]
        vt = v["voucher_type"]
        amt = float(v["net_amount"] or 0)
        if vt in ("Sales Entry", "Tax Invoice", "PAN Invoice", "Customer Payment", "Other Income", "Debit Note"):
            db_in += amt
        elif vt in ("Purchase Entry", "Expense", "Supplier Payment", "Credit Note"):
            db_out += amt

    daybook_summary = {
        "selected_day": selected_day,
        "selected_day_bs": "All Dates" if selected_day == "ALL" else (selected_day if int(selected_day[:4]) > 2050 else ad_to_bs(selected_day)),
        "total_in": round(db_in, 2),
        "total_out": round(db_out, 2),
        "net_day": round(db_in - db_out, 2)
    }

    acc_rows = c.execute("SELECT DISTINCT account_name FROM journal_lines WHERE tenant_id=? ORDER BY account_name", (tid,)).fetchall()
    ledger_accounts = ["Cash & Bank"] + [r[0] for r in acc_rows if r[0] != "Cash & Bank"]
    selected_account = account if account in ledger_accounts else "Cash & Bank"

    ledger_entries = []
    running_bal = ((tenant.get("opening_cash") or 0) + (tenant.get("opening_bank") or 0)) if selected_account == "Cash & Bank" else 0.0
    if selected_account == "Cash & Bank" and running_bal != 0:
        ledger_entries.append({"date": "Opening", "date_bs": "Opening", "voucher_no": "OPN-000", "narration": "Opening Cash & Bank Balance", "debit": running_bal, "credit": 0.0, "balance": running_bal})

    for r in c.execute("SELECT * FROM journal_lines WHERE tenant_id=? AND account_name=? ORDER BY date ASC, id ASC", (tid, selected_account)).fetchall():
        dr = float(r["debit"])
        cr = float(r["credit"])
        running_bal = round(running_bal + dr - cr, 2)
        ledger_entries.append({
            "date": r["date"], "date_bs": r["date_bs"] or ad_to_bs(r["date"]),
            "voucher_no": r["voucher_no"], "narration": r["narration"],
            "debit": dr, "credit": cr, "balance": running_bal
        })

    # Last Purchase & Last Sales Stock Report
    last_ps_map = {}
    for pr in c.execute("SELECT name, category_name, hs_code, stock_qty, purchase_price, sales_price FROM products WHERE tenant_id=? ORDER BY name ASC", (tid,)).fetchall():
        pname = (pr["name"] or "").strip()
        if pname:
            last_ps_map[pname.lower()] = {
                "item_name": pname,
                "category_name": pr["category_name"] or "General",
                "hs_code": pr["hs_code"] or "-",
                "current_stock": float(pr["stock_qty"] or 0),
                "last_pur_date": "-", "last_pur_date_bs": "-", "last_pur_qty": 0.0, "last_pur_rate": float(pr["purchase_price"] or 0), "last_pur_amount": 0.0,
                "last_sale_date": "-", "last_sale_date_bs": "-", "last_sale_qty": 0.0, "last_sale_rate": float(pr["sales_price"] or 0), "last_sale_amount": 0.0,
            }

    for v in c.execute("SELECT id, voucher_type, date, date_bs FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Purchase Entry', 'Sales Entry', 'Tax Invoice', 'PAN Invoice') ORDER BY date ASC, id ASC", (tid,)).fetchall():
        is_pur = (v["voucher_type"] == "Purchase Entry")
        d_ad = v["date"] or ""
        d_bs = v["date_bs"] or ad_to_bs(d_ad)
        for vi in c.execute("SELECT item_name, hs_code, qty, rate, amount FROM voucher_items WHERE voucher_id=?", (v["id"],)).fetchall():
            iname = (vi["item_name"] or "").strip()
            if not iname:
                continue
            ikey = iname.lower()
            if ikey not in last_ps_map:
                last_ps_map[ikey] = {
                    "item_name": iname, "category_name": "General", "hs_code": vi["hs_code"] or "-",
                    "current_stock": 0.0,
                    "last_pur_date": "-", "last_pur_date_bs": "-", "last_pur_qty": 0.0, "last_pur_rate": 0.0, "last_pur_amount": 0.0,
                    "last_sale_date": "-", "last_sale_date_bs": "-", "last_sale_qty": 0.0, "last_sale_rate": 0.0, "last_sale_amount": 0.0,
                }
            entry = last_ps_map[ikey]
            if is_pur:
                entry["last_pur_date"] = d_ad
                entry["last_pur_date_bs"] = d_bs
                entry["last_pur_qty"] = float(vi["qty"] or 0)
                entry["last_pur_rate"] = float(vi["rate"] or 0)
                entry["last_pur_amount"] = float(vi["amount"] or 0)
            else:
                entry["last_sale_date"] = d_ad
                entry["last_sale_date_bs"] = d_bs
                entry["last_sale_qty"] = float(vi["qty"] or 0)
                entry["last_sale_rate"] = float(vi["rate"] or 0)
                entry["last_sale_amount"] = float(vi["amount"] or 0)

    last_ps_stock = list(last_ps_map.values())

    # Party Statement (To Receive vs To Pay)
    party_names_list = [r["name"] for r in parties]
    selected_party = account if account in party_names_list else (party_names_list[0] if party_names_list else "")
    party_statement = []
    ps_running = 0.0
    if selected_party:
        p_lower = selected_party.strip().lower()
        for v in c.execute("SELECT * FROM vouchers WHERE tenant_id=? AND LOWER(TRIM(party_name))=? ORDER BY date ASC, id ASC", (tid, p_lower)).fetchall():
            vt = v["voucher_type"]
            amt = float(v["net_amount"] or 0)
            dr = cr = 0.0
            if vt in ("Sales Entry", "Tax Invoice", "PAN Invoice", "Debit Note"):
                dr = amt
            elif vt in ("Customer Payment", "Credit Note", "Purchase Entry"):
                if vt == "Purchase Entry":
                    cr = amt
                else:
                    cr = amt
            elif vt == "Supplier Payment":
                dr = amt
            elif vt == "Expense" and (v["payment_status"] or "Paid") != "Paid":
                cr = amt
            ps_running = round(ps_running + dr - cr, 2)
            party_statement.append({
                "date": v["date"],
                "date_bs": v["date_bs"] or ad_to_bs(v["date"]),
                "voucher_no": v["voucher_no"],
                "voucher_type": vt,
                "narration": v["notes"] or vt,
                "debit": round(dr, 2),
                "credit": round(cr, 2),
                "balance": ps_running,
                "side": "To Receive (लिनु पर्ने)" if ps_running > 0.01 else ("To Pay (तिर्नु पर्ने)" if ps_running < -0.01 else "Settled")
            })

    party_summary = {
        "party_name": selected_party,
        "closing_balance": ps_running,
        "abs_balance": abs(ps_running),
        "status": "To Receive (लिनु पर्ने)" if ps_running > 0.01 else ("To Pay (तिर्नु पर्ने)" if ps_running < -0.01 else "Settled (हिसाब बराबर)")
    }

    if q and q.strip():
        lq = f"%{q.strip()}%"
        all_tx = [dict(r) for r in c.execute("SELECT * FROM vouchers WHERE tenant_id=? AND (voucher_no LIKE ? OR party_name LIKE ? OR voucher_type LIKE ? OR date_bs LIKE ?) ORDER BY id DESC", (tid, lq, lq, lq, lq)).fetchall()]
    else:
        all_tx = [dict(r) for r in c.execute("SELECT * FROM vouchers WHERE tenant_id=? ORDER BY id DESC", (tid,)).fetchall()]
    for v in all_tx:
        if not v.get("date_bs"):
            v["date_bs"] = ad_to_bs(v["date"])
        v["items"] = [dict(i) for i in c.execute("SELECT * FROM voucher_items WHERE voucher_id=?", (v["id"],)).fetchall()]

    journal_rows = [dict(r) for r in c.execute("SELECT * FROM journal_lines WHERE tenant_id=? ORDER BY date ASC, voucher_id ASC, id ASC", (tid,)).fetchall()]
    grouped_map = {}
    jv_tot_dr = jv_tot_cr = 0.0
    for idx, j in enumerate(journal_rows, start=1):
        if not j.get("date_bs"):
            j["date_bs"] = ad_to_bs(j["date"])
        vno = j["voucher_no"]
        if vno not in grouped_map:
            grouped_map[vno] = {
                "voucher_no": vno,
                "date": j["date"],
                "date_bs": j["date_bs"],
                "narration": j["narration"],
                "debits": [],
                "credits": []
            }
        dr = float(j["debit"] or 0)
        cr = float(j["credit"] or 0)
        jv_tot_dr += dr
        jv_tot_cr += cr
        if dr > 0:
            grouped_map[vno]["debits"].append({"account": j["account_name"], "lf": idx, "amount": dr})
        if cr > 0:
            grouped_map[vno]["credits"].append({"account": j["account_name"], "lf": idx, "amount": cr})
    grouped_journals = list(grouped_map.values())
    journal_totals = {"debit": round(jv_tot_dr, 2), "credit": round(jv_tot_cr, 2)}

    tb_map = {}
    op_cb = (tenant.get("opening_cash") or 0) + (tenant.get("opening_bank") or 0)
    op_cap = tenant.get("opening_capital") or 0
    if op_cb > 0:
        tb_map["Cash & Bank"] = {"account_name": "Cash & Bank", "account_group": "Asset", "debit": op_cb, "credit": 0.0}
    if op_cap > 0:
        tb_map["Owner Capital"] = {"account_name": "Owner Capital", "account_group": "Equity", "debit": 0.0, "credit": op_cap}

    for r in c.execute("SELECT account_name, account_group, SUM(debit) AS dr, SUM(credit) AS cr FROM journal_lines WHERE tenant_id=? GROUP BY account_name", (tid,)).fetchall():
        aname = r["account_name"]
        if aname not in tb_map:
            tb_map[aname] = {"account_name": aname, "account_group": r["account_group"], "debit": 0.0, "credit": 0.0}
        tb_map[aname]["debit"] += float(r["dr"])
        tb_map[aname]["credit"] += float(r["cr"])

    trial_balance = []
    tot_dr = tot_cr = 0.0
    for item in tb_map.values():
        net = round(item["debit"] - item["credit"], 2)
        dr_col = net if net > 0 else 0.0
        cr_col = abs(net) if net < 0 else 0.0
        tot_dr += dr_col
        tot_cr += cr_col
        trial_balance.append({"account_name": item["account_name"], "account_group": item["account_group"], "debit": dr_col, "credit": cr_col})
    tb_totals = {"debit": round(tot_dr, 2), "credit": round(tot_cr, 2)}

    sales_rev = float(c.execute("SELECT COALESCE(SUM(credit - debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Sales Revenue'", (tid,)).fetchone()[0])
    sales_ret = float(c.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Sales Return'", (tid,)).fetchone()[0])
    net_sales = round(sales_rev - sales_ret, 2)

    purchases_cost = float(c.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Purchases & Direct Cost'", (tid,)).fetchone()[0])
    purchase_ret = float(c.execute("SELECT COALESCE(SUM(credit - debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Purchase Return'", (tid,)).fetchone()[0])
    net_purchases = round(purchases_cost - purchase_ret, 2)
    gross_diff = round(net_sales - net_purchases, 2)
    gross_profit = gross_diff if gross_diff >= 0 else 0.0
    gross_loss = abs(gross_diff) if gross_diff < 0 else 0.0

    discount_received = round(float(c.execute("SELECT COALESCE(SUM(credit - debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Discount Received'", (tid,)).fetchone()[0]), 2)
    other_income = round(float(c.execute("SELECT COALESCE(SUM(credit - debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Other Income'", (tid,)).fetchone()[0]), 2)
    discount_allowed = round(float(c.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Discount Allowed'", (tid,)).fetchone()[0]), 2)

    exp_rows = c.execute("SELECT account_name, COALESCE(SUM(debit - credit), 0) AS amt FROM journal_lines WHERE tenant_id=? AND account_name LIKE 'Expense - %' GROUP BY account_name", (tid,)).fetchall()
    expenses_by_cat = [{"name": r["account_name"].replace("Expense - ", ""), "amount": round(float(r["amt"]), 2)} for r in exp_rows]
    if discount_allowed > 0:
        expenses_by_cat.append({"name": "Discount Allowed", "amount": discount_allowed})
    total_expenses = round(sum(e["amount"] for e in expenses_by_cat), 2)

    dr_subtotal = round(gross_loss + total_expenses, 2)
    cr_subtotal = round(gross_profit + discount_received + other_income, 2)
    net_profit = round(cr_subtotal - dr_subtotal, 2)
    net_profit_cd = net_profit if net_profit >= 0 else 0.0
    net_loss_cd = abs(net_profit) if net_profit < 0 else 0.0
    pnl_t_total = round(max(dr_subtotal, cr_subtotal), 2)

    pnl = {
        "sales_rev": sales_rev, "sales_return": sales_ret, "net_sales": net_sales,
        "purchases": purchases_cost, "purchase_return": purchase_ret, "net_purchases": net_purchases,
        "gross_profit": gross_profit, "gross_loss": gross_loss,
        "discount_received": discount_received, "other_income": other_income,
        "expenses_by_cat": expenses_by_cat, "total_expenses": total_expenses,
        "net_profit": net_profit, "net_profit_cd": net_profit_cd, "net_loss_cd": net_loss_cd,
        "pnl_t_total": pnl_t_total
    }

    cash_bank = round(op_cb + c.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Cash & Bank'", (tid,)).fetchone()[0], 2)
    receivables = round(max(0.0, c.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name LIKE 'Accounts Receivable%'", (tid,)).fetchone()[0]), 2)
    inventory_val = round(c.execute("SELECT COALESCE(SUM(stock_qty * purchase_price), 0) FROM products WHERE tenant_id=? AND COALESCE(item_kind,'Product')!='Service'", (tid,)).fetchone()[0], 2)
    input_vat = round(max(0.0, c.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Input VAT Receivable (13%)'", (tid,)).fetchone()[0]), 2)
    tds_rec = round(max(0.0, c.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='TDS Receivable'", (tid,)).fetchone()[0]), 2)
    total_assets = round(cash_bank + receivables + inventory_val + input_vat + tds_rec, 2)

    payables = round(max(0.0, c.execute("SELECT COALESCE(SUM(credit - debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name LIKE 'Accounts Payable%'", (tid,)).fetchone()[0]), 2)
    output_vat = round(max(0.0, c.execute("SELECT COALESCE(SUM(credit - debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='Output VAT Payable (13%)'", (tid,)).fetchone()[0]), 2)
    tds_pay = round(max(0.0, c.execute("SELECT COALESCE(SUM(credit - debit), 0) FROM journal_lines WHERE tenant_id=? AND account_name='TDS Payable'", (tid,)).fetchone()[0]), 2)
    total_liab_eq = round(payables + output_vat + tds_pay + op_cap + net_profit, 2)

    bs = {
        "cash_bank": cash_bank, "receivables": receivables, "inventory_val": inventory_val,
        "input_vat": input_vat, "tds_receivable": tds_rec, "total_assets": total_assets,
        "payables": payables, "output_vat": output_vat, "tds_payable": tds_pay,
        "opening_capital": op_cap, "retained_earnings": net_profit, "total_liab_eq": total_liab_eq
    }

    audit_logs = [dict(r) for r in c.execute("SELECT * FROM audit_logs WHERE tenant_id=? ORDER BY id DESC LIMIT 100", (tid,)).fetchall()]
    audit_stats = {
        "total_vouchers": c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=?", (tid,)).fetchone()[0],
        "vat_invoices": c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND vat_amount > 0", (tid,)).fetchone()[0],
        "tds_entries": c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND tds_amount > 0", (tid,)).fetchone()[0],
        "returns": c.execute("SELECT COUNT(*) FROM vouchers WHERE tenant_id=? AND voucher_type IN ('Credit Note', 'Debit Note')", (tid,)).fetchone()[0],
    }

    return {
        "parties": parties,
        "daybook_rows": daybook_rows, "daybook_summary": daybook_summary,
        "ledger_accounts": ledger_accounts, "selected_account": selected_account, "ledger_entries": ledger_entries,
        "last_ps_stock": last_ps_stock,
        "party_names_list": party_names_list, "selected_party": selected_party,
        "party_statement": party_statement, "party_summary": party_summary,
        "all_tx": all_tx, "journal_rows": journal_rows, "grouped_journals": grouped_journals, "journal_totals": journal_totals,
        "trial_balance": trial_balance, "tb_totals": tb_totals,
        "pnl": pnl, "bs": bs, "audit_logs": audit_logs, "audit_stats": audit_stats
    }

@app.get("/reports", response_class=HTMLResponse)
def reports_default(request: Request, q: str = None):
    if q:
        return RedirectResponse(url=f"/reports/transactions?q={q}", status_code=303)
    return RedirectResponse(url="/reports/day-book", status_code=303)

@app.get("/reports/{sub}", response_class=HTMLResponse)
def reports_subpage(request: Request, sub: str, account: str = None, q: str = None, day_date: str = None, msg: str = None, error: str = None):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, warning_banner, lock_info = check_tenant_access(user)
    if not ok:
        return templates.TemplateResponse(request=request, name="auth.html", context={"request": request, "mode": "locked", "bg_image": get_bg_image(), "lock_info": lock_info})

    valid_subs = ("day-book", "ledger", "party-statement", "last-purchase-sales", "transactions", "journal-entries", "trial-balance", "income-statement", "balance-sheet", "profit-loss", "audit-report")
    if sub not in valid_subs:
        sub = "day-book"

    conn = get_db()
    rdata = build_report_data(conn, tenant, account=account, q=q, day_date=day_date)
    conn.close()

    return render_erp(
        request, user, tenant, warning_banner,
        section="reports", sub=sub, search_q=q, msg=msg, error=error, **rdata
    )

@app.get("/reports/{sub}/export")
def export_report_excel(request: Request, sub: str, account: str = None, q: str = None, day_date: str = None):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, _, _ = check_tenant_access(user)
    if not ok:
        return RedirectResponse(url="/", status_code=303)

    conn = get_db()
    rdata = build_report_data(conn, tenant, account=account, q=q, day_date=day_date)
    conn.close()

    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow([tenant["company_name"], f"Report: {sub.upper()}", f"FY: {tenant.get('fiscal_year') or '2082/83'}"])
    writer.writerow([])

    if sub == "day-book":
        writer.writerow(["Voucher No", "Date (B.S.)", "Date (A.D.)", "Type", "Party", "Particulars", "Net Amount (NPR)"])
        for v in rdata["daybook_rows"]:
            writer.writerow([v["voucher_no"], v["date_bs"], v["date"], v["voucher_type"], v["party_name"], v.get("notes", ""), v["net_amount"]])
    elif sub == "ledger":
        writer.writerow(["Account:", rdata["selected_account"]])
        writer.writerow(["Date (B.S.)", "Date (A.D.)", "Voucher", "Narration", "Debit", "Credit", "Balance"])
        for r in rdata["ledger_entries"]:
            writer.writerow([r["date_bs"], r["date"], r["voucher_no"], r["narration"], r["debit"], r["credit"], r["balance"]])
    elif sub == "party-statement":
        ps = rdata["party_summary"]
        writer.writerow(["Party Statement:", ps["party_name"], "Status:", ps["status"], "Balance:", ps["closing_balance"]])
        writer.writerow(["Date (B.S.)", "Date (A.D.)", "Voucher", "Type", "Particulars", "Debit", "Credit", "Balance"])
        for r in rdata["party_statement"]:
            writer.writerow([r["date_bs"], r["date"], r["voucher_no"], r["voucher_type"], r["narration"], r["debit"], r["credit"], r["balance"]])
    elif sub == "last-purchase-sales":
        writer.writerow(["Item Name", "Category", "HS Code", "Last Pur. Date (B.S.)", "Last Pur. Qty", "Last Pur. Rate", "Last Sale Date (B.S.)", "Last Sale Qty", "Last Sale Rate", "Current Stock"])
        for r in rdata["last_ps_stock"]:
            writer.writerow([r["item_name"], r["category_name"], r["hs_code"], r["last_pur_date_bs"], r["last_pur_qty"], r["last_pur_rate"], r["last_sale_date_bs"], r["last_sale_qty"], r["last_sale_rate"], r["current_stock"]])
    elif sub == "journal-entries":
        writer.writerow(["Date (B.S.)", "Date (A.D.)", "Voucher", "Particulars", "L.F.", "Debit (Rs.)", "Credit (Rs.)"])
        for g in rdata["grouped_journals"]:
            for d in g["debits"]:
                writer.writerow([g["date_bs"], g["date"], g["voucher_no"], f"{d['account']} Dr.", d["lf"], d["amount"], ""])
            for c_item in g["credits"]:
                writer.writerow(["", "", "", f"To {c_item['account']}", c_item["lf"], "", c_item["amount"]])
            writer.writerow(["", "", "", f"({g['narration']})", "", "", ""])
        writer.writerow(["", "", "", "Total", "", rdata["journal_totals"]["debit"], rdata["journal_totals"]["credit"]])
    elif sub == "trial-balance":
        writer.writerow(["Account Head", "Group", "Debit (NPR)", "Credit (NPR)"])
        for r in rdata["trial_balance"]:
            writer.writerow([r["account_name"], r["account_group"], r["debit"], r["credit"]])
        writer.writerow(["TOTAL", "", rdata["tb_totals"]["debit"], rdata["tb_totals"]["credit"]])
    elif sub in ("profit-loss", "income-statement"):
        pnl = rdata["pnl"]
        writer.writerow(["Dr. Particulars (Expenses/Loss)", "Amount (Rs.)", "Cr. Particulars (Income/Gain)", "Amount (Rs.)"])
        if pnl["gross_loss"] > 0:
            writer.writerow(["To Gross Loss b/d", pnl["gross_loss"], "", ""])
        if pnl["gross_profit"] > 0:
            writer.writerow(["", "", "By Gross Profit b/d", pnl["gross_profit"]])
        for exp in pnl["expenses_by_cat"]:
            writer.writerow([f"To {exp['name']}", exp["amount"], "", ""])
        if pnl["discount_received"] > 0:
            writer.writerow(["", "", "By Discount Received", pnl["discount_received"]])
        if pnl["other_income"] > 0:
            writer.writerow(["", "", "By Other Income", pnl["other_income"]])
        if pnl["net_profit_cd"] > 0:
            writer.writerow(["To Net Profit c/d", pnl["net_profit_cd"], "", ""])
        if pnl["net_loss_cd"] > 0:
            writer.writerow(["", "", "By Net Loss c/d", pnl["net_loss_cd"]])
        writer.writerow(["Total", pnl["pnl_t_total"], "Total", pnl["pnl_t_total"]])
    elif sub == "balance-sheet":
        bs = rdata["bs"]
        writer.writerow(["Assets", "Amount (NPR)", "Liabilities & Equity", "Amount (NPR)"])
        writer.writerow(["Cash & Bank", bs["cash_bank"], "Accounts Payable", bs["payables"]])
        writer.writerow(["Accounts Receivable", bs["receivables"], "Output VAT Payable", bs["output_vat"]])
        writer.writerow(["Closing Stock", bs["inventory_val"], "TDS Payable", bs["tds_payable"]])
        writer.writerow(["Input VAT Receivable", bs["input_vat"], "Owner Capital", bs["opening_capital"]])
        writer.writerow(["TDS Receivable", bs["tds_receivable"], "Net Profit / Retained", bs["retained_earnings"]])
        writer.writerow(["TOTAL ASSETS", bs["total_assets"], "TOTAL LIAB & EQUITY", bs["total_liab_eq"]])
    elif sub == "audit-report":
        writer.writerow(["Timestamp", "User", "Action", "Voucher", "Details"])
        for lg in rdata["audit_logs"]:
            writer.writerow([lg["timestamp"], lg["user_email"], lg["action"], lg["voucher_no"], lg["details"]])
    else:
        writer.writerow(["Voucher No", "Type", "Date (B.S.)", "Date (A.D.)", "Party", "Gross", "Discount", "Taxable", "VAT", "TDS", "Net Total"])
        for v in rdata["all_tx"]:
            writer.writerow([v["voucher_no"], v["voucher_type"], v["date_bs"], v["date"], v["party_name"], v["gross_subtotal"], v["discount_amount"], v["subtotal"], v["vat_amount"], v["tds_amount"], v["net_amount"]])

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=cali_star_{sub}.csv"}
    )

@app.get("/configurations", response_class=HTMLResponse)
def config_default(request: Request):
    return RedirectResponse(url="/configurations/organization", status_code=303)

@app.get("/configurations/{sub}", response_class=HTMLResponse)
def config_subpage(request: Request, sub: str, msg: str = None, error: str = None):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    ok, tenant, warning_banner, lock_info = check_tenant_access(user)
    if not ok:
        return templates.TemplateResponse(request=request, name="auth.html", context={"request": request, "mode": "locked", "bg_image": get_bg_image(), "lock_info": lock_info})

    valid_subs = ("users", "import-export", "opening-balance", "subscription", "organization", "other-options", "landing-cost")
    if sub not in valid_subs:
        sub = "organization"

    tid = tenant["id"]
    conn = get_db()
    team_users = [enrich_user_perms(dict(r)) for r in conn.execute("SELECT id, full_name, email, permissions, can_edit, can_delete, can_manage_users, can_view_reports FROM users WHERE tenant_id=? ORDER BY id ASC", (tid,)).fetchall()]
    v_settings = dict(conn.execute("SELECT * FROM vendor_settings WHERE id=1").fetchone())
    conn.close()

    exp_date = datetime.strptime(tenant["expiry_date"], "%Y-%m-%d").date()
    days_left = (exp_date - datetime.today().date()).days
    sub_info = {
        "plan_name": tenant["plan_name"],
        "expiry_date": tenant["expiry_date"],
        "days_left": days_left,
        "vendor_name": v_settings["vendor_name"],
        "vendor_phone": v_settings["vendor_phone"],
        "payment_info": v_settings["payment_info"]
    }

    return render_erp(
        request, user, tenant, warning_banner,
        section="configurations", sub=sub, team_users=team_users, sub_info=sub_info, msg=msg, error=error
    )

@app.post("/configurations/other-options/save")
def config_save_other_options(
    request: Request,
    show_hscode: str = Form(None),
    show_purchase_rate: str = Form(None),
    show_stock: str = Form(None),
    show_tds: str = Form(None),
    show_pos: str = Form(None),
    show_sales_vat: str = Form(None),
    show_purchase_vat: str = Form(None)
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    t_row = conn.execute("SELECT tax_type FROM tenants WHERE id=?", (tid,)).fetchone()
    is_vat_reg = ((t_row["tax_type"] or "VAT").upper() == "VAT")

    hs_val = 1 if show_hscode else 0
    pr_val = 1 if show_purchase_rate else 0
    st_val = 1 if show_stock else 0
    tds_val = 1 if show_tds else 0
    pos_val = 1 if show_pos else 0
    s_vat_val = 1 if (is_vat_reg and show_sales_vat) else 0
    p_vat_val = 1 if (is_vat_reg and show_purchase_vat) else 0
    any_vat_val = 1 if (s_vat_val or p_vat_val) else 0
    any_meta_val = 1 if (hs_val or pr_val or st_val) else 0

    conn.execute("""
        UPDATE tenants
        SET show_hscode=?, show_purchase_rate=?, show_stock=?, show_item_meta=?,
            show_tds=?, show_pos=?, show_sales_vat=?, show_purchase_vat=?, show_vat=?
        WHERE id=?
    """, (hs_val, pr_val, st_val, any_meta_val, tds_val, pos_val, s_vat_val, p_vat_val, any_vat_val, tid))
    log_audit(conn, tid, user["email"], "Updated Other Display Options", "-", f"HS:{hs_val}, PurRate:{pr_val}, Stock:{st_val}, TDS:{tds_val}, POS:{pos_val}")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/configurations/other-options?msg=Display+options+updated+successfully!", status_code=303)

@app.post("/configurations/users/add")
def config_add_user(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    permissions: str = Form("Sales & Billing Staff"),
    can_edit: str = Form(None),
    can_delete: str = Form(None)
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_manage_users"):
        return RedirectResponse(url="/configurations/users?error=Only+Owner+/+Main+Admin+can+add+or+manage+users.", status_code=303)

    tid = user["effective_tenant_id"]
    conn = get_db()
    if conn.execute("SELECT id FROM users WHERE LOWER(email)=LOWER(?)", (email.strip(),)).fetchone():
        conn.close()
        return RedirectResponse(url="/configurations/users?error=Email+already+exists", status_code=303)

    defs = default_permissions_for_role(permissions)
    c_edit = 1 if can_edit else (0 if "Billing Staff" in permissions else defs["can_edit"])
    c_del = 1 if can_delete else (0 if "Billing Staff" in permissions else defs["can_delete"])

    c = conn.cursor()
    c.execute(
        "INSERT INTO users (tenant_id, active_tenant_id, full_name, email, password_hash, role, permissions, can_edit, can_delete, can_manage_users, can_view_reports) VALUES (?, ?, ?, ?, ?, 'client', ?, ?, ?, ?, ?)",
        (tid, tid, full_name.strip(), email.strip().lower(), hash_password(password), permissions, c_edit, c_del, defs["can_manage_users"], defs["can_view_reports"])
    )
    new_uid = c.lastrowid
    c.execute("INSERT INTO user_tenants (user_id, tenant_id, role_label) VALUES (?, ?, ?)", (new_uid, tid, permissions))
    log_audit(conn, tid, user["email"], "Added Team User", "-", f"{full_name.strip()} ({permissions}, Edit:{c_edit}, Del:{c_del})")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/configurations/users?msg=User+Added+With+Permissions", status_code=303)

@app.post("/configurations/users/update-perms/{target_uid}")
def config_update_user_perms(
    request: Request,
    target_uid: int,
    permissions: str = Form(...),
    can_edit: str = Form(None),
    can_delete: str = Form(None)
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    if not user.get("can_manage_users"):
        return RedirectResponse(url="/configurations/users?error=Only+Owner+/+Main+Admin+can+change+user+permissions.", status_code=303)

    tid = user["effective_tenant_id"]
    c_edit = 1 if can_edit else 0
    c_del = 1 if can_delete else 0
    defs = default_permissions_for_role(permissions)

    conn = get_db()
    conn.execute(
        "UPDATE users SET permissions=?, can_edit=?, can_delete=?, can_view_reports=? WHERE id=? AND tenant_id=?",
        (permissions, c_edit, c_del, defs["can_view_reports"], target_uid, tid)
    )
    log_audit(conn, tid, user["email"], "Updated Staff Permissions", f"USR-{target_uid}", f"Role:{permissions}, Edit:{c_edit}, Del:{c_del}")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/configurations/users?msg=Permissions+Updated+Successfully", status_code=303)

@app.post("/configurations/opening-balance/save")
def config_save_opening(request: Request, opening_cash: float = Form(0), opening_bank: float = Form(0), opening_capital: float = Form(0)):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    conn.execute("UPDATE tenants SET opening_cash=?, opening_bank=?, opening_capital=? WHERE id=?", (opening_cash, opening_bank, opening_capital, tid))
    log_audit(conn, tid, user["email"], "Updated Opening Balance", "-", f"Cash: {opening_cash}, Bank: {opening_bank}, Capital: {opening_capital}")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/configurations/opening-balance?msg=Opening+Balances+Saved", status_code=303)

@app.post("/configurations/organization/save")
def config_save_org(
    request: Request,
    name: str = Form(...),
    business_types: List[str] = Form([]),
    tax_type: str = Form("VAT"),
    pan: str = Form(""),
    phone: str = Form(""),
    address: str = Form(""),
    billing_details: str = Form(""),
    fiscal_year: str = Form("2082/83"),
    date_mode: str = Form("BOTH")
):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    tid = user["effective_tenant_id"]
    btypes_clean = sanitize_business_types(business_types) or "Retailer"
    tt_clean = "PAN" if tax_type.upper() == "PAN" else "VAT"
    flags = default_flags_for_business(btypes_clean, tt_clean)

    if date_mode not in ("BS", "AD", "BOTH"):
        date_mode = "BOTH"
    conn = get_db()
    conn.execute("""
        UPDATE tenants
        SET company_name=?, business_types=?, tax_type=?, show_vat=?, show_sales_vat=?, show_purchase_vat=?,
            show_tds=?, show_pos=?, show_hscode=?, show_purchase_rate=?, show_stock=?, show_item_meta=?,
            pan=?, phone=?, address=?, billing_details=?, fiscal_year=?, date_mode=?, onboarding_done=1
        WHERE id=?
    """, (
        name.strip(), btypes_clean, tt_clean, flags["show_sales_vat"], flags["show_sales_vat"], flags["show_purchase_vat"],
        flags["show_tds"], flags["show_pos"], flags["show_hscode"], flags["show_purchase_rate"], flags["show_stock"], flags["show_stock"],
        pan.strip(), phone.strip(), address.strip(), billing_details.strip(), fiscal_year.strip(), date_mode, tid
    ))
    log_audit(conn, tid, user["email"], "Updated Organization & Tax Settings", "-", f"{name.strip()} ({tt_clean})")
    conn.commit()
    conn.close()
    return RedirectResponse(url="/configurations/organization?msg=Organization,+Tax+and+Business+Settings+Saved", status_code=303)

@app.get("/export/csv")
def export_csv(request: Request, kind: str = "transactions"):
    user = get_current_user(request)
    if not user or user["role"] != "client":
        return RedirectResponse(url="/login", status_code=303)
    tid = user["effective_tenant_id"]
    conn = get_db()
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output)

    if kind == "products":
        writer.writerow(["Name", "Type", "Category", "HS Code", "Purchase/Unit Cost", "Sales Rate", "Stock Qty"])
        for r in conn.execute("SELECT name, item_kind, category_name, hs_code, purchase_price, sales_price, stock_qty FROM products WHERE tenant_id=?", (tid,)).fetchall():
            writer.writerow(list(r))
        fname = "cali_star_products.csv"
    elif kind == "parties":
        writer.writerow(["Party Name", "Type", "PAN/VAT", "Phone", "Address"])
        for r in conn.execute("SELECT name, party_type, pan_no, phone, address FROM parties WHERE tenant_id=?", (tid,)).fetchall():
            writer.writerow(list(r))
        fname = "cali_star_parties.csv"
    else:
        writer.writerow(["Voucher No", "Type", "Date (A.D.)", "Date (B.S.)", "Party", "Gross Amount", "Discount", "Taxable Subtotal", "VAT (13%)", "TDS", "Grand Total", "Net Amount", "Status"])
        for r in conn.execute("SELECT voucher_no, voucher_type, date, date_bs, party_name, gross_subtotal, discount_amount, subtotal, vat_amount, tds_amount, grand_total, net_amount, payment_status FROM vouchers WHERE tenant_id=? ORDER BY id DESC", (tid,)).fetchall():
            writer.writerow(list(r))
        fname = "cali_star_transactions.csv"

    conn.close()
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={fname}"}
    )