# tenant-verify

> AI-powered income verification for small landlords. Stop accepting fake pay stubs — automatically extract and validate income from uploaded documents.

## Problem It Solves

Small landlords managing 1–10 units are frequently victims of fraudulent rental applications. Tenants submit doctored pay stubs or inflated income claims, leading to missed rent, costly evictions, and financial stress. Professional property managers use expensive background screening services, but solo landlords have no affordable option. **tenant-verify** provides automated income extraction, fraud indicator detection, and rent-to-income ratio analysis — at a fraction of the cost of manual screening services.

## Features

- **Document upload & parsing** — supports PDF, PNG/JPG (with OCR), and plain text
- **Automatic income extraction** — regex-powered extraction of gross pay, net pay, annual salary, hourly rates
- **Fraud indicator detection** — flags template text, unfilled fields, placeholder content, and income discrepancies
- **Rent-to-income ratio check** — auto-flags applications exceeding the 33% threshold
- **Income verification report** — scored risk assessment with clear APPROVE/CONDITIONAL/DECLINE recommendation
- **Multi-document support** — upload multiple documents per application (pay stubs + bank statement + employment letter)
- **Full REST API** — integrate with any property listing or application portal

## Tech Stack

- **Python 3.11+**
- **FastAPI** — REST API framework
- **PyMuPDF** — PDF text extraction
- **Pytesseract + Pillow** — OCR for image-based documents
- **SQLite** — zero-config database
- **Regex engine** — multi-pattern income extraction

## Installation

```bash
# Clone the repo
git clone https://github.com/Everaldtah/tenant-verify.git
cd tenant-verify

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# For image OCR support (optional)
# macOS: brew install tesseract
# Ubuntu: sudo apt install tesseract-ocr
# Windows: https://github.com/UB-Mannheim/tesseract/wiki

# Configure environment
cp .env.example .env

# Run the server
python main.py
```

API available at `http://localhost:8001`

## Usage

### Step 1: Create a rental application
```bash
curl -X POST http://localhost:8001/applications \
  -F "tenant_name=Jordan Rivera" \
  -F "tenant_email=jordan@example.com" \
  -F "property_address=42 Elm Street, Austin TX 78701" \
  -F "monthly_rent=2200" \
  -F "claimed_monthly_income=7500"
```

### Step 2: Upload income documents
```bash
# Upload a pay stub (PDF, image, or text file)
curl -X POST http://localhost:8001/applications/{app_id}/documents \
  -F "file=@pay_stub.pdf" \
  -F "doc_type=pay_stub"

# Upload a bank statement
curl -X POST http://localhost:8001/applications/{app_id}/documents \
  -F "file=@bank_statement.pdf" \
  -F "doc_type=bank_statement"
```

### Step 3: Run verification
```bash
curl -X POST http://localhost:8001/applications/{app_id}/verify
```

**Example response:**
```json
{
  "verified_monthly_income": 7750.00,
  "risk_score": 0,
  "risk_flags": null,
  "recommendation": "APPROVE — Income verified, all checks passed",
  "status": "verified_approved"
}
```

### Test with the included sample pay stub
```bash
curl -X POST http://localhost:8001/applications \
  -F "tenant_name=Test Tenant" \
  -F "tenant_email=test@example.com" \
  -F "property_address=123 Main St" \
  -F "monthly_rent=2000" \
  -F "claimed_monthly_income=7000"

# Use the returned application_id:
curl -X POST http://localhost:8001/applications/{app_id}/documents \
  -F "file=@sample_paystub.txt" \
  -F "doc_type=pay_stub"

curl -X POST http://localhost:8001/applications/{app_id}/verify
```

## Risk Scoring

| Risk Score | Recommendation | Meaning |
|-----------|---------------|---------|
| 0 | ✅ APPROVE | All checks passed |
| 1–10 | ⚠️ CONDITIONAL | Minor concerns, request more docs |
| 11–25 | 🔶 CAUTION | Significant issues, investigate further |
| 26+ | ❌ DECLINE | High fraud risk or income insufficient |

## Fraud Indicators Detected

- Template/placeholder text in documents
- Income discrepancy >20% vs claimed amount
- Rent-to-income ratio exceeding configurable threshold (default: 33%)
- Unfilled template fields detected in document text

## Monetization Model

| Plan | Price | Features |
|------|-------|---------|
| **Pay-per-report** | $4.99/report | Single verification report |
| **Landlord Pro** | $29/mo | Unlimited verifications, up to 10 units |
| **Property Manager** | $99/mo | Unlimited units, API access, custom branding |

**Additional revenue:** White-label API for tenant screening platforms, property management software integrations, referral fees from background check providers.

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/applications` | Create rental application |
| `GET` | `/applications` | List all applications |
| `GET` | `/applications/{id}` | Get application + documents |
| `POST` | `/applications/{id}/documents` | Upload income document |
| `POST` | `/applications/{id}/verify` | Run income verification |
| `GET` | `/stats` | Verification statistics |

## License

MIT
