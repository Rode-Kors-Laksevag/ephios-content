import bleach
import markdown
from bleach.linkifier import DEFAULT_CALLBACKS
from django import template
from django.utils.safestring import mark_safe

from ephios.extra.templatetags.rich_text import (
    ALLOWED_ATTRIBUTES,
    ALLOWED_PROTOCOLS,
    ALLOWED_TAGS,
    safelink_callback,
)

register = template.Library()

CONTENT_ALLOWED_TAGS = ALLOWED_TAGS | {"img"}
CONTENT_ALLOWED_ATTRIBUTES = {
    **ALLOWED_ATTRIBUTES,
    "img": ["src", "alt", "title", "class"],
    "th": ["align", "colspan", "rowspan"],
    "td": [*ALLOWED_ATTRIBUTES["td"], "colspan", "rowspan"],
}
MARKDOWN_EXTENSIONS = [
    "markdown.extensions.sane_lists",
    "markdown.extensions.nl2br",
    "markdown.extensions.tables",
]


def compile_content_markdown(source: str, excluded_tags: str = "") -> str:
    """Compile Markdown and sanitize HTML using stock ephios rich_text allowlists plus inline images."""
    tags = CONTENT_ALLOWED_TAGS - set(excluded_tags.split(","))
    return bleach.clean(
        markdown.markdown(str(source or ""), extensions=MARKDOWN_EXTENSIONS),
        tags=tags,
        attributes=CONTENT_ALLOWED_ATTRIBUTES,
        protocols=ALLOWED_PROTOCOLS,
    )


@register.filter
def content_rich_text(text: str, excluded_tags: str = ""):
    """Render Markdown and safe HTML (including uploaded inline images) safely."""
    linker = bleach.Linker(
        parse_email=True,
        callbacks=DEFAULT_CALLBACKS + [safelink_callback],
    )
    body_md = linker.linkify(compile_content_markdown(text, excluded_tags=excluded_tags))
    return mark_safe(body_md)
