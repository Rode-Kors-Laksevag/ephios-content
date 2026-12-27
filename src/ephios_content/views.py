from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.forms import modelformset_factory
from django.http import FileResponse, JsonResponse
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import DeleteView, DetailView, FormView, ListView, UpdateView

from ephios.extra.mixins import (
    CustomCheckPermissionMixin,
    CustomPermissionRequiredMixin,
    PluginFormMixin,
)
from ephios_content.forms import (
    BaseProcedureCategoryFormset,
    ImageUploadForm,
    NewsForm,
    PageAttachmentForm,
    ProcedureCategoryForm,
    ProcedureFilter,
    ProcedureForm,
    picture_url,
)
from ephios_content.models import (
    ContentAttachment,
    ContentImage,
    News,
    Procedure,
    ProcedureCategory,
)

# Pictures are served inline, so only image types a browser renders are served at all.
SHOWABLE_IMAGES = frozenset({"image/webp", "image/png", "image/jpeg", "image/gif"})


class PageUpdateView(CustomPermissionRequiredMixin, PluginFormMixin, UpdateView):
    model = Procedure
    form_class = ProcedureForm
    template_name = "content/page_form.html"
    any_perm = True

    def get_required_permissions(self, request=None):
        if self.model is News:
            return ("content.write_news",)
        return (self.get_object().permission("write"), "content.change_page")

    @property
    def success_url(self):
        return reverse(f"content:{self.model.KIND}_list")

    @property
    def upload_url(self):
        return reverse(f"content:{self.model.KIND}_image_upload")

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def get_plugin_forms(self):
        # PluginFormMixin expects the signal-response structure.
        return [(None, [PageAttachmentForm.bound(self.request, self.object)])]

    @transaction.atomic
    def form_valid(self, form):
        self.object = form.instance
        if not self.is_valid(form):
            return self.form_invalid(form)
        return super().form_valid(form)


class PageDetailView(CustomCheckPermissionMixin, DetailView):
    model = Procedure
    template_name = "content/page_detail.html"
    context_object_name = "page"

    def get_object(self, queryset=None):
        if getattr(self, "object", None) is None:
            self.object = super().get_object(queryset)
        return self.object

    def has_permission(self):
        user = self.request.user
        if not user.is_authenticated:
            return False
        return self.model.objects.filter(pk=self.get_object().pk).viewable_by(user).exists()

    def get_context_data(self, **kwargs):
        kwargs.setdefault("attachments", list(self.object.attachments.all()))
        return super().get_context_data(**kwargs)


class PageDeleteView(CustomPermissionRequiredMixin, DeleteView):
    HEADINGS = {
        "news": _("Delete news"),
        "procedure": _("Delete procedure"),
        "document": _("Delete document"),
    }
    model = Procedure
    template_name = "content/page_confirm_delete.html"
    http_method_names = ["get", "post", "head", "options"]

    def get_success_url(self):
        return self.object.get_list_url()

    @property
    def heading(self):
        if self.object.is_template:
            return _("Delete template")
        return self.HEADINGS[self.model.KIND]

    def get_required_permissions(self, request=None):
        return (self.get_object().permission("delete"),)


