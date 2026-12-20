from django.contrib.auth import get_user_model
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView

User = get_user_model()


class EmailOrUsernameTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Accept Django username or email in the `username` field."""

    def validate(self, attrs):
        login = (attrs.get(self.username_field) or "").strip()
        if login and "@" in login:
            user = User.objects.filter(email__iexact=login).first()
            if user is not None:
                attrs[self.username_field] = user.get_username()
        return super().validate(attrs)


class EmailOrUsernameTokenObtainPairView(TokenObtainPairView):
    serializer_class = EmailOrUsernameTokenObtainPairSerializer


class MeView(APIView):
    """GET /api/auth/me/ — the current user, their capabilities and the units
    they may work in (drives the unit switcher). Works before a unit is chosen."""

    unit_exempt = True

    def get(self, request):
        from core import units
        from core.display_only import is_display_only
        from mbm_automation.manhour_override import can_edit

        u = request.user
        return Response(
            {
                "id": u.id,
                "username": u.get_username(),
                "email": u.email,
                "is_staff": u.is_staff,
                "is_superuser": u.is_superuser,
                "can_edit_count_from": can_edit(u),
                "units": units.user_units(u),
                "can_manage_units": bool(u.is_superuser),
                "display_only": is_display_only(u),
            }
        )


class UnitAccessView(APIView):
    """Unit grants per user — superusers only.

    GET  /api/auth/unit-access/            → {units: [...], users: [{…, unit_ids}]}
    PUT  /api/auth/unit-access/<user_id>/  body {unit_ids: [1, 3]} → replaces the grants
    """

    unit_exempt = True

    def _forbidden(self, request):
        if not request.user.is_superuser:
            return Response(
                {"detail": "Only administrators can manage unit access."}, status=403
            )
        return None

    def get(self, request, user_id=None):
        from core import units

        denied = self._forbidden(request)
        if denied:
            return denied
        users = [
            {
                "id": u.id,
                "username": u.get_username(),
                "is_superuser": u.is_superuser,
                "is_active": u.is_active,
                "unit_ids": list(units.user_unit_ids(u)),
            }
            for u in User.objects.order_by("username")
        ]
        return Response({"units": units.all_units(), "users": users})

    def put(self, request, user_id=None):
        from core import units

        denied = self._forbidden(request)
        if denied:
            return denied
        target = User.objects.filter(pk=user_id).first()
        if target is None:
            return Response({"detail": "User not found."}, status=404)
        raw = (request.data or {}).get("unit_ids")
        if not isinstance(raw, list):
            return Response({"detail": "unit_ids must be a list."}, status=400)
        try:
            saved = units.set_user_units(target, raw, granted_by=request.user)
        except (TypeError, ValueError) as exc:
            return Response({"detail": str(exc) or "Invalid unit id."}, status=400)
        return Response(
            {"id": target.id, "username": target.get_username(), "unit_ids": list(saved)}
        )
