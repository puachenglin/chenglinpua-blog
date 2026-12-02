#!/usr/bin/env python3
"""
Chenglin's Thoughts — Firestore Sync, Auto-Translation & Static SEO Builder
===========================================================================
Zero external dependencies (Python 3.9+ standard library only).

What this script does:
1. Fetches every document from Firestore collection "blog post" (paginated).
2. Auto-detects each article's language (English vs Chinese).
3. Translates new or updated articles (EN <-> ZH) using your configured LLM API
   (OpenAI-compatible / Alibaba DashScope / Paratera / DeepSeek / OpenAI /
   Google Gemini / Anthropic Claude) and caches results in data/translations.json.
4. Pre-renders static, 100% Google-crawlable Warm Literary Journal HTML pages:
   - index.html
   - posts/<id>/index.html        (original language + translation side panel)
   - posts/<id>/<alt>/index.html  (translated language + original side panel)
5. Generates sitemap.xml (with hreflang & image tags), feed.xml, llms.txt,
   robots.txt, and data/posts-index.json.

Usage:
  python tools/sync_blog.py                  # Full sync + translate + build
  python tools/sync_blog.py --skip-translate # Rebuild HTML/SEO from cache only
  python tools/sync_blog.py --only <postId>  # Translate only one post ID (still rebuilds site)
  python tools/sync_blog.py --force-translate
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.utils import format_datetime
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
POSTS_DIR = ROOT / "posts"
TRANSLATIONS_PATH = DATA_DIR / "translations.json"
POSTS_INDEX_PATH = DATA_DIR / "posts-index.json"

FIREBASE_PROJECT_ID = "chenglin-pua-blog"
FIRESTORE_COLLECTION = "blog post"
DEFAULT_SITE_URL = "https://puachenglin.github.io/chenglinpua-blog"
PORTFOLIO_URL = "https://puachenglin.github.io/chenglinpua/"
GOOGLE_VERIFICATION_META = "OEK-KS9XBUCfptdbMEoN1zLP1DVzJAmG7GrEJr6MZkc"

DEFAULT_PINNED_IDS = [
    "Dvtvk9lQtspj79z4hLZB",
    "YgcPIkqjudw5aVHjUKqq",
    "bZlE4hKvfn3xiGHPxuVW",
]

SOCIAL_LINKS = [
    ("Portfolio", PORTFOLIO_URL),
    ("Google Scholar", "https://scholar.google.com/citations?user=OSv_Bm4AAAAJ&hl=en"),
    ("ResearchGate", "https://www.researchgate.net/profile/Pua-Chenglin/"),
    ("LinkedIn", "https://www.linkedin.com/in/leonard-pua-cheng-lin-38139418b/"),
    ("YouTube", "https://www.youtube.com/@AtomiMuseum/"),
    ("BiliBili", "https://space.bilibili.com/3493105227533275/"),
    ("GitHub", "https://github.com/puachenglin"),
]

GOOGLE_FONTS_HTML = (
    '  <link rel="preconnect" href="https://fonts.googleapis.com">\n'
    '  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
    '  <link href="https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;0,6..72,600;1,6..72,400&family=Noto+Serif+SC:wght@400;600;700&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">'
)

ANTI_FLASH_SCRIPT = (
    '<script>(function(){try{var t=localStorage.getItem("blog-theme");'
    'var m=(t==="dark"||t==="night")?"dark":((t==="light"||t==="paper"||t==="sepia")?"light":'
    '(window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"));'
    'document.documentElement.setAttribute("data-theme",m);'
    'var s=parseFloat(localStorage.getItem("blog-font-scale"));'
    'if(!isNaN(s)&&s>=0.88&&s<=1.24)document.documentElement.style.setProperty("--reader-scale",String(s));'
    '}catch(e){}})();</script>'
)


# ---------------------------------------------------------------------------
# 1. Environment & Utilities
# ---------------------------------------------------------------------------

def load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def esc_xml(value: Any) -> str:
    return (
        str(value or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def json_ld_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, indent=2).replace("</", "<\\/")
    return f'<script type="application/ld+json">\n{raw}\n  </script>'


def strip_markdown(text: str) -> str:
    s = str(text or "")
    s = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"[`*_>#~]", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def truncate_text(text: str, max_len: int = 180) -> str:
    clean = strip_markdown(text)
    if len(clean) <= max_len:
        return clean
    cut = clean[:max_len].rsplit(" ", 1)[0] if " " in clean[:max_len] else clean[:max_len]
    return cut.rstrip(" ,;:-") + "…"


def detect_language(title: str, content: str) -> str:
    sample = f"{title}\n{content}"
    cjk_count = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", sample))
    latin_words = len(re.findall(r"[A-Za-z]{2,}", sample))
    if cjk_count >= 25 and (latin_words == 0 or cjk_count / (cjk_count + latin_words) >= 0.25):
        return "zh"
    return "en"


def lang_html_code(lang: str, chinese_variant: str = "zh-Hans") -> str:
    return chinese_variant if lang == "zh" else "en"


def lang_display_name(lang: str, chinese_variant: str = "zh-Hans") -> str:
    if lang == "zh":
        return "繁體中文" if chinese_variant == "zh-Hant" else "简体中文"
    return "English"


def estimate_reading_minutes(content: str, lang: str) -> tuple[int, int]:
    clean = strip_markdown(content)
    if lang == "zh":
        count = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", clean))
        minutes = max(1, round(count / 380))
        return minutes, count
    words = len(re.findall(r"\S+", clean))
    minutes = max(1, round(words / 220))
    return minutes, words


def write_utf8(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def publication_label(url: str) -> str:
    if not url:
        return ""
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if "zaobao.com" in host or "zaochenbao.com" in host:
        return "Lianhe Zaobao"
    if "enanyang.my" in host:
        return "Nanyang Siang Pau"
    if "trade.gov.tw" in host:
        return "Taiwan Bureau of Foreign Trade"
    if "sinchew.com" in host:
        return "Sin Chew Daily"
    return host or "External Publication"


def parse_iso_date(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(timezone.utc)
    s = str(raw).strip().replace("Z", "+00:00")
    # Normalize fractional seconds to 6 digits for Python 3.7 fromisoformat compatibility
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(.*)$", s)
    if m:
        frac = m.group(2)
        if frac:
            frac = (frac[:6]).ljust(6, "0")
            s = f"{m.group(1)}.{frac}{m.group(3)}"
        else:
            s = f"{m.group(1)}{m.group(3)}"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return datetime.now(timezone.utc)


def format_date_human(dt: datetime, lang: str = "en") -> str:
    if lang == "zh":
        return f"{dt.year}年{dt.month}月{dt.day}日"
    return f"{dt.strftime('%B')} {dt.day}, {dt.year}"


def format_date_short(dt: datetime) -> str:
    return f"{dt.strftime('%b')} {dt.day}, {dt.year}"


def resolve_image_url(raw: str, site_url: str) -> str:
    raw = str(raw or "").strip()
    if not raw:
        return ""
    if re.match(r"^(https?:|data:|blob:)", raw, re.I):
        return raw
    if raw.startswith("gs://"):
        without = raw[5:]
        if "/" in without:
            bucket, obj = without.split("/", 1)
            return f"https://firebasestorage.googleapis.com/v0/b/{bucket}/o/{quote(obj, safe='')}?alt=media"
    return f"{site_url.rstrip('/')}/{raw.lstrip('/')}"


def extract_cover_and_images(fields: dict[str, Any], content: str, site_url: str) -> tuple[str, list[str]]:
    all_imgs: list[str] = []
    cover = ""
    candidate_keys = [
        "coverImageUrl", "coverimageUrl", "cover_image_url",
        "coverImage", "coverUrl", "imageUrl", "image",
        "thumbnailUrl", "photoUrl", "imagePath", "coverImagePath",
    ]
    lower_map = {k.lower(): v for k, v in fields.items()}
    for k in candidate_keys:
        val = fields.get(k) or lower_map.get(k.lower())
        if isinstance(val, str) and val.strip():
            cover = resolve_image_url(val.strip(), site_url)
            break

    for m in re.finditer(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", content or ""):
        url = resolve_image_url(m.group(1).strip(), site_url)
        if url and url not in all_imgs:
            all_imgs.append(url)

    if not cover and all_imgs:
        cover = all_imgs[0]
    if cover and cover not in all_imgs:
        all_imgs.insert(0, cover)
    return cover, all_imgs


# ---------------------------------------------------------------------------
# 2. Firestore REST Client
# ---------------------------------------------------------------------------

def decode_firestore_value(val: dict[str, Any]) -> Any:
    if not isinstance(val, dict):
        return None
    if "stringValue" in val:
        return val["stringValue"]
    if "integerValue" in val:
        return int(val["integerValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "booleanValue" in val:
        return bool(val["booleanValue"])
    if "timestampValue" in val:
        return val["timestampValue"]
    if "arrayValue" in val:
        return [decode_firestore_value(x) for x in val["arrayValue"].get("values", [])]
    if "mapValue" in val:
        return {k: decode_firestore_value(v) for k, v in val["mapValue"].get("fields", {}).items()}
    return None


def fetch_firestore_posts(site_url: str) -> list[dict[str, Any]]:
    base = (
        f"https://firestore.googleapis.com/v1/projects/{FIREBASE_PROJECT_ID}"
        f"/databases/(default)/documents/{quote(FIRESTORE_COLLECTION)}"
    )
    raw_docs: list[dict[str, Any]] = []
    page_token = ""

    while True:
        url = f"{base}?pageSize=100" + (f"&pageToken={quote(page_token)}" if page_token else "")
        req = Request(url, headers={"Accept": "application/json", "User-Agent": "chenglinpua-blog-sync/1.0"})
        with urlopen(req, timeout=25) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        raw_docs.extend(payload.get("documents", []))
        page_token = payload.get("nextPageToken", "")
        if not page_token:
            break

    posts: list[dict[str, Any]] = []
    for doc in raw_docs:
        doc_id = doc["name"].rsplit("/", 1)[-1]
        fields = {k: decode_firestore_value(v) for k, v in doc.get("fields", {}).items()}
        title = str(fields.get("title") or "Untitled Essay").strip()
        content = str(fields.get("content") or "").replace("\r\n", "\n").strip()
        description = str(fields.get("description") or "").strip() or truncate_text(content, 190)
        publish_dt = parse_iso_date(fields.get("publishDate") or doc.get("createTime"))
        modified_raw = fields.get("updatedAt") or fields.get("modifiedDate") or doc.get("updateTime")
        modified_dt = parse_iso_date(modified_raw) if modified_raw else publish_dt
        if modified_dt < publish_dt:
            modified_dt = publish_dt

        manual_lang = str(fields.get("lang") or "").strip().lower()
        source_lang = manual_lang if manual_lang in ("en", "zh") else detect_language(title, content)
        target_lang = "en" if source_lang == "zh" else "zh"

        cover_url, image_urls = extract_cover_and_images(fields, content, site_url)
        newspaper_url = str(fields.get("newspaperUrl") or "").strip()

        # Check optional manual translation fields in Firestore
        manual_tr = None
        if target_lang == "zh" and fields.get("content_zh"):
            manual_tr = {
                "title": str(fields.get("title_zh") or title).strip(),
                "description": str(fields.get("description_zh") or truncate_text(str(fields["content_zh"]), 160)).strip(),
                "content": str(fields["content_zh"]).replace("\r\n", "\n").strip(),
                "source": "manual",
                "model": "Author",
            }
        elif target_lang == "en" and fields.get("content_en"):
            manual_tr = {
                "title": str(fields.get("title_en") or title).strip(),
                "description": str(fields.get("description_en") or truncate_text(str(fields["content_en"]), 190)).strip(),
                "content": str(fields["content_en"]).replace("\r\n", "\n").strip(),
                "source": "manual",
                "model": "Author",
            }

        posts.append({
            "id": doc_id,
            "title": title,
            "description": description,
            "content": content,
            "publish_dt": publish_dt,
            "modified_dt": modified_dt,
            "publish_iso": publish_dt.isoformat(),
            "modified_iso": modified_dt.isoformat(),
            "newspaper_url": newspaper_url,
            "publication_name": publication_label(newspaper_url),
            "cover_url": cover_url,
            "image_urls": image_urls,
            "pinned": bool(fields.get("pinned")) or (doc_id in DEFAULT_PINNED_IDS),
            "source_lang": source_lang,
            "target_lang": target_lang,
            "manual_translation": manual_tr,
        })

    posts.sort(key=lambda p: p["publish_dt"], reverse=True)
    return posts


# ---------------------------------------------------------------------------
# 3. LLM Auto-Translation Engine (Cached by SHA-256 Content Hash)
# ---------------------------------------------------------------------------

def content_hash(post: dict[str, Any], chinese_variant: str) -> str:
    h = hashlib.sha256()
    parts = [
        post["source_lang"],
        post["target_lang"],
        chinese_variant,
        post["title"],
        post["description"],
        post["content"],
    ]
    h.update("\n\x1f\n".join(parts).encode("utf-8"))
    return h.hexdigest()[:24]


def extract_json_object(raw_text: str) -> dict[str, Any]:
    s = raw_text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        start = s.find("{")
        end = s.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(s[start : end + 1])
        raise


def split_markdown_chunks(content: str, max_chars: int = 8000) -> list[str]:
    if len(content) <= max_chars:
        return [content]
    blocks = re.split(r"\n\s*\n", content)
    chunks: list[str] = []
    buf: list[str] = []
    cur_len = 0
    for block in blocks:
        if buf and cur_len + len(block) + 2 > max_chars:
            chunks.append("\n\n".join(buf))
            buf = [block]
            cur_len = len(block)
        else:
            buf.append(block)
            cur_len += len(block) + 2
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


def call_llm_raw(system_prompt: str, user_prompt: str, cfg: dict[str, str]) -> str:
    provider = cfg["provider"].lower()
    api_key = cfg["api_key"]
    model = cfg["model"]
    base_url = cfg["base_url"].rstrip("/")

    if provider == "gemini":
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model)}:generateContent?key={quote(api_key)}"
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.25},
        }
        req = Request(
            endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["candidates"][0]["content"]["parts"][0]["text"]

    if provider == "anthropic":
        endpoint = f"{base_url or 'https://api.anthropic.com'}/v1/messages"
        body = {
            "model": model,
            "max_tokens": 8192,
            "temperature": 0.25,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        req = Request(
            endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        with urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")

    # Default: OpenAI-compatible (Alibaba DashScope, Paratera, DeepSeek, OpenAI, OpenRouter)
    endpoint = f"{base_url}/chat/completions"
    body = {
        "model": model,
        "temperature": 0.25,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if "dashscope.aliyuncs.com" in base_url:
        body["enable_thinking"] = False

    req = Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "chenglinpua-blog-sync/1.0",
        },
        method="POST",
    )
    with urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def translate_post_via_llm(post: dict[str, Any], cfg: dict[str, str], chinese_variant: str) -> dict[str, Any]:
    src = post["source_lang"]
    tgt = post["target_lang"]
    target_desc = (
        "Traditional Chinese (繁體中文), natural literary essay prose"
        if (tgt == "zh" and chinese_variant == "zh-Hant")
        else ("Simplified Chinese (简体中文), natural literary & journalistic essay prose (like Lianhe Zaobao / FT Chinese)" if tgt == "zh" else "natural, idiomatic, publication-grade English essay prose (like Aeon / The Economist)")
    )
    source_desc = "Chinese" if src == "zh" else "English"

    system_prompt = (
        "You are an accomplished bilingual literary and journalistic translator specializing in essays on "
        "science, artificial intelligence, semiconductors, geopolitics, and society.\n"
        f"Translate faithfully from {source_desc} into {target_desc}.\n"
        "STRICT RULES:\n"
        "1. Preserve every paragraph break, section heading, standalone subtitle line, list item, and blockquote 1-to-1.\n"
        "2. Preserve any Markdown image syntax ![...](https://...) and external URLs verbatim without altering the URL.\n"
        "3. Do NOT summarize, omit, or add commentary. Translate the complete text accurately with refined literary flow.\n"
        "4. Pure target-language fluency: when translating into Chinese, NEVER leave stray common English words (verbs, adjectives, or common nouns) untranslated inside Chinese prose; retain English only for proper names, titles, or standard acronyms (e.g., AI, AGI, PTSD, GDP, TSMC, xAI).\n"
        '5. Return ONLY a single valid JSON object with keys "title", "description", and "content" (no markdown code fences).'
    )

    chunks = split_markdown_chunks(post["content"], max_chars=8500)
    translated_title = ""
    translated_desc = ""
    translated_chunks: list[str] = []

    for idx, chunk in enumerate(chunks):
        payload = {
            "title": post["title"] if idx == 0 else "",
            "description": post["description"] if idx == 0 else "",
            "content": chunk,
        }
        user_prompt = json.dumps(payload, ensure_ascii=False)

        last_err: Exception | None = None
        for attempt in range(2):
            try:
                raw = call_llm_raw(system_prompt, user_prompt, cfg)
                parsed = extract_json_object(raw)
                t_content = str(parsed.get("content") or "").strip()
                if not t_content or len(t_content) < max(40, int(len(chunk) * 0.14)):
                    raise ValueError(f"Translated chunk looks truncated ({len(t_content)} chars for {len(chunk)} source chars)")
                if idx == 0:
                    translated_title = str(parsed.get("title") or "").strip()
                    translated_desc = str(parsed.get("description") or "").strip()
                    if not translated_title:
                        raise ValueError("Missing translated title")
                translated_chunks.append(t_content)
                last_err = None
                break
            except Exception as err:
                last_err = err
                if attempt == 0:
                    time.sleep(2)
        if last_err is not None:
            raise last_err

    final_content = "\n\n".join(translated_chunks)
    if not translated_desc:
        translated_desc = truncate_text(final_content, 160 if tgt == "zh" else 190)

    return {
        "source_lang": src,
        "target_lang": tgt,
        "chinese_variant": chinese_variant if tgt == "zh" else "",
        "source_hash": content_hash(post, chinese_variant),
        "title": translated_title,
        "description": translated_desc,
        "content": final_content,
        "source": "llm",
        "model": cfg["model"],
        "translated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# 4. Markdown Renderer (Matches assets/blog.js 1-to-1)
# ---------------------------------------------------------------------------

def is_standalone_heading_line(line: str) -> bool:
    t = line.strip()
    if not t or len(t) > 96:
        return False
    if re.match(r"^(![\[#]|[-*+]\s|\d+\.\s|>\s|```)", t):
        return False
    if re.search(r"[.?!。？！;；,，:：]$", t):
        return False
    if re.search(r"[\u4e00-\u9fff]", t):
        return 2 <= len(t) <= 30
    words = t.split()
    return 2 <= len(words) <= 11


def render_inline_md(text: str) -> str:
    out = esc(text)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(
        r"!\[([^\]]*)\]\((https?://[^)\s]+)\)",
        r'<img src="\2" alt="\1" loading="lazy">',
        out,
    )
    out = re.sub(
        r"\[([^\]]*)\]\((https?://(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{6,})[^)]*)\)",
        r'<div class="video-embed"><iframe src="https://www.youtube.com/embed/\3" title="\1" allowfullscreen loading="lazy"></iframe></div>',
        out,
    )
    out = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        r'<a href="\2" target="_blank" rel="noopener noreferrer">\1</a>',
        out,
    )
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"__([^_]+)__", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", out)
    return out


def render_markdown(raw_content: str, lang: str, site_url: str, dedupe_cover_url: str = "") -> tuple[str, list[dict[str, Any]]]:
    normalized = str(raw_content or "").replace("\r\n", "\n").strip()
    if not normalized:
        return "<p>No article content is available yet.</p>", []

    raw_blocks = re.split(r"\n\s*\n", normalized)
    blocks: list[str] = []
    for raw_block in raw_blocks:
        lines = [l.strip() for l in raw_block.split("\n") if l.strip()]
        if not lines:
            continue
        buf: list[str] = []

        def flush() -> None:
            if buf:
                blocks.append("\n".join(buf))
                buf.clear()

        for i, line in enumerate(lines):
            is_img = bool(re.match(r"^!\[[^\]]*\]\([^)]+\)$", line))
            is_hash_h = bool(re.match(r"^#{1,4}\s+", line))
            is_bold_h = bool(re.match(r"^\*\*[^*]+\*\*$", line)) and len(line) < 100
            is_plain_subhead = (
                len(lines) > 1
                and i < len(lines) - 1
                and is_standalone_heading_line(line)
                and len(lines[i + 1]) > len(line)
            )
            if is_img or is_hash_h or is_bold_h or is_plain_subhead:
                flush()
                blocks.append(line)
            else:
                buf.append(line)
        flush()

    html_parts: list[str] = []
    headings: list[dict[str, Any]] = []
    dropcap_applied = False
    first_block = True

    for block in blocks:
        trimmed = block.strip()
        if not trimmed:
            continue

        img_m = re.match(r'^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)$', trimmed)
        if img_m:
            alt = img_m.group(1).strip()
            img_url = resolve_image_url(img_m.group(2).strip(), site_url)
            caption = (img_m.group(3) or alt).strip()
            if first_block and dedupe_cover_url and img_url == dedupe_cover_url:
                first_block = False
                continue
            first_block = False
            cap_html = f"<figcaption>{esc(caption)}</figcaption>" if caption else ""
            html_parts.append(
                f'<figure><img src="{esc(img_url)}" alt="{esc(alt or "Article illustration")}" loading="lazy">{cap_html}</figure>'
            )
            continue
        first_block = False

        if re.match(r"^([-*_])\1{2,}$", trimmed):
            html_parts.append("<hr>")
            continue

        h_m = re.match(r"^(#{1,4})\s+(.+)$", trimmed)
        if h_m:
            level = min(3, max(2, len(h_m.group(1))))
            text = h_m.group(2).strip()
            hid = f"sec-{len(headings) + 1}"
            headings.append({"id": hid, "text": text, "level": level})
            html_parts.append(f'<h{level} id="{hid}">{render_inline_md(text)}</h{level}>')
            continue

        bold_m = re.match(r"^\*\*([^*]+)\*\*$", trimmed)
        if bold_m and len(bold_m.group(1).strip()) < 96 and not re.search(r"[.?!。？！]$", bold_m.group(1).strip()):
            text = bold_m.group(1).strip()
            hid = f"sec-{len(headings) + 1}"
            headings.append({"id": hid, "text": text, "level": 2})
            html_parts.append(f'<h2 id="{hid}">{esc(text)}</h2>')
            continue

        if "\n" not in trimmed and is_standalone_heading_line(trimmed):
            hid = f"sec-{len(headings) + 1}"
            headings.append({"id": hid, "text": trimmed, "level": 2})
            html_parts.append(f'<h2 id="{hid}">{render_inline_md(trimmed)}</h2>')
            continue

        split_lines = trimmed.split("\n")
        if all(l.startswith(">") for l in split_lines):
            q = "<br>".join(render_inline_md(re.sub(r"^>\s?", "", l)) for l in split_lines)
            html_parts.append(f"<blockquote><p>{q}</p></blockquote>")
            continue

        if all(re.match(r"^[-*+]\s+", l) for l in split_lines):
            ul_re = re.compile(r"^[-*+]\s+")
            items = "".join(f"<li>{render_inline_md(ul_re.sub('', l))}</li>" for l in split_lines)
            html_parts.append(f"<ul>{items}</ul>")
            continue

        if all(re.match(r"^\d+\.\s+", l) for l in split_lines):
            ol_re = re.compile(r"^\d+\.\s+")
            items = "".join(f"<li>{render_inline_md(ol_re.sub('', l))}</li>" for l in split_lines)
            html_parts.append(f"<ol>{items}</ol>")
            continue

        para_html = "<br>".join(render_inline_md(l) for l in split_lines)
        plain_start = re.sub(r'^["\'“‘(\[]+', "", trimmed)
        can_dropcap = (not dropcap_applied) and lang == "en" and bool(re.match(r"^[A-Za-z]", plain_start)) and len(trimmed) > 90
        if can_dropcap:
            dropcap_applied = True
            html_parts.append(f'<p class="has-dropcap">{para_html}</p>')
        else:
            html_parts.append(f"<p>{para_html}</p>")

    return "\n".join(html_parts), headings


# ---------------------------------------------------------------------------
# 5. HTML Templates (Warm Literary Journal)
# ---------------------------------------------------------------------------

SUN_ICON_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<circle cx="12" cy="12" r="4"/>'
    '<path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41"/>'
    '</svg>'
)

MOON_ICON_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>'
    '</svg>'
)

THEME_SWITCH_HTML = (
    '<div class="theme-switch" role="group" aria-label="Color theme">\n'
    f'          <button type="button" data-set-theme="light" aria-pressed="true" title="Light mode">{SUN_ICON_SVG}<span class="theme-label">Light</span></button>\n'
    f'          <button type="button" data-set-theme="dark" aria-pressed="false" title="Dark mode">{MOON_ICON_SVG}<span class="theme-label">Dark</span></button>\n'
    '        </div>'
)

PANEL_ICON_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<rect x="3" y="4" width="18" height="16" rx="2"/>'
    '<line x1="12" y1="4" x2="12" y2="20"/>'
    '</svg>'
)

SEARCH_ICON_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<circle cx="11" cy="11" r="7"/>'
    '<path d="m20 20-3.5-3.5"/>'
    '</svg>'
)


def render_footer(root_prefix: str) -> str:
    links_html = "\n          ".join(
        f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(name)} &#8599;</a>'
        for name, url in SOCIAL_LINKS
    )
    return f"""  <footer class="site-footer">
    <div class="container">
      <div class="footer-minimal">
        <span>&copy; <span id="current-year">{datetime.now().year}</span> Chenglin Pua &middot; <a href="{root_prefix}about/" style="color:inherit;">About</a></span>
        <div class="footer-links">
          {links_html}
        </div>
      </div>
    </div>
  </footer>"""


def render_about_html(posts: list[dict[str, Any]], site_url: str) -> str:
    canonical = f"{site_url}/about/"
    og_image = f"{site_url}/photo/fallback-cover.svg"
    latest_date = format_date_short(posts[0]["publish_dt"]) if posts else format_date_short(datetime.now(timezone.utc))
    latest_date_zh = format_date_human(posts[0]["publish_dt"], "zh") if posts else format_date_human(datetime.now(timezone.utc), "zh")

    profile_cards = "\n          ".join(
        f'<a class="about-link-card" href="{esc(url)}" target="_blank" rel="noopener noreferrer"><span>{esc(name)}</span><span>&#8599;</span></a>'
        for name, url in SOCIAL_LINKS
    )

    schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Person",
                "@id": f"{PORTFOLIO_URL}#chenglin-pua",
                "name": "Chenglin Pua",
                "alternateName": ["Pua Chenglin", "潘政麟"],
                "url": PORTFOLIO_URL,
                "jobTitle": "PhD Candidate in Materials Science",
                "affiliation": {"@type": "CollegeOrUniversity", "name": "Tsinghua University"},
                "sameAs": [url for _, url in SOCIAL_LINKS if url != PORTFOLIO_URL],
            },
            {
                "@type": "AboutPage",
                "@id": f"{canonical}#page",
                "url": canonical,
                "name": "About | Chenglin’s Thoughts",
                "description": "About Chenglin Pua (潘政麟) and this personal blog on science, artificial intelligence, semiconductors, and society.",
                "mainEntity": {"@id": f"{PORTFOLIO_URL}#chenglin-pua"},
            },
        ],
    }

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="light" data-root-prefix="../">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>About | Chenglin’s Thoughts</title>
  <meta name="description" content="About Chenglin Pua (潘政麟) — Materials Science PhD candidate at Tsinghua University — and his personal blog on science, AI, semiconductors, and society.">
  <meta name="author" content="Chenglin Pua">
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1">
  <meta name="google-site-verification" content="{GOOGLE_VERIFICATION_META}">
  <meta name="theme-color" content="#f8fafc">
  <link rel="canonical" href="{esc(canonical)}">
  <link rel="sitemap" type="application/xml" href="{esc(site_url)}/sitemap.xml">
  <link rel="icon" type="image/svg+xml" href="../assets/favicon.svg">
{GOOGLE_FONTS_HTML}
  {ANTI_FLASH_SCRIPT}
  <link rel="stylesheet" href="../assets/blog.css">

  <meta property="og:type" content="profile">
  <meta property="og:site_name" content="Chenglin’s Thoughts">
  <meta property="og:title" content="About | Chenglin’s Thoughts">
  <meta property="og:description" content="About Chenglin Pua and this personal blog on science, artificial intelligence, semiconductors, and society.">
  <meta property="og:url" content="{esc(canonical)}">
  <meta property="og:image" content="{esc(og_image)}">
  {json_ld_script(schema)}
  <script src="../assets/blog.js" defer></script>
</head>
<body data-page="about">
  <a class="skip-link" href="#main">Skip to content</a>
  <div class="journal-rule" aria-hidden="true"></div>

  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="../index.html">
        <span class="brand-seal" aria-hidden="true">CP</span>
        <span class="brand-text">
          <span class="brand-title">Chenglin’s Thoughts</span>
        </span>
      </a>

      <nav class="site-nav" aria-label="Primary navigation">
        <a href="../index.html">Essays</a>
        <a href="./" aria-current="page">About</a>
        <a href="{esc(PORTFOLIO_URL)}" target="_blank" rel="noopener noreferrer">Portfolio &#8599;</a>
      </nav>

      <div class="header-actions">
        {THEME_SWITCH_HTML}
      </div>
    </div>
  </header>

  <main id="main" class="about-shell">
    <div class="about-container">
      <header class="about-header">
        <div>
          <h1 data-i18n-en>About</h1>
          <h1 data-i18n-zh>关于本站</h1>
        </div>
        <div class="lang-segment" role="group" aria-label="Language">
          <button type="button" class="is-active" data-browse-btn="en" aria-pressed="true">English</button>
          <button type="button" data-browse-btn="zh" aria-pressed="false">中文</button>
        </div>
      </header>

      <section class="about-section">
        <h2 data-i18n-en>Chenglin Pua (潘政麟)</h2>
        <h2 data-i18n-zh>潘政麟（Chenglin Pua）</h2>
        <p data-i18n-en>
          I am a Malaysian PhD candidate in Materials Science at Tsinghua University, where my research centers on electron microscopy and atomic-resolution electron ptychography. Outside the lab, I enjoy writing long-form essays and public commentary exploring how emerging technologies reshape industry, geopolitics, and everyday human life.
        </p>
        <p data-i18n-zh>
          我是一名来自马来西亚、现就读于清华大学材料科学与工程系的博士研究生，主要从事电子显微学与原子分辨率电子叠层成像（Electron Ptychography）研究。在科研之外，我喜欢撰写长篇随笔与时事评论，思考前沿科技如何重塑产业格局、地缘政治与当代人的日常生活。
        </p>
        <p data-i18n-en>
          Several essays collected here first appeared in publications such as <em>Lianhe Zaobao</em> and other regional outlets. For my academic research, publications, and photography, visit my <a href="{esc(PORTFOLIO_URL)}" target="_blank" rel="noopener noreferrer">main portfolio &#8599;</a>.
        </p>
        <p data-i18n-zh>
          本站收录的部分评论文章曾发表于《联合早报》等媒体。如果想了解我的科研工作、学术论文与摄影作品，欢迎访问我的<a href="{esc(PORTFOLIO_URL)}" target="_blank" rel="noopener noreferrer">个人主页 &#8599;</a>。
        </p>
      </section>

      <section class="about-section">
        <h2 data-i18n-en>Reading &amp; Languages</h2>
        <h2 data-i18n-zh>阅读与双语对照</h2>
        <p data-i18n-en>
          Every essay on this blog is available in both English and Chinese. On any article page, click the language button in the top bar (or press <code>Alt+T</code> on desktop) to open the collapsible side-by-side translation panel, drag the center divider to adjust reading width, or switch directly to full-page English or Chinese.
        </p>
        <p data-i18n-zh>
          本站的每一篇文章均提供中文与英文版本。在任意文章页面，点击顶部语言按钮（桌面端也可按 <code>Alt+T</code>）即可展开可拖拽宽度的侧边对照阅读栏，支持同步滚动，也可以随时一键切换整页中文或英文阅读。
        </p>
        <div class="about-stats">
          <div class="about-stat-card">
            <span class="about-stat-value">{len(posts)}</span>
            <span class="about-stat-label" data-i18n-en>Published Essays</span>
            <span class="about-stat-label" data-i18n-zh>已发表文章</span>
          </div>
          <div class="about-stat-card">
            <span class="about-stat-value" data-i18n-en>{esc(latest_date)}</span>
            <span class="about-stat-value" data-i18n-zh>{esc(latest_date_zh)}</span>
            <span class="about-stat-label" data-i18n-en>Latest Update</span>
            <span class="about-stat-label" data-i18n-zh>最近更新</span>
          </div>
          <div class="about-stat-card">
            <span class="about-stat-value" data-i18n-en>Science &amp; Society</span>
            <span class="about-stat-value" data-i18n-zh>科技与社会</span>
            <span class="about-stat-label" data-i18n-en>AI · Semiconductors · Policy</span>
            <span class="about-stat-label" data-i18n-zh>人工智能 · 半导体 · 公共议题</span>
          </div>
        </div>
      </section>

      <section class="about-section">
        <h2 data-i18n-en>Elsewhere</h2>
        <h2 data-i18n-zh>其他平台</h2>
        <div class="about-links-grid">
          {profile_cards}
        </div>
      </section>
    </div>
  </main>

{render_footer("../")}
</body>
</html>
"""


