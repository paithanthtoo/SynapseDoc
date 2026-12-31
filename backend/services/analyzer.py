"""LLM-assisted analysis with a deterministic local ML fallback.

The fallback uses TF-IDF sentence ranking and keyword scoring. LLM providers are
optional: set LLM_PROVIDER=openai or gemini and add the corresponding API key.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from typing import Any

from backend.schemas import ActionItem, AnalysisResult, KeyPoint, ReadingMetrics

logger = logging.getLogger(__name__)

STOPWORDS = {
    "about", "after", "again", "also", "among", "because", "been", "before", "being", "between",
    "could", "does", "during", "each", "from", "have", "having", "into", "just", "more", "most",
    "other", "over", "same", "should", "some", "such", "than", "that", "their", "them", "then",
    "there", "these", "they", "this", "those", "through", "under", "using", "very", "were", "what",
    "when", "where", "which", "while", "will", "with", "would", "your", "here", "there", "document",
    "section", "page", "figure", "table", "shall", "must", "can", "may", "might", "not", "are", "was",
    "for", "and", "the", "to", "of", "in", "on", "a", "an", "is", "it", "as", "by", "or", "be",
}


def _sentences(text: str) -> list[str]:
    # PDF/OCR extraction often preserves line breaks rather than sentence spacing.
    normalised = text.replace("\r\n", "\n").replace("\r", "\n")
    chunks = re.split(r"(?<=[.!?])\s+|\n+", normalised)
    sentences: list[str] = []
    for chunk in chunks:
        part = re.sub(r"^[\s•*▪◦–—-]+", "", chunk).strip()
        if len(part) > 25:
            sentences.append(part)
    return sentences


def _tokens(text: str) -> list[str]:
    # Unicode-aware tokenisation supports non-English OCR text too.
    words = re.findall(r"[^\W_]+(?:['’\-][^\W_]+)*", text.lower(), flags=re.UNICODE)
    return [word for word in words if len(word) > 1 and word not in STOPWORDS]


def _rank_sentences(text: str, limit: int = 8) -> list[str]:
    sentences = _sentences(text)
    if not sentences:
        return [text[:700]] if text.strip() else []
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        import numpy as np

        matrix = TfidfVectorizer(stop_words="english", max_features=6000, ngram_range=(1, 2)).fit_transform(sentences)
        scores = np.asarray(matrix.sum(axis=1)).ravel()
        # Slight preference for informative, reasonably concise sentences.
        scores = scores * [min(max(len(s.split()), 8), 45) / 30 for s in sentences]
        ranked = sorted(range(len(sentences)), key=lambda idx: float(scores[idx]), reverse=True)
        selected = [sentences[i] for i in ranked[:limit]]
    except Exception:
        counts = Counter(_tokens(text))
        scored = []
        for sentence in sentences:
            words = _tokens(sentence)
            score = sum(counts[w] for w in words) / max(len(words), 1)
            scored.append((score, sentence))
        selected = [sentence for _, sentence in sorted(scored, reverse=True)[:limit]]
    # Restore source order so the summary reads naturally.
    selected_set = set(selected)
    return [sentence for sentence in sentences if sentence in selected_set]


def _keyword_candidates(text: str, limit: int = 10) -> list[str]:
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer

        vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), max_features=1500)
        matrix = vectorizer.fit_transform([text])
        terms = vectorizer.get_feature_names_out()
        weights = matrix.toarray()[0]
        return [str(terms[i]).strip().title() for i in weights.argsort()[::-1]
                if len(str(terms[i])) > 2][:limit]
    except Exception:
        counts = Counter(_tokens(text))
        return [word.title() for word, _ in counts.most_common(limit)]


def _metrics(text: str) -> ReadingMetrics:
    words = re.findall(r"\b[\w'-]+\b", text)
    word_count = len(words)
    reading_time = max(1, round(word_count / 220)) if word_count else 0
    sentences = _sentences(text)
    avg_sentence = sum(len(s.split()) for s in sentences) / max(len(sentences), 1)
    long_word_ratio = sum(len(w) >= 8 for w in words) / max(word_count, 1)
    raw_score = 1 + (avg_sentence / 8.5) + (long_word_ratio * 8)
    score = max(1, min(10, round(raw_score)))
    label = "Simple" if score <= 3 else "Moderate" if score <= 6 else "Advanced"
    return ReadingMetrics(
        word_count=word_count,
        reading_time_minutes=reading_time,
        estimated_time_saved_minutes=max(1, round(reading_time * 0.65)) if word_count else 0,
        complexity_score=score,
        complexity_label=label,
    )


def _action_items(text: str) -> list[ActionItem]:
    candidates: list[ActionItem] = []
    patterns = [
        (r"\b(?:must not|do not|don't|warning|caution|risk|danger|prohibited|critical|failure|urgent)\b[^.!?\n]{0,220}", "warning", "critical"),
        (r"\b(?:must|should|need to|required to|ensure|submit|complete|review|contact|register|provide|confirm|prepare)\b[^.!?\n]{0,220}", "task", "important"),
        (r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?:,\s*\d{4})?)\b[^.!?\n]{0,160}", "date", "important"),
        (r"\b(?:\$|£|€|\b\d+(?:,\d{3})*(?:\.\d+)?\s?(?:%|hours?|days?|weeks?|months?|years?|users?|items?|units?)\b)[^.!?\n]{0,150}", "number", "informational"),
    ]
    seen: set[str] = set()
    for pattern, kind, importance in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            snippet = re.sub(r"\s+", " ", match.group(0)).strip(" :;,-")
            key = snippet.lower()
            if len(snippet) >= 12 and key not in seen:
                candidates.append(ActionItem(type=kind, text=snippet[:500], importance=importance))
                seen.add(key)
            if len(candidates) >= 12:
                return candidates
    return candidates


def _fallback_analysis(text: str) -> AnalysisResult:
    ranked = _rank_sentences(text, 8)
    summary_sentences = ranked[:3]
    summary = " ".join(summary_sentences) if summary_sentences else text[:500]
    points = ranked[:8]
    while len(points) < 5:
        addition = f"The source contains {len(text.split())} words of material relevant to the document's main topic."
        if addition not in points:
            points.append(addition)
        else:
            points.append("Review the source sections for supporting detail and context.")
    key_points = [
        KeyPoint(rank=index + 1, text=sentence[:1100], importance="high" if index < 3 else "medium")
        for index, sentence in enumerate(points[:8])
    ]
    tags = _keyword_candidates(text, 10) or ["Document"]
    return AnalysisResult(
        executive_summary=summary[:3900],
        key_points=key_points,
        action_items=_action_items(text),
        topic_tags=tags[:10],
        metrics=_metrics(text),
    )


def _provider_name() -> str:
    configured = os.getenv("LLM_PROVIDER", "auto").strip().lower()
    if configured in {"local", "none"}:
        return "local"
    if configured == "openai" and os.getenv("OPENAI_API_KEY"):
        return "openai"
    if configured == "gemini" and os.getenv("GEMINI_API_KEY"):
        return "gemini"
    if configured == "auto":
        if os.getenv("GEMINI_API_KEY"):
            return "gemini"
        if os.getenv("OPENAI_API_KEY"):
            return "openai"
    return "local"


def active_provider() -> str:
    return _provider_name()


def _call_llm(prompt: str) -> str:
    provider = _provider_name()
    if provider == "openai":
        from openai import OpenAI

        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), timeout=60.0, max_retries=2)
        response = client.chat.completions.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            temperature=0.2,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "You are a careful document analyst. Return valid JSON only."},
                {"role": "user", "content": prompt},
            ],
        )
        return response.choices[0].message.content or "{}"
    if provider == "gemini":
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
        response = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", "gemini-2.0-flash"),
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                response_mime_type="application/json",
            ),
        )
        return response.text or "{}"
    raise RuntimeError("No LLM provider is configured")


def _analysis_prompt(text: str, title: str) -> str:
    return f"""Analyze the provided source as a knowledge synthesizer. Do not add outside facts.
