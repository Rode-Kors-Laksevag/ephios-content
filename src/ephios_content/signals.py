from datetime import timedelta

from django.dispatch import receiver
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from ephios.core import signals as core_signals
from ephios.core.signals import (
    HTML_HEAD,
    HTML_HOMEPAGE_INFO,
    insert_html,
    nav_link,
    periodic_signal,
    register_group_permission_fields,
)
from ephios.extra.permissions import PermissionField
from ephios.modellogging.recorders import register_log_recorders
from ephios_content.models import (
    ContentImage,
    CoverLogRecorder,
    DocumentPage,
    News,
    Procedure,
    TextChangeLogRecorder,
)

IMPORTANT_NEWS_COUNT = 3
HOME_BUTTONS = (
    ("news", _("All news"), "fa-newspaper", 10),
    ("procedure", _("Procedures"), "fa-book", 30),
    ("document", _("Documents"), "fa-file-alt", 40),
)
NAV_ITEMS = (
    (News, "news", _("News")),
    (Procedure, "procedure", _("Procedures")),
    (DocumentPage, "document", _("Documents")),
)
# The group permission fields of each page kind: view/write labels, help texts, and write verbs.
PAGE_GRANTS = {
    "news": (
        _("Can view news"),
        _("If checked, users in this group can view news."),
        _("Can write and edit news"),
        _("If checked, users in this group can write, edit and delete news."),
        ("write", "delete"),
    ),
    "procedure": (
        _("Can view procedures"),
        _("If checked, users in this group can view procedures."),
        _("Can write and edit procedures"),
        _("If checked, users in this group can write, edit and delete procedures and templates."),
        ("write", "delete", "view_template", "write_template", "delete_template"),
    ),
    "document": (
        _("Can view documents"),
        _("If checked, users in this group can view documents."),
        _("Can write and edit documents"),
        _("If checked, users in this group can write, edit and delete documents and templates."),
        ("write", "delete", "view_template", "write_template", "delete_template"),
    ),
}
ABANDONED_UPLOAD = timedelta(days=1)


@receiver(
    register_group_permission_fields,
    dispatch_uid="ephios_content.signals.group_permission_fields",
)
def group_permission_fields(sender, **kwargs):
    fields = []
    for kind, (view, view_help, write, write_help, verbs) in PAGE_GRANTS.items():
        fields += [
            (
                f"{kind}_view",
                PermissionField(
                    label=view, help_text=view_help, permissions=[f"content.view_{kind}"]
                ),
            ),
            (
                f"{kind}_write",
                PermissionField(
                    label=write,
                    help_text=write_help,
                    permissions=[f"content.{verb}_{kind}" for verb in verbs],
                ),
            ),
        ]
    return fields


@receiver(register_log_recorders, dispatch_uid="ephios_content.signals.log_recorders")
def log_recorders(sender, **kwargs):
    return [TextChangeLogRecorder, CoverLogRecorder]


@receiver(periodic_signal, dispatch_uid="ephios_content.signals.prune_pictures")
def prune_pictures(sender, **kwargs):
    abandoned = timezone.now() - ABANDONED_UPLOAD
    for picture in ContentImage.objects.filter(
        pages__isnull=True, cover_pages__isnull=True, created_at__lt=abandoned
    ):
        picture.delete_if_unused()


@receiver(nav_link, dispatch_uid="ephios_content.signals.register_nav_links")
def register_nav_links(sender, request, **kwargs):
    match = request.resolver_match
    in_content = bool(match and match.app_name == "content")
    url_name = match.url_name if in_content else ""
    links = []
    for model, kind, label in NAV_ITEMS:
        if model.objects.reachable(request.user, "view"):
            links.append({
                "label": label,
                "url": reverse(f"content:{kind}_list"),
                "active": in_content and url_name.startswith(f"{kind}_"),
            })
    return links


if (page_buttons := getattr(core_signals, "page_buttons", None)) is not None:

    @receiver(page_buttons, dispatch_uid="ephios_content.signals.offer_buttons")
    def offer_buttons(sender, request, page, **kwargs):
        if page != "home_more":
            return []
        return [
            {
                "label": label,
                "icon": icon,
                "url": reverse(f"content:{kind}_list"),
                "sort": sort,
                "any_permissions": (f"content.view_{kind}", f"content.view_template_{kind}"),
            }
            for kind, label, icon, sort in HOME_BUTTONS
        ]


@receiver(
    insert_html,
    sender=HTML_HEAD,
    dispatch_uid="ephios_content.signals.content_stylesheet",
)
def content_stylesheet(sender, request, **kwargs):
    return format_html(
        '<link type="text/css" rel="stylesheet" href="{}?v=2">', static("content/content.css")
    )


@receiver(
    insert_html,
    sender=HTML_HOMEPAGE_INFO,
    dispatch_uid="ephios_content.signals.important_news",
)
def important_news(sender, request, **kwargs):
    news = News.objects.filter(important=True).accessible_to(request.user, "view")
    items = list(news.with_actions(request.user)[:IMPORTANT_NEWS_COUNT])
    if not items:
        return ""
    return format_html(
        '<div class="mb-3">{}</div>',
        render_to_string("content/home_news.html", {"news_items": items}),
    )
