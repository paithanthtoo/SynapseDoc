"""SynapseDoc FastAPI application and API routes."""
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"
load_dotenv(ROOT_DIR / ".env")

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.database import ChatMessage, Document, get_db, init_db
from backend.schemas import (
    AnalysisResult,
    ChatMessageResponse,
    ChatRequest,
    ChatResponse,
    DocumentResponse,
    HealthResponse,
    HistoryItem,
    TextAnalysisRequest,
    URLAnalysisRequest,
)
from backend.services.analyzer import active_provider, analyze_document, answer_question
from backend.services.extractor import ExtractionError, extract_image, extract_pdf, extract_url


logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
logger = logging.getLogger("synapsedoc")

MAX_UPLOAD_MB = max(1, int(os.getenv("MAX_UPLOAD_MB", "20")))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}

app = FastAPI(
    title="SynapseDoc API",
    description="AI-powered multi-modal knowledge synthesis API.",
    version="1.0.0",
    docs_url="/api/docs",
    redoc_url=None,
)

origins = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    if not FRONTEND_DIR.exists():
        logger.warning("Frontend directory not found at %s", FRONTEND_DIR)


def _safe_title(filename: str) -> str:
    title = Path(filename).name
    title = re.sub(r"[\x00-\x1f]", "", title).strip()
    return (title or "Untitled source")[:300]


