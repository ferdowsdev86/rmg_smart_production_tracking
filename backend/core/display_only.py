"""Display-only (view-only) accounts.

Members of the ``display_only`` group may open every screen of the units they
were granted but cannot change anything: every write request (POST / PUT /
PATCH / DELETE) is refused with 403 by ``DisplayOnlyReadOnly``, a global DRF
permission. Meant for wall-display / TV logins shared on the floor.

A view whose write is only a background refresh the screens trigger themselves
(not a user edit) lists those methods in ``display_only_allow``.

Accounts are created with ``create_unit_user <name> <password> <unit> --display-only``.
"""

from __future__ import annotations

import time

from rest_framework.permissions import SAFE_METHODS, BasePermission

GROUP_NAME = "display_only"
MESSAGE = "This is a display-only account — it can view but not change anything."

_TTL = 15.0
_cache: dict[int, tuple[float, bool]] = {}


def is_display_only(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    hit = _cache.get(user.id)
    if hit and (time.time() - hit[0]) < _TTL:
        return hit[1]
    flag = user.groups.filter(name=GROUP_NAME).exists()
    _cache[user.id] = (time.time(), flag)
    return flag


def set_display_only(user, flag: bool = True) -> None:
    from django.contrib.auth.models import Group

    group, _ = Group.objects.get_or_create(name=GROUP_NAME)
    if flag:
        user.groups.add(group)
    else:
        user.groups.remove(group)
    _cache.pop(user.id, None)


class DisplayOnlyReadOnly(BasePermission):
    message = MESSAGE

    def has_permission(self, request, view) -> bool:
        if request.method in SAFE_METHODS:
            return True
        if request.method in getattr(view, "display_only_allow", ()):
            return True
        return not is_display_only(getattr(request, "user", None))
