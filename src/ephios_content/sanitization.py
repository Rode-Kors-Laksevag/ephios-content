"""HTML sanitization for rich-text page bodies using bleach."""

import re

import bleach

# Headings start at level two; the page title is the level-one heading.
ALLOWED_TAGS = frozenset({
    "h2",
    "h3",
    "h4",
    "p",
    "br",
    "strong",
    "em",
    "ul",
    "ol",
    "li",
    "blockquote",
    "hr",
    "a",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "img",
})

ALLOWED_ALIGN_CLASSES = frozenset({"text-start", "text-center", "text-end"})


def _allow_align_class(tag, name, value):
    if name != "class":
        return False
    classes = value.split()
    return bool(classes) and all(cls in ALLOWED_ALIGN_CLASSES for cls in classes)


ALLOWED_ATTRIBUTES = {
    "a": ["href", "title"],
    "img": ["src", "alt", "title"],
    "th": ["colspan", "rowspan"],
    "td": ["colspan", "rowspan"],
    "p": _allow_align_class,
    "h2": _allow_align_class,
    "h3": _allow_align_class,
    "h4": _allow_align_class,
}

ALLOWED_PROTOCOLS = frozenset({"http", "https", "mailto", "tel"})

_STRIP_BLOCK_ELEMENTS_RE = re.compile(r"(?is)<(script|style)\b[^>]*>.*?</\1>")


def sanitize_html(value: str) -> str:
    """Sanitize rich HTML content, keeping only safe structural tags and attributes."""
    if not value:
        return ""
    cleaned = _STRIP_BLOCK_ELEMENTS_RE.sub("", value)
    return bleach.clean(
        cleaned,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols=ALLOWED_PROTOCOLS,
        strip=True,
        strip_comments=True,
    )
