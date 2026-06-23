# Nota AI Study Tool — Backend

FastAPI backend with full document ingestion, OCR, AI flashcard generation, streaming Q&A, and spaced repetition.

---

## Quickstart

### 1. Python environment (Python 3.11+ required)

Windows (cmd):
```
python -m venv .venv
.venv\Scripts\activate
```

macOS/Linux:
```
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install Python dependencies
```
pip install -r requirements.txt
```

### 3. System dependencies

#### Tesseract OCR (optional — pytesseract fallback)
Gemini Vision is the primary OCR engine. Tesseract is only used if Gemini is unavailable.

- **Windows**: Download from https://github.com/UB-Mannheim/tesseract/wiki and add to PATH
- **macOS**: `brew install tesseract`
- **Ubuntu/Debian**: `sudo apt-get install tesseract-ocr`

#### Poppler (required for scanned PDF OCR via pdf2image)
- **Windows**: Download from https://github.com/oschwartz10612/poppler-windows/releases — extract and add `bin/` to PATH
- **macOS**: `brew install poppler`
- **Ubuntu/Debian**: `sudo apt-get install poppler-utils`

**Note**: If Poppler is not installed, scanned PDFs return empty text (digital PDFs work without it).

### 4. Environment setup
```
copy .env.example .env
```
Edit `.env` and set at minimum:
- `DATABASE_URL` — SQLite path or PostgreSQL URL
- `JWT_SECRET` — a long random string (never use the default in production)
- `GEMINI_API_KEY` — your Google Gemini API key (get one at https://aistudio.google.com)
- `BASE_URL` — your server's base URL (default: `http://localhost:8000`)

### 5. Run database migrations
```
alembic upgrade head
```

### 6. Start the API
```
uvicorn app.main:app --reload --port 8000
```

Docs at: http://localhost:8000/docs

---

## Supported File Types

| Extension | Method | Notes |
|-----------|--------|-------|
| `.pdf` | PyMuPDF (digital) → pdf2image + OCR (scanned) | OCR triggers if < 100 chars extracted |
| `.jpg` `.jpeg` `.png` `.webp` `.bmp` `.tiff` | Gemini Vision OCR → pytesseract fallback | Requires Gemini API key or Tesseract |
| `.docx` `.doc` | python-docx | Text + tables |
| `.pptx` `.ppt` | python-pptx | All slides + shapes |
| `.xlsx` `.xls` | openpyxl | All sheets + cells |
| `.csv` | csv.reader | All rows joined as text |
| `.txt` `.md` `.rst` | Direct UTF-8 read | No transformation |

---

## Environment Variables

```
# App
APP_ENV=development
BASE_URL=http://localhost:8000
FRONTEND_ORIGINS=http://localhost:5173,http://localhost:8080

# Database
DATABASE_URL=sqlite:///./dev.db

# Auth
JWT_SECRET=change-me-to-a-long-random-string
JWT_ALGORITHM=HS256
JWT_ACCESS_TOKEN_EXPIRES=3600

# Storage
UPLOAD_DIR=uploads

# AI
GEMINI_API_KEY=your-api-key-here
GEMINI_MODEL=gemini-1.5-flash
GEMINI_QA_MODEL=gemini-2.5-flash
```

---

## Project Structure

```
backend/
├── app/
│   ├── api/
│   │   ├── auth.py          # Signup / login / JWT
│   │   ├── documents.py     # Upload, list, get, delete
│   │   ├── dashboard.py     # Stats aggregation
│   │   └── flashcards.py    # CRUD + AI generation + SM-2
│   ├── core/
│   │   ├── config.py
│   │   ├── database.py
│   │   ├── deps.py
│   │   └── security.py
│   ├── models/
│   │   ├── user.py
│   │   ├── document.py      # extracted_text column
│   │   ├── flashcard.py     # SM-2 fields
│   │   ├── qa_models.py     # StudySession + StudyMessage
│   │   └── vector_meta.py
│   ├── routers/
│   │   └── qa.py            # Ask + stream + sessions
│   ├── services/
│   │   ├── document_parser.py  # Unified extraction + OCR
│   │   ├── ai_service.py       # Gemini flashcard generation
│   │   ├── qa_service.py       # Gemini Q&A + streaming
│   │   ├── vector_service.py   # ChromaDB embeddings
│   │   ├── chunk_service.py    # BM25 scoring
│   │   └── sm2.py              # Spaced repetition algorithm
│   └── main.py
├── alembic/                 # Migrations
├── requirements.txt
└── README.md
```

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | /health | Health check |
| POST | /api/auth/signup | Register new user |
| POST | /api/auth/login | Login, get JWT |
| POST | /api/documents/upload | Upload file + extract text |
| GET | /api/documents | List user documents |
| GET | /api/documents/{id} | Get document metadata |
| DELETE | /api/documents/{id} | Delete document + file |
| GET | /api/dashboard/stats | Document/flashcard counts |
| POST | /api/flashcards/generate/{id} | Generate AI flashcards |
| GET | /api/flashcards | List all flashcards |
| GET | /api/flashcards/due | Due cards for review |
| GET | /api/flashcards/stats | Progress stats |
| POST | /api/flashcards/{id}/review | SM-2 review |
| POST | /api/qa/ask | Non-streaming Q&A |
| POST | /api/qa/stream | SSE streaming Q&A |
| GET | /api/qa/sessions | List Q&A sessions |
| DELETE | /api/qa/sessions/{id} | Delete session |