class NewsListView(CustomPermissionRequiredMixin, ListView):
    permission_required = "content.view_news"
    model = News
    template_name = "content/news_list.html"

    def get_queryset(self):
        user = self.request.user
        return super().get_queryset().accessible_to(user, "view").with_actions(user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["important_news"] = [page for page in self.object_list if page.important]
        context["news"] = [page for page in self.object_list if not page.important]
        return context


class NewsCreateView(PageUpdateView):
    model = News
    form_class = NewsForm
    accept_object_perms = False

    def get_object(self, queryset=None):
        return None


class ProcedureListView(CustomCheckPermissionMixin, ListView):
    LABELS = {
        "procedure": (_("All procedures"), _("New procedure")),
        "document": (_("All documents"), _("New document")),
    }
    model = Procedure
    template_name = "content/procedure_list.html"
    context_object_name = "procedures"

    def has_permission(self):
        return self.model.objects.reachable(self.request.user, "view")

    @cached_property
    def filterset(self):
        user = self.request.user
        pages = super().get_queryset().filter(is_template=False).accessible_to(user, "view")
        filterset = ProcedureFilter(self.request.GET, queryset=pages)
        filterset.filters["category"].queryset = self.model.category_model.objects.all()
        return filterset

    def get_queryset(self):
        return self.filterset.qs.with_actions(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        kind = context["kind"] = self.model.KIND
        all_label, create_label = self.LABELS[kind]
        templates = list(
            self.model.objects
            .filter(is_template=True)
            .accessible_to(user, "view")
            .with_actions(user)
        )
        context.update(
            title=self.model._meta.verbose_name_plural,
            categories_label=self.model.category_model._meta.verbose_name_plural,
            all_label=all_label,
            create_label=create_label,
            templates=templates,
            may_view_procedures=user.has_perm(f"content.view_{kind}") or bool(self.object_list),
            may_write_procedures=user.has_perm(f"content.write_{kind}"),
            may_view_templates=user.has_perm(f"content.view_template_{kind}") or bool(templates),
            may_write_templates=user.has_perm(f"content.write_template_{kind}"),
            filter_form=self.filterset.form,
            procedure_categories=self.filterset.filters["category"].queryset,
            selected_category=self.filterset.form.cleaned_data.get("category"),
        )
        return context


class ProcedureCreateView(PageUpdateView):
    accept_object_perms = False

    def get_object(self, queryset=None):
        return None

    @property
    def writing_template(self):
        return self.request.GET.get("as") == "template"

    def get_required_permissions(self, request=None):
        return (self.model(is_template=self.writing_template).permission("write"),)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.model(is_template=self.writing_template)
        return kwargs

    @cached_property
    def templates(self):
        return self.model.objects.filter(is_template=True).accessible_to(self.request.user, "view")

    def get_initial(self):
        initial = super().get_initial()
        if chosen := self.request.GET.get("template"):
            if not self.request.user.has_perm(f"content.view_template_{self.model.KIND}"):
                raise PermissionDenied
            if chosen.isdecimal() and (template := self.templates.filter(pk=chosen).first()):
                initial["body"] = template.body
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if not self.writing_template:
            chosen = self.request.GET.get("template")
            context.update(
                offer_templates=True,
                templates=self.templates,
                chosen_template=next((t for t in self.templates if str(t.pk) == chosen), None),
            )
        return context


@method_decorator(transaction.atomic, name="post")
class ProcedureCategorySetUpdateView(CustomPermissionRequiredMixin, FormView):
    model = ProcedureCategory
    template_name = "content/procedurecategories_form.html"

    @property
    def success_url(self):
        return reverse(f"content:{self.model.PAGE_KIND}_list")

    def get_required_permissions(self, request=None):
        return (f"content.write_{self.model.PAGE_KIND}",)

    def get_form_class(self):
        return modelformset_factory(
            self.model,
            form=ProcedureCategoryForm,
            formset=BaseProcedureCategoryFormset,
            fields=["title"],
            extra=0,
            can_delete=True,
        )

    def form_valid(self, form):
        form.save()
        return super().form_valid(form)


class ProcedureCategoryDeleteView(CustomPermissionRequiredMixin, DeleteView):
    accept_object_perms = False
    http_method_names = ["get", "post", "head", "options"]
    model = ProcedureCategory
    template_name = "content/procedurecategory_confirm_delete.html"

    @property
    def success_url(self):
        return reverse(f"content:{self.model.PAGE_KIND}_categories")

    def get_required_permissions(self, request=None):
        return (f"content.write_{self.model.PAGE_KIND}",)

    def get_context_data(self, **kwargs):
        kwargs.setdefault("in_use", self.object.pages.exists())
        return super().get_context_data(**kwargs)

    def form_valid(self, form):
        if self.object.pages.exists():
            return self.form_invalid(form)
        return super().form_valid(form)


class ImageUploadView(CustomCheckPermissionMixin, FormView):
    model = Procedure
    http_method_names = ["post"]
    form_class = ImageUploadForm

    def has_permission(self):
        return self.model.objects.reachable(self.request.user, "write")

    def form_valid(self, form):
        upload = form.cleaned_data["image"]
        picture = ContentImage.objects.store_upload(
            self.request.user,
            upload,
            title=upload.original_name,
        )
        return JsonResponse({"url": picture_url(picture)})

    def form_invalid(self, form):
        return JsonResponse({"error": " ".join(form.errors.get("image", []))}, status=400)


class ImageView(LoginRequiredMixin, DetailView):
    http_method_names = ["get"]

    def get_queryset(self):
        return ContentImage.objects.viewable_by(self.request.user).filter(
            content_type__in=SHOWABLE_IMAGES
        )

    def get(self, request, *args, **kwargs):
        picture = self.get_object()
        response = FileResponse(picture.file.open("rb"), content_type=picture.content_type)
        response["Cache-Control"] = "private, max-age=31536000, immutable"
        return response


class AttachmentDownloadView(LoginRequiredMixin, DetailView):
    http_method_names = ["get"]

    def get_queryset(self):
        return ContentAttachment.objects.viewable_by(self.request.user)

    def get(self, request, *args, **kwargs):
        attachment = self.get_object()
        response = FileResponse(
            attachment.file.open("rb"),
            as_attachment=True,
            filename=attachment.filename,
            content_type="application/octet-stream",
        )
        response["Cache-Control"] = "private, no-store"
        return response