Return one JSON object with this exact shape:
{{
  "executive_summary": "2-3 concise sentences",
  "key_points": [{{"rank": 1, "text": "...", "importance": "high|medium|low"}}],
  "action_items": [{{"type": "date|number|warning|task|other", "text": "...", "importance": "critical|important|informational"}}],
  "topic_tags": ["tag", "tag"],
  "metrics": {{"word_count": 0, "reading_time_minutes": 0, "estimated_time_saved_minutes": 0, "complexity_score": 1, "complexity_label": "Simple|Moderate|Advanced"}}
}}
Requirements: provide 5-8 ranked key points; extract concrete dates, numbers, warnings, and tasks; avoid invented details; use short useful tags. Metrics may be approximate and will be checked. Title: {title}

SOURCE TEXT:
{text}
"""


def _normalise_llm_result(raw: str, fallback: AnalysisResult) -> AnalysisResult:
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("LLM result was not a JSON object")
    key_points = data.get("key_points", [])
    cleaned_points: list[KeyPoint] = []
    for index, point in enumerate(key_points[:8]):
        if isinstance(point, str):
            point = {"text": point}
        if not isinstance(point, dict) or not str(point.get("text", "")).strip():
            continue
        cleaned_points.append(KeyPoint(
            rank=index + 1,
            text=str(point["text"]).strip()[:1100],
            importance=point.get("importance", "medium") if point.get("importance") in {"high", "medium", "low"} else "medium",
        ))
    for point in fallback.key_points:
        if len(cleaned_points) >= 5:
            break
        cleaned_points.append(KeyPoint(rank=len(cleaned_points) + 1, text=point.text, importance=point.importance))

    cleaned_actions: list[ActionItem] = []
    for item in data.get("action_items", [])[:20]:
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict) or not str(item.get("text", "")).strip():
            continue
        item_type = item.get("type", "other")
        importance = item.get("importance", "important")
        cleaned_actions.append(ActionItem(
            type=item_type if item_type in {"date", "number", "warning", "task", "other"} else "other",
            text=str(item["text"]).strip()[:1100],
            importance=importance if importance in {"critical", "important", "informational"} else "important",
        ))

    summary = str(data.get("executive_summary") or fallback.executive_summary).strip()
    tags = data.get("topic_tags", fallback.topic_tags)
    if not isinstance(tags, list):
        tags = fallback.topic_tags
    tags = list(dict.fromkeys(str(tag).strip().title() for tag in tags if str(tag).strip()))[:10]
    if not tags:
        tags = fallback.topic_tags
    return AnalysisResult(
        executive_summary=summary[:3900],
        key_points=cleaned_points[:8],
        action_items=cleaned_actions or fallback.action_items,
        topic_tags=tags,
        metrics=fallback.metrics,
    )


def _select_analysis_chunks(text: str, chunk_size: int = 9000, max_chunks: int = 10) -> str:
    """Select representative chunks across the whole source using TF-IDF similarity."""
    chunks = [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)]
    if len(chunks) <= max_chunks:
        return "\n\n".join(chunks)
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        import numpy as np

        matrix = TfidfVectorizer(stop_words="english", max_features=12000, ngram_range=(1, 2)).fit_transform(chunks)
        centroid = np.asarray(matrix.mean(axis=0))
        scores = cosine_similarity(matrix, centroid).ravel()
        selected_indices = sorted(scores.argsort()[::-1][:max_chunks])
        return "\n\n[Selected source section]\n\n".join(chunks[index] for index in selected_indices)
    except Exception:
        # Still sample across the source rather than silently dropping its later sections.
        indexes = [round(i * (len(chunks) - 1) / (max_chunks - 1)) for i in range(max_chunks)]
        return "\n\n[Selected source section]\n\n".join(chunks[index] for index in indexes)


def analyze_document(text: str, title: str = "Untitled document") -> AnalysisResult:
    fallback = _fallback_analysis(text)
    if _provider_name() == "local":
        return fallback
    try:
        context = _select_analysis_chunks(text)
        raw = _call_llm(_analysis_prompt(context, title))
        return _normalise_llm_result(raw, fallback)
    except Exception as exc:
        logger.warning("LLM analysis failed; using local fallback: %s", exc)
        return fallback


def _relevant_context(text: str, question: str, limit: int = 16000) -> str:
    """Retrieve relevant source passages using word and character TF-IDF."""
    chunks = [text[i:i + 1800] for i in range(0, len(text), 1800) if text[i:i + 1800].strip()]
    if len(chunks) <= 1:
        return text[:limit]

    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        vectorizer = TfidfVectorizer(
            stop_words="english", max_features=10000, ngram_range=(1, 2), sublinear_tf=True
        )
        matrix = vectorizer.fit_transform(chunks + [question])
        scores = cosine_similarity(matrix[-1], matrix[:-1]).ravel()

        # Character n-grams are more tolerant of OCR noise and tokenisation differences.
        if not scores.size or float(scores.max()) <= 0:
            char_vectorizer = TfidfVectorizer(
                analyzer="char_wb", ngram_range=(2, 5), max_features=30000, sublinear_tf=True
            )
            char_matrix = char_vectorizer.fit_transform(chunks + [question])
            scores = cosine_similarity(char_matrix[-1], char_matrix[:-1]).ravel()

        order = scores.argsort()[::-1]
        selected: list[str] = []
        size = 0
        for index in order:
            chunk = chunks[int(index)]
            if size + len(chunk) > limit:
                continue
            selected.append(chunk)
            size += len(chunk)
            if size >= limit * 0.85:
                break
        return "\n\n[Relevant source excerpt]\n\n".join(selected) or text[:limit]
    except Exception:
        logger.exception("Document retrieval failed; using the beginning of the source")
        return text[:limit]


def _local_answer(text: str, question: str, analysis: dict[str, Any] | None = None) -> str:
    """Use saved analysis for common questions, then retrieve matching source sentences."""
    q = question.lower()
    analysis = analysis or {}
    summary = str(analysis.get("executive_summary") or "").strip()
    key_points = analysis.get("key_points") or []
    action_items = analysis.get("action_items") or []

    asks_overview = any(term in q for term in (
        "summary", "summarise", "summarize", "overview", "main point", "main idea",
        "key point", "key takeaway", "takeaway", "remember", "about this document",
        "what is this document", "what's this document", "explain this document"
    ))
    if asks_overview and (summary or key_points):
        parts = []
        if summary:
            parts.append("Executive summary:\n" + summary)
        if key_points:
            points = [item.get("text", "") if isinstance(item, dict) else str(item) for item in key_points]
            points = [point for point in points if point]
            if points:
                parts.append("Key points:\n" + "\n".join(f"{i + 1}. {point}" for i, point in enumerate(points)))
        return "\n\n".join(parts)

    asks_actions = any(term in q for term in ("action", "next step", "what should i do", "task", "todo", "to-do"))
    wants_dates = any(term in q for term in ("date", "deadline", "when is", "by when"))
    wants_numbers = any(term in q for term in ("number", "figure", "amount", "statistic", "how much", "how many"))
    wants_warnings = any(term in q for term in ("warning", "risk", "danger", "problem", "limitation"))
    if (asks_actions or wants_dates or wants_numbers or wants_warnings) and action_items:
        relevant = []
        wanted_types = set()
        if asks_actions:
            wanted_types.update({"date", "number", "warning", "task", "other"})
        if wants_dates:
            wanted_types.add("date")
        if wants_numbers:
            wanted_types.add("number")
        if wants_warnings:
            wanted_types.add("warning")
        for item in action_items:
            if isinstance(item, dict):
                item_type = str(item.get("type", "other")).lower()
                item_text = str(item.get("text", "")).strip()
                if item_text and item_type in wanted_types:
                    relevant.append(item_text)
            elif str(item).strip() and (asks_actions or not wanted_types):
                relevant.append(str(item).strip())
        if relevant:
            if asks_actions:
                heading = "Action items:"
            elif wants_dates and not (wants_numbers or wants_warnings):
                heading = "Important dates and deadlines:"
            elif wants_warnings and not (wants_dates or wants_numbers):
                heading = "Warnings and risks:"
            elif wants_numbers and not (wants_dates or wants_warnings):
                heading = "Important figures:"
            else:
                heading = "Relevant dates, figures and warnings:"
            return heading + "\n" + "\n".join(f"• {item}" for item in relevant[:12])

    sentences = _sentences(text)
    if not sentences:
        return "I couldn't extract readable sentences from this source. Try a clearer PDF or image."

    question_terms = set(_tokens(question))
    scored: list[tuple[float, str]] = []
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        vectorizer = TfidfVectorizer(
            analyzer="char_wb", ngram_range=(2, 5), max_features=40000, sublinear_tf=True
        )
        matrix = vectorizer.fit_transform(sentences + [question])
        similarities = cosine_similarity(matrix[-1], matrix[:-1]).ravel()
        for index, sentence in enumerate(sentences):
            terms = set(_tokens(sentence))
            overlap = len(question_terms & terms) / max(len(question_terms), 1)
            score = float(similarities[index]) + (overlap * 0.25)
            if score > 0.015:
                scored.append((score, sentence))
    except Exception:
        logger.exception("Local chat ranking failed; using token overlap")
        for sentence in sentences:
            terms = set(_tokens(sentence))
            overlap = len(question_terms & terms) / max(len(question_terms), 1)
            if overlap > 0:
                scored.append((overlap, sentence))

    if not scored:
        return (
            "I couldn't locate a passage that directly matches that question using the local search engine. "
            "Try a specific name, phrase, date, number, or heading from the document. "
            "For natural-language questions and paraphrased concepts, configure a Gemini or OpenAI API key."
        )

    best = [sentence for _, sentence in sorted(scored, key=lambda item: item[0], reverse=True)[:5]]
    return "Relevant passages from the document:\n\n" + "\n\n".join(best)


def answer_question(
    text: str,
    question: str,
    history: list[dict[str, str]] | None = None,
    analysis: dict[str, Any] | None = None,
) -> str:
    context = _relevant_context(text, question)
    history_text = "\n".join(f"{item['role']}: {item['content']}" for item in (history or [])[-6:])
    if _provider_name() != "local":
        prompt = f"""Answer the user's question using ONLY the source excerpts below.
If the answer is not explicitly supported by the excerpts, say: "I can't find that information in this document."
Do not use outside knowledge, assumptions, or fabricate quotations. Be direct and distinguish facts from uncertainty.

RECENT CHAT:
{history_text or '(none)'}

SOURCE EXCERPTS:
{context}

QUESTION:
{question}
"""
        try:
            provider = _provider_name()
            if provider == "openai":
                from openai import OpenAI
                client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), timeout=45.0, max_retries=1)
                response = client.chat.completions.create(
                    model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                    temperature=0.1,
                    messages=[{"role": "system", "content": "You answer questions grounded only in the supplied source."},
                              {"role": "user", "content": prompt}],
                )
                return (response.choices[0].message.content or "I couldn't generate an answer.").strip()
            from google import genai
            client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
            response = client.models.generate_content(
                model=os.getenv("GEMINI_MODEL", "gemini-2.0-flash"), contents=prompt
            )
            return (response.text or "I couldn't generate an answer.").strip()
        except Exception as exc:
            logger.warning("LLM chat failed; using local retrieval fallback: %s", exc)

    return _local_answer(text, question, analysis)
