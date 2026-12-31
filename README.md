# SynapseDoc

SynapseDoc is a local-first, AI-assisted multi-modal knowledge workspace. Upload PDFs and images, analyse public article URLs, review structured summaries, search your analysis history, and ask follow-up questions grounded in the extracted source.

## Features

- **PDF extraction:** PyMuPDF text extraction across multiple pages, with Tesseract OCR fallback for pages that look scanned.
- **Image OCR:** PNG and JPEG text extraction using Pillow and Tesseract.
- **Web extraction:** article-focused extraction with Trafilatura and BeautifulSoup fallback. The fetcher only accepts public HTTP(S) destinations and validates redirect targets to reduce SSRF exposure.
- **Analysis:** Gemini or OpenAI structured JSON generation, with a local TF-IDF / keyword / extractive fallback when no API key is configured or an LLM call fails.
- **Grounded Q&A:** retrieves relevant chunks from the active document and instructs the configured LLM to answer only from those excerpts. Local mode uses extractive sentence matching.
- **Persistence:** SQLite stores documents, summaries, and chat messages.
- **Workspace UI:** responsive three-pane design, drag-and-drop uploads, history search, dark/light themes, copy controls, and Markdown / text exports.

## Requirements

- Python **3.10 or newer** (Python 3.11 or 3.12 recommended).
- Tesseract OCR installed on the operating system for image OCR and scanned-PDF OCR.
- An OpenAI or Gemini API key is optional. Without one, SynapseDoc uses its local analysis and Q&A fallback.

### Install Tesseract OCR

The Python `pytesseract` package is only a wrapper. The Tesseract application must also be installed:

- **Windows:** install the Tesseract OCR Windows build, then add the installation folder (usually `C:\Program Files\Tesseract-OCR`) to `PATH`. Restart the terminal after updating `PATH`.
- **macOS:** `brew install tesseract`
- **Ubuntu / Debian:** `sudo apt-get update && sudo apt-get install -y tesseract-ocr`

To verify it is available, run `tesseract --version` in a new terminal.

## Local setup

Run these commands from the `synapsedoc/` project root.

### 1. Create and activate a virtual environment

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install the Python dependencies

```bash
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
```

### 3. Configure environment variables

Copy `.env.example` to `.env`.

**Windows PowerShell**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux**

```bash
cp .env.example .env
```

Open `.env` and choose a provider:

```dotenv
LLM_PROVIDER=auto
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash

# Or use OpenAI instead:
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
```

`LLM_PROVIDER=auto` prefers Gemini when `GEMINI_API_KEY` is set, then OpenAI when `OPENAI_API_KEY` is set. Use `LLM_PROVIDER=local` to force the local fallback. Do not commit `.env` or expose API keys in frontend code.

### 4. Start the application

From the project root:

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in your browser. Interactive API documentation is available at **http://127.0.0.1:8000/api/docs**.

The SQLite database is created automatically at `backend/synapsedoc.db` on first startup. Uploaded files are processed in memory; SynapseDoc stores extracted text and analysis history, not a permanent copy of each uploaded file.

## API reference

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/health` | Health check and active analysis provider |
| `POST` | `/api/analyze/upload` | Analyse one PDF, PNG, JPG, or JPEG (`multipart/form-data`, field `file`) |
| `POST` | `/api/analyze/url` | Analyse a public URL (`{"url":"https://..."}`) |
| `POST` | `/api/analyze/text` | Analyse pasted source text (`{"title":"...","text":"..."}`) |
| `GET` | `/api/history` | List saved analyses; optional `q` and `limit` parameters |
| `GET` | `/api/documents/{id}` | Retrieve an analysis |
| `DELETE` | `/api/documents/{id}` | Delete an analysis and its chat history |
| `GET` | `/api/documents/{id}/chat` | Retrieve chat messages for a document |
| `POST` | `/api/documents/{id}/chat` | Ask a source-grounded question (`{"question":"..."}`) |

The analysis response contains `executive_summary`, `key_points`, `action_items`, `topic_tags`, and `metrics`. Each key point includes a rank and importance; action items are typed as dates, numbers, warnings, tasks, or other details.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `LLM_PROVIDER` | `auto` | `auto`, `openai`, `gemini`, or `local` |
| `OPENAI_API_KEY` | empty | OpenAI API key |
| `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI model name |
| `GEMINI_API_KEY` | empty | Google Gemini API key |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model name |
| `DATABASE_URL` | project SQLite file | SQLAlchemy database URL |
| `MAX_UPLOAD_MB` | `20` | Per-file upload size limit (also shown in the upload UI) |
| `MAX_URL_BYTES` | `5242880` | Maximum downloaded page size (5 MB) |
| `MAX_PDF_PAGES` | `250` | Maximum PDF page count |
| `MAX_EXTRACTED_CHARS` | `500000` | Maximum extracted text stored per source |
| `CORS_ORIGINS` | localhost origins | Comma-separated allowed browser origins |
| `LOG_LEVEL` | `INFO` | Python logging level |

## Project structure

```text
synapsedoc/
├── backend/
│   ├── __init__.py
│   ├── main.py
│   ├── database.py
│   ├── schemas.py
│   ├── requirements.txt
│   └── services/
│       ├── __init__.py
│       ├── extractor.py
│       └── analyzer.py
├── frontend/
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── .env.example
├── .gitignore
└── README.md
```

## Operational and security notes

This codebase is designed to run locally and gives you a practical production-minded foundation, but it is **not yet a hardened public multi-user deployment**. Before exposing it to the internet, add authentication and per-user document authorization, request-rate limiting, audit logging, backup/retention policies, HTTPS, a managed database, and a controlled outbound network policy for URL fetching. Restrict `CORS_ORIGINS` to your real frontend origin. Keep API keys server-side.

The URL fetcher blocks localhost and non-public IP destinations and re-validates redirects, but SSRF protection should be reinforced at the network layer in a public deployment. LLM output and OCR can be imperfect; always verify important dates, amounts, and compliance requirements against the original source. Local fallback analysis is intentionally lightweight and may be less nuanced than an LLM.

## Troubleshooting

- **`tesseract is not installed or it's not in your PATH`:** install the Tesseract application, restart your terminal, and retry the upload.
- **Scanned PDF has no text:** check Tesseract first. The PDF OCR fallback is attempted on pages with little or no embedded text.
- **LLM provider falls back to local:** verify the API key, provider name, model name, and network access. The app logs the provider failure and still returns a local analysis.
- **Page cannot be analysed:** the URL endpoint intentionally rejects private/local hosts, sign-in-only pages, unsupported content types, oversized pages, and redirects to non-public destinations.
- **Database reset:** stop the app and remove `backend/synapsedoc.db`. This permanently deletes saved analysis and chat history.
- **Key Points / Must Know cards do not appear, or history items cannot be reopened:** replace `frontend/app.js` with the latest project version and hard-refresh the browser (`Ctrl+F5`). The renderer must use `doc` for the saved analysis object so it does not shadow the browser DOM `document`. Saved analyses are stored in `backend/synapsedoc.db`; opening a history item fetches the complete stored result from `/api/documents/{id}`.



.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

winget install --id UB-Mannheim.TesseractOCR --exact --accept-package-agreements --accept-source-agreements

.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
