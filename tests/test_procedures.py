from tempfile import TemporaryDirectory

from django.contrib.auth.models import Group
from django.test import override_settings
from django.urls import reverse
from guardian.shortcuts import assign_perm

from ephios.core.models import UserProfile
from ephios_content.models import (
    DocumentCategory,
    DocumentPage,
    Procedure,
    ProcedureCategory,
)
from tests.conftest import SignedInTestCase, image_upload


class ProcedureTests(SignedInTestCase):
    def test_a_new_procedure_starts_empty(self):
        response = self.client.get(reverse("content:procedure_create"))
        self.assertEqual(response.context["form"].initial.get("body", ""), "")

    def test_a_procedure_is_written_and_then_adjusted(self):
        sea, _created = ProcedureCategory.objects.get_or_create(title="Sea")
        land, _created = ProcedureCategory.objects.get_or_create(title="Land")
        response = self.client.post(
            reverse("content:procedure_create"),
            {
                "number": 1,
                "title": "Radio check",
                "body": "## Purpose\n\nThird step is next.",
                "category": sea.pk,
            },
        )
        self.assertRedirects(response, reverse("content:procedure_list"))
        procedure = Procedure.objects.get()
        original_url = procedure.get_absolute_url()
        self.assertEqual(procedure.number, 1)
        self.assertContains(
            self.client.get(original_url),
            "<h2>Purpose</h2>",
            html=True,
        )
        self.assertEqual(procedure.category, sea)
        self.client.post(
            reverse("content:procedure_edit", args=[procedure.pk]),
            {
                "number": 2,
                "title": "Radio check",
                "body": "## Purpose\n\nCheck in on channel 2.",
                "category": land.pk,
            },
        )
        procedure.refresh_from_db()
        self.assertEqual(procedure.number, 2)
        self.assertEqual(procedure.get_absolute_url(), original_url)
        self.assertContains(self.client.get(reverse("content:procedure_list")), "002 - Radio check")
        self.assertIn("channel 2", procedure.body)
        self.assertNotIn("Third step", procedure.body)
        self.assertEqual(procedure.category, land)

    def test_markdown_tables_and_blockquotes_render_cleanly(self):
        body = "> Read this first.\n\n| Fuel | Amount |\n| --- | --- |\n| Petrol | 20 l |"
        self.client.post(
            reverse("content:procedure_create"), {"number": 1, "title": "Boat", "body": body}
        )
        procedure = Procedure.objects.get()
        self.assertEqual(procedure.body, body)
        detail = self.client.get(procedure.get_absolute_url())
        self.assertContains(detail, "<blockquote><p>Read this first.</p></blockquote>", html=True)
        self.assertContains(
            detail,
            "<table><thead><tr><th>Fuel</th><th>Amount</th></tr></thead>"
            "<tbody><tr><td>Petrol</td><td>20 l</td></tr></tbody></table>",
            html=True,
        )

    def test_both_procedure_and_template_forms_require_a_positive_id(self):
        address = reverse("content:procedure_create")
        for suffix in ("", "?as=template"):
            for number in ("", "0", "-1"):
                with self.subTest(suffix=suffix, number=number):
                    response = self.client.post(
                        address + suffix,
                        {
                            "number": number,
                            "title": "Invalid ID",
                            "body": "<p>Steps.</p>",
                        },
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("number", response.context["form"].errors)
        self.assertFalse(Procedure.objects.exists())

    def test_a_procedure_is_listed_and_can_be_read(self):
        sea, _created = ProcedureCategory.objects.get_or_create(title="Sea")
        land, _created = ProcedureCategory.objects.get_or_create(title="Land")
        procedure = Procedure.objects.create(
            title="Radio check", body="<p>Channel 2.</p>", category=sea, number=7
        )
        listing = self.client.get(reverse("content:procedure_list"))
        # The list names a procedure and shows its picture; its text is read on its own page.
        self.assertContains(listing, "Radio check")
        self.assertNotContains(listing, "Channel 2.")
        self.assertContains(
            self.client.get(reverse("content:procedure_detail", args=[procedure.pk])), "Channel 2."
        )
        other = Procedure.objects.create(
            title="Land checklist", body="<p>Check.</p>", category=land
        )
        uncategorized = Procedure.objects.create(title="General checklist", body="<p>Check.</p>")
        template = Procedure.objects.create(
            title="Standard template", body="<p>Check.</p>", is_template=True
        )
        filtered = self.client.get(reverse("content:procedure_list"), {"category": sea.pk})
        self.assertQuerySetEqual(filtered.context["procedures"], [procedure])
        self.assertQuerySetEqual(filtered.context["templates"], [template])
        self.assertEqual(filtered.context["selected_category"], sea)
        searched = self.client.get(
            reverse("content:procedure_list"), {"q": "  RADIO  ", "category": sea.pk}
        )
        self.assertQuerySetEqual(searched.context["procedures"], [procedure])
        self.assertContains(searched, 'name="q"')
        self.assertContains(searched, 'id="filter-form"')
        self.assertNotContains(searched, 'id="procedure-filter"')
        self.assertQuerySetEqual(
            self.client.get(
                reverse("content:procedure_list"), {"q": "Radio", "category": land.pk}
            ).context["procedures"],
            [],
        )
        all_procedures = self.client.get(reverse("content:procedure_list"), {"category": "unknown"})
        self.assertCountEqual(
            all_procedures.context["procedures"], [procedure, other, uncategorized]
        )
        self.assertIsNone(all_procedures.context["selected_category"])


class ProcedureCategoryTests(SignedInTestCase):
    def test_an_empty_document_category_can_be_deleted(self):
        assign_perm("content.write_document", self.user)
        category = DocumentCategory.objects.create(title="Manuals")
        response = self.client.post(reverse("content:document_category_delete", args=[category.pk]))
        self.assertRedirects(response, reverse("content:document_categories"))
        self.assertFalse(DocumentCategory.objects.filter(pk=category.pk).exists())

    def category_payload(self):
        categories = list(ProcedureCategory.objects.all())
        data = {"form-TOTAL_FORMS": len(categories) + 1, "form-INITIAL_FORMS": len(categories)}
        for index, category in enumerate(categories):
            data[f"form-{index}-id"] = category.pk
            data[f"form-{index}-title"] = category.title
        data[f"form-{len(categories)}-title"] = ""
        return data, categories

    def test_categories_can_be_added_and_renamed_but_not_deleted_in_the_editor(self):
        address = reverse("content:procedure_categories")
        sea, _created = ProcedureCategory.objects.get_or_create(title="Sea")
        procedure = Procedure.objects.create(
            title="Boat checklist", body="<p>Check.</p>", category=sea
        )
        data, categories = self.category_payload()
        data[f"form-{categories.index(sea)}-title"] = "Sea rescue"
        data[f"form-{len(categories)}-title"] = "Medical"
        category_page = self.client.get(address)
        self.assertContains(category_page, 'name="form-TOTAL_FORMS"')
        self.assertRegex(
            category_page.content.decode(),
            r'(?s)<a [^>]*>Back</a>\s*<input type="submit" class="btn btn-primary float-end"',
        )
        self.assertEqual(self.client.post(address, data).status_code, 302)
        sea.refresh_from_db()
        procedure.refresh_from_db()
        self.assertEqual(sea.title, "Sea rescue")
        self.assertEqual(procedure.category, sea)
        self.assertContains(self.client.get(reverse("content:procedure_list")), "Medical")
        self.assertContains(
            self.client.get(address), reverse("content:procedure_category_delete", args=[sea.pk])
        )
        procedure.category = None
        procedure.save()
        data, categories = self.category_payload()
        data[f"form-{categories.index(sea)}-DELETE"] = "on"
        self.assertEqual(self.client.post(address, data).status_code, 302)
        self.assertTrue(ProcedureCategory.objects.filter(pk=sea.pk).exists())

    def test_a_category_is_deleted_on_its_confirm_page_only_once_empty(self):
        sea, _created = ProcedureCategory.objects.get_or_create(title="Sea")
        procedure = Procedure.objects.create(
            title="Boat checklist", body="<p>Check.</p>", category=sea
        )
        address = reverse("content:procedure_category_delete", args=[sea.pk])
        page = self.client.get(address)
        self.assertContains(page, "Cannot delete a category that still has procedures in it.")
        self.assertNotContains(page, 'type="submit"')
        self.assertEqual(self.client.post(address).status_code, 200)
        procedure.refresh_from_db()
        self.assertEqual(procedure.category, sea)
        procedure.category = None
        procedure.save()
        self.assertContains(
            self.client.get(address), "Are you sure you want to delete the category"
        )
        self.assertRedirects(self.client.post(address), reverse("content:procedure_categories"))
        self.assertFalse(ProcedureCategory.objects.filter(pk=sea.pk).exists())

    def test_duplicate_categories_do_not_save_other_changes(self):
        ProcedureCategory.objects.get_or_create(title="Sea")
        data, categories = self.category_payload()
        original = categories[0].title
        data["form-0-title"] = "Renamed"
        data[f"form-{len(categories)}-title"] = "Sea"
        response = self.client.post(reverse("content:procedure_categories"), data)
        self.assertEqual(response.status_code, 200)
        categories[0].refresh_from_db()
        self.assertEqual(categories[0].title, original)


class ProcedureTemplateTests(SignedInTestCase):
    def test_object_only_editors_return_to_a_list_of_their_pages(self):
        for model in (Procedure, DocumentPage):
            for is_template in (False, True):
                with self.subTest(kind=model.KIND, is_template=is_template):
                    editor = UserProfile.objects.create(
                        email=f"editor-{model.KIND}-{is_template}@example.test"
                    )
                    page = model.objects.create(
                        title="Assigned page", body="<p>Original.</p>", is_template=is_template
                    )
                    model.objects.create(title="Other page", body="<p>Other.</p>")
                    assign_perm("content.change_page", editor, page)
                    self.client.force_login(editor)
                    address = reverse(f"content:{model.KIND}_list")
                    listing = self.client.get(address)
                    self.assertContains(listing, "Assigned page")
                    self.assertNotContains(listing, "Other page")
                    self.assertNotContains(
                        listing, f'href="{reverse(f"content:{model.KIND}_create")}"'
                    )
                    self.assertRedirects(
                        self.client.post(
                            page.get_edit_url(),
                            {
                                "number": 1,
                                "title": page.title,
                                "body": "<p>Updated.</p>",
                                "responsible_users": [editor.pk],
                            },
                        ),
                        address,
                    )

    def test_a_private_template_cannot_be_copied_by_its_id(self):
        crew = Group.objects.create(name="Template readers")
        for model in (Procedure, DocumentPage):
            with self.subTest(kind=model.KIND):
                writer = UserProfile.objects.create(email=f"{model.KIND}@example.test")
                assign_perm(f"content.write_template_{model.KIND}", writer)
                assign_perm(f"content.view_template_{model.KIND}", writer)
                template = model.objects.create(
                    title="Private template", body="<p>Private instructions.</p>", is_template=True
                )
                assign_perm("content.view_page", crew, template)
                self.client.force_login(writer)
                address = reverse(f"content:{model.KIND}_create")
                query = {"as": "template", "template": template.pk}
                response = self.client.get(address, query)
                self.assertNotContains(response, "Private instructions.")
                self.assertEqual(response.context["form"].initial.get("body", ""), "")
                crew.user_set.add(writer)
                self.assertContains(self.client.get(address, query), "Private instructions.")

    def test_staff_keep_a_procedure_of_their_own_as_a_template(self):
        sea, _created = ProcedureCategory.objects.get_or_create(title="Sea")
        self.client.post(
            reverse("content:procedure_create") + "?as=template",
            {
                "number": 1,
                "title": "Boat callout",
                "category": sea.pk,
                "body": "<h2>Boat</h2><p>Fuel first.</p>",
            },
        )
        template = Procedure.objects.get()
        self.assertTrue(template.is_template)
        self.assertEqual(template.category, sea)
        self.assertEqual(template.number, 1)
        procedure = Procedure.objects.create(title="Radio check", body="<p>Channel 2.</p>")
        listing = self.client.get(reverse("content:procedure_list"))
        self.assertQuerySetEqual(listing.context["templates"], [template])
        self.assertQuerySetEqual(listing.context["procedures"], [procedure])
        self.assertContains(
            self.client.get(reverse("content:procedure_create")),
            f'href="?template={template.pk}"',
        )
        self.client.post(
            reverse("content:procedure_edit", args=[template.pk]),
            {
                "number": 1,
                "title": template.title,
                "category": sea.pk,
                "body": "<p>Updated template.</p>",
            },
        )
        template.refresh_from_db()
        self.assertTrue(template.is_template)

    def test_a_new_procedure_starts_from_the_template_staff_chose(self):
        template = Procedure.objects.create(
            title="Boat callout", is_template=True, body="<h2>Boat</h2><p>Fuel first.</p>"
        )
        address = f"{reverse('content:procedure_create')}?template={template.pk}"
        self.assertContains(self.client.get(address), "Fuel first.")

    def test_a_template_is_not_offered_a_template_to_start_from(self):
        address = reverse("content:procedure_create")
        # The picker stands on the page before the first template is written.
        self.assertContains(self.client.get(address), "Start from a template")
        Procedure.objects.create(title="Standard", body="<p>Standard.</p>", is_template=True)
        self.assertContains(self.client.get(address), "?template=")
        self.assertNotContains(self.client.get(f"{address}?as=template"), "Start from a template")
        self.assertIn("category", self.client.get(f"{address}?as=template").context["form"].fields)

    def test_only_a_template_may_be_started_from(self):
        plain = Procedure.objects.create(title="Radio check", body="<p>Channel 2.</p>")
        address = f"{reverse('content:procedure_create')}?template={plain.pk}"
        self.assertNotContains(self.client.get(address), "Channel 2.")

    def test_a_template_that_is_gone_leaves_an_empty_procedure(self):
        address = "{}?template=404".format(reverse("content:procedure_create"))
        self.assertEqual(self.client.get(address).status_code, 200)

    def test_a_procedure_with_its_own_grants_shows_only_to_them(self):
        crew = Group.objects.create(name="Crew")
        insider, outsider, editor = (
            UserProfile.objects.create(email=f"{name}@example.test", display_name=name)
            for name in ("insider", "outsider", "editor")
        )
        crew.user_set.add(insider)
        for reader in (insider, outsider):
            assign_perm("content.view_procedure", reader)
        self.client.post(
            reverse("content:procedure_create"),
            {
                "number": 7,
                "title": "Sealed",
                "body": "<p>x</p>",
                "visible_for": [crew.pk],
                "responsible_users": [editor.pk],
            },
        )
        procedure = Procedure.objects.get(title="Sealed")
        for user, sees in ((insider, True), (outsider, False), (editor, True), (self.user, True)):
            with self.subTest(user=user.email):
                self.assertEqual(
                    Procedure.objects.filter(pk=procedure.pk).viewable_by(user).exists(), sees
                )
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(procedure.get_absolute_url()).status_code, 403)
        self.client.force_login(editor)
        self.assertEqual(self.client.get(procedure.get_edit_url()).status_code, 200)
        self.assertEqual(self.client.get(procedure.get_delete_url()).status_code, 403)
        # Updating grants through the form revokes removed groups/users and keeps remaining ones.
        self.client.force_login(self.user)
        edit_form = self.client.get(procedure.get_edit_url()).context["form"]
        self.assertQuerySetEqual(edit_form.initial["visible_for"], [crew])
        self.assertQuerySetEqual(edit_form.initial["responsible_users"], [editor])
        self.client.post(
            procedure.get_edit_url(),
            {
                "number": 7,
                "title": "Sealed",
                "body": "Updated.",
                "visible_for": [],
                "responsible_groups": [crew.pk],
                "responsible_users": [],
            },
        )
        self.assertTrue(Procedure.objects.filter(pk=procedure.pk).viewable_by(outsider).exists())
        self.assertFalse(
            Procedure.objects.filter(pk=procedure.pk).accessible_to(editor, "write").exists()
        )
        self.assertTrue(
            Procedure.objects.filter(pk=procedure.pk).accessible_to(insider, "write").exists()
        )


