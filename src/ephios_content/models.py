from pathlib import PurePosixPath
from uuid import uuid4

from django.conf import settings
from django.contrib.contenttypes.fields import GenericRelation
from django.core.exceptions import PermissionDenied
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Cast
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from guardian.ctypes import get_content_type
from guardian.models import GroupObjectPermission, UserObjectPermission
from guardian.shortcuts import get_objects_for_user

from ephios.modellogging.log import ModelFieldsLogConfig, dont_log, register_model_for_logging
from ephios.modellogging.recorders import (
    ModelFieldLogRecorder,
    RedactedModelFieldLogRecorder,
)


def signed_in(user):
    """Whether this is a signed-in, active account."""
    return bool(user and user.is_authenticated and user.is_active)


def _safe_filename(filename):
    return PurePosixPath(filename.replace("\\", "/")).name


def image_upload_path(instance, filename):
    return f"content/images/{uuid4().hex}/{_safe_filename(filename)}"


def attachment_upload_path(instance, filename):
    return f"content/attachments/{uuid4().hex}/{_safe_filename(filename)}"


def viewable_pages(user):
    """All pages (news, procedures, documents) that ``user`` is allowed to view."""
    if not signed_in(user):
        return Page.objects.none()
    visible = Q()
    for model in (News, Procedure, DocumentPage):
        visible |= Q(pk__in=model.objects.viewable_by(user).values("pk"))
    return Page.objects.filter(visible)


class ContentImageQuerySet(models.QuerySet):
    def viewable_by(self, user):
        if not signed_in(user):
            return self.none()
        orphan = Q(pages__isnull=True, cover_pages__isnull=True, uploader=user)
        visible = viewable_pages(user)
        linked = Q(pages__in=visible) | Q(cover_pages__in=visible)
        return self.filter(orphan | linked).distinct()


class ContentImageManager(models.Manager.from_queryset(ContentImageQuerySet)):
    def store_upload(self, user, upload, *, title=None):
        """Store an uploaded image owned by ``user`` until linked to one or more pages."""
        if not signed_in(user):
            raise PermissionDenied
        filename = _safe_filename(upload.name)
        return self.create(
            title=title or filename,
            filename=filename,
            file=upload,
            uploader=user,
            content_type=getattr(upload, "content_type", None) or "image/webp",
        )


@dont_log
class ContentImage(models.Model):
    """Cover picture or inline image embedded in one or more content pages."""

    title = models.CharField(max_length=255)
    filename = models.CharField(max_length=255)
    file = models.FileField(upload_to=image_upload_path, max_length=1024)
    content_type = models.CharField(max_length=255, default="image/webp")
    uploader = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_content_images",
    )
    pages = models.ManyToManyField("content.Page", related_name="images", blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    objects = ContentImageManager()

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["file"], name="unique_content_image_path"),
        ]
        verbose_name = _("Content image")
        verbose_name_plural = _("Content images")

    def __str__(self):
        return str(self.title)

    def get_absolute_url(self):
        return reverse("content:image", args=[self.pk])

    def show_on(self, page):
        self.pages.add(page)

    @transaction.atomic
    def delete_if_unused(self):
        if self.pages.exists() or self.cover_pages.exists():
            return
        self.delete()


class ContentAttachmentQuerySet(models.QuerySet):
    def viewable_by(self, user):
        if not signed_in(user):
            return self.none()
        return self.filter(page__in=viewable_pages(user))


class ContentAttachmentManager(models.Manager.from_queryset(ContentAttachmentQuerySet)):
    def create_for_page(self, user, page, upload, *, title=None):
        if not signed_in(user) or not page.may_change(user):
            raise PermissionDenied
        filename = _safe_filename(upload.name)
        return self.create(
            page=page,
            title=title or filename,
            filename=filename,
            file=upload,
            uploader=user,
            content_type=getattr(upload, "content_type", None) or "application/octet-stream",
        )


class ContentAttachment(models.Model):
    """A downloadable file attached to a content page."""

    page = models.ForeignKey(
        "content.Page",
        on_delete=models.CASCADE,
        related_name="attachments",
    )
    title = models.CharField(max_length=255)
    filename = models.CharField(max_length=255)
    file = models.FileField(upload_to=attachment_upload_path, max_length=1024)
    content_type = models.CharField(max_length=255, default="application/octet-stream")
    uploader = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_content_attachments",
    )
    created_at = models.DateTimeField(default=timezone.now)

    objects = ContentAttachmentManager()

    class Meta:
        ordering = ["filename", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["file"], name="unique_content_attachment_path"),
        ]
        verbose_name = _("Attachment")
        verbose_name_plural = _("Attachments")

    def __str__(self):
        return str(self.filename)

    def get_absolute_url(self):
        return reverse("content:attachment_download", args=[self.pk])


def _delete_stored_file(sender, instance, using, **kwargs):
    if instance.file and instance.file.name:
        storage = instance.file.storage
        name = instance.file.name
        transaction.on_commit(lambda: storage.delete(name), using=using)


models.signals.post_delete.connect(_delete_stored_file, sender=ContentImage)
models.signals.post_delete.connect(_delete_stored_file, sender=ContentAttachment)