def _save_document(
    db: Session,
    *,
    title: str,
    source_type: str,
    source_name: str,
    source_url: str | None,
    extracted_text: str,
) -> DocumentResponse:
    result = analyze_document(extracted_text, title)
    document = Document(
        id=str(uuid.uuid4()),
        title=title[:300],
        source_type=source_type,
        source_name=source_name[:500],
        source_url=source_url,
        extracted_text=extracted_text,
        result_json=json.dumps(result.model_dump(mode="json"), ensure_ascii=False),
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    return DocumentResponse(
        id=document.id,
        title=document.title,
        source_type=document.source_type,
        source_name=document.source_name,
        source_url=document.source_url,
        created_at=document.created_at,
        result=result,
    )


def _get_document(db: Session, document_id: str) -> Document:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return document


def _document_response(document: Document) -> DocumentResponse:
    try:
        result = AnalysisResult.model_validate(json.loads(document.result_json))
    except Exception as exc:
        logger.exception("Stored analysis for %s is invalid", document.id)
        raise HTTPException(status_code=500, detail="The saved analysis could not be read.") from exc
    return DocumentResponse(
        id=document.id,
        title=document.title,
        source_type=document.source_type,
        source_name=document.source_name,
        source_url=document.source_url,
        created_at=document.created_at,
        result=result,
    )


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    provider = active_provider()
    return HealthResponse(status="ok", provider=provider, llm_enabled=provider != "local", max_upload_mb=MAX_UPLOAD_MB)


@app.post("/api/analyze/upload", response_model=DocumentResponse)
async def analyze_upload(file: UploadFile = File(...), db: Session = Depends(get_db)) -> DocumentResponse:
    filename = _safe_title(file.filename or "upload")
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=415, detail="Supported files are PDF, PNG, JPG, and JPEG.")

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if not data:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"File is larger than the {MAX_UPLOAD_MB} MB upload limit.")

    try:
        if extension == ".pdf":
            if not data.startswith(b"%PDF"):
                raise ExtractionError("The uploaded file does not appear to be a valid PDF.")
            extracted_text, _metadata = await run_in_threadpool(extract_pdf, data)
            source_type = "pdf"
        else:
            # Pillow performs format validation; extension alone is not trusted.
            extracted_text, _metadata = await run_in_threadpool(extract_image, data)
            source_type = "image"
        return await run_in_threadpool(
            _save_document,
            db,
            title=Path(filename).stem[:300],
            source_type=source_type,
            source_name=filename,
            source_url=None,
            extracted_text=extracted_text,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/analyze/url", response_model=DocumentResponse)
async def analyze_web_url(payload: URLAnalysisRequest, db: Session = Depends(get_db)) -> DocumentResponse:
    url = str(payload.url)
    try:
        extracted_text, metadata = await extract_url(url)
    except ExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("URL extraction failed: %s", exc)
        raise HTTPException(status_code=502, detail="Could not retrieve this page. Check the URL and try again.") from exc

    final_url = metadata.get("final_url", url)
    parsed = urlparse(final_url)
    title = parsed.path.rstrip("/").split("/")[-1].replace("-", " ") or parsed.netloc
    title = title[:300]
    return await run_in_threadpool(
        _save_document,
        db,
        title=title,
        source_type="url",
        source_name=parsed.netloc,
        source_url=final_url,
        extracted_text=extracted_text,
    )


@app.post("/api/analyze/text", response_model=DocumentResponse)
async def analyze_text(payload: TextAnalysisRequest, db: Session = Depends(get_db)) -> DocumentResponse:
    text = payload.text.strip()
    if len(text) < 30:
        raise HTTPException(status_code=422, detail="Please provide at least 30 characters of source text.")
    return await run_in_threadpool(
        _save_document,
        db,
        title=payload.title.strip(),
        source_type="text",
        source_name="Pasted text",
        source_url=None,
        extracted_text=text,
    )


@app.get("/api/history", response_model=list[HistoryItem])
def history(q: str | None = None, limit: int = 60, db: Session = Depends(get_db)) -> list[HistoryItem]:
    limit = max(1, min(limit, 100))
    statement = select(Document).order_by(desc(Document.created_at)).limit(limit)
    if q and q.strip():
        term = f"%{q.strip()[:100]}%"
        statement = select(Document).where(
            or_(Document.title.ilike(term), Document.source_name.ilike(term))
        ).order_by(desc(Document.created_at)).limit(limit)
    documents = db.scalars(statement).all()
    results: list[HistoryItem] = []
    for document in documents:
        try:
            preview = json.loads(document.result_json).get("executive_summary", "")
        except Exception:
            preview = "Saved analysis"
        results.append(HistoryItem(
            id=document.id,
            title=document.title,
            source_type=document.source_type,
            source_name=document.source_name,
            created_at=document.created_at,
            summary_preview=preview[:220],
        ))
    return results


@app.get("/api/documents/{document_id}", response_model=DocumentResponse)
def get_document(document_id: str, db: Session = Depends(get_db)) -> DocumentResponse:
    return _document_response(_get_document(db, document_id))


@app.get("/api/documents/{document_id}/chat", response_model=list[ChatMessageResponse])
def get_chat_history(document_id: str, db: Session = Depends(get_db)) -> list[ChatMessageResponse]:
    document = _get_document(db, document_id)
    return [ChatMessageResponse.model_validate(message) for message in document.chat_messages[-100:]]


@app.post("/api/documents/{document_id}/chat", response_model=ChatResponse)
async def chat_with_document(
    document_id: str,
    payload: ChatRequest,
    db: Session = Depends(get_db),
) -> ChatResponse:
    document = _get_document(db, document_id)
    question = payload.question.strip()
    previous = db.scalars(
        select(ChatMessage).where(ChatMessage.document_id == document_id)
        .order_by(desc(ChatMessage.created_at)).limit(8)
    ).all()
    history_context = [{"role": message.role, "content": message.content} for message in reversed(previous)]
    try:
        analysis_context = json.loads(document.result_json)
    except (TypeError, json.JSONDecodeError):
        analysis_context = {}
    answer = await run_in_threadpool(
        answer_question,
        document.extracted_text,
        question,
        history_context,
        analysis_context,
    )

    user_message = ChatMessage(document_id=document_id, role="user", content=question)
    assistant_message = ChatMessage(document_id=document_id, role="assistant", content=answer)
    db.add_all([user_message, assistant_message])
    db.commit()
    db.refresh(user_message)
    db.refresh(assistant_message)
    recent = db.scalars(
        select(ChatMessage).where(ChatMessage.document_id == document_id)
        .order_by(desc(ChatMessage.created_at)).limit(40)
    ).all()
    messages = [ChatMessageResponse.model_validate(message) for message in reversed(recent)]
    return ChatResponse(answer=answer, messages=messages)


@app.delete("/api/documents/{document_id}")
def delete_document(document_id: str, db: Session = Depends(get_db)) -> JSONResponse:
    document = _get_document(db, document_id)
    db.delete(document)
    db.commit()
    return JSONResponse({"deleted": True, "id": document_id})


# API routes are registered before the static mount so /api paths stay reserved.
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
