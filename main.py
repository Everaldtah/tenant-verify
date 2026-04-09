"""
tenant-verify: AI-powered tenant income verification for small landlords.
Analyzes uploaded pay stubs, bank statements, and employment letters to
verify income claims and flag potential fraud indicators.
"""

import os
import re
import uuid
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, UploadFile, HTTPException, Form
from fastapi.responses import JSONResponse
from pydantic import BaseModel

load_dotenv()

app = FastAPI(
    title="TenantVerify",
    description="AI-powered income verification for landlords",
    version="1.0.0"
)

DB_PATH = os.getenv("DB_PATH", "tenant_verify.db")
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "uploads"))
UPLOAD_DIR.mkdir(exist_ok=True)

MAX_RENT_TO_INCOME_RATIO = float(os.getenv("MAX_RENT_TO_INCOME_RATIO", "0.33"))


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS applications (
            id TEXT PRIMARY KEY,
            tenant_name TEXT NOT NULL,
            tenant_email TEXT NOT NULL,
            property_address TEXT NOT NULL,
            monthly_rent REAL NOT NULL,
            claimed_monthly_income REAL NOT NULL,
            verified_monthly_income REAL,
            income_sources TEXT,
            verification_status TEXT DEFAULT 'pending',
            risk_score INTEGER DEFAULT 0,
            risk_flags TEXT,
            recommendation TEXT,
            created_at TEXT NOT NULL,
            verified_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            application_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            doc_type TEXT,
            file_path TEXT,
            extracted_income REAL,
            extracted_employer TEXT,
            extracted_period TEXT,
            analysis_notes TEXT,
            uploaded_at TEXT NOT NULL,
            FOREIGN KEY (application_id) REFERENCES applications(id)
        )
    """)
    conn.commit()
    conn.close()


init_db()


# --- Income Extraction Engine ---

INCOME_PATTERNS = [
    r'(?:gross\s+pay|gross\s+earnings?|total\s+gross)[:\s]+\$?([\d,]+\.?\d*)',
    r'(?:net\s+pay|take[- ]home)[:\s]+\$?([\d,]+\.?\d*)',
    r'(?:monthly\s+salary|monthly\s+income|monthly\s+earnings?)[:\s]+\$?([\d,]+\.?\d*)',
    r'(?:annual\s+salary|yearly\s+salary|annual\s+income)[:\s]+\$?([\d,]+\.?\d*)',
    r'(?:hourly\s+rate)[:\s]+\$?([\d,]+\.?\d*)',
    r'\$\s*([\d,]+\.?\d*)\s*(?:per\s+month|/month|monthly)',
    r'\$\s*([\d,]+\.?\d*)\s*(?:per\s+year|/year|annually|annual)',
]

EMPLOYER_PATTERNS = [
    r'(?:employer|company|organization|business)[:\s]+([A-Za-z0-9\s&.,\'"-]+?)(?:\n|$)',
    r'(?:pay\s+from|paid\s+by)[:\s]+([A-Za-z0-9\s&.,\'"-]+?)(?:\n|$)',
]

PERIOD_PATTERNS = [
    r'(?:pay\s+period|period)[:\s]+([A-Za-z0-9\s\-/,]+?)(?:\n|$)',
    r'(?:for\s+the\s+(?:month|period)\s+of)[:\s]+([A-Za-z\s]+\d{4})',
    r'((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})',
    r'(\d{1,2}/\d{1,2}/\d{4}\s*[-–]\s*\d{1,2}/\d{1,2}/\d{4})',
]

FRAUD_INDICATORS = [
    (r'(?:arial|calibri|times new roman)', "Common font name visible in document text (possible template artifact)", 1),
    (r'(?:lorem ipsum|placeholder|sample|template|dummy)', "Placeholder/template text detected", 5),
    (r'(?:your\s+name|employee\s+name\s+here|insert)', "Unfilled template fields detected", 8),
    (r'(\d{3}[-.\s]?\d{2}[-.\s]?\d{4})', "SSN pattern detected (verify legitimacy)", 0),
]


def extract_text_from_document(file_path: Path, filename: str) -> str:
    """
    Extract text from uploaded documents.
    Supports PDF (via PyMuPDF if installed) and plain text files.
    """
    suffix = filename.lower().split('.')[-1]

    if suffix == 'txt':
        return file_path.read_text(errors='ignore')

    if suffix == 'pdf':
        try:
            import fitz  # PyMuPDF
            doc = fitz.open(str(file_path))
            text = ""
            for page in doc:
                text += page.get_text()
            doc.close()
            return text
        except ImportError:
            return f"[PDF parsing requires PyMuPDF: pip install pymupdf]\nFilename: {filename}"
        except Exception as e:
            return f"[PDF extraction error: {e}]\nFilename: {filename}"

    # For images, return a note (would integrate OCR in production)
    if suffix in ('jpg', 'jpeg', 'png'):
        try:
            import pytesseract
            from PIL import Image
            img = Image.open(str(file_path))
            return pytesseract.image_to_string(img)
        except ImportError:
            return f"[Image OCR requires tesseract+Pillow: pip install pytesseract Pillow]\nFilename: {filename}"

    return f"[Unsupported format: {suffix}]\nFilename: {filename}"


def extract_income_from_text(text: str) -> tuple[Optional[float], str]:
    """Extract income figures from document text, normalize to monthly."""
    text_lower = text.lower()
    notes = []

    for pattern in INCOME_PATTERNS:
        matches = re.findall(pattern, text_lower, re.IGNORECASE)
        for m in matches:
            try:
                amount = float(m.replace(',', ''))
                if amount < 100:
                    continue  # Skip tiny numbers

                # Detect if annual and convert
                if any(kw in pattern for kw in ['annual', 'yearly', 'year']):
                    monthly = amount / 12
                    notes.append(f"Extracted annual income ${amount:,.2f} → monthly ${monthly:,.2f}")
                    return monthly, "; ".join(notes)

                # Detect hourly and estimate monthly (assuming 160 hrs/mo)
                if 'hourly' in pattern:
                    monthly = amount * 160
                    notes.append(f"Extracted hourly rate ${amount:.2f} → estimated monthly ${monthly:,.2f}")
                    return monthly, "; ".join(notes)

                notes.append(f"Extracted monthly income ${amount:,.2f}")
                return amount, "; ".join(notes)
            except ValueError:
                continue

    return None, "No income figures detected in document"


def extract_employer_from_text(text: str) -> Optional[str]:
    for pattern in EMPLOYER_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return m.group(1).strip()[:100]
    return None


def extract_period_from_text(text: str) -> Optional[str]:
    for pattern in PERIOD_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return m.group(1).strip()[:50]
    return None


def check_fraud_indicators(text: str) -> tuple[int, list[str]]:
    """Return (risk_score_increase, list_of_flags)."""
    flags = []
    score = 0
    for pattern, description, weight in FRAUD_INDICATORS:
        if re.search(pattern, text, re.IGNORECASE):
            flags.append(description)
            score += weight
    return score, flags


def calculate_verification(application_id: str) -> dict:
    """Aggregate all document analysis into a final verification result."""
    conn = get_db()
    app_row = conn.execute("SELECT * FROM applications WHERE id=?", (application_id,)).fetchone()
    docs = conn.execute(
        "SELECT * FROM documents WHERE application_id=?", (application_id,)
    ).fetchall()
    conn.close()

    if not app_row or not docs:
        return {"error": "No data"}

    monthly_rent = app_row["monthly_rent"]
    claimed_income = app_row["claimed_monthly_income"]

    # Aggregate extracted incomes
    extracted_incomes = [d["extracted_income"] for d in docs if d["extracted_income"]]
    all_flags = []
    total_risk = 0

    # Collect fraud flags from notes
    for doc in docs:
        if doc["analysis_notes"]:
            notes = doc["analysis_notes"]
            if "template" in notes.lower() or "placeholder" in notes.lower():
                all_flags.append(f"Document '{doc['filename']}': Suspicious content detected")
                total_risk += 5

    if not extracted_incomes:
        verified_income = None
        income_discrepancy_pct = None
    else:
        verified_income = max(extracted_incomes)  # Use highest verified income
        if claimed_income > 0:
            income_discrepancy_pct = abs(verified_income - claimed_income) / claimed_income * 100
            if income_discrepancy_pct > 20:
                all_flags.append(
                    f"Income discrepancy: claimed ${claimed_income:,.0f} vs verified ${verified_income:,.0f} "
                    f"({income_discrepancy_pct:.1f}% difference)"
                )
                total_risk += min(int(income_discrepancy_pct / 5), 20)

    # Rent-to-income ratio check
    check_income = verified_income or claimed_income
    if check_income > 0:
        ratio = monthly_rent / check_income
        if ratio > MAX_RENT_TO_INCOME_RATIO:
            all_flags.append(
                f"Rent-to-income ratio {ratio:.1%} exceeds recommended {MAX_RENT_TO_INCOME_RATIO:.0%} threshold"
            )
            total_risk += 10

    # Determine recommendation
    if total_risk == 0 and not all_flags:
        recommendation = "APPROVE — Income verified, all checks passed"
        status = "verified_approved"
    elif total_risk <= 10:
        recommendation = "CONDITIONAL — Minor concerns; request additional documentation"
        status = "verified_conditional"
    elif total_risk <= 25:
        recommendation = "CAUTION — Significant concerns detected; further investigation recommended"
        status = "flagged"
    else:
        recommendation = "DECLINE — High fraud risk indicators or insufficient income"
        status = "flagged_high_risk"

    return {
        "verified_monthly_income": verified_income,
        "risk_score": total_risk,
        "risk_flags": "; ".join(all_flags) if all_flags else None,
        "recommendation": recommendation,
        "status": status,
    }


# --- Routes ---

@app.get("/")
def root():
    return {"service": "tenant-verify", "version": "1.0.0"}


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/applications", status_code=201)
def create_application(
    tenant_name: str = Form(...),
    tenant_email: str = Form(...),
    property_address: str = Form(...),
    monthly_rent: float = Form(...),
    claimed_monthly_income: float = Form(...),
):
    app_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    conn = get_db()
    conn.execute(
        """INSERT INTO applications
           (id, tenant_name, tenant_email, property_address, monthly_rent, claimed_monthly_income, created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (app_id, tenant_name, tenant_email, property_address, monthly_rent, claimed_monthly_income, now)
    )
    conn.commit()
    conn.close()

    ratio = monthly_rent / claimed_monthly_income if claimed_monthly_income else 0
    return {
        "application_id": app_id,
        "claimed_rent_to_income_ratio": f"{ratio:.1%}",
        "message": "Application created. Upload income documents to proceed.",
        "next_step": f"POST /applications/{app_id}/documents"
    }


