from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios.modellogging.models import LogEntry
from ephios.modellogging.recorders import InstanceActionType
from ephios_content.models import News, Procedure
from tests.conftest import ContentTestCase


class ContentDeletionTests(ContentTestCase):
    def setUp(self):
        super().setUp()
        self.user = UserProfile.objects.create(
            email="editor@example.test", display_name="Editor", preferred_language="en"
        )
        self.client.force_login(self.user)

    def test_each_delete_permission_controls_confirmation_and_post_and_records_history(self):
        assign_perm("modellogging.view_logentry", self.user)
        for kind, model, extra, suffix in (
            ("news", News, {}, "news"),
            ("procedure", Procedure, {}, "procedure"),
            ("procedure", Procedure, {"is_template": True}, "template_procedure"),
        ):
            with self.subTest(suffix=suffix):
                record = model.objects.create(
                    title=f"Delete {suffix}", body="<p>Recorded text.</p>", **extra
                )
                record_id = record.pk
                address = reverse(f"content:{kind}_delete", args=[record_id])
                entries = LogEntry.objects.filter(
                    content_type=ContentType.objects.get_for_model(model),
                    content_object_id=record_id,
                    action_type=InstanceActionType.DELETE,
                )
                # Writing and deleting are distinct; another content type's delete grant does not help.
                assign_perm(f"content.write_{suffix}", self.user)
                self.assertEqual(self.client.get(address).status_code, 403)
                self.assertEqual(self.client.post(address).status_code, 403)
                self.assertTrue(model.objects.filter(pk=record_id).exists())
                self.assertFalse(entries.exists())
                assign_perm(f"content.delete_{suffix}", self.user)
                self.assertContains(self.client.get(address), record.title)
                self.assertTrue(model.objects.filter(pk=record_id).exists())
                self.client.handler.enforce_csrf_checks = True
                self.assertEqual(self.client.post(address).status_code, 403)
                self.client.handler.enforce_csrf_checks = False
                self.assertEqual(self.client.delete(address).status_code, 405)
                self.assertEqual(self.client.post(address).status_code, 302)
                self.assertFalse(model.objects.filter(pk=record_id).exists())
                entry = entries.get()
                self.assertEqual(entry.user_id, self.user.pk)
                self.assertEqual(entry.data["__str__"], record.title)
                self.assertTrue(entry.request_id)
                self.assertContains(self.client.get(reverse("core:log")), record.title)

    def test_delete_buttons_follow_the_matching_permission(self):
        news = News.objects.create(title="News")
        procedure = Procedure.objects.create(title="Procedure")
        template = Procedure.objects.create(title="Template", is_template=True)
        # Reading opens the list; writing opens the editor.
        for permission in (
            "content.view_news",
            "content.write_news",
            "content.view_procedure",
            "content.write_procedure",
            "content.view_template_procedure",
            "content.write_template_procedure",
        ):
            assign_perm(permission, self.user)
        for record, suffix, kind in (
            (news, "news", "news"),
            (procedure, "procedure", "procedure"),
            (template, "template_procedure", "procedure"),
        ):
            address = reverse(f"content:{kind}_delete", args=[record.pk])
            editor = reverse(f"content:{kind}_edit", args=[record.pk])
            listing = reverse(f"content:{kind}_list")
            # Delete belongs to the card and requires the matching delete permission.
            self.assertNotContains(self.client.get(listing), address)
            self.assertNotContains(self.client.get(editor), address)
            assign_perm(f"content.delete_{suffix}", self.user)
            self.assertContains(self.client.get(listing), address)
            self.assertNotContains(self.client.get(editor), address)
