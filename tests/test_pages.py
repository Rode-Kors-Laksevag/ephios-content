import json
import re
from pathlib import Path

from django.contrib.contenttypes.models import ContentType
from django.test import SimpleTestCase
from django.urls import reverse
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios.extra.widgets import MarkdownTextarea
from ephios.modellogging.models import LogEntry
from ephios_content.models import News, Procedure, ProcedureCategory
from ephios_content.templatetags.content_extras import content_rich_text
from tests.conftest import WRITE_PERMISSIONS, SignedInTestCase


class CardMarkupTests(SimpleTestCase):
    """A page's text has links of its own, and a link inside a link splits the card's row."""

    def test_no_card_wraps_a_page_text_in_a_link_and_body_uses_content_rich_text(self):
        offenders = []
        raw_safe = []
        templates = Path(__file__).resolve().parents[1] / "src" / "ephios_content" / "templates"
        for template in templates.rglob("*.html"):
            markup = template.read_text(encoding="utf-8")
            if "body|safe" in markup:
                raw_safe.append(template.relative_to(templates).as_posix())
            if "body|content_rich_text" not in markup:
                continue
            stripped = re.sub(r"{% comment %}.*?{% endcomment %}", "", markup, flags=re.DOTALL)
            stripped = re.sub(r"{%.*?%}", "", stripped).strip()
            opening = re.search(r"<(\w+)", stripped)
            if opening and opening.group(1) == "a":
                offenders.append(template.relative_to(templates).as_posix())
        self.assertEqual(raw_safe, [])
        self.assertEqual(offenders, [])


def directives(response):
    policy = response.headers["Content-Security-Policy"].split("; ")
    return dict(directive.split(" ", 1) for directive in policy)


class EditorTests(SignedInTestCase):
    def test_pages_use_stock_markdown_textarea_with_no_custom_js_editor(self):
        for url_name in ("content:news_create", "content:procedure_create"):
            with self.subTest(url_name=url_name):
                response = self.client.get(reverse(url_name))
                body = response.content.decode()
                self.assertIsInstance(
                    response.context["form"].fields["body"].widget,
                    MarkdownTextarea,
                )
                self.assertNotIn("content-editor.js", body)
                self.assertNotIn("data-content-editor", body)
                self.assertEqual(directives(response)["script-src"], "'self'")

    def test_content_rich_text_renders_markdown_tables_images_and_safelinks(self):
        source = (
            "## Briefing\n\n"
            "Check **channel 2** and https://example.org/docs\n\n"
            "[Internal](/procedures/)\n\n"
            "| Item | Qty |\n"
            "| --- | --- |\n"
            "| Radio | 2 |\n\n"
            '![Depot](/content/images/1/ "Depot photo")\n\n'
            '<script>alert(1)</script><img src="/content/images/1/" onerror="alert(1)">'
        )
        rendered = str(content_rich_text(source))
        self.assertIn("<h2>Briefing</h2>", rendered)
        self.assertIn("<strong>channel 2</strong>", rendered)
        self.assertIn("<table>", rendered)
        self.assertIn("<td>Radio</td>", rendered)
        self.assertIn('src="/content/images/1/"', rendered)
        self.assertIn('alt="Depot"', rendered)
        self.assertIn(
            '<a href="https://example.org/docs" rel="noopener" target="_blank">https://example.org/docs</a>',
            rendered,
        )
        self.assertIn('<a href="/procedures/" rel="nofollow">Internal</a>', rendered)
        self.assertNotIn("<script", rendered)
        self.assertNotIn("onerror", rendered)

    def test_other_pages_with_a_nonce_keep_it_out_of_script_src(self):
        response = self.client.get(reverse("core:event_list"))
        nonce = str(response.wsgi_request.csp_nonce)
        self.assertIn(f"nonce-{nonce}", directives(response)["style-src"])
        self.assertNotIn("nonce-", directives(response)["script-src"])


