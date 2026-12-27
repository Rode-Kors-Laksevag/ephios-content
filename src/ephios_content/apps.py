from django.utils.translation import gettext_lazy as _

from ephios.core.plugins import PluginConfig


class PluginApp(PluginConfig):
    name = "ephios_content"
    label = "content"

    class EphiosPluginMeta:
        name = _("News and Procedures")
        author = "Laksevåg Røde Kors"
        description = _(
            "This plugin lets you create and edit news, procedures, and document pages."
        )

    def ready(self):
        from . import signals  # noqa: F401