@dont_log
class Page(models.Model):
    """News articles, procedures, documents and their categories, one table; each proxy model
    below shows one kind."""

    class Kinds(models.TextChoices):
        NEWS = "news", _("News article")
        PROCEDURE = "procedure", _("Procedure")
        CATEGORY = "category", _("Procedure category")
        DOCUMENT = "document", _("Document")
        DOCUMENT_CATEGORY = "document_category", _("Document category")

    kind = models.CharField(max_length=20, choices=Kinds.choices)
    # The number staff give a procedure or a template, not the primary key.
    number = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_("ID"),
        validators=[MinValueValidator(1)],
    )
    title = models.CharField(max_length=200, verbose_name=_("Title"))
    category = models.ForeignKey(
        "content.ProcedureCategory",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pages",
        verbose_name=_("Category"),
    )
    body = models.TextField(verbose_name=_("Text"))
    cover = models.ForeignKey(
        "content.ContentImage",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cover_pages",
        verbose_name=_("Cover picture"),
    )
    important = models.BooleanField(default=False, verbose_name=_("Important"))
    is_template = models.BooleanField(
        default=False,
        verbose_name=_("Use as template"),
        help_text=_("Templates are offered as a starting text when a procedure is created."),
    )
    created_at = models.DateTimeField(default=timezone.now, verbose_name=_("Written"))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_pages",
        verbose_name=_("Written by"),
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Last changed"))
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_pages",
        verbose_name=_("Last edited by"),
    )
    user_object_permission_set = GenericRelation(UserObjectPermission, object_id_field="object_pk")
    group_object_permission_set = GenericRelation(
        GroupObjectPermission, object_id_field="object_pk"
    )

    class Meta:
        ordering = ["number", "pk"]
        indexes = [models.Index(fields=["kind"], name="page_kind_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "title"],
                condition=models.Q(kind__in=["category", "document_category"]),
                name="page_unique_category_title",
            )
        ]
        # Who may see and edit a procedure or a document is granted per page, as for events.
        default_permissions = ("view", "change")
        verbose_name = _("Page")
        verbose_name_plural = _("Pages")

    def __str__(self):
        # pylint: disable=invalid-str-returned
        if self.number is not None:
            return f"{self.number:03d} - {self.title}"
        return self.title

    def get_absolute_url(self):
        if self.kind == self.Kinds.CATEGORY:
            return f"{reverse('content:procedure_list')}?category={self.pk}"
        if self.kind == self.Kinds.DOCUMENT_CATEGORY:
            return f"{reverse('content:document_list')}?category={self.pk}"
        return reverse(f"content:{self.kind}_detail", args=[self.pk])

    def get_edit_url(self):
        return reverse(f"content:{self.kind}_edit", args=[self.pk])

    def get_delete_url(self):
        return reverse(f"content:{self.kind}_delete", args=[self.pk])

    def get_list_url(self):
        return reverse(f"content:{self.kind}_list")

    def may_change(self, user):
        model = type(self)
        if not hasattr(model, "KIND"):
            model = PAGE_MODELS.get(self.kind, model)
        return model.objects.filter(pk=self.pk).accessible_to(user, "write").exists()

    def permission(self, verb):
        """The kind's permission for this verb, or its templates' one for a template."""
        return f"content.{verb}_{'template_' if self.is_template else ''}{self.KIND}"

    def save(self, *args, **kwargs):
        self.kind = getattr(self, "KIND", self.kind)
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        image_ids = set(self.images.values_list("pk", flat=True))
        if self.cover_id:
            image_ids.add(self.cover_id)
        result = super().delete(*args, **kwargs)
        for image in ContentImage.objects.filter(pk__in=image_ids):
            image.delete_if_unused()
        return result


class PageQuerySet(models.QuerySet):
    def accessible_to(self, user, verb):
        """The kind's global grants, plus a page's own view and edit grants, as with events."""
        if not user.is_authenticated:
            return self.none()
        kind = self.model.KIND
        pages = self.filter(
            is_template__in=[
                is_template
                for is_template, perm in (
                    (False, f"{verb}_{kind}"),
                    (True, f"{verb}_template_{kind}"),
                )
                if user.has_perm(f"content.{perm}")
            ]
        )
        if kind == Page.Kinds.NEWS or verb == "delete":
            return pages
        responsible = get_objects_for_user(
            user, "content.change_page", self, accept_global_perms=False
        )
        if verb == "write" or user.has_perm(f"content.write_{kind}"):
            return (pages | responsible).distinct()
        # A page visible for some groups shows only to those, the others to everyone above.
        granted = get_objects_for_user(user, "content.view_page", pages, accept_global_perms=False)
        group_visibility = GroupObjectPermission.objects.filter(
            content_type=get_content_type(self.model),
            object_pk=Cast(models.OuterRef("pk"), output_field=models.CharField()),
            permission__codename="view_page",
        )
        # Guardian stores object keys as text; an explicit cast also works on PostgreSQL.
        open_pages = pages.filter(~models.Exists(group_visibility))
        return (open_pages | granted | responsible).distinct()

    def viewable_by(self, user):
        return self.accessible_to(user, "view")

    def reachable(self, user, verb):
        """Whether the user holds the kind's or its templates' grant, or one page's own."""
        if not user.is_authenticated:
            return False
        return (
            user.has_perm(f"content.{verb}_{self.model.KIND}")
            or user.has_perm(f"content.{verb}_template_{self.model.KIND}")
            or self.accessible_to(user, verb).exists()
        )

    def with_actions(self, user):
        page = models.OuterRef("pk")
        return self.annotate(
            can_change=models.Exists(self.accessible_to(user, "write").filter(pk=page)),
            can_delete=models.Exists(self.accessible_to(user, "delete").filter(pk=page)),
        )


