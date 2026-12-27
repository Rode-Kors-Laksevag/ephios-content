from html import unescape
from html.parser import HTMLParser
from io import BytesIO
from pathlib import PurePosixPath

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.forms import (
    BaseModelFormSet,
    BooleanField,
    FileField,
    Form,
    HiddenInput,
    ImageField,
    ModelForm,
    ModelMultipleChoiceField,
    NumberInput,
    TextInput,
)
from django.forms.formsets import DELETION_FIELD_NAME
from django.template.defaultfilters import filesizeformat
from django.urls import reverse
from django.utils.html import strip_tags
from django.utils.translation import gettext_lazy as _
from django_filters import CharFilter, FilterSet, ModelChoiceFilter
from django_select2.forms import Select2MultipleWidget
from guardian.shortcuts import assign_perm, get_users_with_perms, remove_perm
from PIL import Image, ImageOps

from ephios.core.forms.events import BasePluginFormMixin
from ephios.core.models import UserProfile
from ephios.core.widgets import MultiUserProfileWidget
from ephios.extra.permissions import get_groups_with_perms
from ephios.extra.widgets import MarkdownTextarea
from ephios_content.models import (
    ContentAttachment,
    ContentImage,
    News,
    Page,
    Procedure,
    ProcedureCategory,
)
from ephios_content.templatetags.content_extras import compile_content_markdown

MAX_FILE_SIZE = 30 * 1024 * 1024
MAX_IMAGE_SIZE = 3 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_PICTURE_SIDE = 1200


class _ImageSourceParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources = set()
        self.missing_src = False

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            src = dict(attrs).get("src")
            if src:
                self.sources.add(src)
            else:
                self.missing_src = True


def picture_url(picture):
    return reverse("content:image", args=[picture.pk])


def validate_uploads(uploads):
    uploads = [upload for upload in uploads if upload]
    if not uploads:
        return
    if any(upload.size > MAX_FILE_SIZE for upload in uploads):
        raise ValidationError(
            _("Files can be up to %(limit)s."),
            params={"limit": filesizeformat(MAX_FILE_SIZE)},
        )
    _used, free = settings.GET_USERCONTENT_QUOTA()
    if sum(upload.size for upload in uploads) > free:
        raise ValidationError(
            _("The file is too large. There are only %(quota)s available."),
            params={"quota": filesizeformat(free)},
        )


def to_webp(upload):
    """Validate an uploaded image, resize to fit MAX_PICTURE_SIDE, and convert to WebP."""
    if upload.size > MAX_IMAGE_SIZE:
        raise ValidationError(
            _("The image is too large. Images can be up to %(limit)s."),
            params={"limit": filesizeformat(MAX_IMAGE_SIZE)},
        )
    if upload.image.width * upload.image.height > MAX_IMAGE_PIXELS:
        raise ValidationError(_("The image dimensions are too large."))
    try:
        upload.seek(0)
        with Image.open(upload) as img:
            img = ImageOps.exif_transpose(img)
            if img.width * img.height > MAX_IMAGE_PIXELS:
                raise ValidationError(_("The image dimensions are too large."))
            if img.mode not in ("RGB", "RGBA"):
                has_alpha = "transparency" in img.info or img.mode in ("LA", "P")
                img = img.convert("RGBA" if has_alpha else "RGB")
            img.thumbnail((MAX_PICTURE_SIDE, MAX_PICTURE_SIDE), Image.Resampling.LANCZOS)
            output = BytesIO()
            img.save(output, format="WEBP", quality=85)
    except ValidationError:
        raise
    except (OSError, ValueError) as error:
        raise ValidationError(_("The picture could not be read. Choose a valid image.")) from error
    stem = PurePosixPath(upload.name.replace("\\", "/")).stem
    converted = ContentFile(output.getvalue(), name=f"{stem}.webp")
    converted.content_type = "image/webp"
    converted.original_name = upload.name
    validate_uploads([converted])
    return converted


class WebPImageField(ImageField):
    def clean(self, data, initial=None):
        upload = super().clean(data, initial)
        return to_webp(upload) if upload else upload


class ImageUploadForm(Form):
    image = WebPImageField()