def render_index_html(posts: list[dict[str, Any]], translations: dict[str, Any], site_url: str, chinese_variant: str) -> str:
    canonical = f"{site_url}/"
    og_image = f"{site_url}/photo/fallback-cover.svg"
    latest_date = format_date_short(posts[0]["publish_dt"]) if posts else format_date_short(datetime.now(timezone.utc))
    bilingual_count = sum(1 for p in posts if p["id"] in translations and translations[p["id"]].get("content"))

    # Helper to get EN & ZH views for any post
    def bilingual_meta(p: dict[str, Any]) -> dict[str, Any]:
        tr = translations.get(p["id"])
        has_tr = bool(tr and tr.get("content"))
        if p["source_lang"] == "en":
            en_title, en_desc, en_href = p["title"], p["description"], f"./posts/{quote(p['id'])}/"
            zh_title = tr["title"] if has_tr else p["title"]
            zh_desc = tr["description"] if has_tr else p["description"]
            zh_href = f"./posts/{quote(p['id'])}/zh/" if has_tr else en_href
        else:
            zh_title, zh_desc, zh_href = p["title"], p["description"], f"./posts/{quote(p['id'])}/"
            en_title = tr["title"] if has_tr else p["title"]
            en_desc = tr["description"] if has_tr else p["description"]
            en_href = f"./posts/{quote(p['id'])}/en/" if has_tr else zh_href
        read_min, _ = estimate_reading_minutes(p["content"], p["source_lang"])
        return {
            "has_tr": has_tr,
            "en_title": en_title,
            "en_desc": en_desc,
            "en_href": en_href,
            "zh_title": zh_title,
            "zh_desc": zh_desc,
            "zh_href": zh_href,
            "primary_href": f"./posts/{quote(p['id'])}/",
            "alt_href": f"./posts/{quote(p['id'])}/{p['target_lang']}/" if has_tr else "",
            "alt_label": "中文版" if p["target_lang"] == "zh" else "English",
            "read_min": read_min,
        }

    # Featured spread: prefer pinned posts, ensure lead has a real cover photo
    pinned_posts = [p for p in posts if p["pinned"]]
    if len(pinned_posts) < 3:
        for p in posts:
            if p not in pinned_posts:
                pinned_posts.append(p)
            if len(pinned_posts) >= 3:
                break
    pinned_posts = pinned_posts[:3]
    lead_idx = next((i for i, p in enumerate(pinned_posts) if p["cover_url"]), 0)
    if pinned_posts and lead_idx != 0:
        pinned_posts.insert(0, pinned_posts.pop(lead_idx))

    def render_featured_card(p: dict[str, Any], is_lead: bool) -> str:
        m = bilingual_meta(p)
        has_media = bool(p["cover_url"])
        classes = ["featured-card", "is-lead" if is_lead else "is-compact"]
        classes.append("has-media" if has_media else "is-text-only")
        priority_attr = 'fetchpriority="high" ' if is_lead else ""
        media_html = (
            f'<a class="featured-media" href="{m["primary_href"]}">'
            f'<img src="{esc(p["cover_url"])}" alt="{esc(p["title"])}" '
            f'{priority_attr}decoding="async" '
            f'onerror="this.onerror=null;this.src=\'./photo/fallback-cover.svg\'"></a>'
            if has_media
            else ""
        )
        pub_inline = f' &middot; {esc(p["publication_name"])}' if p["publication_name"] else ""
        return f"""          <article class="{' '.join(classes)}">
            {media_html}
            <div class="featured-body">
              <div class="card-meta-row">
                <span class="meta-inline">{format_date_short(p["publish_dt"])} &middot; {m["read_min"]} min{pub_inline}</span>
              </div>
              <h3 class="featured-title">
                <a href="{m["en_href"]}" data-i18n-en>{esc(m["en_title"])}</a>
                <a href="{m["zh_href"]}" data-i18n-zh>{esc(m["zh_title"])}</a>
              </h3>
              <p class="featured-excerpt" data-i18n-en>{esc(m["en_desc"])}</p>
              <p class="featured-excerpt" data-i18n-zh>{esc(m["zh_desc"])}</p>
              <div class="card-actions">
                <a class="action-link" href="{m["en_href"]}" data-i18n-en>Read &rarr;</a>
                <a class="action-link" href="{m["zh_href"]}" data-i18n-zh>阅读全文 &rarr;</a>
              </div>
            </div>
          </article>"""

    featured_html = ""
    if pinned_posts:
        lead_html = render_featured_card(pinned_posts[0], is_lead=True)
        stack_html = "\n".join(render_featured_card(p, is_lead=False) for p in pinned_posts[1:])
        featured_html = f"""    <section id="featured" class="journal-section">
      <div class="container">
        <div class="section-bar">
          <h2 data-i18n-en>Selected Reads</h2>
          <h2 data-i18n-zh>精选文章</h2>
        </div>
        <div class="featured-spread">
{lead_html}
          <div class="featured-stack">
{stack_html}
          </div>
        </div>
      </div>
    </section>"""

    # Complete archive rows
    archive_rows: list[str] = []
    for p in posts:
        m = bilingual_meta(p)
        search_blob = " ".join(filter(None, [m["en_title"], m["en_desc"], m["zh_title"], m["zh_desc"], p["publication_name"]]))
        thumb_html = (
            f'<a class="archive-thumb" href="{m["primary_href"]}">'
            f'<img src="{esc(p["cover_url"])}" alt="{esc(p["title"])}" loading="lazy" '
            f'onerror="this.onerror=null;this.src=\'./photo/fallback-cover.svg\'"></a>'
            if p["cover_url"]
            else ""
        )
        pub_line = f'<span class="meta-inline">{esc(p["publication_name"])}</span>' if p["publication_name"] else ""
        news_link = (
            f'<a class="action-link pub" href="{esc(p["newspaper_url"])}" target="_blank" rel="noopener noreferrer">Original Publication &#8599;</a>'
            if p["newspaper_url"]
            else ""
        )
        archive_rows.append(f"""          <article class="archive-item" data-post-id="{esc(p["id"])}" data-search="{esc(search_blob)}">
            <div class="archive-date-col">
              <time class="archive-date" datetime="{esc(p["publish_iso"])}">{format_date_short(p["publish_dt"])}</time>
              <span>{m["read_min"]} min read</span>
              {pub_line}
            </div>
            <div class="archive-main">
              <h3>
                <a href="{m["en_href"]}" data-i18n-en>{esc(m["en_title"])}</a>
                <a href="{m["zh_href"]}" data-i18n-zh>{esc(m["zh_title"])}</a>
              </h3>
              <p class="archive-excerpt" data-i18n-en>{esc(m["en_desc"])}</p>
              <p class="archive-excerpt" data-i18n-zh>{esc(m["zh_desc"])}</p>
              <div class="archive-actions">
                <a class="action-link" href="{m["en_href"]}" data-i18n-en>Read &rarr;</a>
                <a class="action-link" href="{m["zh_href"]}" data-i18n-zh>阅读全文 &rarr;</a>
                {news_link}
              </div>
            </div>
            {thumb_html}
          </article>""")

    # Structured data for Google Search
    item_list_elements = []
    for idx, p in enumerate(posts, start=1):
        post_url = f"{site_url}/posts/{quote(p['id'])}/"
        item: dict[str, Any] = {
            "@type": "BlogPosting",
            "headline": p["title"],
            "description": p["description"],
            "url": post_url,
            "datePublished": p["publish_iso"],
            "dateModified": p["modified_iso"],
            "inLanguage": lang_html_code(p["source_lang"], chinese_variant),
            "author": {"@id": f"{PORTFOLIO_URL}#chenglin-pua"},
        }
        if p["cover_url"]:
            item["image"] = p["cover_url"]
        item_list_elements.append({"@type": "ListItem", "position": idx, "item": item})

    schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Person",
                "@id": f"{PORTFOLIO_URL}#chenglin-pua",
                "name": "Chenglin Pua",
                "alternateName": ["Pua Chenglin", "潘政麟"],
                "url": PORTFOLIO_URL,
                "jobTitle": "PhD Candidate in Materials Science",
                "affiliation": {"@type": "CollegeOrUniversity", "name": "Tsinghua University"},
                "sameAs": [url for _, url in SOCIAL_LINKS if url != PORTFOLIO_URL],
            },
            {
                "@type": "Blog",
                "@id": f"{canonical}#blog",
                "url": canonical,
                "name": "Chenglin’s Thoughts",
                "description": "Bilingual essays by Chenglin Pua on artificial intelligence, semiconductors, science, geopolitics, and society.",
                "inLanguage": ["en", chinese_variant],
                "author": {"@id": f"{PORTFOLIO_URL}#chenglin-pua"},
            },
            {
                "@type": "ItemList",
                "@id": f"{canonical}#essays",
                "name": "Essays on Chenglin’s Thoughts",
                "itemListElement": item_list_elements,
            },
        ],
    }

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="light" data-root-prefix="./">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Chenglin’s Thoughts | Essays by Chenglin Pua</title>
  <meta name="description" content="Long-form essays and commentary by Chenglin Pua on artificial intelligence, semiconductors, science, geopolitics, and society — readable in English and Chinese.">
  <meta name="author" content="Chenglin Pua">
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1">
  <meta name="google-site-verification" content="{GOOGLE_VERIFICATION_META}">
  <meta name="theme-color" content="#f8fafc">
  <link rel="canonical" href="{esc(canonical)}">
  <link rel="sitemap" type="application/xml" href="{esc(site_url)}/sitemap.xml">
  <link rel="icon" type="image/svg+xml" href="./assets/favicon.svg">
{GOOGLE_FONTS_HTML}
  {ANTI_FLASH_SCRIPT}
  <link rel="stylesheet" href="./assets/blog.css">

  <meta property="og:type" content="website">
  <meta property="og:site_name" content="Chenglin’s Thoughts">
  <meta property="og:title" content="Chenglin’s Thoughts | Essays by Chenglin Pua">
  <meta property="og:description" content="Long-form bilingual essays on artificial intelligence, semiconductors, science, and society.">
  <meta property="og:url" content="{esc(canonical)}">
  <meta property="og:image" content="{esc(og_image)}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="Chenglin’s Thoughts | Essays by Chenglin Pua">
  <meta name="twitter:description" content="Long-form bilingual essays on artificial intelligence, semiconductors, science, and society.">
  <meta name="twitter:image" content="{esc(og_image)}">
  {json_ld_script(schema)}
  <script src="./assets/blog.js" defer></script>
