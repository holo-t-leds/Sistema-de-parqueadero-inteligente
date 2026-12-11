"""Pruebas de verificación para los criterios 1.1 a 2.4 sin alterar la BD ni los triggers."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import DatabaseError, IntegrityError, connection
from django.db.models import ProtectedError
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from .admin import (
    BitacoraMovimientosAdmin,
    EstacionamientosAdmin,
    PagosAdmin,
    VehiculosAdmin,
)
from .models import (
    Bitacora,
    BitacoraMovimientos,
    Estacionamiento,
    Estacionamientos,
    Pago,
    Pagos,
    Vehiculo,
    Vehiculos,
)
from .services import ParqueaderoService
from .validators import ValidadorContrasenaRobusta

BASE_DIR = Path(__file__).resolve().parent.parent


class TestRubricaEtapas1Y2(SimpleTestCase):
    # ------------------------------------------------------------------
    # Criterio 1.1: Diagrama de clases UML
    # ------------------------------------------------------------------
    def test_1_1_diagramas_uml_y_cardinalidad_corregida(self):
        self.assertTrue((BASE_DIR / 'docs' / 'diagramas' / 'clases.png').is_file())
        mmd = (BASE_DIR / 'docs' / 'diagramas' / 'diagrama_clases.mmd').read_text(encoding='utf-8')
        md = (BASE_DIR / 'docs' / 'diagramas' / 'diagrama_clases.md').read_text(encoding='utf-8')

        for entidad in ('class Vehiculos', 'class Estacionamientos', 'class Pagos', 'class BitacoraMovimientos'):
            self.assertIn(entidad, mmd)
        self.assertIn('Vehiculos "1" --> "0..*" Estacionamientos', mmd)
        self.assertIn('Estacionamientos "1" --> "0..1" Pagos', mmd)
        self.assertIn('trg_validar_doble_ingreso', mmd)
        self.assertIn('```mermaid', md)

    # ------------------------------------------------------------------
    # Criterio 1.2: Esquema SQL y triggers intactos
    # ------------------------------------------------------------------
    def test_1_2_sql_tablas_y_triggers_intactos(self):
        sql = (BASE_DIR / 'database' / '01_esquema_y_triggers.sql').read_text(encoding='utf-8')
        sql_upper = sql.upper()
        for tabla in ('VEHICULOS', 'ESTACIONAMIENTOS', 'PAGOS', 'BITACORA_MOVIMIENTOS'):
            self.assertIn(f'CREATE TABLE IF NOT EXISTS {tabla}', sql_upper)
        for trigger in (
            'TRG_VALIDAR_DOBLE_INGRESO',
            'TRG_REGISTRAR_BITACORA_ENTRADA',
            'TRG_REGISTRAR_BITACORA_SALIDA_ESTADO',
        ):
            self.assertIn(trigger, sql_upper)

    # ------------------------------------------------------------------
    # Criterio 2.1: Clases del dominio POO y configuración ORM segura
    # ------------------------------------------------------------------
    def test_2_1_modelos_oop_y_defaults_compatibles_con_mysql(self):
        self.assertIs(Vehiculo, Vehiculos)
        self.assertIs(Estacionamiento, Estacionamientos)
        self.assertIs(Pago, Pagos)
        self.assertIs(Bitacora, BitacoraMovimientos)

        # managed = False garantiza que Django nunca altere tablas ni triggers MySQL
        for modelo in (Vehiculos, Estacionamientos, Pagos, BitacoraMovimientos):
            self.assertFalse(modelo._meta.managed)

        # hora_entrada delegada a MySQL y estado_parqueo por defecto ACTIVO
        campo_hora = Estacionamientos._meta.get_field('hora_entrada')
        campo_estado = Estacionamientos._meta.get_field('estado_parqueo')
        self.assertFalse(campo_hora.editable)
        self.assertTrue(campo_hora.null)
        self.assertEqual(campo_estado.default, 'ACTIVO')

        pago = Pagos(id_estacionamiento_id=1, valor_total=Decimal('4000.00'))
        pago.clean()
        self.assertFalse(pago.esta_pagado())

        pago_negativo = Pagos(id_estacionamiento_id=1, valor_total=Decimal('-100.00'))
        with self.assertRaises(ValidationError):
            pago_negativo.clean()

    # ------------------------------------------------------------------
    # Criterio 2.2: Validación de placas y campos obligatorios
    # ------------------------------------------------------------------
    def test_2_2_validacion_vehiculos(self):
        for placa_valida, esperado in (
            ('abc-123', 'ABC123'),
            ('xyz 45d', 'XYZ45D'),
            ('abc123d', 'ABC123D'),
        ):
            v = Vehiculos(placa=placa_valida, tipo_vehiculo='Moto', marca='Yamaha')
            v.clean()
            self.assertEqual(v.placa, esperado)

        for placa_invalida in ('', '   ', '123', '123ABC', 'AB!@#1'):
            v = Vehiculos(placa=placa_invalida, tipo_vehiculo='Carro', marca='Mazda')
            with self.assertRaises(ValidationError):
                v.clean()

        with self.assertRaises(ValidationError):
            Vehiculos(placa='ABC123', tipo_vehiculo='   ', marca='Mazda').clean()

        with self.assertRaises(ValidationError):
            Vehiculos(placa='ABC123', tipo_vehiculo='Carro', marca='   ').clean()

    # ------------------------------------------------------------------
    # Criterio 2.3: Registro de entrada automático con hora MySQL + triggers
    # ------------------------------------------------------------------
    @patch('app_parqueadero.models.Estacionamientos.objects')
    @patch('app_parqueadero.models.Vehiculos.objects')
    @patch('app_parqueadero.models.connection')
    def test_2_3_entrada_automatica_omite_hora_en_python(
        self, mock_conn, mock_veh_mgr, mock_est_mgr
    ):
        mock_veh_mgr.filter.return_value.exists.return_value = True
        mock_cursor = MagicMock()
        mock_cursor.lastrowid = 42
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        hora_mysql = datetime(2026, 11, 20, 10, 45, 0)
        esperado = Estacionamientos(
            id_estacionamiento=42,
            placa_vehiculo_id='ABC123',
            hora_entrada=hora_mysql,
            estado_parqueo='ACTIVO',
        )
        mock_est_mgr.select_related.return_value.get.return_value = esperado

        resultado = ParqueaderoService.registrar_entrada_automatica('abc-123')

        self.assertEqual(resultado.hora_entrada, hora_mysql)
        self.assertEqual(resultado.estado_parqueo, 'ACTIVO')
        sql_ejecutado, params = mock_cursor.execute.call_args[0]
        self.assertEqual(sql_ejecutado, 'INSERT INTO estacionamientos (placa_vehiculo) VALUES (%s)')
        self.assertEqual(params, ['ABC123'])

    @patch('app_parqueadero.models.Vehiculos.objects')
    @patch('app_parqueadero.models.connection')
    def test_2_3_propaga_bloqueo_de_trigger_doble_entrada(self, mock_conn, mock_veh_mgr):
        mock_veh_mgr.filter.return_value.exists.return_value = True
        mock_cursor = MagicMock()
        mock_cursor.execute.side_effect = DatabaseError(
            "Error: El vehículo ya cuenta con un registro de entrada ACTIVO."
        )
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        with self.assertRaises(ValidationError) as ctx:
            ParqueaderoService.registrar_entrada_automatica('ABC123')
        self.assertIn('Trigger', str(ctx.exception))

    # ------------------------------------------------------------------
    # Criterio 2.4: Consulta directa de hora, estado actual e historial
    # ------------------------------------------------------------------
    @patch('app_parqueadero.services.BitacoraMovimientos.consultar_por_placa')
    @patch('app_parqueadero.services.Estacionamientos.objects')
    @patch('app_parqueadero.services.Vehiculos.objects')
    @patch('app_parqueadero.services.connection')
    def test_2_4_consulta_hora_estado_e_historial(
        self, mock_conn, mock_veh_mgr, mock_est_mgr, mock_bitacora
    ):
        ahora_mysql = datetime(2026, 11, 20, 11, 15, 0)
        entrada_mysql = datetime(2026, 11, 20, 10, 45, 0)

        mock_veh_mgr.filter.return_value.first.return_value = Vehiculos(
            placa='ABC123', tipo_vehiculo='Carro', marca='Renault'
        )
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = (ahora_mysql,)
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        est = Estacionamientos(
            id_estacionamiento=42,
            placa_vehiculo_id='ABC123',
            hora_entrada=entrada_mysql,
            estado_parqueo='ACTIVO',
        )
        mock_est_mgr.filter.return_value.order_by.return_value = [est]
        mock_bitacora.return_value = [
            BitacoraMovimientos(
                id_bitacora=1,
                placa_referencia='ABC123',
                evento='Ingreso registrado. Estado: ACTIVO',
                fecha_evento=entrada_mysql,
            )
        ]

        reporte = ParqueaderoService.consultar_estado_y_historial('abc-123')
        self.assertEqual(reporte['hora_actual_mysql'], ahora_mysql)
        self.assertEqual(reporte['estacionamiento_actual'].estado_parqueo, 'ACTIVO')
        self.assertEqual(reporte['estacionamiento_actual'].hora_entrada, entrada_mysql)
        self.assertEqual(len(reporte['historial_movimientos']), 1)



class TestSeguridadFase2(TestCase):
    """Pruebas de integración de seguridad, roles, atomicidad y reglas de negocio."""

    PASSWORD_FUERTE = 'Parqueadero#2026'

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user(
            username='admin_test',
            email='admin@parkpulse.local',
            password=self.PASSWORD_FUERTE,
            is_staff=True,
            is_superuser=False,
        )
        self.cliente1 = User.objects.create_user(
            username='1000111222',
            email='cliente1@parkpulse.local',
            password=self.PASSWORD_FUERTE,
            first_name='Laura',
            last_name='Castañeda',
            is_staff=False,
            is_superuser=False,
        )
        self.cliente2 = User.objects.create_user(
            username='1000333444',
            email='cliente2@parkpulse.local',
            password=self.PASSWORD_FUERTE,
            first_name='Carlos',
            last_name='Pérez',
            is_staff=False,
            is_superuser=False,
        )

    def tearDown(self):
        cache.clear()

    def _obtener_jwt(self, username: str) -> str:
        resp = self.client.post(
            reverse('token_obtain_pair'),
            {'username': username, 'password': self.PASSWORD_FUERTE},
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        return resp.json()['access']

    def test_configuracion_testing_sqlite_y_env_obligatorio(self):
        from django.conf import settings
        from proyecto_principal import settings as settings_mod

        self.assertTrue(settings.TESTING)
        self.assertEqual(
            settings.DATABASES['default']['ENGINE'],
            'django.db.backends.sqlite3',
        )
        with self.assertRaises(ImproperlyConfigured):
            settings_mod._requerir_env('VARIABLE_SEGURIDAD_INEXISTENTE_XYZ')

    def test_api_roles_y_proteccion_idor(self):
        Vehiculos.registrar_vehiculo('ABC123', 'Carro', 'Mazda', usuario=self.cliente1)
        Vehiculos.registrar_vehiculo('XYZ987', 'Carro', 'Renault', usuario=self.cliente2)

        # Anónimo rechazado con 401
        self.assertEqual(self.client.get(reverse('api_vehiculos')).status_code, 401)
        self.assertEqual(self.client.get(reverse('api_bitacora')).status_code, 401)

        token_cliente1 = self._obtener_jwt(self.cliente1.username)
        headers_c1 = {'HTTP_AUTHORIZATION': f'Bearer {token_cliente1}'}

        # Cliente recibe 403 en endpoints administrativos/operativos
        self.assertEqual(
            self.client.get(reverse('api_vehiculos'), **headers_c1).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse('api_vehiculos'),
                {'placa': 'DEF456', 'tipo_vehiculo': 'Carro', 'marca': 'Kia'},
                content_type='application/json',
                **headers_c1,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse('api_estacionamientos'), **headers_c1).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse('api_entrada_automatica'),
                {'placa': 'ABC123'},
                content_type='application/json',
                **headers_c1,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse('api_bitacora'), **headers_c1).status_code,
            403,
        )
        # IDOR bloqueado sobre placa de otro usuario
        self.assertEqual(
            self.client.get(
                reverse('api_consulta_estado', kwargs={'placa': 'XYZ987'}),
                **headers_c1,
            ).status_code,
            403,
        )
        # Cliente sí puede consultar su propio vehículo
        self.assertEqual(
            self.client.get(
                reverse('api_consulta_estado', kwargs={'placa': 'ABC123'}),
                **headers_c1,
            ).status_code,
            200,
        )

        # Admin tiene acceso completo
        token_admin = self._obtener_jwt(self.admin.username)
        headers_admin = {'HTTP_AUTHORIZATION': f'Bearer {token_admin}'}
        self.assertEqual(
            self.client.post(
                reverse('api_vehiculos'),
                {'placa': 'DEF456', 'tipo_vehiculo': 'Carro', 'marca': 'Kia'},
                content_type='application/json',
                **headers_admin,
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.post(
                reverse('api_entrada_automatica'),
                {'placa': 'DEF456'},
                content_type='application/json',
                **headers_admin,
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.get(reverse('api_bitacora'), **headers_admin).status_code,
            200,
        )

    def test_landing_sin_fuga_de_datos_y_logout_solo_post(self):
        Vehiculos.registrar_vehiculo('AAA111', 'Carro', 'Mazda', usuario=self.cliente1)
        est = ParqueaderoService.registrar_entrada_automatica('AAA111')
        ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=True)

        resp_landing = self.client.get(reverse('landing'))
        self.assertEqual(resp_landing.status_code, 200)
        self.assertEqual(resp_landing.context['recaudo_display'], '—')
        self.assertEqual(resp_landing.context['ultimos_activos'], [])
        self.assertNotContains(resp_landing, 'AAA111')

        self.client.force_login(self.cliente1)
        self.assertEqual(self.client.get(reverse('logout')).status_code, 405)
        resp_logout = self.client.post(reverse('logout'))
        self.assertEqual(resp_logout.status_code, 302)

    def test_vista_cliente_bloquea_idor_y_apropiacion_placa(self):
        Vehiculos.registrar_vehiculo('ABC123', 'Carro', 'Toyota', usuario=self.cliente1)
        Vehiculos.registrar_vehiculo('ADM999', 'Carro', 'Ford', usuario=None)

        self.client.force_login(self.cliente2)

        # No puede consultar placa ajena ni placa sin propietario
        resp_ajena = self.client.get(reverse('vista_cliente'), {'placa': 'ABC123'})
        self.assertEqual(resp_ajena.status_code, 200)
        self.assertIsNone(resp_ajena.context['vehiculo'])

        resp_admin_v = self.client.get(reverse('vista_cliente'), {'placa': 'ADM999'})
        self.assertIsNone(resp_admin_v.context['vehiculo'])

        # No puede apropiarse de placa existente
        self.client.post(
            reverse('vista_cliente'),
            {'placa_nueva': 'ABC123', 'tipo_vehiculo': 'Carro', 'marca': 'Toyota'},
        )
        self.assertEqual(Vehiculos.objects.get(placa='ABC123').usuario_id, self.cliente1.id)

        # Sí puede registrar y consultar una placa nueva propia
        resp_nueva = self.client.post(
            reverse('vista_cliente'),
            {'placa_nueva': 'NEW777', 'tipo_vehiculo': 'Carro', 'marca': 'Mazda'},
            follow=True,
        )
        self.assertEqual(resp_nueva.status_code, 200)
        self.assertEqual(Vehiculos.objects.get(placa='NEW777').usuario_id, self.cliente2.id)
        self.assertIsNotNone(resp_nueva.context['vehiculo'])

    def test_registro_usuario_validacion_servidor_y_rol_minimo(self):
        # Correo inválido / identificación con símbolos / contraseña débil
        resp_mal = self.client.post(
            reverse('registro'),
            {
                'nombre': 'Ana 123',
                'identificacion': 'id mala!',
                'email': 'correo-invalido',
                'password': '123',
                'confirmar_password': '456',
            },
        )
        self.assertEqual(resp_mal.status_code, 200)
        self.assertFalse(User.objects.filter(email='correo-invalido').exists())

        resp_ok = self.client.post(
            reverse('registro'),
            {
                'nombre': 'Sofía Gómez',
                'identificacion': '1020304050',
                'email': 'sofia@parkpulse.local',
                'password': self.PASSWORD_FUERTE,
                'confirmar_password': self.PASSWORD_FUERTE,
            },
        )
        self.assertEqual(resp_ok.status_code, 302)
        nuevo = User.objects.get(username='1020304050')
        self.assertFalse(nuevo.is_staff)
        self.assertFalse(nuevo.is_superuser)
        self.assertTrue(nuevo.password.startswith('pbkdf2_'))

    def test_login_bloqueo_fuerza_bruta(self):
        url_login = reverse('login')
        for _ in range(5):
            resp = self.client.post(
                url_login,
                {'username': self.cliente1.username, 'password': 'WrongPassword!1'},
            )
            self.assertEqual(resp.status_code, 200)

        # 6to intento bloqueado incluso con la contraseña correcta
        resp_bloqueado = self.client.post(
            url_login,
            {'username': self.cliente1.username, 'password': self.PASSWORD_FUERTE},
        )
        self.assertEqual(resp_bloqueado.status_code, 429)

    def test_pagos_positivos_evasion_moroso_y_bloqueo_reingreso(self):
        v = Vehiculos.registrar_vehiculo('LFS28D', 'Moto', 'Yamaha')
        est = ParqueaderoService.registrar_entrada_automatica('LFS28D')
        self.assertTrue(v.tiene_estacionamiento_activo())

        # Rechazar valor 0, negativo y no numérico
        for malo in (Decimal('0.00'), Decimal('-500.00'), 'no-numero'):
            with self.assertRaises(ValidationError):
                Pagos.objects.create(
                    id_estacionamiento=est,
                    valor_total=malo,
                    estado_pago=Pagos.ESTADO_PENDIENTE,
                )

        # Evasión (MOROSO + PENDIENTE)
        pago = ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=False)
        self.assertEqual(pago.estado_pago, Pagos.ESTADO_PENDIENTE)
        self.assertEqual(pago.valor_total, Decimal('3000.00'))

        est.refresh_from_db()
        self.assertEqual(est.estado_parqueo, Estacionamientos.ESTADO_MOROSO)
        self.assertFalse(v.tiene_estacionamiento_activo())
        self.assertTrue(v.tiene_deuda_pendiente())

        # Bloqueo de reingreso mientras tenga deuda MOROSO/PENDIENTE
        with self.assertRaises(ValidationError):
            ParqueaderoService.registrar_entrada_automatica('LFS28D')

    def test_bloqueo_doble_cobro_y_saldar_moroso(self):
        Vehiculos.registrar_vehiculo('COB123', 'Carro', 'Mazda')
        est = ParqueaderoService.registrar_entrada_automatica('COB123')

        self.client.force_login(self.admin)
        url_cobro = reverse('cobro_salida', kwargs={'id_estacionamiento': est.id_estacionamiento})

        # Acción inválida rechazada
        self.client.post(url_cobro, {'accion': 'gratis'})
        self.assertEqual(Pagos.objects.count(), 0)

        # Primer cobro exitoso
        resp_ok = self.client.post(url_cobro, {'accion': 'pagar'})
        self.assertEqual(resp_ok.status_code, 302)
        self.assertEqual(Pagos.objects.filter(id_estacionamiento=est).count(), 1)

        # Segundo cobro por vista web o servicio bloqueado
        resp_dup = self.client.post(url_cobro, {'accion': 'pagar'})
        self.assertEqual(resp_dup.status_code, 302)
        self.assertEqual(Pagos.objects.filter(id_estacionamiento=est).count(), 1)
        with self.assertRaises(ValidationError):
            ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=True)

        # Flujo de saldar moroso
        Vehiculos.registrar_vehiculo('MOR456', 'Carro', 'Kia')
        est_m = ParqueaderoService.registrar_entrada_automatica('MOR456')
        ParqueaderoService.liquidar_salida(est_m.id_estacionamiento, pagado=False)

        resp_saldar = self.client.post(
            reverse('saldar_moroso', kwargs={'id_estacionamiento': est_m.id_estacionamiento})
        )
        self.assertEqual(resp_saldar.status_code, 302)
        est_m.refresh_from_db()
        pago_m = Pagos.objects.get(id_estacionamiento=est_m)
        self.assertEqual(est_m.estado_parqueo, Estacionamientos.ESTADO_FINALIZADO)
        self.assertEqual(pago_m.estado_pago, Pagos.ESTADO_PAGADO)
        self.assertIsNotNone(pago_m.fecha_pago)

    def test_rollback_atomico_en_liquidar_salida(self):
        from django.db.backends.utils import CursorWrapper

        Vehiculos.registrar_vehiculo('ROL123', 'Carro', 'Chevrolet')
        est = ParqueaderoService.registrar_entrada_automatica('ROL123')

        execute_original = CursorWrapper.execute

        def execute_con_fallo(cursor_self, sql, params=None):
            if 'UPDATE estacionamientos' in sql:
                raise DatabaseError('Fallo simulado al actualizar estacionamiento')
            return execute_original(cursor_self, sql, params)

        with patch.object(CursorWrapper, 'execute', execute_con_fallo):
            with self.assertRaises(DatabaseError):
                ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=True)

        # El pago creado antes del UPDATE fallido debe haberse revertido por completo
        self.assertEqual(Pagos.objects.filter(id_estacionamiento=est).count(), 0)
        est.refresh_from_db()
        self.assertEqual(est.estado_parqueo, Estacionamientos.ESTADO_ACTIVO)

    def test_inmutabilidad_pagos_confirmados_bitacora_y_asentar_pago(self):
        v = Vehiculos.registrar_vehiculo('INM123', 'Carro', 'Nissan')
        est = ParqueaderoService.registrar_entrada_automatica('INM123')
        pago = ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=False)

        # asentar_pago cierra atómicamente pago y estacionamiento
        self.assertTrue(pago.asentar_pago())
        self.assertFalse(pago.asentar_pago())

        est.refresh_from_db()
        pago.refresh_from_db()
        self.assertEqual(pago.estado_pago, Pagos.ESTADO_PAGADO)
        self.assertEqual(est.estado_parqueo, Estacionamientos.ESTADO_FINALIZADO)

        # No permite modificar ni eliminar pago confirmado
        pago.valor_total = Decimal('9999.00')
        with self.assertRaises(ValidationError):
            pago.save()
        with self.assertRaises(ValidationError):
            pago.delete()

        # No permite eliminar bitácora ni vehículo con historial
        mov = BitacoraMovimientos.objects.first()
        self.assertIsNotNone(mov)
        with self.assertRaises(ValidationError):
            mov.delete()
        with self.assertRaises(ProtectedError):
            v.delete()

    def test_estadia_vencida_mas_de_24_horas_y_fecha_futura(self):
        Vehiculos.registrar_vehiculo('VEN123', 'Carro', 'Hyundai')
        est = ParqueaderoService.registrar_entrada_automatica('VEN123')

        hace_25h = timezone.now() - timedelta(hours=25)
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE estacionamientos SET hora_entrada = %s WHERE id_estacionamiento = %s',
                [hace_25h.strftime('%Y-%m-%d %H:%M:%S'), est.id_estacionamiento],
            )
        est.refresh_from_db()
        self.assertTrue(est.esta_vencido())
        calc = ParqueaderoService.calcular_estadia_y_valor(est.id_estacionamiento)
        self.assertTrue(calc['excede_limite'])
        self.assertGreaterEqual(calc['horas_cobradas'], 25)
        self.assertGreaterEqual(calc['subtotal'], Decimal('75000.00'))

        # Hora de entrada en el futuro detectada como inconsistencia
        en_el_futuro = timezone.now() + timedelta(hours=2)
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE estacionamientos SET hora_entrada = %s WHERE id_estacionamiento = %s',
                [en_el_futuro.strftime('%Y-%m-%d %H:%M:%S'), est.id_estacionamiento],
            )
        with self.assertRaises(ValidationError):
            ParqueaderoService.calcular_estadia_y_valor(est.id_estacionamiento)

    def test_permisos_admin_django_y_tarifa_unificada(self):
        site = AdminSite()
        req = RequestFactory().get('/admin/')
        req.user = User.objects.create_superuser(
            username='super_test',
            email='super@parkpulse.local',
            password=self.PASSWORD_FUERTE,
        )

        veh_admin = VehiculosAdmin(Vehiculos, site)
        est_admin = EstacionamientosAdmin(Estacionamientos, site)
        pagos_admin = PagosAdmin(Pagos, site)
        bit_admin = BitacoraMovimientosAdmin(BitacoraMovimientos, site)

        for adm in (veh_admin, est_admin, pagos_admin, bit_admin):
            self.assertFalse(adm.has_delete_permission(req))

        Vehiculos.registrar_vehiculo('ADM123', 'Carro', 'Mazda')
        est1 = ParqueaderoService.registrar_entrada_automatica('ADM123')
        pago_pend = ParqueaderoService.liquidar_salida(est1.id_estacionamiento, pagado=False)
        self.assertTrue(pagos_admin.has_change_permission(req, obj=pago_pend))

        pago_pend.asentar_pago()
        pago_pend.refresh_from_db()
        self.assertFalse(pagos_admin.has_change_permission(req, obj=pago_pend))

        # Verificar que acción masiva en admin cobra tarifa unificada $3.000
        Vehiculos.registrar_vehiculo('ADM456', 'Carro', 'Toyota')
        est2 = ParqueaderoService.registrar_entrada_automatica('ADM456')
        with patch.object(est_admin, 'message_user'):
            est_admin.registrar_salida_pagada(
                req,
                Estacionamientos.objects.filter(id_estacionamiento=est2.id_estacionamiento),
            )
        pago2 = Pagos.objects.get(id_estacionamiento=est2)
        self.assertEqual(pago2.valor_total, Decimal('3000.00'))
        self.assertEqual(pago2.estado_pago, Pagos.ESTADO_PAGADO)



class TestPlantillasYTarifasFase3(TestCase):
    """Pruebas de renderizado de plantillas corregidas, logout POST y tarifas unificadas."""

    PASSWORD_FUERTE = 'Parqueadero#2026'

    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin_ui',
            email='admin_ui@parkpulse.local',
            password=self.PASSWORD_FUERTE,
            is_staff=True,
            is_superuser=False,
        )
        self.cliente = User.objects.create_user(
            username='1000555666',
            email='cliente_ui@parkpulse.local',
            password=self.PASSWORD_FUERTE,
            is_staff=False,
            is_superuser=False,
        )

    def test_cliente_html_estados_reales_y_estadia_vencida(self):
        Vehiculos.registrar_vehiculo('UIX123', 'Carro', 'Mazda', usuario=self.cliente)
        est = ParqueaderoService.registrar_entrada_automatica('UIX123')

        self.client.force_login(self.cliente)
        url_cliente = reverse('vista_cliente')

        # Estado ACTIVO en mayúsculas
        resp_activo = self.client.get(url_cliente, {'placa': 'UIX123'})
        self.assertEqual(resp_activo.status_code, 200)
        self.assertContains(resp_activo, 'DENTRO DEL PARQUEADERO')
        self.assertContains(resp_activo, '● Activo')
        self.assertContains(resp_activo, '$3000')
        self.assertNotContains(resp_activo, 'FUERA DEL PARQUEADERO')
        self.assertNotContains(resp_activo, 'ESTADÍA VENCIDA')

        # Estadía vencida (> 24 h)
        hace_25h = timezone.now() - timedelta(hours=25)
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE estacionamientos SET hora_entrada = %s WHERE id_estacionamiento = %s',
                [hace_25h.strftime('%Y-%m-%d %H:%M:%S'), est.id_estacionamiento],
            )
        resp_vencido = self.client.get(url_cliente, {'placa': 'UIX123'})
        self.assertContains(resp_vencido, 'ESTADÍA VENCIDA')
        self.assertContains(resp_vencido, 'Vencida (&gt;24h)')

        # Estado MOROSO + PENDIENTE
        pago = ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=False)
        resp_moroso = self.client.get(url_cliente, {'placa': 'UIX123'})
        self.assertContains(resp_moroso, 'SALIDA PENDIENTE DE PAGO (MOROSO)')
        self.assertContains(resp_moroso, 'Salió (Moroso)')
        self.assertContains(resp_moroso, '⚠ Pendiente')

        # Estado FINALIZADO + PAGADO
        pago.asentar_pago()
        resp_fin = self.client.get(url_cliente, {'placa': 'UIX123'})
        self.assertContains(resp_fin, 'FUERA DEL PARQUEADERO')
        self.assertContains(resp_fin, '✓ Pagado')
        self.assertNotContains(resp_fin, 'DENTRO DEL PARQUEADERO')

    def test_bitacora_html_muestra_placa_referencia_y_clases_evento(self):
        Vehiculos.registrar_vehiculo('BIT123', 'Carro', 'Renault')
        est = ParqueaderoService.registrar_entrada_automatica('BIT123')
        ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=False)
        ParqueaderoService.saldar_moroso(est.id_estacionamiento)

        self.client.force_login(self.admin)
        resp = self.client.get(reverse('bitacora'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '<span class="placa-badge">BIT123</span>')
        self.assertContains(resp, 'event-badge alerta')
        self.assertContains(resp, 'event-badge salida')

    def test_base_dashboard_tailwind_y_formularios_logout_post(self):
        tpl_dir = BASE_DIR / 'app_parqueadero' / 'templates' / 'app_parqueadero'
        base_txt = (tpl_dir / 'base_dashboard.html').read_text(encoding='utf-8')
        self.assertIn('<script src="https://cdn.tailwindcss.com"></script>', base_txt)
        self.assertNotIn('[https://cdn.tailwindcss.com]', base_txt)

        for nombre in (
            'base_dashboard.html',
            'bitacora.html',
            'cliente.html',
            'gestion.html',
            'landing.html',
            'panel_principal.html',
        ):
            contenido = (tpl_dir / nombre).read_text(encoding='utf-8')
            self.assertNotIn('href="{% url \'logout\' %}"', contenido, msg=nombre)
            self.assertIn('action="{% url \'logout\' %}"', contenido, msg=nombre)
            self.assertIn('{% csrf_token %}', contenido, msg=nombre)

        self.client.force_login(self.admin)
        for ruta in (
            reverse('landing'),
            reverse('panel_principal'),
            reverse('gestion_vehiculos'),
            reverse('bitacora'),
            reverse('vista_cliente'),
        ):
            resp = self.client.get(ruta)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'action="/logout/"')

    def test_login_html_sin_enlace_roto_a_registro(self):
        resp = self.client.get(reverse('login'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="ayudaRecuperacion"')
        self.assertNotContains(
            resp,
            '<a href="/registro/" class="forgot-link">',
        )

    def test_maxlength_7_cobro_vencido_y_sin_tarifa_obsoleta_2000(self):
        tpl_dir = BASE_DIR / 'app_parqueadero' / 'templates' / 'app_parqueadero'
        for nombre in ('cliente.html', 'bitacora.html', 'panel_principal.html'):
            contenido = (tpl_dir / nombre).read_text(encoding='utf-8')
            self.assertNotIn('maxlength="6"', contenido, msg=nombre)
            self.assertIn('maxlength="7"', contenido, msg=nombre)

        for ruta_archivo in (
            BASE_DIR / 'app_parqueadero' / 'admin.py',
            BASE_DIR / 'app_parqueadero' / 'services.py',
            BASE_DIR / 'app_parqueadero' / 'web_views.py',
            tpl_dir / 'cobro.html',
            tpl_dir / 'cliente.html',
            tpl_dir / 'panel_principal.html',
        ):
            texto = ruta_archivo.read_text(encoding='utf-8')
            self.assertNotIn('2000', texto, msg=str(ruta_archivo))
            self.assertNotIn('2.000', texto, msg=str(ruta_archivo))

        # Verificar indicador de estadía vencida también en cobro.html y panel_principal.html
        Vehiculos.registrar_vehiculo('ABC123D', 'Moto', 'Yamaha')
        est = ParqueaderoService.registrar_entrada_automatica('ABC123D')
        hace_26h = timezone.now() - timedelta(hours=26)
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE estacionamientos SET hora_entrada = %s WHERE id_estacionamiento = %s',
                [hace_26h.strftime('%Y-%m-%d %H:%M:%S'), est.id_estacionamiento],
            )
        self.client.force_login(self.admin)
        resp_panel = self.client.get(reverse('panel_principal'))
        self.assertContains(resp_panel, 'Vencida (&gt;24h)')
        resp_cobro = self.client.get(
            reverse('cobro_salida', kwargs={'id_estacionamiento': est.id_estacionamiento})
        )
        self.assertContains(resp_cobro, 'Estadía vencida (&gt;24h)')
        self.assertContains(resp_cobro, '$3000 COP')



class TestEvaluacionSeguridadFase4(TestCase):
    """Pruebas de evaluación de seguridad para los criterios 25-26 y 28-31."""

    PASSWORD_FUERTE = 'Parqueadero#2026'

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user(
            username='admin_eval',
            email='admin_eval@parkpulse.local',
            password=self.PASSWORD_FUERTE,
            is_staff=True,
            is_superuser=False,
        )
        self.cliente = User.objects.create_user(
            username='1000888999',
            email='cliente_eval@parkpulse.local',
            password=self.PASSWORD_FUERTE,
            is_staff=False,
            is_superuser=False,
        )

    def tearDown(self):
        cache.clear()

    def _headers_admin_jwt(self) -> dict[str, str]:
        resp = self.client.post(
            reverse('token_obtain_pair'),
            {'username': self.admin.username, 'password': self.PASSWORD_FUERTE},
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        return {'HTTP_AUTHORIZATION': f"Bearer {resp.json()['access']}"}

    def test_criterio_28_pagos_confirmados_pendientes_y_regularizacion(self):
        Vehiculos.registrar_vehiculo('PAG123', 'Carro', 'Mazda')
        Vehiculos.registrar_vehiculo('PEN123', 'Carro', 'Renault')
        est_pagado = ParqueaderoService.registrar_entrada_automatica('PAG123')
        est_pend = ParqueaderoService.registrar_entrada_automatica('PEN123')

        self.client.force_login(self.admin)

        # 1. Pago confirmado vía cobro_view
        resp_pagar = self.client.post(
            reverse('cobro_salida', kwargs={'id_estacionamiento': est_pagado.id_estacionamiento}),
            {'accion': 'pagar'},
        )
        self.assertEqual(resp_pagar.status_code, 302)
        est_pagado.refresh_from_db()
        pago_ok = Pagos.objects.get(id_estacionamiento=est_pagado)
        self.assertEqual(pago_ok.estado_pago, Pagos.ESTADO_PAGADO)
        self.assertIsNotNone(pago_ok.fecha_pago)
        self.assertEqual(pago_ok.valor_total, Decimal('3000.00'))
        self.assertEqual(est_pagado.estado_parqueo, Estacionamientos.ESTADO_FINALIZADO)
        self.assertIsNotNone(est_pagado.hora_salida)

        # 2. Pago pendiente por evasión -> MOROSO, no suma al recaudo confirmado
        resp_evasion = self.client.post(
            reverse('cobro_salida', kwargs={'id_estacionamiento': est_pend.id_estacionamiento}),
            {'accion': 'evasion'},
        )
        self.assertEqual(resp_evasion.status_code, 302)
        est_pend.refresh_from_db()
        pago_pend = Pagos.objects.get(id_estacionamiento=est_pend)
        self.assertEqual(pago_pend.estado_pago, Pagos.ESTADO_PENDIENTE)
        self.assertIsNone(pago_pend.fecha_pago)
        self.assertEqual(est_pend.estado_parqueo, Estacionamientos.ESTADO_MOROSO)

        resp_panel = self.client.get(reverse('panel_principal'))
        self.assertEqual(resp_panel.context['recaudo'], Decimal('3000.00'))
        self.assertEqual(
            [m.placa_vehiculo_id for m in resp_panel.context['morosos']],
            ['PEN123'],
        )

        # 3. Bloqueo de cierre FINALIZADO mientras el pago sigue PENDIENTE (ORM y SQL)
        est_pend.estado_parqueo = Estacionamientos.ESTADO_FINALIZADO
        with self.assertRaises(ValidationError):
            est_pend.save()
        with self.assertRaises(DatabaseError):
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE estacionamientos SET estado_parqueo = 'FINALIZADO' "
                    'WHERE id_estacionamiento = %s',
                    [est_pend.id_estacionamiento],
                )

        # 4. Regularización del moroso -> pasa a PAGADO y FINALIZADO y suma al recaudo
        resp_saldar = self.client.post(
            reverse('saldar_moroso', kwargs={'id_estacionamiento': est_pend.id_estacionamiento})
        )
        self.assertEqual(resp_saldar.status_code, 302)
        est_pend.refresh_from_db()
        pago_pend.refresh_from_db()
        self.assertEqual(pago_pend.estado_pago, Pagos.ESTADO_PAGADO)
        self.assertIsNotNone(pago_pend.fecha_pago)
        self.assertEqual(est_pend.estado_parqueo, Estacionamientos.ESTADO_FINALIZADO)

        resp_panel_final = self.client.get(reverse('panel_principal'))
        self.assertEqual(resp_panel_final.context['recaudo'], Decimal('6000.00'))
        self.assertEqual(resp_panel_final.context['morosos'], [])

    def test_criterio_29_control_pagos_duplicados(self):
        Vehiculos.registrar_vehiculo('DUP123', 'Carro', 'Chevrolet')
        est = ParqueaderoService.registrar_entrada_automatica('DUP123')

        self.client.force_login(self.admin)
        url_cobro = reverse('cobro_salida', kwargs={'id_estacionamiento': est.id_estacionamiento})

        self.client.post(url_cobro, {'accion': 'pagar'})
        self.assertEqual(Pagos.objects.filter(id_estacionamiento=est).count(), 1)

        # Reenvío por vista web
        self.client.post(url_cobro, {'accion': 'pagar'})
        self.assertEqual(Pagos.objects.filter(id_estacionamiento=est).count(), 1)

        # Reintento por servicio
        with self.assertRaises(ValidationError):
            ParqueaderoService.liquidar_salida(est.id_estacionamiento, pagado=True)

        # Reintento directo por ORM
        with self.assertRaises(ValidationError):
            Pagos.objects.create(
                id_estacionamiento=est,
                valor_total=Decimal('3000.00'),
                estado_pago=Pagos.ESTADO_PAGADO,
            )

        # Reintento directo por SQL (restricción UNIQUE)
        with self.assertRaises(IntegrityError):
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO pagos (id_estacionamiento, valor_total, estado_pago) "
                    "VALUES (%s, 3000.00, 'PAGADO')",
                    [est.id_estacionamiento],
                )

        # Doble envío en regularización de moroso tampoco duplica
        Vehiculos.registrar_vehiculo('DUP456', 'Carro', 'Kia')
        est_m = ParqueaderoService.registrar_entrada_automatica('DUP456')
        ParqueaderoService.liquidar_salida(est_m.id_estacionamiento, pagado=False)

        url_saldar = reverse('saldar_moroso', kwargs={'id_estacionamiento': est_m.id_estacionamiento})
        self.client.post(url_saldar)
        resp_segundo_saldar = self.client.post(url_saldar, follow=True)
        self.assertEqual(resp_segundo_saldar.status_code, 200)
        self.assertEqual(Pagos.objects.filter(id_estacionamiento=est_m).count(), 1)

        resp_panel = self.client.get(reverse('panel_principal'))
        self.assertEqual(resp_panel.context['recaudo'], Decimal('6000.00'))

    def test_criterio_30_vencidos_finalizados_morosos_no_aparecen_como_activos(self):
        v_act = Vehiculos.registrar_vehiculo('ACT123', 'Carro', 'Mazda', usuario=self.cliente)
        v_ven = Vehiculos.registrar_vehiculo('VEN123', 'Carro', 'Toyota', usuario=self.cliente)
        v_fin = Vehiculos.registrar_vehiculo('FIN123', 'Carro', 'Nissan', usuario=self.cliente)
        v_mor = Vehiculos.registrar_vehiculo('MOR123', 'Carro', 'Hyundai', usuario=self.cliente)

        ParqueaderoService.registrar_entrada_automatica('ACT123')
        est_ven = ParqueaderoService.registrar_entrada_automatica('VEN123')
        est_fin = ParqueaderoService.registrar_entrada_automatica('FIN123')
        est_mor = ParqueaderoService.registrar_entrada_automatica('MOR123')

        hace_30h = timezone.now() - timedelta(hours=30)
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE estacionamientos SET hora_entrada = %s WHERE id_estacionamiento = %s',
                [hace_30h.strftime('%Y-%m-%d %H:%M:%S'), est_ven.id_estacionamiento],
            )

        ParqueaderoService.liquidar_salida(est_fin.id_estacionamiento, pagado=True)
        ParqueaderoService.liquidar_salida(est_mor.id_estacionamiento, pagado=False)

        self.assertTrue(v_act.tiene_estacionamiento_activo())
        self.assertTrue(v_ven.tiene_estacionamiento_activo())
        self.assertFalse(v_fin.tiene_estacionamiento_activo())
        self.assertFalse(v_mor.tiene_estacionamiento_activo())

        # Panel y gestión muestran únicamente ACT123 y VEN123 como activos
        self.client.force_login(self.admin)
        resp_panel = self.client.get(reverse('panel_principal'))
        placas_panel = {item.placa_vehiculo_id for item in resp_panel.context['activos']}
        self.assertEqual(placas_panel, {'ACT123', 'VEN123'})

        resp_gestion = self.client.get(reverse('gestion_vehiculos'))
        activos_gestion = {
            item.placa_vehiculo_id: item for item in resp_gestion.context['activos']
        }
        self.assertEqual(set(activos_gestion.keys()), {'ACT123', 'VEN123'})
        self.assertFalse(activos_gestion['ACT123'].excede_limite)
        self.assertTrue(activos_gestion['VEN123'].excede_limite)

        # API filtrada por ACTIVO excluye FINALIZADO y MOROSO
        headers_admin = self._headers_admin_jwt()
        resp_api = self.client.get(
            f"{reverse('api_estacionamientos')}?estado=ACTIVO",
            **headers_admin,
        )
        self.assertEqual(resp_api.status_code, 200)
        placas_api = {row['placa_vehiculo'] for row in resp_api.json()['estacionamientos']}
        self.assertEqual(placas_api, {'ACT123', 'VEN123'})

        # Vista cliente diferencia correctamente cada estado
        self.client.force_login(self.cliente)
        resp_fin = self.client.get(reverse('vista_cliente'), {'placa': 'FIN123'})
        self.assertContains(resp_fin, 'FUERA DEL PARQUEADERO')
        self.assertNotContains(resp_fin, 'DENTRO DEL PARQUEADERO')

        resp_mor = self.client.get(reverse('vista_cliente'), {'placa': 'MOR123'})
        self.assertContains(resp_mor, 'MOROSO')
        self.assertNotContains(resp_mor, 'DENTRO DEL PARQUEADERO')

        resp_ven = self.client.get(reverse('vista_cliente'), {'placa': 'VEN123'})
        self.assertContains(resp_ven, 'ESTADÍA VENCIDA')

    def test_criterio_31_sqli_xss_entradas_inesperadas_y_parametros_malformados(self):
        Vehiculos.registrar_vehiculo('SEG123', 'Carro', 'Mazda')
        total_inicial = Vehiculos.objects.count()
        headers_admin = self._headers_admin_jwt()

        # 1. Payloads de SQL Injection en API y vistas web
        sqli_payloads = (
            "' OR '1'='1",
            "'; DROP TABLE vehiculos; --",
            "SEG123' OR 1=1 --",
        )
        self.client.force_login(self.admin)
        for payload in sqli_payloads:
            self.assertEqual(
                self.client.post(
                    reverse('api_vehiculos'),
                    {'placa': payload, 'tipo_vehiculo': 'Carro', 'marca': 'Mazda'},
                    content_type='application/json',
                    **headers_admin,
                ).status_code,
                400,
            )
            self.assertEqual(
                self.client.post(
                    reverse('api_entrada_automatica'),
                    {'placa': payload},
                    content_type='application/json',
                    **headers_admin,
                ).status_code,
                400,
            )
            self.assertEqual(
                self.client.get(
                    reverse('api_consulta_estado', kwargs={'placa': payload}),
                    **headers_admin,
                ).status_code,
                404,
            )
            self.assertEqual(
                self.client.get(reverse('gestion_vehiculos'), {'q': payload}).status_code,
                200,
            )
            self.assertEqual(
                self.client.get(reverse('bitacora'), {'placa': payload}).status_code,
                200,
            )
        self.assertEqual(Vehiculos.objects.count(), total_inicial)

        # 2. Payloads XSS rechazados en registro/vehículos y escapados en búsquedas
        xss_payload = '<script>alert(1)</script>'
        self.assertEqual(
            self.client.post(
                reverse('api_vehiculos'),
                {'placa': 'XSS123', 'tipo_vehiculo': 'Carro', 'marca': xss_payload},
                content_type='application/json',
                **headers_admin,
            ).status_code,
            400,
        )
        resp_gestion_xss = self.client.get(reverse('gestion_vehiculos'), {'q': xss_payload})
        self.assertNotContains(resp_gestion_xss, xss_payload)
        self.assertContains(resp_gestion_xss, '&lt;script&gt;alert(1)&lt;/script&gt;')

        resp_bit_xss = self.client.get(reverse('bitacora'), {'placa': xss_payload})
        self.assertNotContains(resp_bit_xss, xss_payload)
        self.assertContains(resp_bit_xss, '&lt;script&gt;alert(1)&lt;/script&gt;')

        # 3. Parámetros malformados en API, JWT inválido y tipos de vehículo/placa cruzados
        for limite_malo in ('0', '-5', '201', 'abc'):
            self.assertEqual(
                self.client.get(
                    f"{reverse('api_bitacora')}?limite={limite_malo}",
                    **headers_admin,
                ).status_code,
                400,
            )
        self.assertEqual(
            self.client.get(
                f"{reverse('api_estacionamientos')}?estado=DESCONOCIDO",
                **headers_admin,
            ).status_code,
            400,
        )
        for malo in (
            {'placa': 'LFS28D', 'tipo_vehiculo': 'Carro', 'marca': 'Mazda'},
            {'placa': 'ABC123', 'tipo_vehiculo': 'Moto', 'marca': 'Yamaha'},
            {'placa': 'ABC123', 'tipo_vehiculo': 'Avion', 'marca': 'Boeing'},
            {'placa': 'XYZ123', 'tipo_vehiculo': 'Carro', 'marca': '12345'},
        ):
            self.assertEqual(
                self.client.post(
                    reverse('api_vehiculos'),
                    malo,
                    content_type='application/json',
                    **headers_admin,
                ).status_code,
                400,
            )

        self.assertEqual(
            self.client.get(
                reverse('api_bitacora'),
                HTTP_AUTHORIZATION='Bearer token.invalido.jwt',
            ).status_code,
            401,
        )

        # 4. ValidadorContrasenaRobusta y valores de pago inválidos
        validador = ValidadorContrasenaRobusta()
        for clave_debil in ('Ab1!', 'minuscula1!', 'MAYUSCULA1!', 'SinNumero!', 'SinEspecial1'):
            with self.assertRaises(ValidationError):
                validador.validate(clave_debil)

        est_seg = ParqueaderoService.registrar_entrada_automatica('SEG123')
        for monto_malo in (Decimal('NaN'), Decimal('Infinity'), None, Decimal('0.00'), Decimal('-1.00')):
            with self.assertRaises(ValidationError):
                Pagos.objects.create(
                    id_estacionamiento=est_seg,
                    valor_total=monto_malo,
                    estado_pago=Pagos.ESTADO_PENDIENTE,
                )

        # 5. Rutas inexistentes o métodos HTTP no permitidos
        self.assertEqual(
            self.client.post(reverse('cobro_salida', kwargs={'id_estacionamiento': 999999}), {'accion': 'pagar'}).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('saldar_moroso', kwargs={'id_estacionamiento': 1})).status_code,
            405,
        )

    def test_scripts_backup_y_restore_configurados(self):
        backup_ps1 = BASE_DIR / 'scripts' / 'backup_mysql.ps1'
        restore_ps1 = BASE_DIR / 'scripts' / 'restore_mysql.ps1'
        self.assertTrue(backup_ps1.is_file())
        self.assertTrue(restore_ps1.is_file())

        b_txt = backup_ps1.read_text(encoding='utf-8')
        for flag in ('--single-transaction', '--routines', '--triggers', 'MYSQL_PWD', 'SHA256'):
            self.assertIn(flag, b_txt)

        r_txt = restore_ps1.read_text(encoding='utf-8')
        for token in ('AllowOverwriteProduction', 'SHOW TABLES', 'INFORMATION_SCHEMA.TRIGGERS', 'MYSQL_PWD', 'SHA256'):
            self.assertIn(token, r_txt)
