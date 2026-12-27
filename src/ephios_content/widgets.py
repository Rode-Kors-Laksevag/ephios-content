"""Rich-text HTML editor widget with image upload toolbar."""

from django import forms


class ContentEditorWidget(forms.Textarea):
    template_name = "content/widgets/content_editor.html"

    def __init__(self, attrs=None):
        default_attrs = {"rows": 12, "class": "form-control content-editor-textarea"}
        if attrs:
            default_attrs.update(attrs)
        super().__init__(attrs=default_attrs)