</head>
<body data-page="home">
  <a class="skip-link" href="#main">Skip to essays</a>
  <div class="journal-rule" aria-hidden="true"></div>

  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="./index.html">
        <span class="brand-seal" aria-hidden="true">CP</span>
        <span class="brand-text">
          <span class="brand-title">Chenglin’s Thoughts</span>
        </span>
      </a>

      <nav class="site-nav" aria-label="Primary navigation">
        <a href="./index.html" aria-current="page">Essays</a>
        <a href="./about/">About</a>
        <a href="{esc(PORTFOLIO_URL)}" target="_blank" rel="noopener noreferrer">Portfolio &#8599;</a>
      </nav>

      <div class="header-actions">
        {THEME_SWITCH_HTML}
      </div>
    </div>
  </header>

  <main id="main">
    <section class="masthead-hero">
      <div class="container">
        <div class="masthead-intro">
          <h1>Chenglin’s <em>Thoughts</em></h1>
          <p class="masthead-lead" data-i18n-en>
            Personal essays on science, technology, and contemporary society.
          </p>
          <p class="masthead-lead" data-i18n-zh>
            关于科学、技术与当代社会的随笔与评论。
          </p>
        </div>

        <div class="masthead-controls">
          <div class="search-wrap">
            {SEARCH_ICON_SVG}
            <label class="sr-only" for="essay-search">Search essays</label>
            <input id="essay-search" class="search-input" type="search" placeholder="Search essays…">
            <button id="essay-search-clear" class="search-clear" type="button" aria-label="Clear search" hidden>&times;</button>
          </div>
          <div class="lang-segment" role="group" aria-label="Language">
            <button type="button" class="is-active" data-browse-btn="en" aria-pressed="true">English</button>
            <button type="button" data-browse-btn="zh" aria-pressed="false">中文</button>
          </div>
        </div>
      </div>
    </section>

