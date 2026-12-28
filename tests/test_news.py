from django.urls import reverse

from ephios_content.models import News, Procedure
from tests.conftest import SignedInTestCase


class NewsTests(SignedInTestCase):
    def test_both_sections_are_on_the_news_page(self):
        News.objects.create(
            title="Winter check", body="<p>Every box is marked.</p>", important=True
        )
        News.objects.create(title="Board minutes", body="<p>September minutes.</p>")
        body = self.client.get(reverse("content:news_list")).content.decode()
        self.assertIn("Important news", body)
        self.assertIn("Winter check", body)
        self.assertIn("Board minutes", body)
        # The important one stands in the section above the ordinary news.
        self.assertLess(body.index("Winter check"), body.index("Board minutes"))

    def test_writing_news_publishes_it(self):
        response = self.client.post(
            reverse("content:news_create"),
            {
                "title": "Radio procedure",
                "body": "Check in on **channel 2**.",
                "important": "on",
            },
        )
        self.assertRedirects(response, reverse("content:news_list"))
        news = News.objects.get()
        self.assertTrue(news.important)
        self.assertEqual(news.body, "Check in on **channel 2**.")
        self.assertContains(
            self.client.get(news.get_absolute_url()),
            "<strong>channel 2</strong>",
            html=True,
        )

    def test_editing_news_keeps_the_same_item(self):
        news = News.objects.create(title="Draft", body="<p>Nothing yet.</p>")
        self.client.post(
            reverse("content:news_edit", args=[news.pk]),
            {"title": "Winter check", "body": "<p>Now it says something.</p>"},
        )
        news.refresh_from_db()
        self.assertEqual(news.title, "Winter check")
        self.assertEqual(News.objects.count(), 1)

    def test_unsafe_html_is_sanitized_when_rendered(self):
        self.client.post(
            reverse("content:news_create"),
            {
                "title": "Attempt",
                "body": 'Text\n\n<script>alert(1)</script><iframe src="x"></iframe>',
            },
        )
        news = News.objects.get()
        detail = self.client.get(news.get_absolute_url()).content.decode()
        page_content = detail[detail.index('<div class="page-content">') : detail.index("</main>")]
        self.assertNotIn("<script", page_content)
        self.assertNotIn("<iframe", page_content)
        self.assertIn("Text", page_content)

    def test_a_news_article_opens_on_a_page_of_its_own(self):
        news = News.objects.create(title="Winter check", body="<p>Every box is marked.</p>")
        response = self.client.get(news.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        shown = response.content.decode()
        page = shown[shown.index('<div class="page-header') : shown.index("</main>")]
        self.assertIn("Winter check", page)
        self.assertIn("Every box is marked.", page)
        # The byline reads as two lines below the text.
        self.assertLess(page.index("Written by"), page.index("Last updated by"))
        self.assertLess(page.index("Every box is marked."), page.index("Written by"))
        # The text stands on the page itself rather than in a card.
        self.assertNotIn("card", page)
        self.assertIn(reverse("content:news_list"), page)
        self.assertNotIn(reverse("content:news_edit", args=[news.pk]), page)
        # Delete belongs to the overview card.
        self.assertNotIn(reverse("content:news_delete", args=[news.pk]), page)
        # The overview card is what opens it.
        self.assertContains(
            self.client.get(reverse("content:news_list")), f'href="{news.get_absolute_url()}"'
        )

    def test_a_page_with_nothing_written_in_it_is_not_saved(self):
        for body in ("", "<p></p>", "<p>&nbsp;</p>", "<p> </p>"):
            with self.subTest(body=body):
                for page in ("news", "procedure"):
                    response = self.client.post(
                        reverse(f"content:{page}_create"),
                        {"number": 1, "title": "23", "body": body},
                    )
                    self.assertEqual(response.status_code, 200)
        self.assertFalse(News.objects.exists())
        self.assertFalse(Procedure.objects.exists())

    def test_the_page_is_only_for_people_who_are_signed_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("content:news_list")).status_code, 302)
        self.assertEqual(self.client.get(reverse("content:news_create")).status_code, 302)


class PreviewTests(SignedInTestCase):
    """A news card sends the whole text; .page-preview in content.css holds it to three lines."""

    def setUp(self):
        super().setUp()
        self.lead = "Every box in the depot is marked and checked. " * 40
        self.body = f"{self.lead}\n\nAnd then it is signed."

    def assert_preview(self, url):
        page = self.client.get(url).content.decode()
        self.assertIn("page-preview", page)
        self.assertIn("Every box in the depot is marked and checked.", page)
        self.assertIn("And then it is signed.", page)

    def test_news_shows_the_whole_text_in_a_preview(self):
        News.objects.create(title="Winter check", body=self.body, important=True)
        self.assert_preview(reverse("content:news_list"))

    def test_the_start_page_shows_the_whole_text_in_a_preview(self):
        News.objects.create(title="Winter check", body=self.body, important=True)
        self.assert_preview("/")


class StartPageTests(SignedInTestCase):
    def test_the_start_page_carries_the_important_news_and_links_on(self):
        News.objects.create(
            title="Winter check", body="<p>Every box is marked.</p>", important=True
        )
        News.objects.create(title="Board minutes", body="<p>September minutes.</p>")
        response = self.client.get("/")
        self.assertContains(response, "Winter check")
        self.assertContains(response, "Every box is marked.")
        self.assertNotContains(response, "Board minutes")
        self.assertContains(response, 'href="{}"'.format(reverse("content:news_list")))
        self.assertContains(response, 'href="{}"'.format(reverse("content:procedure_list")))

    def test_the_start_page_carries_no_placeholder_news(self):
        self.assertNotContains(self.client.get("/"), "placehold.co")

    def test_important_news_card_renders_even_when_empty(self):
        response = self.client.get("/")
        self.assertContains(response, "Important news")
        self.assertContains(response, "No results")
