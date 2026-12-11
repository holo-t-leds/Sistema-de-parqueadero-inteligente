from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import DatabaseError

from .models import BitacoraMovimientos, Estacionamientos, Pagos, Vehiculos
from .services import ParqueaderoService


@admin.register(Vehiculos)
class VehiculosAdmin(admin.ModelAdmin):
    list_display = ('placa', 'tipo_vehiculo', 'marca', 'usuario')
    search_fields = ('placa', 'tipo_vehiculo', 'marca', 'usuario__username')
    list_filter = ('tipo_vehiculo',)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Estacionamientos)
class EstacionamientosAdmin(admin.ModelAdmin):
    list_display = (
        'id_estacionamiento',
        'placa_vehiculo',
        'hora_entrada',
        'hora_salida',
        'estado_parqueo',
    )
    list_filter = ('estado_parqueo',)
    search_fields = ('placa_vehiculo__placa',)
    readonly_fields = ('hora_entrada',)
    exclude = ('hora_salida',)
    actions = ['registrar_salida_pagada', 'registrar_salida_sin_pago']

    def get_exclude(self, request, obj=None):
        # Al crear un nuevo ingreso, nunca mostrar hora_entrada (la asigna MySQL)
        if obj is None:
            return ('hora_entrada', 'hora_salida')
        return ('hora_salida',)

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        try:
            obj.full_clean()
            super().save_model(request, obj, form, change)
            if obj.pk:
                obj.refresh_from_db()
        except (ValidationError, DatabaseError) as exc:
            messages.set_level(request, messages.ERROR)
            messages.error(request, f'Bloqueo de seguridad: {exc}')

    @admin.action(description='1. Registrar salida PAGADA (Tarifa unificada $3.000/h)')
    def registrar_salida_pagada(self, request, queryset):
        procesados = 0
        for est in queryset.filter(estado_parqueo=Estacionamientos.ESTADO_ACTIVO):
            try:
                ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=True)
                procesados += 1
            except (ValidationError, DatabaseError) as exc:
                self.message_user(
                    request,
                    f'Error al liquidar #{est.id_estacionamiento}: {exc}',
                    level=messages.ERROR,
                )
        if procesados:
            self.message_user(
                request,
                f'{procesados} salida(s) pagadas y liquidadas con éxito.',
            )

    @admin.action(description='2. Registrar salida SIN PAGO (Moroso)')
    def registrar_salida_sin_pago(self, request, queryset):
        procesados = 0
        for est in queryset.filter(estado_parqueo=Estacionamientos.ESTADO_ACTIVO):
            try:
                ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=False)
                procesados += 1
            except (ValidationError, DatabaseError) as exc:
                self.message_user(
                    request,
                    f'Error al reportar evasión #{est.id_estacionamiento}: {exc}',
                    level=messages.ERROR,
                )
        if procesados:
            self.message_user(
                request,
                f'{procesados} vehículo(s) registrados como MOROSO con deuda calculada.',
                level=messages.WARNING,
            )


@admin.register(Pagos)
class PagosAdmin(admin.ModelAdmin):
    list_display = (
        'id_pago',
        'id_estacionamiento',
        'valor_total',
        'estado_pago',
        'fecha_pago',
    )
    list_filter = ('estado_pago',)

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.estado_pago == Pagos.ESTADO_PAGADO:
            return False
        return super().has_change_permission(request, obj)

    def get_readonly_fields(self, request, obj=None):
        if obj is not None and obj.estado_pago == Pagos.ESTADO_PAGADO:
            return ('id_estacionamiento', 'valor_total', 'estado_pago', 'fecha_pago')
        return ('fecha_pago',)


@admin.register(BitacoraMovimientos)
class BitacoraMovimientosAdmin(admin.ModelAdmin):
    list_display = ('id_bitacora', 'placa_referencia', 'evento', 'fecha_evento')
    search_fields = ('placa_referencia', 'evento')
    ordering = ('-fecha_evento', '-id_bitacora')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