{featured_html}

    <section id="archive" class="journal-section">
      <div class="container">
        <div class="section-bar">
          <h2 data-i18n-en>All Essays</h2>
          <h2 data-i18n-zh>全部文章</h2>
          <span id="archive-count" class="section-note">{len(posts)} essays</span>
        </div>
        <div id="archive-list" class="archive-list">
{chr(10).join(archive_rows)}
        </div>
        <div id="archive-empty" class="empty-search" hidden>
          No essays match your search query.
        </div>
      </div>
    </section>
  </main>

{render_footer("./")}
</body>
</html>
"""


def render_article_page(
    post: dict[str, Any],
    translation: dict[str, Any] | None,
    *,
    is_translated_view: bool,
    prev_post: dict[str, Any] | None,
    next_post: dict[str, Any] | None,
    translations_map: dict[str, Any],
    site_url: str,
    chinese_variant: str,
) -> str:
    has_tr = bool(translation and translation.get("content"))
    src_lang = post["source_lang"]
    tgt_lang = post["target_lang"]

    if is_translated_view and has_tr:
        main_lang = tgt_lang
        side_lang = src_lang
        main_title = translation["title"]
        main_desc = translation["description"]
        main_content = translation["content"]
        side_title = post["title"]
        side_desc = post["description"]
        side_content = post["content"]
        root_prefix = "../../../"
        canonical_url = f"{site_url}/posts/{quote(post['id'])}/{tgt_lang}/"
        sibling_url = "../"
        panel_origin_note = "Original Edition" if src_lang == "en" else "原文版本"
    else:
        main_lang = src_lang
        side_lang = tgt_lang
        main_title = post["title"]
        main_desc = post["description"]
        main_content = post["content"]
        side_title = translation["title"] if has_tr else ""
        side_desc = translation["description"] if has_tr else ""
        side_content = translation["content"] if has_tr else ""
        root_prefix = "../../"
        canonical_url = f"{site_url}/posts/{quote(post['id'])}/"
        sibling_url = f"./{tgt_lang}/" if has_tr else ""
        panel_origin_note = (
            f"Auto-translated · {translation.get('model', 'LLM')}"
            if (has_tr and translation.get("source") == "llm")
            else ("Author Translation" if has_tr else "Translation Pending")
        )

    en_url = f"{site_url}/posts/{quote(post['id'])}/" if src_lang == "en" else (f"{site_url}/posts/{quote(post['id'])}/en/" if has_tr else "")
    zh_url = f"{site_url}/posts/{quote(post['id'])}/" if src_lang == "zh" else (f"{site_url}/posts/{quote(post['id'])}/zh/" if has_tr else "")

    hreflang_lines = []
    if en_url:
        hreflang_lines.append(f'  <link rel="alternate" hreflang="en" href="{esc(en_url)}">')
    if zh_url:
        hreflang_lines.append(f'  <link rel="alternate" hreflang="{esc(chinese_variant)}" href="{esc(zh_url)}">')
    hreflang_lines.append(f'  <link rel="alternate" hreflang="x-default" href="{esc(site_url)}/posts/{quote(post["id"])}/">')

    main_html, headings = render_markdown(main_content, main_lang, site_url, dedupe_cover_url=post["cover_url"])
    side_html, _ = (
        render_markdown(side_content, side_lang, site_url, dedupe_cover_url=post["cover_url"])
        if has_tr
        else ("", [])
    )

    read_min, word_count = estimate_reading_minutes(main_content, main_lang)
    main_html_lang = lang_html_code(main_lang, chinese_variant)
    side_html_lang = lang_html_code(side_lang, chinese_variant)
    main_cls = "lang-zh" if main_lang == "zh" else "lang-en"
    side_cls = "lang-zh" if side_lang == "zh" else "lang-en"

    human_date = format_date_human(post["publish_dt"], main_lang)
    og_image = post["cover_url"] or f"{site_url}/photo/fallback-cover.svg"

    # TOC when >= 2 headings
    toc_html = ""
    if len(headings) >= 2:
        toc_items = "\n            ".join(f'<li><a href="#{h["id"]}">{esc(h["text"])}</a></li>' for h in headings)
        toc_title = "文章目录" if main_lang == "zh" else "In this essay"
        toc_html = f"""          <details class="article-toc" open>
            <summary>{toc_title}</summary>
            <ol>
            {toc_items}
            </ol>
          </details>"""

    # Language switch pill in header
    en_rel = sibling_url if (main_lang == "zh" and sibling_url) else "./"
    zh_rel = sibling_url if (main_lang == "en" and sibling_url) else "./"
    lang_switch_html = ""
    if has_tr:
        lang_switch_html = f"""        <div class="lang-segment" role="navigation" aria-label="Switch primary language">
          <a href="{esc(en_rel)}" class="{'is-active' if main_lang == 'en' else ''}" hreflang="en">EN</a>
          <a href="{esc(zh_rel)}" class="{'is-active' if main_lang == 'zh' else ''}" hreflang="{esc(chinese_variant)}">中文</a>
        </div>"""

    # Panel toggle button label
    panel_btn_label = "中文" if side_lang == "zh" else "English"
    floating_label = "中文" if side_lang == "zh" else "English"
    panel_lang_pill = lang_display_name(side_lang, chinese_variant)

    # Panel body content
    if has_tr:
        panel_body_html = f"""        <div class="{side_cls}" lang="{esc(side_html_lang)}">
          <h2 class="panel-article-title {side_cls}">{esc(side_title)}</h2>
          {f'<div class="panel-summary">{esc(side_desc)}</div>' if side_desc else ''}
          <div class="article-prose {side_cls}">
{side_html}
          </div>
        </div>"""
    else:
        panel_body_html = f"""        <div class="byok-box">
          <h3>{esc('译文尚未生成' if side_lang == 'zh' else 'Translation not generated yet')}</h3>
          <p>
            Configure your LLM API key in <code>.env</code> (locally) or GitHub Repository Secrets and run <code>python tools/sync_blog.py</code> to generate and cache the {esc(panel_lang_pill)} edition automatically.
          </p>
        </div>"""

    # Prev / Next essay pager
    def pager_title(p: dict[str, Any]) -> str:
        if main_lang == p["source_lang"]:
            return p["title"]
        tr_p = translations_map.get(p["id"])
        if tr_p and tr_p.get("title"):
            return tr_p["title"]
        return p["title"]

    def pager_href(p: dict[str, Any]) -> str:
        base = f"{root_prefix}posts/{quote(p['id'])}/"
        if main_lang != p["source_lang"] and translations_map.get(p["id"], {}).get("content"):
            return f"{base}{main_lang}/"
        return base

    pager_cards = []
    if prev_post:
        pager_cards.append(
            f'<a class="pager-card" href="{pager_href(prev_post)}">'
            f'<span class="pager-label">&larr; {"上一篇" if main_lang == "zh" else "Newer Essay"}</span>'
            f'<span class="pager-title">{esc(pager_title(prev_post))}</span></a>'
        )
    else:
        pager_cards.append("<div></div>")

    if next_post:
        pager_cards.append(
            f'<a class="pager-card is-next" href="{pager_href(next_post)}">'
            f'<span class="pager-label">{"下一篇" if main_lang == "zh" else "Earlier Essay"} &rarr;</span>'
            f'<span class="pager-title">{esc(pager_title(next_post))}</span></a>'
        )
    else:
        pager_cards.append("<div></div>")

    # JSON-LD BlogPosting + BreadcrumbList (with bilingual workTranslation linkage)
    blog_posting: dict[str, Any] = {
        "@type": "BlogPosting",
        "@id": f"{canonical_url}#article",
        "url": canonical_url,
        "mainEntityOfPage": {"@type": "WebPage", "@id": canonical_url},
        "isPartOf": {"@type": "Blog", "@id": f"{site_url}/#blog", "name": "Chenglin’s Thoughts", "url": f"{site_url}/"},
        "headline": main_title,
        "description": main_desc,
        "image": post["image_urls"] or [og_image],
        "thumbnailUrl": og_image,
        "inLanguage": main_html_lang,
        "datePublished": post["publish_iso"],
        "dateModified": post["modified_iso"],
        "wordCount": word_count,
        "author": {
            "@type": "Person",
            "@id": f"{PORTFOLIO_URL}#chenglin-pua",
            "name": "Chenglin Pua",
            "url": PORTFOLIO_URL,
        },
        "publisher": {
            "@type": "Organization",
            "name": "Chenglin’s Thoughts",
            "url": f"{site_url}/",
        },
    }
    if has_tr:
        alt_abs_url = f"{site_url}/posts/{quote(post['id'])}/" if is_translated_view else f"{site_url}/posts/{quote(post['id'])}/{tgt_lang}/"
        if is_translated_view:
            blog_posting["translationOfWork"] = {"@type": "BlogPosting", "@id": f"{alt_abs_url}#article", "url": alt_abs_url, "inLanguage": lang_html_code(src_lang, chinese_variant)}
        else:
            blog_posting["workTranslation"] = {"@type": "BlogPosting", "@id": f"{alt_abs_url}#article", "url": alt_abs_url, "inLanguage": lang_html_code(tgt_lang, chinese_variant)}
    if post["newspaper_url"]:
        blog_posting["sameAs"] = post["newspaper_url"]

    schema = {
        "@context": "https://schema.org",
        "@graph": [
            blog_posting,
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Chenglin’s Thoughts", "item": f"{site_url}/"},
                    {"@type": "ListItem", "position": 2, "name": main_title, "item": canonical_url},
                ],
            },
        ],
    }

    pub_badge = (
        f'<div class="article-tags"><a class="badge badge-pub" href="{esc(post["newspaper_url"])}" target="_blank" rel="noopener noreferrer" style="text-decoration:none">'
        f'{esc(post["publication_name"])} &#8599;</a></div>'
        if post["newspaper_url"]
        else ""
    )
    cover_html = (
        f'          <figure class="article-hero-figure"><img src="{esc(post["cover_url"])}" alt="{esc(main_title)}" onerror="this.onerror=null;this.src=\'{root_prefix}photo/fallback-cover.svg\'"></figure>'
        if post["cover_url"]
        else ""
    )
    summary_label = "摘要" if main_lang == "zh" else "Summary"
    back_text = "文章" if main_lang == "zh" else "Essays"
    read_label = f"约 {read_min} 分钟阅读" if main_lang == "zh" else f"{read_min} min read"
    full_view_btn = (
        f'<a class="panel-mini-btn" href="{esc(sibling_url)}" title="Read this language full-width">Full View &#8599;</a>'
        if sibling_url
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="{esc(main_html_lang)}" data-theme="light" data-root-prefix="{root_prefix}">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{esc(main_title)} | Chenglin’s Thoughts</title>
  <meta name="description" content="{esc(main_desc)}">
  <meta name="author" content="Chenglin Pua">
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1">
  <meta name="google-site-verification" content="{GOOGLE_VERIFICATION_META}">
  <meta name="theme-color" content="#f8fafc">
  <link rel="canonical" href="{esc(canonical_url)}">
  <link rel="sitemap" type="application/xml" href="{esc(site_url)}/sitemap.xml">
{chr(10).join(hreflang_lines)}
  <link rel="icon" type="image/svg+xml" href="{root_prefix}assets/favicon.svg">
{GOOGLE_FONTS_HTML}
  {ANTI_FLASH_SCRIPT}
  <link rel="stylesheet" href="{root_prefix}assets/blog.css">

  <meta property="og:type" content="article">
  <meta property="og:site_name" content="Chenglin’s Thoughts">
  <meta property="og:locale" content="{'zh_CN' if main_lang == 'zh' else 'en_US'}">
  {f'<meta property="og:locale:alternate" content="{"en_US" if main_lang == "zh" else "zh_CN"}">' if has_tr else ''}
  <meta property="og:title" content="{esc(main_title)}">
  <meta property="og:description" content="{esc(main_desc)}">
  <meta property="og:url" content="{esc(canonical_url)}">
  <meta property="og:image" content="{esc(og_image)}">
  <meta property="article:published_time" content="{esc(post['publish_iso'])}">
  <meta property="article:modified_time" content="{esc(post['modified_iso'])}">
  <meta property="article:author" content="Chenglin Pua">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{esc(main_title)}">
  <meta name="twitter:description" content="{esc(main_desc)}">
  <meta name="twitter:image" content="{esc(og_image)}">
  {json_ld_script(schema)}
  <script src="{root_prefix}assets/blog.js" defer></script>
</head>
<body data-page="article">
  <a class="skip-link" href="#article-main">Skip to essay</a>
  <div class="reading-progress" aria-hidden="true"><div class="reading-progress-bar"></div></div>

  <header class="reader-header">
    <div class="reader-bar">
      <a class="back-link" href="{root_prefix}index.html">&larr; {back_text}</a>
      <div class="reader-running-title" aria-hidden="true">{esc(main_title)}</div>
      <div class="reader-tools">
        <button type="button" class="panel-toggle-btn" data-panel-toggle aria-expanded="false" aria-controls="translation-panel" title="Toggle parallel translation side panel (Alt+T)">
          {PANEL_ICON_SVG}
          <span>{esc(panel_btn_label)}</span>
        </button>
{lang_switch_html}
        <div class="font-step-group" role="group" aria-label="Adjust font size">
          <button type="button" data-font-step="down" title="Decrease font size">A&minus;</button>
          <button type="button" data-font-step="up" title="Increase font size">A+</button>
        </div>
        {THEME_SWITCH_HTML}
      </div>
    </div>
  </header>

  <main id="article-main" class="reader-shell">
    <div class="reader-workspace" id="reader-workspace">
      <div class="primary-pane">
        <article class="{main_cls}">
          <header class="article-header">
            {pub_badge}
            <h1 class="article-title">{esc(main_title)}</h1>
            <div class="article-byline">
              <div class="byline-left">
                <a class="byline-author" href="{root_prefix}about/">Chenglin Pua</a>
                <span class="byline-dot">&middot;</span>
                <time datetime="{esc(post['publish_iso'])}">{esc(human_date)}</time>
                <span class="byline-dot">&middot;</span>
                <span>{esc(read_label)}</span>
              </div>
            </div>
          </header>

{cover_html}

          <div class="article-summary">
            <span class="article-summary-label">{summary_label}</span>
            <p>{esc(main_desc)}</p>
          </div>

{toc_html}

          <div class="article-prose {main_cls}">
{main_html}
          </div>
        </article>

        <div class="article-end-actions">
          <button type="button" class="icon-pill" data-copy-link>Copy link</button>
          {f'<a class="action-link pub" href="{esc(post["newspaper_url"])}" target="_blank" rel="noopener noreferrer">Original Publication ({esc(post["publication_name"])}) &#8599;</a>' if post["newspaper_url"] else ''}
        </div>

        <nav class="article-pager" aria-label="Adjacent essays">
          {pager_cards[0]}
          {pager_cards[1]}
        </nav>

        <div class="article-signoff">
          <span>{"作者：潘政麟（Chenglin Pua）" if main_lang == "zh" else "Written by Chenglin Pua"}</span>
          <a class="action-link secondary" href="{root_prefix}about/">{"关于作者 →" if main_lang == "zh" else "About →"}</a>
        </div>
      </div>

      <div class="split-resizer" role="separator" aria-orientation="vertical" aria-label="Drag to resize reading panes" tabindex="0" title="Drag to resize · Double-click to reset">
        <div class="split-resizer-grip" aria-hidden="true"><span></span><span></span><span></span></div>
      </div>

      <aside id="translation-panel" class="translation-panel" aria-label="{esc(panel_lang_pill)} parallel translation" aria-hidden="true">
        <div class="panel-header">
          <div class="panel-heading">
            <span class="panel-lang-pill">{esc(panel_lang_pill)}</span>
            <span class="panel-submeta">{esc(panel_origin_note)}</span>
          </div>
          <div class="panel-controls">
            <button type="button" class="panel-mini-btn" data-sync-scroll aria-pressed="true" title="Toggle synchronized scroll">Sync</button>
            {full_view_btn}
            <button type="button" class="panel-mini-btn close-btn" data-panel-close aria-label="Close side panel">&times;</button>
          </div>
        </div>
        <div class="panel-scroll">
{panel_body_html}
        </div>
        <div class="panel-footer">
          <span>Shortcut: Alt+T to toggle &middot; Esc to close</span>
          <span>Drag divider to resize</span>
        </div>
      </aside>
    </div>

    <button type="button" class="floating-lang-tab" data-panel-toggle data-open-only title="Open parallel language side panel (Alt+T)">
      {esc(floating_label)}
    </button>
    <div class="panel-backdrop" aria-hidden="true"></div>
  </main>

{render_footer(root_prefix)}
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 6. SEO Artifacts: sitemap.xml, feed.xml, llms.txt, robots.txt
# ---------------------------------------------------------------------------

def generate_sitemap(posts: list[dict[str, Any]], translations: dict[str, Any], site_url: str, chinese_variant: str) -> str:
    today = datetime.now(timezone.utc).date().isoformat()
    home_lastmod = posts[0]["modified_dt"].date().isoformat() if posts else today

    entries = [
        f"""  <url>
    <loc>{esc_xml(site_url)}/</loc>
    <lastmod>{home_lastmod}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>1.0</priority>
  </url>""",
        f"""  <url>
    <loc>{esc_xml(site_url)}/about/</loc>
    <lastmod>{home_lastmod}</lastmod>
    <changefreq>monthly</changefreq>
    <priority>0.7</priority>
  </url>""",
    ]

    for p in posts:
        lastmod = p["modified_dt"].date().isoformat()
        tr = translations.get(p["id"])
        has_tr = bool(tr and tr.get("content"))
        primary_url = f"{site_url}/posts/{quote(p['id'])}/"
        alt_url = f"{site_url}/posts/{quote(p['id'])}/{p['target_lang']}/" if has_tr else ""

        en_url = primary_url if p["source_lang"] == "en" else alt_url
        zh_url = primary_url if p["source_lang"] == "zh" else alt_url

        hreflang_xml = ""
        if has_tr:
            hreflang_xml = (
                f'\n    <xhtml:link rel="alternate" hreflang="en" href="{esc_xml(en_url)}" />'
                f'\n    <xhtml:link rel="alternate" hreflang="{esc_xml(chinese_variant)}" href="{esc_xml(zh_url)}" />'
                f'\n    <xhtml:link rel="alternate" hreflang="x-default" href="{esc_xml(primary_url)}" />'
            )

        img_xml = "".join(
            f'\n    <image:image>\n      <image:loc>{esc_xml(img)}</image:loc>\n      <image:title>{esc_xml(p["title"])}</image:title>\n    </image:image>'
            for img in p["image_urls"]
        )

        entries.append(
            f"""  <url>
    <loc>{esc_xml(primary_url)}</loc>
    <lastmod>{lastmod}</lastmod>
    <changefreq>monthly</changefreq>
    <priority>0.85</priority>{hreflang_xml}{img_xml}
  </url>"""
        )

        if has_tr:
            tr_img_xml = "".join(
                f'\n    <image:image>\n      <image:loc>{esc_xml(img)}</image:loc>\n      <image:title>{esc_xml(tr["title"])}</image:title>\n    </image:image>'
                for img in p["image_urls"]
            )
            entries.append(
                f"""  <url>
    <loc>{esc_xml(alt_url)}</loc>
    <lastmod>{lastmod}</lastmod>
    <changefreq>monthly</changefreq>
    <priority>0.80</priority>{hreflang_xml}{tr_img_xml}
  </url>"""
            )

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"\n'
        '        xmlns:xhtml="http://www.w3.org/1999/xhtml"\n'
        '        xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n'
        + "\n".join(entries)
        + "\n</urlset>\n"
    )


def generate_rss_feed(posts: list[dict[str, Any]], site_url: str) -> str:
    now_rfc = format_datetime(datetime.now(timezone.utc))
    items = []
    for p in posts:
        link = f"{site_url}/posts/{quote(p['id'])}/"
        pub_rfc = format_datetime(p["publish_dt"])
        items.append(
            f"""    <item>
      <title>{esc_xml(p["title"])}</title>
      <link>{esc_xml(link)}</link>
      <guid isPermaLink="true">{esc_xml(link)}</guid>
      <pubDate>{esc_xml(pub_rfc)}</pubDate>
      <description>{esc_xml(p["description"])}</description>
    </item>"""
        )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>Chenglin’s Thoughts — Chenglin Pua</title>
    <link>{esc_xml(site_url)}/</link>
    <description>Bilingual essays on artificial intelligence, semiconductors, science, and society.</description>
    <language>en</language>
    <lastBuildDate>{esc_xml(now_rfc)}</lastBuildDate>
    <atom:link href="{esc_xml(site_url)}/feed.xml" rel="self" type="application/rss+xml" />
{chr(10).join(items)}
  </channel>
</rss>
"""