class PageAttachmentForm(BasePluginFormMixin, Form):
    attachments = ModelMultipleChoiceField(
        queryset=ContentAttachment.objects.none(),
        required=False,
        widget=Select2MultipleWidget,
        label=_("Attached files"),
    )
    upload = FileField(required=False, label=_("Upload a file"))

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("prefix", "attachments")
        self.target = kwargs.pop("target")
        self.request = kwargs.pop("request")
        super().__init__(*args, **kwargs)
        existing = self.existing_attachments()
        field = self.fields["attachments"]
        field.queryset = existing
        field.initial = list(existing)
        # Files are taken off one by one; the field has no cross that clears them all.
        field.widget.attrs["data-allow-clear"] = "false"

    @classmethod
    def bound(cls, request, target):
        """The form for this page, bound to what the request posted."""
        return cls(request.POST or None, request.FILES or None, request=request, target=target)

    def clean_upload(self):
        upload = self.cleaned_data.get("upload")
        validate_uploads([upload])
        return upload

    def existing_attachments(self):
        if not (self.target and self.target.pk):
            return ContentAttachment.objects.none()
        return self.target.attachments.all()

    def save(self):
        with transaction.atomic():
            if not (self.target and self.target.pk):
                return
            for removed in self.existing_attachments().exclude(
                pk__in=self.cleaned_data["attachments"]
            ):
                removed.delete()
            if upload := self.cleaned_data.get("upload"):
                ContentAttachment.objects.create_for_page(self.request.user, self.target, upload)

    @property
    def heading(self):
        return _("Attach files")

    def is_function_active(self):
        return self.existing_attachments().exists()


class PageForm(ModelForm):
    cover = WebPImageField(required=False, label=_("Cover picture"))
    remove_cover = BooleanField(required=False, label=_("Remove cover picture"))

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        if "body" in self.fields:
            self.fields["body"].help_text = _(
                "You can use Markdown formatting (headings, lists, tables, links, and inline images)."
            )

    def clean_body(self):
        raw_body = self.cleaned_data["body"]
        rendered = compile_content_markdown(raw_body)
        parser = _ImageSourceParser()
        parser.feed(rendered)
        sources = parser.sources
        ids = [source.rstrip("/").rsplit("/", 1)[-1] for source in sources]
        images = ContentImage.objects.viewable_by(self.user).filter(
            pk__in=[pk for pk in ids if pk.isdecimal()]
        )
        # Match only our private image routes; pages never embed remote images.
        self.body_images = [image for image in images if picture_url(image) in sources]
        if parser.missing_src or sources != {picture_url(image) for image in self.body_images}:
            raise ValidationError(_("Only uploaded images from this site can be embedded."))
        # Empty markup (e.g. "<p></p>", "<p>&nbsp;</p>") should not pass as filled text.
        if not unescape(strip_tags(rendered)).replace("\xa0", " ").strip() and not self.body_images:
            raise ValidationError(_("Write the text before saving."))
        return raw_body

    @transaction.atomic
    def save(self, commit=True):
        if upload := self.cleaned_data.get("cover"):
            self.instance.cover = ContentImage.objects.store_upload(
                self.user, upload, title=upload.original_name
            )
        elif self.cleaned_data.get("remove_cover"):
            self.instance.cover = None
        if self.instance._state.adding:
            self.instance.created_by = self.user
        self.instance.updated_by = self.user
        page = super().save(commit)
        if commit:
            shown = [*self.body_images, *filter(None, [page.cover])]
            shown_ids = {picture.pk for picture in shown}
            previous_ids = set(page.images.values_list("pk", flat=True))
            page.images.set(shown)
            released_ids = previous_ids - shown_ids
            for picture in ContentImage.objects.filter(pk__in=released_ids):
                picture.delete_if_unused()
        return page


class NewsForm(PageForm):
    class Meta:
        model = News
        fields = ["title", "important", "body"]
        widgets = {"body": MarkdownTextarea}

    @property
    def heading(self):
        return _("Edit news") if self.instance.pk else _("Write news")


PERMISSION_HELP_TEXTS = {
    Page.Kinds.PROCEDURE: (
        _(
            "Select groups which the procedure shall be visible for. Regardless, the procedure "
            "will be visible for responsible groups and persons."
        ),
        _("This procedure is always editable by <b>{groups}</b>, because they manage ephios."),
        _("Individuals can also be given edit access to a procedure."),
    ),
    Page.Kinds.DOCUMENT: (
        _(
            "Select groups which the document shall be visible for. Regardless, the document "
            "will be visible for responsible groups and persons."
        ),
        _("This document is always editable by <b>{groups}</b>, because they manage ephios."),
        _("Individuals can also be given edit access to a document."),
    ),
}


