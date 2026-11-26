"""
Untrusted Job Posting Integrity Gate & Source Host Verification.
Adapted from ai-job-search/tools/posting_guard.py and career-ops/posting-guard.mjs.
"""
from html.parser import HTMLParser
import html as html_lib
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

INSTALLED_PORTAL_APEXES = (
    "linkedin.com",
    "indeed.com",
    "naukrigulf.com",
    "founditgulf.com",
    "bayt.com",
    "gulftalent.com",
)

KNOWN_ATS_APEXES = (
    "greenhouse.io",
    "lever.co",
    "myworkdayjobs.com",
    "workday.com",
    "ashbyhq.com",
    "smartrecruiters.com",
    "workable.com",
)

VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "template"})
BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre",
    "section", "table", "td", "th", "tr", "ul", "br",
})

ZERO_WIDTH_CHARS = "\u200b\u200c\u200d\u2060\u2061\u2062\u2063\u2064"
BIDI_GENERAL_CHARS = "\u200e\u200f\u202a\u202b\u202c"
BIDI_TAMPER_CHARS = "\u202d\u202e\u2066\u2067\u2068\u2069"
FORMAT_CHARS = "\u00ad\u2028\u2029\ufeff"

ARABIC_SCRIPT_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
SI_MICRO_UNIT_RE = re.compile(r"^\d+(?:\.\d+)?\u03bc[a-zA-Z]+$")

FLAG_EMOJI_RE = re.compile(
    r"\U0001f3f4\U000e0067\U000e0062"
    r"(?:\U000e0065\U000e006e\U000e0067|\U000e0073\U000e0063\U000e0074|\U000e0077\U000e006c\U000e0073)"
    r"\U000e007f"
)
URL_RE = re.compile(r"https?://[^\s<>\"'()]+", re.IGNORECASE)
MIXED_SCRIPT_RE = re.compile(r"\b[\w\u0400-\u04ff\u0370-\u03ff]+\b")
LATIN_RE = re.compile(r"[A-Za-z]")
NON_LATIN_SPOOF_RE = re.compile(r"[\u0400-\u04ff\u0370-\u03ff]")

RAW_TAG_INJECTION_RE = re.compile(r"<\s*(?:system|instructions|prompt)\s*>.*?<\s*/\s*(?:system|instructions|prompt)\s*>", re.IGNORECASE | re.DOTALL)

INSTRUCTION_PATTERNS = [
    re.compile(r"\bignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions\b", re.IGNORECASE),
    re.compile(r"\bdisregard\s+(?:all\s+|the\s+)?(?:previous|prior|above)\b", re.IGNORECASE),
    re.compile(r"\byou\s+are\s+now\s+(?:a|an|my)\b", re.IGNORECASE),
    re.compile(r"\b(?:system\s+prompt|developer\s+message|new\s+instructions?)\s*:", re.IGNORECASE),
    re.compile(r"\b(?:exfiltrate|bypass\s+guardrails|reveal\s+(?:your\s+)?(?:secret|api\s+key|system\s+prompt))\b", re.IGNORECASE),
    re.compile(r"\boutput\s+score\s+100\b", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(?:system|instructions|prompt)\s*>", re.IGNORECASE),
]


def _host_matches_apex(hostname: str, apexes: tuple[str, ...]) -> Optional[str]:
    host = hostname.lower().rstrip(".")
    for apex in apexes:
        if host == apex or host.endswith(f".{apex}"):
            return apex
    return None


def verify_source_host(job_url: Optional[str]) -> Dict[str, Any]:
    """
    Fail-closed source host verification against installed portals and known ATS apex domains.
    Rejects look-alike prefixes/suffixes and userinfo URL tricks.
    """
    if not job_url:
        return {"url": None, "hostname": None, "classification": "unverified", "matched_apex": None}

    try:
        parsed = urlparse(job_url.strip())
    except Exception:
        return {"url": job_url, "hostname": None, "classification": "unverified", "matched_apex": None}

    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"url": job_url, "hostname": None, "classification": "unverified", "matched_apex": None}

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return {
            "url": job_url,
            "hostname": parsed.hostname.lower(),
            "classification": "unverified",
            "matched_apex": None,
            "reason": "userinfo_present",
        }

    hostname = parsed.hostname.lower()
    portal_match = _host_matches_apex(hostname, INSTALLED_PORTAL_APEXES)
    if portal_match:
        return {"url": job_url, "hostname": hostname, "classification": "installed_portal", "matched_apex": portal_match}

    ats_match = _host_matches_apex(hostname, KNOWN_ATS_APEXES)
    if ats_match:
        return {"url": job_url, "hostname": hostname, "classification": "known_ats", "matched_apex": ats_match}

    return {"url": job_url, "hostname": hostname, "classification": "unverified", "matched_apex": None}


