from contextlib import contextmanager
from io import BytesIO
from os import urandom

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import translation
from dynamic_preferences.registries import global_preferences_registry
from guardian.shortcuts import assign_perm
from PIL import Image

from ephios.core.models import UserProfile

WRITE_PERMISSIONS = (
    "content.view_news",
    "content.write_news",
    "content.view_procedure",
    "content.write_procedure",
    "content.view_template_procedure",
    "content.write_template_procedure",
)


@contextmanager
def only(*modules):
    from ephios.core.forms.users import GroupForm

    preferences = global_preferences_registry.manager()
    before_plugins = preferences["general__enabled_plugins"]
    before_fields = dict(GroupForm.base_fields)
    preferences["general__enabled_plugins"] = list(modules)
    GroupForm.base_fields = dict(before_fields)
    try:
        yield
    finally:
        preferences["general__enabled_plugins"] = before_plugins
        GroupForm.base_fields = before_fields


TEST_SETTINGS = {
    "LANGUAGE_CODE": "en",
    "COMPRESS_ENABLED": False,
    "COMPRESS_PRECOMPILERS": (),
    "PASSWORD_HASHERS": ["django.contrib.auth.hashers.MD5PasswordHasher"],
}


@pytest.fixture(autouse=True)
def _stock_ephios_test_environment(request):
    """Ensure English UI strings, fast compressor-free test rendering, and enabled plugin."""
    with override_settings(**TEST_SETTINGS), translation.override("en"):
        if "django_db" in request.fixturenames or issubclass(
            getattr(request, "cls", object) or object, TestCase
        ):
            preferences = global_preferences_registry.manager()
            before = preferences["general__enabled_plugins"]
            if "ephios_content" not in before:
                preferences["general__enabled_plugins"] = [*before, "ephios_content"]
            try:
                yield
            finally:
                preferences["general__enabled_plugins"] = before
        else:
            yield


def image_upload(name="depot.png", size=(40, 30)):
    content = BytesIO()
    Image.new("RGB", size, "red").save(content, "PNG")
    return SimpleUploadedFile(name, content.getvalue(), content_type="image/png")


def oversized_image_upload():
    """A real image past the limit: noise does not compress, so the file is its size."""
    content = BytesIO()
    Image.frombytes("RGB", (1200, 1000), urandom(1200 * 1000 * 3)).save(content, "PNG")
    return SimpleUploadedFile("huge.png", content.getvalue(), content_type="image/png")


class ContentTestCase(TestCase):
    """Base TestCase enabling ephios_content and English language on stock ephios."""

    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(**TEST_SETTINGS))
        self.enterContext(translation.override("en"))
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        preferences = global_preferences_registry.manager()
        before = preferences["general__enabled_plugins"]
        self.addCleanup(preferences.__setitem__, "general__enabled_plugins", before)
        if "ephios_content" not in before:
            preferences["general__enabled_plugins"] = [*before, "ephios_content"]


class SignedInTestCase(ContentTestCase):
    def setUp(self):
        super().setUp()
        self.user = UserProfile.objects.create(
            email="member@example.test", display_name="Member", preferred_language="en"
        )
        for permission in WRITE_PERMISSIONS:
            assign_perm(permission, self.user)
        self.client.force_login(self.user)