class ProcedureForm(PageForm):
    visible_for = ModelMultipleChoiceField(
        queryset=Group.objects.all(),
        label=_("Visible for"),
        widget=Select2MultipleWidget,
        required=False,
    )
    responsible_groups = ModelMultipleChoiceField(
        queryset=Group.objects.all(),
        required=False,
        label=_("Responsible groups"),
        widget=Select2MultipleWidget,
    )
    responsible_users = ModelMultipleChoiceField(
        queryset=UserProfile.objects.all(),
        required=False,
        label=_("Responsible persons"),
        widget=MultiUserProfileWidget,
    )

    class Meta:
        model = Procedure
        fields = ["number", "title", "body", "category"]
        widgets = {
            "number": NumberInput(attrs={"min": 1, "placeholder": "001"}),
            "body": MarkdownTextarea,
        }

    @property
    def heading(self):
        if self.instance.is_template:
            return _("Edit template") if self.instance.pk else _("New template")
        if self.instance.KIND == Page.Kinds.DOCUMENT:
            return _("Edit document") if self.instance.pk else _("New document")
        return _("Edit procedure") if self.instance.pk else _("New procedure")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["number"].required = True
        self.fields["category"].queryset = self.instance.category_model.objects.all()
        kind = self.instance.KIND
        visible, editable, persons = PERMISSION_HELP_TEXTS[kind]
        writers = get_groups_with_perms(None, only_with_perms_in=[f"content.write_{kind}"])
        self.fields["visible_for"].queryset = Group.objects.all()
        self.fields["visible_for"].help_text = visible
        self.fields["responsible_groups"].help_text = editable.format(
            groups=", ".join(group.name for group in writers)
        )
        self.fields["responsible_users"].help_text = persons
        if self.instance.pk:
            self.initial.update(
                visible_for=get_groups_with_perms(
                    self.instance,
                    only_with_perms_in=["view_page"],
                    accept_global_perms=False,
                ),
                responsible_groups=get_groups_with_perms(
                    self.instance,
                    only_with_perms_in=["change_page"],
                    accept_global_perms=False,
                ),
                responsible_users=get_users_with_perms(
                    self.instance,
                    only_with_perms_in=["change_page"],
                    with_group_users=False,
                ),
            )

    @transaction.atomic
    def save(self, commit=True):
        page = super().save(commit)
        if commit:
            for group in get_groups_with_perms(
                page,
                only_with_perms_in=["view_page", "change_page"],
                must_have_all_perms=False,
                accept_global_perms=False,
            ):
                remove_perm("view_page", group, page)
                remove_perm("change_page", group, page)
            for user in get_users_with_perms(
                page,
                only_with_perms_in=["change_page"],
                with_group_users=False,
            ):
                remove_perm("change_page", user, page)

            assign_perm("view_page", self.cleaned_data["visible_for"], page)
            assign_perm("change_page", self.cleaned_data["responsible_groups"], page)
            assign_perm("change_page", self.cleaned_data["responsible_users"], page)
        return page


class ProcedureFilter(FilterSet):
    q = CharFilter(
        field_name="title",
        lookup_expr="icontains",
        label=_("Search for…"),
        widget=TextInput(attrs={"placeholder": _("Search for…"), "aria-label": _("Search for…")}),
    )
    category = ModelChoiceFilter(queryset=ProcedureCategory.objects.all(), widget=HiddenInput)


class ProcedureCategoryForm(ModelForm):
    class Meta:
        model = ProcedureCategory
        fields = ["title"]
        labels = {"title": _("Name")}

    def clean_title(self):
        title = self.cleaned_data["title"]
        if self._meta.model.objects.exclude(pk=self.instance.pk).filter(title=title).exists():
            if self.instance.PAGE_KIND == Page.Kinds.DOCUMENT:
                raise ValidationError(_("Document category with this Name already exists."))
            raise ValidationError(_("Procedure category with this Name already exists."))
        return title


class BaseProcedureCategoryFormset(BaseModelFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        if form.instance.pk:
            del form.fields[DELETION_FIELD_NAME]

    def clean(self):
        super().clean()
        names = [
            form.cleaned_data["title"]
            for form in self.forms
            if form.cleaned_data.get("title") and not self._should_delete_form(form)
        ]
        if len(names) != len(set(names)):
            raise ValidationError(
                _("Please correct the duplicate data for name, which must be unique.")
            )