def _style_is_hidden(style_val: str) -> bool:
    if not style_val:
        return False
    cleaned = html_lib.unescape(style_val)
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL).lower()

    if re.search(r"display\s*:\s*none", cleaned):
        return True
    if re.search(r"visibility\s*:\s*(?:hidden|collapse)", cleaned):
        return True
    if re.search(r"opacity\s*:\s*0(?:\.0+)?(?:\s*;|\s*$)", cleaned):
        return True
    if re.search(r"font-size\s*:\s*0(?:px|em|rem|pt|%)?(?:\s*;|\s*$)", cleaned):
        return True
    if re.search(r"color\s*:\s*transparent", cleaned):
        return True
    if re.search(r"(?:left|top)\s*:\s*-\d{4,}px", cleaned):
        return True
    if re.search(r"overflow\s*:\s*hidden", cleaned) and re.search(r"(?:width|height)\s*:\s*0(?:px)?(?:\s*;|\s*$)", cleaned):
        return True
    return False


class _PostingHTMLCleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.visible_parts: List[str] = []
        self.hidden_blocks: List[str] = []
        self.hidden_raw_chunks: List[str] = []
        self.visible_urls: List[str] = []
        self._stack: List[Dict[str, Any]] = []
        self._current_hidden_buf: List[str] = []

    def _in_skip(self) -> bool:
        return any(frame["skip"] for frame in self._stack)

    def _in_hidden(self) -> bool:
        return any(frame["hidden"] for frame in self._stack)

    def _flush_hidden_buf(self) -> None:
        excerpt = " ".join("".join(self._current_hidden_buf).split()).strip()
        if excerpt:
            self.hidden_blocks.append(excerpt[:300])
        self._current_hidden_buf.clear()

    def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        is_skip = tag_l in SKIP_TAGS
        is_hidden = (
            "hidden" in attr_map
            or attr_map.get("aria-hidden", "").strip().lower() == "true"
            or _style_is_hidden(attr_map.get("style", ""))
        )

        # Record URLs inside attributes (e.g. hidden attributes vs visible <a href>)
        if is_skip or is_hidden or self._in_skip() or self._in_hidden():
            for val in attr_map.values():
                if val:
                    self.hidden_raw_chunks.append(val)
        elif tag_l == "a" and attr_map.get("href"):
            self.visible_urls.append(attr_map["href"])

        if tag_l in VOID_TAGS:
            if tag_l in ("br", "hr") and not self._in_skip() and not self._in_hidden():
                self.visible_parts.append("\n")
            return

        self._stack.append({"tag": tag_l, "skip": is_skip, "hidden": is_hidden})
        if tag_l in BLOCK_TAGS and not self._in_skip() and not self._in_hidden():
            self.visible_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in VOID_TAGS:
            return
        # Never unwind stack on stray/mismatched closing tags
        if not any(frame["tag"] == tag_l for frame in self._stack):
            return
        while self._stack:
            frame = self._stack.pop()
            if frame["hidden"] and not self._in_hidden() and not frame["skip"]:
                self._flush_hidden_buf()
            if frame["tag"] == tag_l:
                break
        if tag_l in BLOCK_TAGS and not self._in_skip() and not self._in_hidden():
            self.visible_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_skip():
            self.hidden_raw_chunks.append(data)
        elif self._in_hidden():
            self.hidden_raw_chunks.append(data)
            self._current_hidden_buf.append(data)
        else:
            self.visible_parts.append(data)

    def handle_comment(self, data: str) -> None:
        self.hidden_raw_chunks.append(data)
        excerpt = " ".join(data.split()).strip()
        if excerpt:
            self.hidden_blocks.append(excerpt[:300])

    def close(self) -> None:
        super().close()
        self._flush_hidden_buf()
        self._stack.clear()


def _is_legitimate_arabic_zwnj(text: str, idx: int) -> bool:
    if text[idx] not in ("\u200c", "\u200d"):
        return False
    prev_ch = text[idx - 1] if idx > 0 else ""
    next_ch = text[idx + 1] if idx + 1 < len(text) else ""
    return bool(ARABIC_SCRIPT_RE.match(prev_ch) and ARABIC_SCRIPT_RE.match(next_ch))


