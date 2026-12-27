from tempfile import TemporaryDirectory

from django.core.files.storage import default_storage
from django.test import override_settings
from django.urls import reverse
from guardian.shortcuts import assign_perm
from PIL import Image

from ephios.core.models import UserProfile
from ephios_content.forms import MAX_PICTURE_SIDE, picture_url
from ephios_content.models import ContentImage, News, Procedure
from tests.conftest import SignedInTestCase, image_upload


class CoverPictureTests(SignedInTestCase):
    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=directory.name))

    def write(self, page="news", **extra):
        self.client.post(
            reverse(f"content:{page}_create"),
            {"number": 1, "title": "Winter check", "body": "<p>Marked.</p>", **extra},
        )
        return (News if page == "news" else Procedure).objects.get()

    def test_a_cover_is_stored_with_the_page_and_shown_in_its_list(self):
        for page in ("news", "procedure"):
            with self.subTest(page=page):
                record = self.write(page, cover=image_upload())
                self.assertTrue(record.cover.file.name.endswith(".webp"))
                self.assertContains(
                    self.client.get(reverse(f"content:{page}_list")),
                    picture_url(record.cover),
                )
                self.assertTrue(record.images.filter(pk=record.cover.pk).exists())

    def test_a_cover_is_taken_off_by_its_own_cross(self):
        record = self.write(cover=image_upload())
        cover, edit = record.cover, reverse("content:news_edit", args=[record.pk])
        self.assertContains(self.client.get(edit), 'name="remove_cover"')
        self.assertContains(self.client.get(edit), 'class="page-cover')
        self.client.post(
            edit, {"title": record.title, "body": "<p>Marked.</p>", "remove_cover": "on"}
        )
        record.refresh_from_db()
        self.assertIsNone(record.cover)
        self.assertFalse(ContentImage.objects.filter(pk=cover.pk).exists())

    def test_the_start_page_shows_an_important_article_with_its_cover(self):
        record = self.write(cover=image_upload())
        News.objects.filter(pk=record.pk).update(important=True)
        self.assertContains(self.client.get("/"), picture_url(record.cover))

    def test_a_picture_larger_than_a_page_shows_is_stored_smaller(self):
        news = self.write("news", cover=image_upload("wide.png", (2400, 1600)))
        with news.cover.file.open("rb") as fp, Image.open(fp) as stored:
            self.assertEqual(stored.width, MAX_PICTURE_SIDE)
            # The shape it was taken in is the shape it keeps.
            self.assertEqual(stored.height, MAX_PICTURE_SIDE * 1600 // 2400)

    def test_a_reader_of_the_page_may_see_its_cover(self):
        for page, permission in (
            ("news", "content.view_news"),
            ("procedure", "content.view_procedure"),
        ):
            with self.subTest(page=page):
                record = self.write(page, cover=image_upload())
                reader = UserProfile.objects.create(email=f"reader-{page}@example.test")
                self.client.force_login(reader)
                self.assertEqual(self.client.get(picture_url(record.cover)).status_code, 404)
                assign_perm(permission, reader)
                response = self.client.get(picture_url(record.cover))
                self.assertEqual(response.status_code, 200)
                response.close()
                self.client.force_login(self.user)

    def test_deleting_the_page_takes_its_cover_with_it(self):
        for page, kind in (("news", "news"), ("procedure", "procedure")):
            with self.subTest(page=page):
                record = self.write(page, cover=image_upload())
                path = record.cover.file.name
                assign_perm(f"content.delete_{kind}", self.user)
                with self.captureOnCommitCallbacks(execute=True):
                    self.client.post(reverse(f"content:{page}_delete", args=[record.pk]))
                # A template is a procedure, so it goes the same way.
                self.assertFalse(ContentImage.objects.exists())
                self.assertFalse(default_storage.exists(path))

    def test_a_new_cover_takes_the_old_ones_place_and_its_file(self):
        for page in ("news", "procedure"):
            with self.subTest(page=page):
                record = self.write(page, cover=image_upload())
                first = record.cover
                path = first.file.name
                with self.captureOnCommitCallbacks(execute=True):
                    self.client.post(
                        reverse(f"content:{page}_edit", args=[record.pk]),
                        {
                            "number": 1,
                            "title": record.title,
                            "body": record.body,
                            "cover": image_upload("other.png", (20, 20)),
                        },
                    )
                record.refresh_from_db()
                self.assertIsNotNone(record.cover)
                self.assertNotEqual(record.cover, first)
                self.assertFalse(ContentImage.objects.filter(pk=first.pk).exists())
                self.assertFalse(default_storage.exists(path))
