from django.contrib.auth.models import Group
from django.urls import reverse
from guardian.shortcuts import assign_perm, remove_perm

from ephios.core.models import UserProfile
from ephios.plugins.pages.models import Page as FooterPage
from ephios_content.models import DocumentPage, News, Procedure
from tests.conftest import ContentTestCase


class CapabilityTests(ContentTestCase):
    def setUp(self):
        super().setUp()
        self.user = UserProfile.objects.create(
            email="member@example.test", display_name="Member", preferred_language="en"
        )
        self.client.force_login(self.user)
        self.news = News.objects.create(title="Winter check", body="<p>Marked.</p>")
        self.procedure = Procedure.objects.create(title="Radio check", body="<p>Channel 2.</p>")

    def test_reading_news_needs_the_news_view_permission(self):
        self.assertEqual(self.client.get(reverse("content:news_list")).status_code, 403)
        assign_perm("content.view_news", self.user)
        self.assertEqual(self.client.get(reverse("content:news_list")).status_code, 200)

    def test_reading_a_news_article_needs_the_news_view_permission(self):
        detail = self.news.get_absolute_url()
        self.assertEqual(self.client.get(detail).status_code, 403)
        assign_perm("content.view_news", self.user)
        self.assertEqual(self.client.get(detail).status_code, 200)
        edit = reverse("content:news_edit", args=[self.news.pk])
        self.assertNotContains(self.client.get(detail), edit)
        assign_perm("content.write_news", self.user)
        self.assertNotContains(self.client.get(detail), edit)
        self.assertContains(self.client.get(reverse("content:news_list")), edit)

    def test_writing_news_needs_its_own_permission(self):
        assign_perm("content.view_news", self.user)
        self.assertEqual(self.client.get(reverse("content:news_create")).status_code, 403)
        edit = reverse("content:news_edit", args=[self.news.pk])
        self.assertEqual(self.client.get(edit).status_code, 403)
        assign_perm("content.write_news", self.user)
        self.assertEqual(self.client.get(reverse("content:news_create")).status_code, 200)
        self.assertEqual(self.client.get(edit).status_code, 200)
        remove_perm("content.write_news", self.user)
        self.assertEqual(
            self.client.post(
                reverse("content:news_create"),
                {
                    "title": "Denied",
                    "body": "<p>Denied.</p>",
                },
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(edit, {"title": "Denied", "body": "<p>Denied.</p>"}).status_code, 403
        )

    def test_reading_procedures_needs_the_procedure_view_permission(self):
        detail = reverse("content:procedure_detail", args=[self.procedure.pk])
        self.assertEqual(self.client.get(reverse("content:procedure_list")).status_code, 403)
        self.assertEqual(self.client.get(detail).status_code, 403)
        assign_perm("content.view_procedure", self.user)
        self.assertEqual(self.client.get(reverse("content:procedure_list")).status_code, 200)
        self.assertEqual(self.client.get(detail).status_code, 200)

    def test_category_management_uses_the_existing_global_procedure_edit_permission(self):
        address = reverse("content:procedure_categories")
        assign_perm("content.view_procedure", self.user)
        assign_perm("content.write_template_procedure", self.user)
        self.assertEqual(self.client.get(address).status_code, 403)
        self.assertEqual(self.client.post(address, {}).status_code, 403)
        editors = Group.objects.create(name="Procedure editors")
        self.user.groups.add(editors)
        assign_perm("content.write_procedure", editors)
        self.assertEqual(self.client.get(address).status_code, 200)

    def test_news_permissions_do_not_open_procedures(self):
        for permission in ("content.view_news", "content.write_news"):
            assign_perm(permission, self.user)
        self.assertEqual(self.client.get(reverse("content:procedure_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("content:procedure_create")).status_code, 403)

    def test_creating_a_template_needs_the_template_permission(self):
        for permission in ("content.view_procedure", "content.write_procedure"):
            assign_perm(permission, self.user)
        address = reverse("content:procedure_create") + "?as=template"
        self.assertNotContains(
            self.client.get(reverse("content:procedure_list")), f'href="{address}"'
        )
        self.assertNotContains(
            self.client.get(reverse("content:procedure_create")), "id_is_template"
        )
        # Neither the query string nor a forged field grants template creation.
        response = self.client.post(
            address,
            {"title": "Boat callout", "is_template": "on", "body": "<p>Fuel first.</p>"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Procedure.objects.filter(title="Boat callout").exists())
        assign_perm("content.write_template_procedure", self.user)
        self.assertContains(self.client.get(reverse("content:procedure_list")), f'href="{address}"')
        self.client.post(
            address, {"number": 1, "title": "Boat template", "body": "<p>Fuel first.</p>"}
        )
        self.assertTrue(Procedure.objects.get(title="Boat template").is_template)

    def test_template_view_is_separate_from_procedures_and_controls_direct_urls(self):
        template = Procedure.objects.create(
            title="Template only", body="<p>Template text.</p>", is_template=True
        )
        assign_perm("content.view_procedure", self.user)
        self.assertNotContains(self.client.get(reverse("content:procedure_list")), "Template only")
        self.assertEqual(self.client.get(template.get_absolute_url()).status_code, 403)
        assign_perm("content.write_procedure", self.user)
        for chosen in (str(template.pk), "unknown"):
            self.assertEqual(
                self.client.get(
                    reverse("content:procedure_create") + "?template=" + chosen
                ).status_code,
                403,
            )
        assign_perm("content.view_template_procedure", self.user)
        remove_perm("content.view_procedure", self.user)
        listing = self.client.get(reverse("content:procedure_list"))
        self.assertContains(listing, "Template only")
        self.assertNotContains(listing, "Radio check")
        self.assertContains(self.client.get(template.get_absolute_url()), "Template text.")
        self.assertEqual(self.client.get(self.procedure.get_absolute_url()).status_code, 403)
        self.assertContains(
            self.client.get(reverse("content:procedure_create") + f"?template={template.pk}"),
            "Template text.",
        )

    def test_template_writing_and_editing_do_not_grant_procedure_writing(self):
        address = reverse("content:procedure_create") + "?as=template"
        payload = {"number": 1, "title": "Template only", "body": "<p>Template text.</p>"}
        self.assertEqual(self.client.post(address, payload).status_code, 403)
        assign_perm("content.write_template_procedure", self.user)
        self.assertEqual(self.client.get(address).status_code, 200)
        self.assertEqual(self.client.post(address, payload).status_code, 302)
        template = Procedure.objects.get(title="Template only")
        self.assertTrue(template.is_template)
        self.assertEqual(self.client.get(reverse("content:procedure_create")).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("content:procedure_edit", args=[self.procedure.pk]), payload
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("content:procedure_edit", args=[template.pk]), payload
            ).status_code,
            302,
        )
        template.refresh_from_db()
        self.assertTrue(template.is_template)

    def test_procedure_editing_cannot_bypass_template_permissions(self):
        template = Procedure.objects.create(
            title="Template only", body="<p>Template text.</p>", is_template=True
        )
        assign_perm("content.write_procedure", self.user)
        payload = {"number": 1, "title": "Changed", "body": "<p>Changed.</p>"}
        self.assertEqual(
            self.client.post(
                reverse("content:procedure_edit", args=[template.pk]), payload
            ).status_code,
            403,
        )
        self.client.post(
            reverse("content:procedure_edit", args=[self.procedure.pk]),
            payload | {"is_template": "on"},
        )
        self.procedure.refresh_from_db()
        self.assertFalse(self.procedure.is_template)

    def test_the_start_page_holds_back_news_from_whoever_may_not_read_it(self):
        News.objects.create(title="Winter check", body="<p>Marked.</p>", important=True)
        self.assertNotContains(self.client.get("/"), "Winter check")
        assign_perm("content.view_news", self.user)
        self.assertContains(self.client.get("/"), "Winter check")


class PageVisibilityTests(ContentTestCase):
    def test_group_restrictions_and_responsibility_apply_to_pages_and_templates(self):
        crew = Group.objects.create(name="Crew")
        outsider, member, editor = (
            UserProfile.objects.create(email=f"{name}@example.test")
            for name in ("outsider", "member", "editor")
        )
        member.groups.add(crew)
        for model in (Procedure, DocumentPage):
            for user in (outsider, member, editor):
                assign_perm(f"content.view_{model.KIND}", user)
                assign_perm(f"content.view_template_{model.KIND}", user)
        for model in (Procedure, DocumentPage):
            for is_template in (False, True):
                with self.subTest(kind=model.KIND, is_template=is_template):
                    public, restricted, assigned = (
                        model.objects.create(title=title, is_template=is_template)
                        for title in ("Public", "Restricted", "Assigned")
                    )
                    # Edit grants alone must not restrict a page's readers.
                    assign_perm("content.change_page", crew, public)
                    for page in (restricted, assigned):
                        assign_perm("content.view_page", crew, page)
                    assign_perm("content.change_page", editor, assigned)
                    pages = model.objects.filter(pk__in=[public.pk, restricted.pk, assigned.pk])
                    for user, expected in (
                        (outsider, [public]),
                        (member, [public, restricted, assigned]),
                        (editor, [public, assigned]),
                    ):
                        with self.subTest(user=user.email):
                            self.assertCountEqual(pages.accessible_to(user, "view"), expected)
                            with_actions = list(pages.viewable_by(user).with_actions(user))
                            self.assertCountEqual(with_actions, expected)
                            if user == editor:
                                self.assertEqual(
                                    {page.pk: page.can_change for page in with_actions},
                                    {public.pk: False, assigned.pk: True},
                                )

    def test_another_models_group_permission_does_not_restrict_a_page_with_the_same_id(self):
        reader = UserProfile.objects.create(email="reader@example.test")
        assign_perm("content.view_procedure", reader)
        procedure = Procedure.objects.create(title="Public procedure")
        footer = FooterPage.objects.create(pk=procedure.pk, title="Footer page", slug="footer")
        crew = Group.objects.create(name="Crew")
        assign_perm("pages.view_page", crew, footer)

        self.assertQuerySetEqual(Procedure.objects.accessible_to(reader, "view"), [procedure])
