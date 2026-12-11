"""Formularios Django con validación estricta en servidor."""

from __future__ import annotations

import re

from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError


PATRON_NOMBRE = re.compile(r"^[A-Za-zÁÉÍÓÚáéíóúÑñÜü\s'\-]+$")
PATRON_IDENTIFICACION = re.compile(r'^[A-Za-z0-9._-]{5,30}$')


class RegistroUsuarioForm(forms.Form):
    """Valida datos personales, unicidad y fortaleza de contraseña al registrar conductores."""

    nombre = forms.CharField(
        min_length=2,
        max_length=150,
        error_messages={
            'required': 'El nombre completo es obligatorio.',
            'min_length': 'El nombre debe tener al menos 2 caracteres.',
            'max_length': 'El nombre no puede superar los 150 caracteres.',
        },
    )
    identificacion = forms.CharField(
        min_length=5,
        max_length=30,
        error_messages={
            'required': 'La identificación es obligatoria.',
            'min_length': 'La identificación debe tener al menos 5 caracteres.',
            'max_length': 'La identificación no puede superar los 30 caracteres.',
        },
    )
    email = forms.EmailField(
        max_length=254,
        error_messages={
            'required': 'El correo electrónico es obligatorio.',
            'invalid': 'Ingrese un correo electrónico válido.',
        },
    )
    password = forms.CharField(widget=forms.PasswordInput)
    confirmar_password = forms.CharField(widget=forms.PasswordInput)

    def clean_nombre(self) -> str:
        nombre = self.cleaned_data['nombre'].strip()
        if not PATRON_NOMBRE.fullmatch(nombre):
            raise ValidationError(
                'El nombre solo puede contener letras, espacios, apóstrofes o guiones.'
            )
        return nombre

    def clean_identificacion(self) -> str:
        identificacion = self.cleaned_data['identificacion'].strip()
        if not PATRON_IDENTIFICACION.fullmatch(identificacion):
            raise ValidationError(
                'La identificación debe tener entre 5 y 30 caracteres alfanuméricos (o . _ -).'
            )
        if User.objects.filter(username=identificacion).exists():
            raise ValidationError('Esa identificación ya se encuentra registrada.')
        return identificacion

    def clean_email(self) -> str:
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError('Ese correo electrónico ya está registrado.')
        return email

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get('password') or ''
        confirmar = cleaned.get('confirmar_password') or ''

        if password and confirmar and password != confirmar:
            self.add_error('confirmar_password', 'Las contraseñas no coinciden.')
            return cleaned

        if password and not self.errors:
            nombre = cleaned.get('nombre', '')
            partes = nombre.split(' ', 1)
            usuario_temporal = User(
                username=cleaned.get('identificacion', ''),
                email=cleaned.get('email', ''),
                first_name=partes[0] if partes else '',
                last_name=partes[1] if len(partes) > 1 else '',
            )
            validate_password(password, user=usuario_temporal)

        return cleaned
