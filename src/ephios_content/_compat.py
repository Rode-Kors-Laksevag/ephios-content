"""Small compatibility helpers for stock ephios."""

from django.db import models
from guardian.shortcuts import assign_perm, get_users_with_perms, remove_perm

from ephios.extra.permissions import get_groups_with_perms


def foreign_key(to, on_delete, related_name=None, verbose_name=None, **options):
    """A nullable foreign key; its index is declared and named in Meta.indexes."""
    options = {"null": True, "blank": True, "db_index": False} | options
    return models.ForeignKey(
        to, on_delete, related_name=related_name, verbose_name=verbose_name, **options
    )


def indexes(prefix, *fields):
    """A named index on each of these foreign keys."""
    return [models.Index(fields=[field], name=f"{prefix}_{field}_idx") for field in fields]


# A form's access fields and the permission on the object that their groups and users hold.
ACCESS = {
    "visible_for": "view",
    "responsible_users": "change",
    "responsible_groups": "change",
}


def get_access(obj):
    """The groups the object is visible for and the users and groups responsible for it."""
    model = obj._meta.concrete_model._meta.model_name
    return {
        "visible_for": get_groups_with_perms(
            obj, only_with_perms_in=[f"view_{model}"], accept_global_perms=False
        ),
        "responsible_users": get_users_with_perms(
            obj, only_with_perms_in=[f"change_{model}"], with_group_users=False
        ),
        "responsible_groups": get_groups_with_perms(
            obj, only_with_perms_in=[f"change_{model}"], accept_global_perms=False
        ),
    }


def set_access(obj, **access):
    current = get_access(obj)
    model = obj._meta.concrete_model._meta.model_name
    for name, holders in access.items():
        permission = f"{ACCESS[name]}_{model}"
        for holder in current[name].exclude(pk__in=holders):
            remove_perm(permission, holder, obj)
        assign_perm(permission, holders, obj)
