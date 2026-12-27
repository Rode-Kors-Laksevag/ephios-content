from django.conf import settings
from django.urls import reverse
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios_content.models import DocumentCategory, DocumentPage, Procedure
from tests.conftest import SignedInTestCase


class DocumentTests(SignedInTestCase):
    def setUp(self):
        super().setUp()
        for permission in ("view_document", "write_document", "delete_document"):
            assign_perm(f"content.{permission}", self.user)

    def test_documents_are_kept_apart_from_procedures(self):
        manuals = DocumentCategory.objects.create(title="Manuals")
        self.client.post(
            reverse("content:document_create"),
            {"number": 1, "title": "Boat manual", "body": "<p>Fuel.</p>", "category": manuals.pk},
        )
        document = DocumentPage.objects.get()
        self.assertEqual(document.category, manuals)
        self.assertFalse(Procedure.objects.exists())
        listing = self.client.get(reverse("content:document_list"))
        self.assertContains(listing, "001 - Boat manual")
        self.assertQuerySetEqual(listing.context["procedure_categories"], [manuals])
        self.assertNotContains(self.client.get(reverse("content:procedure_list")), "Manuals")
        self.assertContains(self.client.get(document.get_absolute_url()), "Fuel.")
        self.assertRedirects(
            self.client.post(document.get_delete_url()), reverse("content:document_list")
        )
        self.assertFalse(DocumentPage.objects.exists())

    def test_visitors_are_sent_to_the_login_page(self):
        self.client.logout()
        for name in ("procedure_list", "document_list", "document_image_upload"):
            with self.subTest(name=name):
                address = reverse(f"content:{name}")
                response = (
                    self.client.post(address) if "upload" in name else self.client.get(address)
                )
                self.assertRedirects(response, f"{settings.LOGIN_URL}?next={address}")

    def test_procedure_permissions_do_not_open_documents(self):
        reader = UserProfile.objects.create(email="reader@example.test", display_name="Reader")
        assign_perm("content.view_procedure", reader)
        self.client.force_login(reader)
        self.assertEqual(self.client.get(reverse("content:document_list")).status_code, 403)
        assign_perm("content.view_document", reader)
        self.assertEqual(self.client.get(reverse("content:document_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("content:document_create")).status_code, 403)
