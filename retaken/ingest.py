"""Turn whatever the user drops in into a deal the room can be built from.

A pitch deck is a PDF or a PPTX; a one-pager is a DOCX; a founder's notes are a
markdown file. All four are handled here with the standard library only, so
there is nothing to install before someone can try the product.
"""
from __future__ import annotations

import html
import io
import json
import re
import zipfile
import zlib

from . import llm

MAX_CHARS = 24000


# --------------------------------------------------------------------- files
def _pdf_strings(data):
    """Pull the text show operators out of one decompressed content stream."""
    token = re.compile(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>")
    for match in token.finditer(data):
        raw = match.group(0)
        if raw.startswith(b"("):
            body = raw[1:-1]
            body = (body.replace(b"\\n", b" ")
                        .replace(b"\\r", b" ")
                        .replace(b"\\t", b" ")
                        .replace(b"\\(", b"(")
                        .replace(b"\\)", b")")
                        .replace(b"\\\\", b"\\"))
            yield body.decode("latin-1", "ignore")
            continue
        digits = re.sub(rb"\s+", b"", raw[1:-1])
        if not digits or len(digits) % 2:
            continue
        try:
            blob = bytes.fromhex(digits.decode())
        except ValueError:
            continue
        if len(blob) > 1 and blob[0] == 0:
            yield blob.decode("utf-16-be", "ignore")
        else:
            yield blob.decode("latin-1", "ignore")


def pdf_text(blob):
    chunks = []
    for match in re.finditer(rb"stream(?:\r\n|\n|\r)(.*?)endstream", blob, re.S):
        raw = match.group(1)
        try:
            data = zlib.decompress(raw)
        except zlib.error:
            data = raw
        if b"BT" not in data and b"Tj" not in data and b"TJ" not in data:
            continue
        chunks.extend(_pdf_strings(data))
    text = " ".join(chunks)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()


def _office_text(blob, prefixes, tags):
    out = []
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names = [n for n in archive.namelist()
                 if any(n.startswith(p) for p in prefixes) and n.endswith(".xml")]
        names.sort(key=lambda n: [int(d) if d.isdigit() else d
                                  for d in re.split(r"(\d+)", n)])
        for name in names:
            xml = archive.read(name).decode("utf-8", "ignore")
            runs = []
            for tag in tags:
                runs.extend(re.findall(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), xml, re.S))
            if runs:
                out.append(" ".join(html.unescape(r).strip() for r in runs if r.strip()))
    return "\n\n".join(part for part in out if part.strip())


def _pptx_text(blob):
    slides = _office_text(blob, ("ppt/slides/slide",), ["a:t"])
    notes = _office_text(blob, ("ppt/notesSlides/notesSlide",), ["a:t"])
    return (slides + ("\n\nSpeaker notes:\n" + notes if notes else "")).strip()