class AuthorshipTests(SignedInTestCase):
    def another_writer(self, name="Other"):
        other = UserProfile.objects.create(
            email=f"{name.lower()}@example.test", display_name=name, preferred_language="en"
        )
        for permission in WRITE_PERMISSIONS:
            assign_perm(permission, other)
        return other

    def test_writing_a_page_records_who_wrote_it(self):
        self.client.post(
            reverse("content:news_create"), {"title": "Winter check", "body": "<p>Marked.</p>"}
        )
        news = News.objects.get()
        self.assertEqual(news.created_by, self.user)
        self.assertEqual(news.updated_by, self.user)

    def test_editing_keeps_the_author_and_records_the_latest_editor(self):
        self.client.post(
            reverse("content:news_create"), {"title": "Winter check", "body": "<p>Marked.</p>"}
        )
        news = News.objects.get()
        other = self.another_writer()
        self.client.force_login(other)
        self.client.post(
            reverse("content:news_edit", args=[news.pk]),
            {"title": "Winter check", "body": "<p>Marked twice.</p>"},
        )
        news.refresh_from_db()
        self.assertEqual(news.created_by, self.user)
        self.assertEqual(news.updated_by, other)
        detail = reverse("content:news_detail", args=[news.pk])
        self.assertContains(self.client.get(detail), "Member")

    def test_the_article_names_the_writer_and_the_last_editor(self):
        self.client.post(
            reverse("content:news_create"), {"title": "Winter check", "body": "<p>Marked.</p>"}
        )
        page = self.client.get(reverse("content:news_detail", args=[News.objects.get().pk]))
        self.assertContains(page, "Last updated by")
        authors = page.content.decode().split("Written by")[1]
        # Both lines stand even when the same person wrote and last changed it.
        self.assertEqual(authors.count("Member"), 2)

    def test_a_procedure_names_its_writer(self):
        self.client.post(
            reverse("content:procedure_create"),
            {"number": 1, "title": "Radio check", "body": "<p>Channel 2.</p>"},
        )
        procedure = Procedure.objects.get()
        self.assertEqual(procedure.created_by, self.user)
        self.assertContains(
            self.client.get(reverse("content:procedure_detail", args=[procedure.pk])), "Member"
        )

    def test_a_page_outlives_the_accounts_named_on_it(self):
        author = self.another_writer("Gone")
        news = News.objects.create(
            title="Winter check", body="<p>Marked.</p>", created_by=author, updated_by=author
        )
        author.delete()
        news.refresh_from_db()
        self.assertIsNone(news.created_by)
        self.assertIsNone(news.updated_by)


class ContentHistoryTests(SignedInTestCase):
    def changes_recorded_for(self, model, record, action):
        entry = LogEntry.objects.get(
            content_type=ContentType.objects.get_for_model(model),
            content_object_id=record.pk,
            action_type=action,
        )
        statements = (
            statement
            for recorder in entry.records
            for statement in (
                recorder.change_statements() if action == "change" else recorder.value_statements()
            )
        )
        return entry, {statement["label"]: str(statement["value"]) for statement in statements}

    def test_rewriting_a_page_is_recorded_as_a_change_of_text_and_nothing_of_it(self):
        assign_perm("modellogging.view_logentry", self.user)
        for kind, model, extra in (
            ("news", News, {}),
            ("procedure", Procedure, {}),
            ("procedure", Procedure, {"is_template": True}),
        ):
            with self.subTest(kind=kind, template=bool(extra)):
                record = model.objects.create(
                    title=f"History {kind}{' template' if extra else ''}",
                    body="<p>What it said before.</p>",
                    number=1 if kind == "procedure" else None,
                    **extra,
                )
                self.client.post(
                    reverse(f"content:{kind}_edit", args=[record.pk]),
                    {"number": 1, "title": record.title, "body": "<p>What it says now.</p>"},
                )
                entry, changes = self.changes_recorded_for(model, record, "change")
                self.assertEqual(changes, {"Text": "changed"})
                self.assertNotIn("What it said before", json.dumps(entry.data, default=str))
                self.assertNotIn("What it says now", json.dumps(entry.data, default=str))
                log = self.client.get(reverse("core:log"))
                self.assertContains(log, record.title)
                self.assertNotContains(log, "What it says now")

    def test_a_page_is_written_and_deleted_under_its_own_name_and_without_its_text(self):
        self.client.post(
            reverse("content:news_create"), {"title": "Winter callout", "body": "<p>Only here.</p>"}
        )
        news = News.objects.get()
        entry, values = self.changes_recorded_for(News, news, "create")
        self.assertEqual(entry.data["__str__"], "Winter callout")
        self.assertNotIn("Text", values)
        self.assertNotIn("Only here", json.dumps(entry.data, default=str))
        assign_perm("content.delete_news", self.user)
        self.client.post(reverse("content:news_delete", args=[news.pk]))
        entry, values = self.changes_recorded_for(News, news, "delete")
        self.assertEqual(entry.data["__str__"], "Winter callout")
        self.assertNotIn("Text", values)
        self.assertNotIn("Only here", json.dumps(entry.data, default=str))

    def test_category_changes_render_cleanly_in_the_stock_log(self):
        assign_perm("modellogging.view_logentry", self.user)
        category = ProcedureCategory.objects.create(title="Sea rescue")
        log = self.client.get(reverse("core:log"))
        self.assertEqual(log.status_code, 200)
        self.assertContains(log, category.title)
