"""Servicios de aplicación y reglas de negocio del parqueadero.

Interactúa con MySQL/MariaDB (y SQLite en pruebas unitarias) respetando
los triggers y transacciones atómicas:
- `trg_validar_doble_ingreso` (BEFORE INSERT ON estacionamientos)
- `trg_registrar_bitacora_entrada` (AFTER INSERT ON estacionamientos)
- `trg_validar_cierre_estacionamiento` (BEFORE UPDATE ON estacionamientos)
- `trg_registrar_bitacora_salida_estado` (AFTER UPDATE ON estacionamientos)
"""

from __future__ import annotations

from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
import math
import re
from typing import Any, Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from .models import BitacoraMovimientos, Estacionamientos, Pagos, Vehiculos


def _parsear_fecha_motor(valor: Any) -> Any:
    """Convierte cadenas ISO devueltas por SQLite en datetime UTC aware."""
    if isinstance(valor, str):
        dt = datetime.fromisoformat(valor)
        if settings.USE_TZ and timezone.is_naive(dt):
            return timezone.make_aware(dt, dt_timezone.utc)
        return dt
    return valor


class ParqueaderoService:
    """Casos de uso operativos y reglas de negocio seguras sobre MySQL/MariaDB."""

    TARIFA_HORA = Decimal('3000.00')
    MAX_HORAS_ESTADIA = 24

    @classmethod
    def obtener_tarifa_hora(cls) -> Decimal:
        """Retorna la tarifa horaria vigente desde settings o el valor por defecto."""
        return Decimal(getattr(settings, 'TARIFA_HORA', cls.TARIFA_HORA)).quantize(
            Decimal('0.01')
        )

    @classmethod
    def obtener_max_horas_estadia(cls) -> int:
        """Retorna el límite máximo en horas antes de marcar estadía vencida."""
        return int(getattr(settings, 'MAX_HORAS_ESTADIA', cls.MAX_HORAS_ESTADIA))

    @staticmethod
    def _obtener_hora_motor() -> Any:
        """Consulta la fecha/hora actual directamente en el motor de BD."""
        with connection.cursor() as cursor:
            if connection.vendor == 'sqlite':
                cursor.execute('SELECT CURRENT_TIMESTAMP')
                (valor,) = cursor.fetchone()
                return _parsear_fecha_motor(valor)
            cursor.execute('SELECT NOW()')
            (hora_motor,) = cursor.fetchone()
            return hora_motor

    # ------------------------------------------------------------------
    # Criterio 2.1: Verificación de conexión y reloj de MySQL
    # ------------------------------------------------------------------
    @staticmethod
    def verificar_conexion_mysql() -> dict[str, Any]:
        """Consulta directamente al motor MySQL la BD activa, versión y hora actual."""
        with connection.cursor() as cursor:
            if connection.vendor == 'sqlite':
                cursor.execute('SELECT sqlite_version(), CURRENT_TIMESTAMP')
                version_sqlite, hora_motor = cursor.fetchone()
                return {
                    'base_datos': 'sqlite3',
                    'version_mysql': f'SQLite {version_sqlite}',
                    'hora_motor_mysql': _parsear_fecha_motor(hora_motor),
                }
            cursor.execute('SELECT DATABASE(), VERSION(), NOW()')
            base_datos, version_mysql, hora_motor_mysql = cursor.fetchone()
        return {
            'base_datos': base_datos,
            'version_mysql': version_mysql,
            'hora_motor_mysql': hora_motor_mysql,
        }

    # ------------------------------------------------------------------
    # Criterio 2.2: Registro y listado de vehículos con validaciones
    # ------------------------------------------------------------------
    @staticmethod
    def validar_formato_por_tipo(placa: str, tipo_vehiculo: str, marca: str) -> str:
        """Valida formato estricto según tipo de vehículo y marca alfabética."""
        placa_norm = Vehiculos.validar_placa(placa)
        tipo_norm = (tipo_vehiculo or '').strip().capitalize()
        marca_limpia = (marca or '').strip()

        if tipo_norm in ('Carro', 'Automóvil', 'Camioneta'):
            if not re.fullmatch(r'[A-Z]{3}[0-9]{3}', placa_norm):
                raise ValidationError(
                    'Para Carro/Automóvil la placa debe tener 3 letras y 3 números (Ej: ABC123).'
                )
        elif tipo_norm in ('Moto', 'Motocicleta'):
            if not re.fullmatch(r'[A-Z]{3}[0-9]{2,3}[A-Z]', placa_norm):
                raise ValidationError(
                    'Para Moto/Motocicleta la placa debe tener formato AAA12A o AAA123A (Ej: LFS28D).'
                )
        else:
            raise ValidationError('Seleccione un tipo de vehículo válido (Carro o Moto).')

        if (
            not marca_limpia
            or len(marca_limpia) > 30
            or not all(c.isalpha() or c.isspace() or c == '-' for c in marca_limpia)
        ):
            raise ValidationError(
                'La marca es obligatoria, máximo 30 caracteres y solo debe contener letras.'
            )

        return placa_norm

    @classmethod
    def registrar_vehiculo(
        cls,
        placa: str,
        tipo_vehiculo: str,
        marca: str,
        usuario=None,
        validar_estricto: bool = True,
    ) -> Vehiculos:
        """Valida formato de placa y campos obligatorios, y guarda el vehículo en BD."""
        if validar_estricto:
            placa = cls.validar_formato_por_tipo(placa, tipo_vehiculo, marca)
        tipo_limpio = (tipo_vehiculo or '').strip().capitalize()
        marca_limpia = (marca or '').strip()
        try:
            return Vehiculos.registrar_vehiculo(
                placa=placa,
                tipo_vehiculo=tipo_limpio,
                marca=marca_limpia,
                usuario=usuario,
            )
        except IntegrityError as exc:
            placa_norm = Vehiculos.normalizar_placa(placa)
            raise ValidationError(
                {'placa': [f"Ya existe un vehículo registrado con la placa '{placa_norm}'."]}
            ) from exc

    @staticmethod
    def listar_vehiculos():
        """Retorna todos los vehículos almacenados ordenados por placa."""
        return Vehiculos.objects.all().order_by('placa')

    # ------------------------------------------------------------------
    # Criterio 2.3: Registro de entrada automático (hora generada por MySQL)
    # ------------------------------------------------------------------
    @staticmethod
    def registrar_entrada_automatica(placa: str) -> Estacionamientos:
        """Registra una entrada delegando fecha/hora y bitácora al motor BD.

        - No recibe ni solicita hora manual en Python.
        - Ejecuta `INSERT INTO estacionamientos (placa_vehiculo) VALUES (%s)`.
        - El motor asigna `hora_entrada` y `estado_parqueo` por defecto.
        - Ejecuta `trg_validar_doble_ingreso` (bloquea doble ACTIVO o MOROSO)
          y `trg_registrar_bitacora_entrada` (registra el evento en bitácora).
        """
        try:
            return Estacionamientos.crear_entrada(placa)
        except DatabaseError as exc:
            raise ValidationError(
                f'Bloqueo de seguridad del motor MySQL (Trigger): {exc}'
            ) from exc

    @classmethod
    def registrar_vehiculo_y_entrada(
        cls,
        placa: str,
        tipo_vehiculo: str,
        marca: str,
        usuario=None,
    ) -> Estacionamientos:
        """Registra el vehículo si es nuevo y crea su ingreso en una transacción atómica."""
        with transaction.atomic():
            placa_norm = cls.validar_formato_por_tipo(placa, tipo_vehiculo, marca)
            if not Vehiculos.objects.filter(placa=placa_norm).exists():
                cls.registrar_vehiculo(
                    placa=placa_norm,
                    tipo_vehiculo=tipo_vehiculo,
                    marca=marca,
                    usuario=usuario,
                    validar_estricto=False,
                )
            return cls.registrar_entrada_automatica(placa_norm)

    # ------------------------------------------------------------------
    # Criterio 2.4: Consulta directa a MySQL de hora, estado e historial
    # ------------------------------------------------------------------
    @classmethod
    def consultar_estado_y_historial(cls, placa: str) -> dict[str, Any]:
        """Consulta directamente a BD la hora exacta, estado actual e historial."""
        placa_norm = Vehiculos.validar_placa(placa)

        vehiculo = Vehiculos.objects.filter(placa=placa_norm).first()
        if vehiculo is None:
            raise ValidationError(
                f"No existe ningún vehículo registrado con la placa '{placa_norm}'."
            )

        hora_actual_mysql = cls._obtener_hora_motor()

        estacionamientos = list(
            Estacionamientos.objects.filter(placa_vehiculo_id=placa_norm).order_by(
                '-hora_entrada', '-id_estacionamiento'
            )
        )
        estacionamiento_actual = estacionamientos[0] if estacionamientos else None
        movimientos = list(BitacoraMovimientos.consultar_por_placa(placa_norm))

        return {
            'hora_actual_mysql': hora_actual_mysql,
            'vehiculo': vehiculo,
            'estacionamiento_actual': estacionamiento_actual,
            'historial_estacionamientos': estacionamientos,
            'historial_movimientos': movimientos,
        }

    @classmethod
    def listar_estacionamientos(cls, estado: Optional[str] = None) -> dict[str, Any]:
        """Consulta en BD los registros de estacionamiento (opcionalmente filtrados)."""
        estado_norm = estado.strip().upper() if estado else None
        estados_validos = {e[0] for e in Estacionamientos.ESTADOS_PARQUEO}
        if estado_norm and estado_norm not in estados_validos:
            raise ValidationError(
                f"Estado inválido '{estado_norm}'. Use: {', '.join(sorted(estados_validos))}."
            )

        hora_actual_mysql = cls._obtener_hora_motor()

        qs = Estacionamientos.objects.select_related('placa_vehiculo').order_by(
            '-hora_entrada', '-id_estacionamiento'
        )
        if estado_norm:
            qs = qs.filter(estado_parqueo=estado_norm)

        return {
            'hora_actual_mysql': hora_actual_mysql,
            'estacionamientos': list(qs),
        }

    @classmethod
    def consultar_bitacora(
        cls,
        placa: Optional[str] = None,
        limite: int = 30,
    ) -> dict[str, Any]:
        """Consulta el historial de movimientos generados por los triggers en BD."""
        if limite <= 0 or limite > 200:
            raise ValidationError(
                'El límite de registros debe estar entre 1 y 200.'
            )

        hora_actual_mysql = cls._obtener_hora_motor()

        qs = BitacoraMovimientos.objects.all().order_by('-fecha_evento', '-id_bitacora')
        if placa:
            placa_norm = Vehiculos.normalizar_placa(placa)
            qs = qs.filter(placa_referencia=placa_norm)

        return {
            'hora_actual_mysql': hora_actual_mysql,
            'movimientos': list(qs[:limite]),
        }

    # ------------------------------------------------------------------
    # Cálculo de tarifas, liquidación atómica y regularización de morosos
    # ------------------------------------------------------------------
    @classmethod
    def calcular_estadia_y_valor(cls, id_estacionamiento: int) -> dict[str, Any]:
        """Calcula los minutos transcurridos y el total usando el reloj del motor BD."""
        with connection.cursor() as cursor:
            if connection.vendor == 'sqlite':
                cursor.execute(
                    "SELECT CAST(ROUND((julianday('now') - julianday(hora_entrada)) * 1440.0) AS INTEGER), "
                    'CURRENT_TIMESTAMP '
                    'FROM estacionamientos WHERE id_estacionamiento = %s',
                    [id_estacionamiento],
                )
            else:
                cursor.execute(
                    'SELECT TIMESTAMPDIFF(MINUTE, hora_entrada, NOW()), NOW() '
                    'FROM estacionamientos WHERE id_estacionamiento = %s',
                    [id_estacionamiento],
                )
            row = cursor.fetchone()

        if row is None:
            raise ValidationError('El registro de estacionamiento no existe.')

        minutos_reales = row[0] if row[0] is not None else 0
        if minutos_reales < 0:
            raise ValidationError(
                'Inconsistencia temporal: la hora de entrada es posterior a la hora actual del motor.'
            )

        minutos = max(1, int(minutos_reales))
        hora_salida_estimada = _parsear_fecha_motor(row[1])
        tarifa_hora = cls.obtener_tarifa_hora()
        max_horas = cls.obtener_max_horas_estadia()
        horas_cobradas = math.ceil(minutos / 60)
        subtotal = (Decimal(horas_cobradas) * tarifa_hora).quantize(Decimal('0.01'))

        return {
            'minutos': minutos,
            'horas_cobradas': horas_cobradas,
            'tarifa_hora': tarifa_hora,
            'subtotal': subtotal,
            'hora_salida_estimada': hora_salida_estimada,
            'excede_limite': minutos > (max_horas * 60),
            'max_horas_estadia': max_horas,
        }

    @classmethod
    def liquidar_salida(cls, id_estacionamiento: int, pagado: bool) -> Pagos:
        """Registra el pago único y actualiza hora_salida con atomicidad/rollback."""
        with transaction.atomic():
            est = (
                Estacionamientos.objects.select_for_update()
                .filter(id_estacionamiento=id_estacionamiento)
                .first()
            )
            if est is None or est.estado_parqueo != Estacionamientos.ESTADO_ACTIVO:
                raise ValidationError(
                    'El estacionamiento no existe o ya fue finalizado.'
                )

            if Pagos.objects.select_for_update().filter(id_estacionamiento=est).exists():
                raise ValidationError(
                    'Ya existe un pago registrado para este estacionamiento.'
                )

            calculo = cls.calcular_estadia_y_valor(id_estacionamiento)
            nuevo_estado_parqueo = (
                Estacionamientos.ESTADO_FINALIZADO
                if pagado
                else Estacionamientos.ESTADO_MOROSO
            )
            estado_pago = (
                Pagos.ESTADO_PAGADO if pagado else Pagos.ESTADO_PENDIENTE
            )

            pago = Pagos.objects.create(
                id_estacionamiento=est,
                valor_total=calculo['subtotal'],
                estado_pago=estado_pago,
            )

            with connection.cursor() as cursor:
                cursor.execute(
                    'UPDATE estacionamientos '
                    'SET hora_salida = CURRENT_TIMESTAMP, estado_parqueo = %s '
                    'WHERE id_estacionamiento = %s',
                    [nuevo_estado_parqueo, id_estacionamiento],
                )

            return pago

    @classmethod
    def saldar_moroso(cls, id_estacionamiento: int) -> Pagos:
        """Regulariza atómicamente una salida MOROSO pasando el pago a PAGADO y cerrando a FINALIZADO."""
        with transaction.atomic():
            est = (
                Estacionamientos.objects.select_for_update()
                .filter(id_estacionamiento=id_estacionamiento)
                .first()
            )
            if est is None:
                raise ValidationError('El registro de estacionamiento no existe.')
            if est.estado_parqueo != Estacionamientos.ESTADO_MOROSO:
                raise ValidationError(
                    'Solo se pueden regularizar estacionamientos en estado MOROSO.'
                )

            if (
                Pagos.objects.select_for_update()
                .filter(id_estacionamiento=est, estado_pago=Pagos.ESTADO_PAGADO)
                .exists()
            ):
                raise ValidationError(
                    'Este estacionamiento ya cuenta con un pago confirmado.'
                )

            pago = (
                Pagos.objects.select_for_update()
                .filter(id_estacionamiento=est, estado_pago=Pagos.ESTADO_PENDIENTE)
                .first()
            )
            if pago is not None:
                pago.estado_pago = Pagos.ESTADO_PAGADO
                pago.fecha_pago = timezone.now()
                pago.save()
            else:
                calculo = cls.calcular_estadia_y_valor(id_estacionamiento)
                pago = Pagos.objects.create(
                    id_estacionamiento=est,
                    valor_total=calculo['subtotal'],
                    estado_pago=Pagos.ESTADO_PAGADO,
                )

            with connection.cursor() as cursor:
                cursor.execute(
                    'UPDATE estacionamientos SET estado_parqueo = %s '
                    'WHERE id_estacionamiento = %s',
                    [Estacionamientos.ESTADO_FINALIZADO, id_estacionamiento],
                )

            return pago