@app.post("/applications/{app_id}/documents")
async def upload_document(
    app_id: str,
    file: UploadFile = File(...),
    doc_type: str = Form("pay_stub"),
):
    conn = get_db()
    row = conn.execute("SELECT id FROM applications WHERE id=?", (app_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Application not found")
    conn.close()

    doc_id = str(uuid.uuid4())
    save_path = UPLOAD_DIR / f"{doc_id}_{file.filename}"

    content = await file.read()
    save_path.write_bytes(content)

    # Extract and analyze
    text = extract_text_from_document(save_path, file.filename)
    extracted_income, notes = extract_income_from_text(text)
    employer = extract_employer_from_text(text)
    period = extract_period_from_text(text)
    risk_score, flags = check_fraud_indicators(text)

    if flags:
        notes = (notes or "") + "; FLAGS: " + "; ".join(flags)

    conn = get_db()
    conn.execute(
        """INSERT INTO documents
           (id, application_id, filename, doc_type, file_path, extracted_income,
            extracted_employer, extracted_period, analysis_notes, uploaded_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (doc_id, app_id, file.filename, doc_type, str(save_path),
         extracted_income, employer, period, notes, datetime.utcnow().isoformat())
    )
    conn.commit()
    conn.close()

    return {
        "document_id": doc_id,
        "filename": file.filename,
        "doc_type": doc_type,
        "extracted_monthly_income": extracted_income,
        "extracted_employer": employer,
        "extracted_period": period,
        "analysis_notes": notes,
        "fraud_flags": flags,
    }


@app.post("/applications/{app_id}/verify")
def verify_application(app_id: str):
    conn = get_db()
    row = conn.execute("SELECT id FROM applications WHERE id=?", (app_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Application not found")
    conn.close()

    result = calculate_verification(app_id)

    conn = get_db()
    conn.execute(
        """UPDATE applications SET
           verified_monthly_income=?, risk_score=?, risk_flags=?,
           recommendation=?, verification_status=?, verified_at=?
           WHERE id=?""",
        (result.get("verified_monthly_income"), result.get("risk_score"),
         result.get("risk_flags"), result.get("recommendation"),
         result.get("status"), datetime.utcnow().isoformat(), app_id)
    )
    conn.commit()
    conn.close()

    return result


@app.get("/applications/{app_id}")
def get_application(app_id: str):
    conn = get_db()
    row = conn.execute("SELECT * FROM applications WHERE id=?", (app_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Application not found")
    docs = conn.execute(
        "SELECT * FROM documents WHERE application_id=? ORDER BY uploaded_at", (app_id,)
    ).fetchall()
    conn.close()
    return {"application": dict(row), "documents": [dict(d) for d in docs]}


@app.get("/applications")
def list_applications(status: Optional[str] = None):
    conn = get_db()
    if status:
        rows = conn.execute(
            "SELECT * FROM applications WHERE verification_status=? ORDER BY created_at DESC", (status,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM applications ORDER BY created_at DESC"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.get("/stats")
def stats():
    conn = get_db()
    total = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
    approved = conn.execute(
        "SELECT COUNT(*) FROM applications WHERE verification_status LIKE 'verified_approved'"
    ).fetchone()[0]
    flagged = conn.execute(
        "SELECT COUNT(*) FROM applications WHERE verification_status LIKE 'flagged%'"
    ).fetchone()[0]
    pending = conn.execute(
        "SELECT COUNT(*) FROM applications WHERE verification_status='pending'"
    ).fetchone()[0]
    conn.close()
    return {
        "total_applications": total,
        "approved": approved,
        "flagged": flagged,
        "pending": pending,
        "approval_rate": f"{(approved/total*100):.1f}%" if total > 0 else "N/A"
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=True)