class PageManager(models.Manager.from_queryset(PageQuerySet)):
    def get_queryset(self):
        return super().get_queryset().filter(kind=self.model.KIND)


class News(Page):
    KIND = Page.Kinds.NEWS
    objects = PageManager()

    class Meta:
        proxy = True
        permissions = [
            ("write_news", _("Can write and edit news")),
        ]
        ordering = ["-created_at", "-pk"]
        verbose_name = _("News article")
        verbose_name_plural = _("News")


class ProcedureCategory(Page):
    KIND = Page.Kinds.CATEGORY
    # The kind of page whose list the category sorts.
    PAGE_KIND = Page.Kinds.PROCEDURE
    objects = PageManager()

    class Meta:
        proxy = True
        ordering = ["title"]
        verbose_name = _("Procedure category")
        verbose_name_plural = _("Procedure categories")

    def get_absolute_url(self):
        return f"{reverse(f'content:{self.PAGE_KIND}_list')}?category={self.pk}"


class DocumentCategory(ProcedureCategory):
    KIND = Page.Kinds.DOCUMENT_CATEGORY
    PAGE_KIND = Page.Kinds.DOCUMENT

    class Meta:
        proxy = True
        ordering = ["title"]
        verbose_name = _("Document category")
        verbose_name_plural = _("Document categories")


class Procedure(Page):
    KIND = Page.Kinds.PROCEDURE
    category_model = ProcedureCategory
    objects = PageManager()

    class Meta:
        proxy = True
        permissions = [
            ("write_procedure", _("Can write and edit procedures")),
            ("view_template_procedure", _("Can view templates")),
            ("write_template_procedure", _("Can write and edit templates")),
            ("delete_template_procedure", _("Can delete templates")),
        ]
        verbose_name = _("Procedure")
        verbose_name_plural = _("Procedures")


class DocumentPage(Page):
    KIND = Page.Kinds.DOCUMENT
    category_model = DocumentCategory
    objects = PageManager()

    class Meta:
        proxy = True
        default_permissions = ()
        permissions = [
            ("view_document", _("Can view documents")),
            ("write_document", _("Can write and edit documents")),
            ("delete_document", _("Can delete documents")),
            ("view_template_document", _("Can view templates")),
            ("write_template_document", _("Can write and edit templates")),
            ("delete_template_document", _("Can delete templates")),
        ]
        verbose_name = _("Document")
        verbose_name_plural = _("Documents")


PAGE_MODELS = {
    Page.Kinds.NEWS: News,
    Page.Kinds.PROCEDURE: Procedure,
    Page.Kinds.DOCUMENT: DocumentPage,
}


class TextChangeLogRecorder(RedactedModelFieldLogRecorder):
    """Records that a page's text changed, and never the text itself."""

    slug = "content-text"

    def change_statements(self):
        yield {"label": self.label, "value": _("changed")}

    def value_statements(self):
        yield from ()


class CoverLogRecorder(ModelFieldLogRecorder):
    slug = "page-cover"

    def value_statements(self):
        if self.new_value:
            yield from super().value_statements()


PAGE_LOG_CONFIG = ModelFieldsLogConfig(
    unlogged_fields=[
        "id",
        "body",
        "cover",
        "created_at",
        "created_by",
        "updated_at",
        "updated_by",
    ],
    initial_recorders_func=lambda page: [
        TextChangeLogRecorder(page._meta.get_field("body")),
        CoverLogRecorder(page._meta.get_field("cover")),
    ],
)

CATEGORY_LOG_CONFIG = ModelFieldsLogConfig(
    unlogged_fields=[
        "id",
        "kind",
        "number",
        "category",
        "body",
        "cover",
        "important",
        "is_template",
        "created_at",
        "created_by",
        "updated_at",
        "updated_by",
    ],
)


register_model_for_logging(News, PAGE_LOG_CONFIG)
register_model_for_logging(Procedure, PAGE_LOG_CONFIG)
register_model_for_logging(DocumentPage, PAGE_LOG_CONFIG)
register_model_for_logging(ProcedureCategory, CATEGORY_LOG_CONFIG)
register_model_for_logging(DocumentCategory, CATEGORY_LOG_CONFIG)
register_model_for_logging(
    ContentAttachment,
    ModelFieldsLogConfig(
        unlogged_fields=["id", "page", "file", "content_type", "uploader", "created_at"],
        attach_to_func=lambda attachment: (Page, attachment.page_id),
    ),
)