def _docx_text(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8", "ignore")
    paragraphs = []
    for block in re.split(r"</w:p>", xml):
        runs = re.findall(r"<w:t[^>]*>(.*?)</w:t>", block, re.S)
        if runs:
            paragraphs.append(html.unescape("".join(runs)).strip())
    return "\n".join(p for p in paragraphs if p)


def text_from_bytes(filename, blob):
    """Extract readable text, or raise ValueError with something actionable."""
    name = (filename or "").lower()
    if name.endswith(".pdf") or blob[:5] == b"%PDF-":
        text = pdf_text(blob)
        kind = "pdf"
    elif name.endswith((".pptx", ".ppsx")):
        text, kind = _pptx_text(blob), "pptx"
    elif name.endswith(".docx"):
        text, kind = _docx_text(blob), "docx"
    elif name.endswith((".txt", ".md", ".markdown", ".csv", ".json", ".rtf")):
        text, kind = blob.decode("utf-8", "ignore"), "text"
    else:
        try:
            text, kind = blob.decode("utf-8"), "text"
        except UnicodeDecodeError:
            raise ValueError(
                "I can read PDF, PPTX, DOCX, TXT and MD. That file looks like "
                "something else — export it to PDF and drop it again.")

    text = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
    if len(text) < 40:
        raise ValueError(
            "I got %d characters out of that %s. If the deck is image-only, "
            "export it to PPTX or paste the key lines instead." % (len(text), kind))
    return {"text": text[:MAX_CHARS], "kind": kind, "chars": len(text)}


# --------------------------------------------------------------------- offer
PROMPT = """You read a sales deck or pitch notes and turn it into four fields
a buyer simulator needs.

Return JSON only, exactly these keys:
{{"product": str, "what": str, "price": str, "buyer": str, "claims": [str]}}

- product: the name of what is being sold. Short.
- what: one sentence, under 25 words, saying what it does for the buyer.
- price: the stated price with its unit ("$49 per coach per month"). If no price
  is stated, use "" — never invent one.
- buyer: who pays for it, in a phrase ("pitch coaches and accelerator leads").
- claims: up to five numbers or proof points the deck actually states. Quote
  them. Never add a number that is not in the text.

If the text is not a sales pitch at all, still return your best four fields.

TEXT:
-----
{text}
-----"""


def _heuristic(text, filename):
    lines = [ln.strip(" #*-•\t") for ln in text.splitlines()]
    lines = [ln for ln in lines if len(ln) > 2]
    product = (lines[0] if lines else "Untitled pitch")[:70]
    body = " ".join(lines[1:8])[:400]
    price_match = re.search(
        r"([$£€]\s?\d[\d,.]*)\s*(?:/|per\s+)?\s*(month|mo|year|yr|seat|user|coach|hour)?",
        text, re.I)
    return {
        "product": product,
        "what": body or "the product in the deck",
        "price": price_match.group(0).strip() if price_match else "",
        "buyer": "the person who signs off on this",
        "claims": [],
        "source": "heuristic",
    }


def _clean(value, default=""):
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return default
    return " ".join(value.split()).strip()[:400] or default


def offer_from_text(text, filename="deck", provider=None):
    """Model first, regex second. Never invents a price."""
    if llm.available(provider):
        try:
            raw = llm.complete(
                [{"role": "system", "content": "You extract structured deal data."},
                 {"role": "user", "content": PROMPT.format(text=text[:16000])}],
                provider)
            doc = llm.parse_json(raw, fallback=None)
            if isinstance(doc, dict):
                claims = [ _clean(c) for c in (doc.get("claims") or []) if _clean(c)][:5]
                return {
                    "product": _clean(doc.get("product"), "Untitled pitch"),
                    "what": _clean(doc.get("what"), "what the deck describes"),
                    "price": _clean(doc.get("price")),
                    "buyer": _clean(doc.get("buyer"), "the person who signs off"),
                    "claims": claims,
                    "source": "model",
                }
        except Exception:
            pass  # a model outage must not lose the user's upload
    return _heuristic(text, filename)


def offer_from_json(payload):
    """What the form posts. Same shape, whatever the front end sends."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            payload = {"product": payload}
    claims = payload.get("claims")
    if claims is None:
        claims = payload.get("proof")
    claims = claims or []
    if isinstance(claims, str):
        claims = [c.strip() for c in claims.splitlines() if c.strip()]
    mode = _clean(payload.get("mode"), "pitch").lower()
    if mode not in ("pitch", "interview"):
        mode = "pitch"
    company = _clean(payload.get("company"), "")
    product = _clean(payload.get("product"), "") or company or "Untitled pitch"
    if not company:
        company = product
    out = {
        "mode": mode,
        "company": company,
        "target_person": _clean(payload.get("target_person"), ""),
        "product": product,
        "what": _clean(payload.get("what"), ""),
        "price": _clean(payload.get("price"), ""),
        "buyer": _clean(payload.get("buyer"),
                        "hiring panel" if mode == "interview" else "the person who signs off"),
        "claims": [_clean(c) for c in claims if _clean(c)][:5],
        "notes": (payload.get("notes") or "")[:MAX_CHARS],
    }
    if payload.get("ask"):
        out["ask"] = _clean(payload.get("ask"), "")
    return out