def generate_llms_txt(posts: list[dict[str, Any]], translations: dict[str, Any], site_url: str) -> str:
    lines = [
        "# Chenglin's Thoughts — Bilingual Personal Blog of Chenglin Pua",
        "",
        f"> Site: {site_url}/",
        f"> Main Portfolio: {PORTFOLIO_URL}",
        "> Author: Chenglin Pua (潘政麟), Malaysian Materials Science PhD candidate at Tsinghua University.",
        "> Topics: Artificial intelligence, semiconductors, space industry, environmental policy, technology & society.",
        "",
        "## Published Essays",
        "",
    ]
    for p in posts:
        url = f"{site_url}/posts/{quote(p['id'])}/"
        date_s = p["publish_dt"].date().isoformat()
        lines.append(f"- [{p['title']}]({url}) ({date_s}) — {p['description']}")
        tr = translations.get(p["id"])
        if tr and tr.get("content"):
            alt_url = f"{site_url}/posts/{quote(p['id'])}/{p['target_lang']}/"
            lines.append(f"  - Parallel ({p['target_lang'].upper()}): [{tr['title']}]({alt_url})")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 7. Main Orchestration
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Firebase blog posts, auto-translate EN<->ZH, and build static SEO site.")
    parser.add_argument("--skip-translate", action="store_true", help="Skip LLM API calls and build from cached translations only.")
    parser.add_argument("--force-translate", action="store_true", help="Re-translate posts even when cached hash matches.")
    parser.add_argument("--only", default="", help="Only translate a specific post ID (still rebuilds full site).")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and report without writing files.")
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")

    site_url = (os.environ.get("SITE_URL") or DEFAULT_SITE_URL).rstrip("/")
    chinese_variant = (os.environ.get("LLM_CHINESE_VARIANT") or "zh-Hans").strip()
    if chinese_variant not in ("zh-Hans", "zh-Hant"):
        chinese_variant = "zh-Hans"

    llm_cfg = {
        "provider": (os.environ.get("LLM_PROVIDER") or "openai_compatible").strip(),
        "base_url": (os.environ.get("LLM_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1").strip(),
        "model": (os.environ.get("LLM_MODEL") or "qwen3.7-plus").strip(),
        "api_key": (os.environ.get("LLM_API_KEY") or "").strip(),
    }

    print(f"[1/4] Fetching posts from Firestore ({FIREBASE_PROJECT_ID} / '{FIRESTORE_COLLECTION}')...")
    posts = fetch_firestore_posts(site_url)
    print(f"      Found {len(posts)} post(s).")

    translations: dict[str, Any] = {}
    if TRANSLATIONS_PATH.is_file():
        try:
            translations = json.loads(TRANSLATIONS_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"      Warning: could not parse existing translations.json ({exc}); starting fresh.")

    # Step 2: Auto-translate missing or modified articles
    print("[2/4] Checking bilingual translations (auto-detected EN <-> ZH)...")
    translated_new = 0
    for p in posts:
        pid = p["id"]
        src_hash = content_hash(p, chinese_variant)

        # Manual Firestore translation always takes precedence
        if p["manual_translation"]:
            mt = p["manual_translation"]
            translations[pid] = {
                "source_lang": p["source_lang"],
                "target_lang": p["target_lang"],
                "chinese_variant": chinese_variant if p["target_lang"] == "zh" else "",
                "source_hash": src_hash,
                "title": mt["title"],
                "description": mt["description"],
                "content": mt["content"],
                "source": "manual",
                "model": "Author",
                "translated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            print(f"      [manual] {pid} ({p['source_lang']} -> {p['target_lang']})")
            continue

        cached = translations.get(pid)
        cache_valid = (
            isinstance(cached, dict)
            and cached.get("source_hash") == src_hash
            and cached.get("target_lang") == p["target_lang"]
            and bool(cached.get("content"))
        )
        if cache_valid and not args.force_translate:
            print(f"      [cached] {pid} ({p['source_lang']} -> {p['target_lang']}): {cached.get('title', '')[:45]}")
            continue

        if args.skip_translate:
            print(f"      [skip]   {pid} (translation skipped via --skip-translate)")
            continue
        if args.only and pid != args.only:
            print(f"      [skip]   {pid} (not matching --only)")
            continue
        if not llm_cfg["api_key"]:
            print(f"      [no-key] {pid}: set LLM_API_KEY in .env or GitHub Secrets to auto-translate.")
            continue

        if args.dry_run:
            print(f"      [dry-run] Would translate {pid} ({p['source_lang']} -> {p['target_lang']}) via {llm_cfg['provider']}/{llm_cfg['model']}")
            continue

        print(f"      [translating] {pid} ({p['source_lang']} -> {p['target_lang']}) via {llm_cfg['model']}...")
        try:
            tr_obj = translate_post_via_llm(p, llm_cfg, chinese_variant)
            translations[pid] = tr_obj
            translated_new += 1
            # Save incrementally so partial progress is never lost
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            TRANSLATIONS_PATH.write_text(json.dumps(translations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"      [done]   {pid} -> {tr_obj['title'][:55]}")
        except (HTTPError, URLError, Exception) as exc:
            print(f"      [error]  Failed to translate {pid}: {exc}", file=sys.stderr)

    if args.dry_run:
        print("Dry run complete; no files written.")
        return 0

    # Step 3: Write data manifests & static HTML pages
    print("[3/4] Generating Warm Literary Journal static HTML pages...")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    POSTS_DIR.mkdir(parents=True, exist_ok=True)

    # Persist translations.json (keep only active post IDs + preserve order)
    active_ids = {p["id"] for p in posts}
    cleaned_translations = {k: v for k, v in translations.items() if k in active_ids}
    TRANSLATIONS_PATH.write_text(json.dumps(cleaned_translations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Remove stale post directories if a post was removed from Firestore
    for existing in list(POSTS_DIR.iterdir()):
        if existing.is_dir() and existing.name not in active_ids:
            shutil.rmtree(existing)

    # Build posts-index.json
    index_manifest = []
    for p in posts:
        tr = cleaned_translations.get(p["id"])
        index_manifest.append({
            "id": p["id"],
            "title": p["title"],
            "description": p["description"],
            "publishDate": p["publish_iso"],
            "sourceLang": p["source_lang"],
            "targetLang": p["target_lang"],
            "hasTranslation": bool(tr and tr.get("content")),
            "translatedTitle": tr.get("title", "") if tr else "",
            "coverUrl": p["cover_url"],
            "newspaperUrl": p["newspaper_url"],
            "pinned": p["pinned"],
        })
    POSTS_INDEX_PATH.write_text(json.dumps(index_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Render index.html & about/index.html
    write_utf8(
        ROOT / "index.html",
        render_index_html(posts, cleaned_translations, site_url, chinese_variant),
    )
    write_utf8(
        ROOT / "about" / "index.html",
        render_about_html(posts, site_url),
    )

    # Render each article's original page + translated alternate page
    pages_written = 2
    for i, p in enumerate(posts):
        prev_post = posts[i - 1] if i > 0 else None
        next_post = posts[i + 1] if i + 1 < len(posts) else None
        tr = cleaned_translations.get(p["id"])
        post_dir = POSTS_DIR / p["id"]
        post_dir.mkdir(parents=True, exist_ok=True)

        primary_html = render_article_page(
            p,
            tr,
            is_translated_view=False,
            prev_post=prev_post,
            next_post=next_post,
            translations_map=cleaned_translations,
            site_url=site_url,
            chinese_variant=chinese_variant,
        )
        write_utf8(post_dir / "index.html", primary_html)
        pages_written += 1

        if tr and tr.get("content"):
            alt_dir = post_dir / p["target_lang"]
            alt_dir.mkdir(parents=True, exist_ok=True)
            alt_html = render_article_page(
                p,
                tr,
                is_translated_view=True,
                prev_post=prev_post,
                next_post=next_post,
                translations_map=cleaned_translations,
                site_url=site_url,
                chinese_variant=chinese_variant,
            )
            write_utf8(alt_dir / "index.html", alt_html)
            pages_written += 1

    # Step 4: Write behind-the-scenes SEO artifacts for Google Search
    print("[4/4] Writing sitemap.xml, llms.txt, and robots.txt...")
    write_utf8(
        ROOT / "sitemap.xml",
        generate_sitemap(posts, cleaned_translations, site_url, chinese_variant),
    )
    write_utf8(ROOT / "llms.txt", generate_llms_txt(posts, cleaned_translations, site_url))
    write_utf8(ROOT / "robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {site_url}/sitemap.xml\n")

    print(
        f"Done! Synced {len(posts)} posts ({translated_new} newly translated), "
        f"generated {pages_written} static HTML pages + sitemap.xml + llms.txt."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
