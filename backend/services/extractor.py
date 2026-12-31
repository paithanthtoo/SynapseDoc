"""Text extraction for PDF files, images, and public web pages."""
from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import socket
from io import BytesIO
from urllib.parse import urljoin, urlparse

import httpx
try:
    import trafilatura
except ImportError:  # BeautifulSoup remains available as the article-text fallback.
    trafilatura = None
from bs4 import BeautifulSoup
from PIL import Image, ImageOps


MAX_URL_BYTES = int(os.getenv("MAX_URL_BYTES", str(5 * 1024 * 1024)))
MAX_PDF_PAGES = int(os.getenv("MAX_PDF_PAGES", "250"))
MAX_EXTRACTED_CHARS = int(os.getenv("MAX_EXTRACTED_CHARS", "500000"))


class ExtractionError(ValueError):
    """Raised when a source cannot be safely or usefully extracted."""


def clean_text(text: str) -> str:
    text = text.replace("\x00", " ").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_EXTRACTED_CHARS]


def extract_pdf(data: bytes) -> tuple[str, dict]:
    try:
        import fitz

        document = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ExtractionError("The PDF could not be opened. It may be damaged or password-protected.") from exc

    if document.page_count == 0:
        raise ExtractionError("This PDF does not contain any pages.")
    if document.page_count > MAX_PDF_PAGES:
        raise ExtractionError(f"This PDF has {document.page_count} pages; the limit is {MAX_PDF_PAGES}.")

    page_count = document.page_count
    page_text: list[str] = []
    ocr_pages = 0
    try:
        for page_number, page in enumerate(document, start=1):
            text = page.get_text("text", sort=True).strip()
            # Scanned pages often contain no text layer. OCR only those pages.
            if len(text) < 35:
                try:
                    import pytesseract

                    pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
                    image = Image.open(BytesIO(pix.tobytes("png")))
                    text = pytesseract.image_to_string(image).strip()
                    if text:
                        ocr_pages += 1
                except (ImportError, RuntimeError, OSError):
                    # Keep any native text and explain the OCR requirement in metadata.
                    pass
            if text:
                page_text.append(f"[Page {page_number}]\n{text}")
    finally:
        document.close()

    extracted = clean_text("\n\n".join(page_text))
    if len(extracted) < 40:
        raise ExtractionError(
            "No readable text was found in this PDF. For scanned documents, install Tesseract OCR and try again."
        )
    return extracted, {"page_count": page_count, "ocr_pages": ocr_pages}


def extract_image(data: bytes) -> tuple[str, dict]:
    try:
        image = Image.open(BytesIO(data))
        if image.format not in {"PNG", "JPEG"}:
            raise ExtractionError("Only PNG and JPEG images are supported.")
        image = ImageOps.exif_transpose(image).convert("RGB")
    except Exception as exc:
        raise ExtractionError("The image could not be opened. Use a valid PNG or JPEG file.") from exc

    try:
        import pytesseract

        text = pytesseract.image_to_string(image, config="--psm 6")
    except ImportError as exc:
        raise ExtractionError("OCR support is not installed. Install the Python package and Tesseract OCR.") from exc
    except Exception as exc:
        raise ExtractionError(
            "Tesseract OCR could not run. Check that the Tesseract application is installed and on PATH."
        ) from exc

    extracted = clean_text(text)
    if len(extracted) < 10:
        raise ExtractionError("No readable text was detected in this image. Try a sharper, well-lit image.")
    return extracted, {"image_width": image.width, "image_height": image.height}


def _is_public_host(hostname: str) -> bool:
    """Reject local/private destinations to reduce server-side request forgery risk."""
    hostname = hostname.rstrip(".").lower()
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".local"):
        return False
    try:
        addresses = {ipaddress.ip_address(hostname)}
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(info[4][0])
                for info in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
            }
        except socket.gaierror:
            return False
    return bool(addresses) and all(address.is_global for address in addresses)


def validate_public_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ExtractionError("Only http:// and https:// links are supported.")
    if not parsed.hostname or not _is_public_host(parsed.hostname):
        raise ExtractionError("This address is not publicly reachable and cannot be fetched.")
    if parsed.username or parsed.password:
        raise ExtractionError("Links containing embedded credentials are not supported.")
    return url


async def extract_url(url: str) -> tuple[str, dict]:
    current_url = validate_public_url(url)
    timeout = httpx.Timeout(20.0, connect=8.0)
    headers = {"User-Agent": "SynapseDoc/1.0 (+document text extraction)"}
    body: bytes | None = None
    final_url = current_url
    content_type = ""

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False, headers=headers) as client:
        for _ in range(4):
            async with client.stream("GET", final_url) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise ExtractionError("The page returned an invalid redirect.")
                    final_url = validate_public_url(urljoin(final_url, location))
                    continue
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").lower()
                if not any(kind in content_type for kind in ("text/html", "application/xhtml+xml", "text/plain")):
                    raise ExtractionError("That link does not point to an HTML or plain-text page.")
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > MAX_URL_BYTES:
                    raise ExtractionError("The web page is larger than the allowed 5 MB limit.")
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_URL_BYTES:
                        raise ExtractionError("The web page is larger than the allowed 5 MB limit.")
                    chunks.append(chunk)
                body = b"".join(chunks)
                break
        else:
            raise ExtractionError("The page redirected too many times.")

    if body is None:
        raise ExtractionError("The web page could not be downloaded.")

    if "text/plain" in content_type:
        extracted = body.decode("utf-8", errors="replace")
    else:
        downloaded = body.decode("utf-8", errors="replace")
        extracted = (trafilatura.extract(downloaded, include_comments=False, include_tables=True, favor_recall=True) if trafilatura else "") or ""
        if len(extracted.strip()) < 100:
            soup = BeautifulSoup(downloaded, "html.parser")
            for element in soup(["script", "style", "nav", "footer", "header", "noscript", "svg"]):
                element.decompose()
            main = soup.find("article") or soup.find("main") or soup.body or soup
            extracted = main.get_text("\n", strip=True)

    extracted = clean_text(extracted)
    if len(extracted) < 80:
        raise ExtractionError("Not enough article text could be extracted from this page.")
    return extracted, {"final_url": final_url, "content_type": content_type}
