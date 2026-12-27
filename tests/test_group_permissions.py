from django.conf import settings
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse
from guardian.shortcuts import assign_perm, remove_perm

from ephios.core.forms.users import GroupForm
from ephios.core.models import UserProfile
from ephios.core.signals import nav_link, register_group_permission_fields
from ephios_content.models import DocumentPage, News, Procedure
from tests.conftest import ContentTestCase, only


class ContentGroupPermissionsTests(ContentTestCase):
    def setUp(self):
        super().setUp()
        self.admin = UserProfile.objects.create(
            email="admin@example.test", is_superuser=True, preferred_language="en"
        )
        self.member = UserProfile.objects.create(
            email="member@example.test", preferred_language="en"
        )
        self.group = Group.objects.create(name="Content team")
        self.group.user_set.add(self.member)
        self.client.force_login(self.admin)
        self.member_client = Client()
        self.member_client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        self.member_client.force_login(self.member)

    def test_each_group_checkbox_grants_and_revokes_only_its_capabilities(self):
        news = News.objects.create(title="News")
        procedure = Procedure.objects.create(title="Procedure")
        template = Procedure.objects.create(title="Template", is_template=True)
        document = DocumentPage.objects.create(title="Document")
        options = (
            ("news_view", ("content.view_news",), (reverse("content:news_list"),)),
            (
                "news_write",
                ("content.write_news", "content.delete_news"),
                (
                    reverse("content:news_create"),
                    reverse("content:news_delete", args=[news.pk]),
                ),
            ),
            ("procedure_view", ("content.view_procedure",), (procedure.get_absolute_url(),)),
            (
                "procedure_write",
                (
                    "content.write_procedure",
                    "content.delete_procedure",
                    "content.view_template_procedure",
                    "content.write_template_procedure",
                    "content.delete_template_procedure",
                ),
                (
                    reverse("content:procedure_create"),
                    reverse("content:procedure_delete", args=[procedure.pk]),
                    template.get_absolute_url(),
                    reverse("content:procedure_create") + "?as=template",
                    reverse("content:procedure_delete", args=[template.pk]),
                ),
            ),
            ("document_view", ("content.view_document",), (document.get_absolute_url(),)),
            (
                "document_write",
                (
                    "content.write_document",
                    "content.delete_document",
                    "content.view_template_document",
                    "content.write_template_document",
                    "content.delete_template_document",
                ),
                (
                    reverse("content:document_create"),
                    reverse("content:document_delete", args=[document.pk]),
                ),
            ),
        )
        group_url = reverse("core:group_edit", args=[self.group.pk])
        data = {"name": self.group.name, "users": [self.member.pk]}
        with only("ephios_content"):
            for field, permissions, addresses in options:
                with self.subTest(field=field):
                    self.assertEqual(
                        self.client.post(group_url, data | {field: "on"}).status_code, 302
                    )
                    member = UserProfile.objects.get(pk=self.member.pk)
                    for _, others, _ in options:
                        for other_permission in others:
                            self.assertEqual(
                                member.has_perm(other_permission),
                                others == permissions,
                            )
                    for address in addresses:
                        self.assertEqual(self.member_client.get(address).status_code, 200)
                    self.assertEqual(self.client.post(group_url, data).status_code, 302)
                    for address in addresses:
                        self.assertEqual(self.member_client.get(address).status_code, 403)

    def test_plugin_switch_controls_permission_hooks_and_navigation(self):
        for permission in (
            "content.view_news",
            "content.view_procedure",
            "content.view_document",
        ):
            assign_perm(permission, self.member)
        with only("ephios_content"):
            fields = GroupForm(instance=self.group).fields
            self.assertIn("news_write", fields)
            self.assertIn("procedure_write", fields)
            self.assertIn("document_write", fields)
            home = self.member_client.get("/")
            self.assertContains(home, 'href="/news/"')
            self.assertContains(home, 'href="/procedures/"')
            self.assertContains(home, 'href="/content/documents/"')
            nav_items = [
                item
                for _, items in nav_link.send(None, request=home.wsgi_request)
                for item in items
                if item["url"] in ("/news/", "/procedures/", "/content/documents/")
            ]
            self.assertEqual(len(nav_items), 3)
            for item in nav_items:
                self.assertEqual(set(item.keys()), {"label", "url", "active"})
            remove_perm("content.view_procedure", self.member)
            assign_perm("content.view_template_procedure", self.member)
            self.assertContains(self.member_client.get("/"), 'href="/procedures/"')
        with only():
            self.assertEqual(register_group_permission_fields.send(None), [])
            fields = GroupForm(instance=self.group).fields
            self.assertNotIn("news_write", fields)
            self.assertNotIn("procedure_write", fields)
            self.assertNotIn("document_write", fields)
            self.client.post(
                reverse("core:group_edit", args=[self.group.pk]),
                {
                    "name": self.group.name,
                    "users": [self.member.pk],
                    "news_write": "on",
                },
            )
            self.assertFalse(self.member.has_perm("content.write_news"))
            home = self.member_client.get("/")
            self.assertNotContains(home, 'href="/news/"')
            self.assertNotContains(home, 'href="/procedures/"')
            self.assertNotContains(home, 'href="/content/documents/"')
