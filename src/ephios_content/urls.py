from django.urls import path

from ephios_content.forms import NewsForm
from ephios_content.models import (
    DocumentCategory,
    DocumentPage,
    News,
    Procedure,
    ProcedureCategory,
)
from ephios_content.views import (
    AttachmentDownloadView,
    ImageUploadView,
    ImageView,
    NewsCreateView,
    NewsListView,
    PageDeleteView,
    PageDetailView,
    PageUpdateView,
    ProcedureCategoryDeleteView,
    ProcedureCategorySetUpdateView,
    ProcedureCreateView,
    ProcedureListView,
)


def page_routes(prefix, page, category):
    """The procedure routes, which documents share; the names start with the page kind."""
    return [
        path(
            prefix + route,
            view.as_view(model=category if of_category else page),
            name=f"{page.KIND}_{name}",
        )
        for route, view, name, of_category in (
            ("", ProcedureListView, "list", False),
            ("categories/", ProcedureCategorySetUpdateView, "categories", True),
            ("categories/<int:pk>/delete/", ProcedureCategoryDeleteView, "category_delete", True),
            ("create/", ProcedureCreateView, "create", False),
            ("<int:pk>/", PageDetailView, "detail", False),
            ("<int:pk>/edit/", PageUpdateView, "edit", False),
            ("<int:pk>/delete/", PageDeleteView, "delete", False),
            ("images/upload/", ImageUploadView, "image_upload", False),
        )
    ]


app_name = "content"
urlpatterns = [
    path("news/", NewsListView.as_view(), name="news_list"),
    path("news/create/", NewsCreateView.as_view(), name="news_create"),
    path("news/<int:pk>/", PageDetailView.as_view(model=News), name="news_detail"),
    path(
        "news/<int:pk>/edit/",
        PageUpdateView.as_view(model=News, form_class=NewsForm),
        name="news_edit",
    ),
    path("news/<int:pk>/delete/", PageDeleteView.as_view(model=News), name="news_delete"),
    path("news/images/upload/", ImageUploadView.as_view(model=News), name="news_image_upload"),
    *page_routes("procedures/", Procedure, ProcedureCategory),
    *page_routes("content/documents/", DocumentPage, DocumentCategory),
    path("content/images/<int:pk>/", ImageView.as_view(), name="image"),
    path(
        "content/attachments/<int:pk>/",
        AttachmentDownloadView.as_view(),
        name="attachment_download",
    ),
]