class ProcedureImagePermissionTests(SignedInTestCase):
    def test_global_writers_can_upload_before_any_page_exists(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            for model in (Procedure, DocumentPage):
                self.assertFalse(model.objects.exists())
                for permission in ("write", "write_template"):
                    with self.subTest(kind=model.KIND, permission=permission):
                        user = UserProfile.objects.create(
                            email=f"{permission}-{model.KIND}@example.test"
                        )
                        assign_perm(f"content.{permission}_{model.KIND}", user)
                        self.client.force_login(user)
                        response = self.client.post(
                            reverse(f"content:{model.KIND}_image_upload"),
                            {"image": image_upload()},
                        )
                        self.assertEqual(response.status_code, 200)
                        self.assertIn("url", response.json())

    def test_only_an_existing_pages_editor_can_upload_without_global_write_access(self):
        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            for model in (Procedure, DocumentPage):
                with self.subTest(kind=model.KIND):
                    page = model.objects.create(title="Existing page", body="<p>Text.</p>")
                    user = UserProfile.objects.create(email=f"reader-{model.KIND}@example.test")
                    assign_perm(f"content.view_{model.KIND}", user)
                    self.client.force_login(user)
                    address = reverse(f"content:{model.KIND}_image_upload")
                    self.assertEqual(
                        self.client.post(address, {"image": image_upload()}).status_code, 403
                    )
                    assign_perm("content.change_page", user, page)
                    self.assertEqual(
                        self.client.post(address, {"image": image_upload()}).status_code, 200
                    )
