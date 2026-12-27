from datetime import timedelta
from tempfile import TemporaryDirectory

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios.extra.widgets import MarkdownTextarea
from ephios_content.forms import picture_url
from ephios_content.models import ContentAttachment, ContentImage, News, Procedure
from ephios_content.signals import ABANDONED_UPLOAD, prune_pictures
from tests.conftest import SignedInTestCase, image_upload, oversized_image_upload


class PageImageTests(SignedInTestCase):
    def upload(self, kind="news", file=None):
        return self.client.post(
            reverse(f"content:{kind}_image_upload"), {"image": file or image_upload()}
        )

    def test_multiple_pictures_stay_between_paragraphs_on_both_pages_and_when_reopened(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            for kind, model, page in (
                ("news", News, "news"),
                ("procedure", Procedure, "procedure"),
            ):
                first = self.upload(kind).json()["url"]
                second = self.upload(kind).json()["url"]
                body = (
                    f"First step\n\n![First]({first})\n\n"
                    f"Second step\n\n![Second]({second})\n\nDone"
                )
                response = self.client.post(
                    reverse(f"content:{page}_create"), {"number": 1, "title": "Steps", "body": body}
                )
                self.assertEqual(response.status_code, 302)
                record = model.objects.get()
                self.assertEqual(record.body, body)
                self.assertTrue(record.images.filter(file__endswith=".webp").exists())
                edit = self.client.get(reverse(f"content:{page}_edit", args=[record.pk]))
                self.assertNotContains(edit, 'name="image"')
                self.assertIsInstance(
                    edit.context["form"].fields["body"].widget,
                    MarkdownTextarea,
                )
                self.assertEqual(edit.context["form"].initial["body"], body)
                detail = self.client.get(record.get_absolute_url())
                self.assertContains(detail, f'<img alt="First" src="{first}">', html=True)
                self.assertContains(detail, f'<img alt="Second" src="{second}">', html=True)
                picture = self.client.get(first)
                self.assertEqual(picture.status_code, 200)
                self.assertEqual(picture["Content-Type"], "image/webp")
                picture.close()

    def test_uploads_are_validated_and_require_write_access_and_csrf(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            for file in (
                oversized_image_upload(),
                SimpleUploadedFile("bad.png", b"<script>bad</script>"),
            ):
                self.assertEqual(self.upload(file=file).status_code, 400)
            self.assertFalse(ContentImage.objects.exists())
            reader = UserProfile.objects.create(email="reader@example.test")
            assign_perm("content.view_news", reader)
            self.client.force_login(reader)
            self.assertEqual(self.upload().status_code, 403)
            self.client.force_login(self.user)
            self.client.handler.enforce_csrf_checks = True
            self.assertEqual(self.upload().status_code, 403)

    def test_a_draft_upload_is_only_its_uploaders_to_embed_or_read(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            address = self.upload().json()["url"]
            # A picture is the uploader's own until a page is saved with it, whichever
            # kind of page that turns out to be.
            response = self.client.post(
                reverse("content:procedure_create"),
                {
                    "number": 1,
                    "title": "Own picture",
                    "body": f"Picture\n\n![Own]({address})",
                },
            )
            self.assertEqual(response.status_code, 302)
            other = UserProfile.objects.create(email="other-editor@example.test")
            for permission in ("content.view_news", "content.write_news"):
                assign_perm(permission, other)
            self.client.force_login(other)
            self.assertEqual(self.client.get(address).status_code, 404)
            response = self.client.post(
                reverse("content:news_create"),
                {
                    "title": "Other draft",
                    "body": f"Picture\n\n![Other]({address})",
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertFalse(News.objects.exists())
            self.client.logout()
            self.assertEqual(self.client.get(address).status_code, 302)

    def test_external_images_are_rejected_and_image_event_handlers_are_removed(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            for bad_body in (
                "Text\n\n![Remote](https://example.com/picture.png)",
                '<p>Text</p><img src="https://example.com/picture.png">',
                "Text\n\n![Bad](javascript:alert(1))",
            ):
                self.client.post(
                    reverse("content:news_create"),
                    {"title": "Remote", "body": bad_body},
                )
            self.assertFalse(News.objects.exists())
            address = self.upload().json()["url"]
            self.client.post(
                reverse("content:news_create"),
                {
                    "title": "Safe",
                    "body": f'<p>Text</p><img src="{address}" onerror="alert(1)">',
                },
            )
            news = News.objects.get()
            detail = self.client.get(news.get_absolute_url()).content.decode()
            self.assertIn(f'src="{address}"', detail)
            self.assertNotIn("onerror", detail)

    def test_a_published_picture_follows_news_access(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            picture = ContentImage.objects.store_upload(self.user, image_upload())
            news = News.objects.create(
                title="Published news", body=f'<img src="{picture_url(picture)}">'
            )
            picture.show_on(news)
            reader = UserProfile.objects.create(email="news-reader@example.test")
            assign_perm("content.view_news", reader)
            self.client.force_login(reader)

            response = self.client.get(picture_url(picture))

            self.assertEqual(response.status_code, 200)
            response.close()


class PictureCleanupTests(SignedInTestCase):
    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=directory.name))

    def upload(self, kind="news"):
        url = self.client.post(
            reverse(f"content:{kind}_image_upload"), {"image": image_upload()}
        ).json()["url"]
        return ContentImage.objects.get(pk=url.rstrip("/").rsplit("/", 1)[-1]), url

    def write_news(self, title, url):
        self.client.post(
            reverse("content:news_create"),
            {"title": title, "body": f"{title}\n\n![Picture]({url})"},
        )
        return News.objects.get(title=title)

    def stored(self, path):
        return default_storage.exists(path)

    def test_deleting_a_page_takes_the_pictures_only_it_showed(self):
        picture, url = self.upload()
        news = self.write_news("Winter callout", url)
        path = picture.file.name
        assign_perm("content.delete_news", self.user)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("content:news_delete", args=[news.pk]))
        self.assertFalse(ContentImage.objects.filter(pk=picture.pk).exists())
        self.assertFalse(self.stored(path))

    def test_a_picture_another_page_still_shows_survives_the_first_page(self):
        picture, url = self.upload()
        first = self.write_news("First", url)
        second = self.write_news("Second", url)
        path = picture.file.name
        assign_perm("content.delete_news", self.user)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("content:news_delete", args=[first.pk]))
        self.assertTrue(ContentImage.objects.filter(pk=picture.pk).exists())
        self.assertTrue(self.stored(path))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("content:news_delete", args=[second.pk]))
        self.assertFalse(ContentImage.objects.filter(pk=picture.pk).exists())
        self.assertFalse(self.stored(path))

    def test_an_edit_that_takes_a_picture_out_of_the_page_releases_it(self):
        picture, url = self.upload()
        news = self.write_news("Winter callout", url)
        path = picture.file.name
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("content:news_edit", args=[news.pk]),
                {"title": "Winter callout", "body": "<p>Written without a picture now.</p>"},
            )
        self.assertFalse(ContentImage.objects.filter(pk=picture.pk).exists())
        self.assertFalse(self.stored(path))

    def test_an_upload_no_page_saved_stays_its_uploader_own(self):
        picture, url = self.upload()
        # Nothing links it, so it is a file of the writer's and of nobody else's.
        self.assertFalse(picture.pages.exists())
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        response.close()
        other = UserProfile.objects.create(email="other-writer@example.test")
        assign_perm("content.write_news", other)
        self.client.force_login(other)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_pruning_drops_an_abandoned_page_picture_and_leaves_attachments_alone(self):
        abandoned, __ = self.upload()
        fresh, __ = self.upload()
        news = News.objects.create(title="Kept news", body="<p>Body.</p>")
        attachment = ContentAttachment.objects.create_for_page(
            self.user, news, SimpleUploadedFile("holiday.txt", b"plan"), title="Holiday plan"
        )
        stale = timezone.now() - ABANDONED_UPLOAD - timedelta(hours=1)
        ContentImage.objects.filter(pk=abandoned.pk).update(created_at=stale)
        ContentAttachment.objects.filter(pk=attachment.pk).update(created_at=stale)
        with self.captureOnCommitCallbacks(execute=True):
            prune_pictures(None)
        # The editor's abandoned upload goes; fresh uploads and attachments stay.
        self.assertFalse(ContentImage.objects.filter(pk=abandoned.pk).exists())
        self.assertFalse(self.stored(abandoned.file.name))
        self.assertTrue(ContentImage.objects.filter(pk=fresh.pk).exists())
        self.assertTrue(ContentAttachment.objects.filter(pk=attachment.pk).exists())
        self.assertTrue(self.stored(attachment.file.name))
