"""Clases de permisos basadas en rol y propiedad para la API REST."""

from __future__ import annotations

from rest_framework.permissions import BasePermission


class EsAdministrador(BasePermission):
    """Permite acceso únicamente a usuarios autenticados con rol administrativo (`is_staff`)."""

    message = 'Acceso restringido a operadores o administradores autorizados.'

    def has_permission(self, request, view) -> bool:
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated or not user.is_staff:
            return False
        auth = getattr(request, 'auth', None)
        if auth is not None and hasattr(auth, 'get') and 'role' in auth:
            return auth.get('role') == 'admin'
        return True


class EsAdminOPropietarioVehiculo(BasePermission):
    """Permite acceso al administrador o al usuario propietario del vehículo."""

    message = 'No tiene permiso para consultar o operar sobre este vehículo.'

    def has_object_permission(self, request, view, obj) -> bool:
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return False
        if user.is_staff:
            return True
        return getattr(obj, 'usuario_id', None) == user.id