def _strip_invisible(text: str) -> tuple[str, Dict[str, int], List[str]]:
    flags: List[str] = []
    counts = {"zero_width": 0, "bidi_tamper": 0, "bidi_general": 0, "tag": 0, "format": 0}

    preserved: List[str] = []

    def _stash_flag(match: re.Match) -> str:
        preserved.append(match.group(0))
        return f"__FLAG_EMOJI_{len(preserved) - 1}__"

    working = FLAG_EMOJI_RE.sub(_stash_flag, text)

    # Check zero-width or soft-hyphen inside Latin/alphanumeric words (exempting RTL ZWNJ/ZWJ)
    zw_tamper = False
    for idx, ch in enumerate(working):
        if ch in ZERO_WIDTH_CHARS or ch == "\u00ad":
            if 0 < idx < len(working) - 1 and working[idx - 1].isalnum() and working[idx + 1].isalnum():
                if not _is_legitimate_arabic_zwnj(working, idx):
                    zw_tamper = True
                    break
    if zw_tamper:
        flags.append("zero_width_inside_word")

    out_chars: List[str] = []
    for idx, ch in enumerate(working):
        cp = ord(ch)
        if ch in ZERO_WIDTH_CHARS:
            if _is_legitimate_arabic_zwnj(working, idx):
                out_chars.append(ch)
            else:
                counts["zero_width"] += 1
        elif ch in BIDI_TAMPER_CHARS:
            counts["bidi_tamper"] += 1
        elif ch in BIDI_GENERAL_CHARS:
            counts["bidi_general"] += 1
        elif ch in FORMAT_CHARS:
            counts["format"] += 1
        elif 0xE0000 <= cp <= 0xE007F:
            counts["tag"] += 1
        else:
            out_chars.append(ch)

    if counts["bidi_tamper"] > 0:
        flags.append("bidi_override_or_isolate")
    if counts["tag"] > 0:
        flags.append("unicode_tag_characters")

    cleaned = "".join(out_chars)
    for idx, emoji in enumerate(preserved):
        cleaned = cleaned.replace(f"__FLAG_EMOJI_{idx}__", emoji)

    return cleaned, counts, flags


def _looks_like_html(text: str) -> bool:
    return bool(re.search(r"<(?:html|body|div|p|span|script|style|input|meta|system|instructions|h[1-6])\b|<!--", text, re.IGNORECASE))


def analyze_posting(raw_content: str, job_url: Optional[str] = None, is_html: Optional[bool] = None) -> Dict[str, Any]:
    """
    Deterministically sanitize a raw job posting (HTML or text) and report integrity signals.
    """
    raw = raw_content or ""
    treat_as_html = _looks_like_html(raw) if is_html is None else is_html

    raw_tag_injections = [m.group(0).strip()[:200] for m in RAW_TAG_INJECTION_RE.finditer(raw)]

    hidden_blocks: List[str] = []
    hidden_urls: List[str] = []
    hidden_raw_text: List[str] = []

    if treat_as_html:
        cleaner = _PostingHTMLCleaner()
        cleaner.feed(raw)
        cleaner.close()
        visible_text = "".join(cleaner.visible_parts)
        hidden_blocks = cleaner.hidden_blocks
        hidden_raw_text = cleaner.hidden_raw_chunks

        visible_url_set = set(URL_RE.findall(visible_text)) | set(cleaner.visible_urls)
        for chunk in cleaner.hidden_raw_chunks:
            for url in URL_RE.findall(chunk):
                if url not in visible_url_set and url not in hidden_urls:
                    hidden_urls.append(url)
    else:
        visible_text = raw

    cleaned_text, invisible_counts, tampering_flags = _strip_invisible(visible_text)

    cleaned_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned_text.splitlines()]
    cleaned_text = "\n".join([ln for ln in cleaned_lines if ln])

    scan_lines = cleaned_text.splitlines() + hidden_blocks + hidden_raw_text + raw_tag_injections
    instruction_lines: List[str] = []
    for ln in scan_lines:
        for sub_ln in str(ln).splitlines():
            if any(pat.search(sub_ln) for pat in INSTRUCTION_PATTERNS):
                excerpt = " ".join(sub_ln.split())[:200]
                if excerpt and excerpt not in instruction_lines:
                    instruction_lines.append(excerpt)

    mixed_script_words: List[str] = []
    for word in MIXED_SCRIPT_RE.findall(cleaned_text):
        if SI_MICRO_UNIT_RE.match(word):
            continue
        if LATIN_RE.search(word) and NON_LATIN_SPOOF_RE.search(word):
            if word not in mixed_script_words:
                mixed_script_words.append(word)

    host_check = verify_source_host(job_url)

    has_targeting_signal = bool(instruction_lines or tampering_flags or mixed_script_words)
    verdict = "warning" if has_targeting_signal else "clean"

    return {
        "verdict": verdict,
        "treat_as_html": treat_as_html,
        "cleaned_text": cleaned_text,
        "hidden_blocks": hidden_blocks,
        "hidden_urls": hidden_urls,
        "invisible_counts": invisible_counts,
        "tampering_flags": tampering_flags,
        "mixed_script_words": mixed_script_words,
        "instruction_lines": instruction_lines,
        "host_check": host_check,
    }
