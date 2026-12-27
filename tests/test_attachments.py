from tempfile import TemporaryDirectory

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios_content.models import ContentAttachment, ContentImage, News, Procedure
from tests.conftest import SignedInTestCase, image_upload


class PageAttachmentTests(SignedInTestCase):
    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=directory.name))

    def test_a_page_carries_the_files_attached_to_it(self):
        for page, model in (("news", News), ("procedure", Procedure)):
            with self.subTest(page=page):
                record = model.objects.create(title="Winter check", body="<p>Marked.</p>")
                response = self.client.post(
                    reverse(f"content:{page}_edit", args=[record.pk]),
                    {
                        "number": 1,
                        "title": record.title,
                        "body": record.body,
                        "attachments-upload": SimpleUploadedFile("plan.txt", b"the plan"),
                    },
                )
                self.assertEqual(response.status_code, 302)
                attachment = record.attachments.get()
                self.assertEqual(attachment.filename, "plan.txt")
                address = reverse("content:attachment_download", args=[attachment.pk])
                self.assertContains(self.client.get(record.get_absolute_url()), address)
                # Whoever may read the page may fetch what it carries.
                served = self.client.get(address)
                self.assertEqual(served.status_code, 200)
                self.assertEqual(b"".join(served.streaming_content), b"the plan")
                served.close()

    def test_a_file_can_be_attached_when_creating_a_page(self):
        response = self.client.post(
            reverse("content:news_create"),
            {
                "title": "New briefing",
                "body": "<p>See file.</p>",
                "attachments-upload": SimpleUploadedFile("briefing.txt", b"details"),
            },
        )
        self.assertEqual(response.status_code, 302)
        news = News.objects.get(title="New briefing")
        self.assertEqual(news.attachments.get().filename, "briefing.txt")

    def test_a_file_the_page_lets_go_of_is_deleted(self):
        news = News.objects.create(title="Winter check", body="<p>Marked.</p>")
        self.client.post(
            reverse("content:news_edit", args=[news.pk]),
            {
                "title": news.title,
                "body": news.body,
                "attachments-upload": SimpleUploadedFile("plan.txt", b"the plan"),
            },
        )
        carried = news.attachments.get()
        path = carried.file.name

        with self.captureOnCommitCallbacks(execute=True):
            # Taking it off the list of attached files is what lets it go.
            self.client.post(
                reverse("content:news_edit", args=[news.pk]),
                {
                    "title": news.title,
                    "body": news.body,
                    "attachments-attachments": [],
                },
            )

        self.assertFalse(news.attachments.exists())
        self.assertFalse(ContentAttachment.objects.filter(pk=carried.pk).exists())
        self.assertFalse(default_storage.exists(path))

    def test_deleting_a_page_deletes_its_attached_files(self):
        news = News.objects.create(title="Winter check", body="<p>Marked.</p>")
        self.client.post(
            reverse("content:news_edit", args=[news.pk]),
            {
                "title": news.title,
                "body": news.body,
                "attachments-upload": SimpleUploadedFile("plan.txt", b"the plan"),
            },
        )
        carried = news.attachments.get()
        path = carried.file.name
        assign_perm("content.delete_news", self.user)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("content:news_delete", args=[news.pk]))
        self.assertFalse(ContentAttachment.objects.filter(pk=carried.pk).exists())
        self.assertFalse(default_storage.exists(path))

    def test_attaching_a_file_leaves_the_pages_own_picture_alone(self):
        news = News.objects.create(title="Winter check", body="<p>Marked.</p>")
        self.client.post(
            reverse("content:news_edit", args=[news.pk]),
            {
                "title": news.title,
                "body": news.body,
                "cover": image_upload(),
            },
        )
        news.refresh_from_db()
        cover = news.cover
        self.assertIsNotNone(cover)

        self.client.post(
            reverse("content:news_edit", args=[news.pk]),
            {
                "title": news.title,
                "body": news.body,
                "attachments-upload": SimpleUploadedFile("plan.txt", b"the plan"),
            },
        )

        news.refresh_from_db()
        # The cover is the page's text, so attaching a file neither lists nor drops it.
        self.assertEqual(news.cover, cover)
        self.assertTrue(ContentImage.objects.filter(pk=cover.pk).exists())
        self.assertEqual([att.filename for att in news.attachments.all()], ["plan.txt"])
        # The list names what the page carries, so no picture of its own stands in it.
        offered = self.client.get(reverse("content:news_edit", args=[news.pk]))
        listed = offered.context["plugin_forms"][0].fields["attachments"].queryset
        self.assertEqual([att.filename for att in listed], ["plan.txt"])

    def test_a_page_names_a_file_it_carries_by_its_own_name(self):
        news = News.objects.create(title="Winter check", body="<p>Marked.</p>")
        self.client.post(
            reverse("content:news_edit", args=[news.pk]),
            {
                "title": news.title,
                "body": news.body,
                "attachments-upload": SimpleUploadedFile("vinter plan.txt", b"the plan"),
            },
        )
        attachment = ContentAttachment.objects.get(filename="vinter plan.txt")
        attachment.title = "Renamed title"
        attachment.save(update_fields=["title"])
        # A badge reads the file's own name.
        page = self.client.get(reverse("content:news_detail", args=[news.pk]))
        self.assertContains(page, "vinter plan.txt")
        self.assertNotContains(page, "Renamed title")

    def test_attachment_download_follows_page_view_permissions(self):
        news = News.objects.create(title="Members only", body="<p>Secret.</p>")
        self.client.post(
            reverse("content:news_edit", args=[news.pk]),
            {
                "title": news.title,
                "body": news.body,
                "attachments-upload": SimpleUploadedFile("secret.txt", b"secret"),
            },
        )
        address = news.attachments.get().get_absolute_url()
        outsider = UserProfile.objects.create(email="outsider@example.test")
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(address).status_code, 404)
        assign_perm("content.view_news", outsider)
        served = self.client.get(address)
        self.assertEqual(served.status_code, 200)
        served.close()
