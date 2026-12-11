"""Test runner que aprovisiona en SQLite (:memory:) las tablas no gestionadas
(`managed = False`) y triggers equivalentes a MySQL/MariaDB durante `manage.py test`.
"""

from __future__ import annotations

from django.db import connection
from django.test.runner import DiscoverRunner


DDL_SQLITE_TABLAS_Y_TRIGGERS = [
    'PRAGMA foreign_keys = ON;',
    """
    CREATE TABLE IF NOT EXISTS vehiculos (
        placa VARCHAR(10) PRIMARY KEY,
        tipo_vehiculo VARCHAR(20) NOT NULL,
        marca VARCHAR(30) NOT NULL,
        id_usuario INTEGER NULL,
        CHECK (length(trim(placa)) >= 6),
        CHECK (length(trim(tipo_vehiculo)) > 0),
        CHECK (length(trim(marca)) > 0)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS estacionamientos (
        id_estacionamiento INTEGER PRIMARY KEY AUTOINCREMENT,
        placa_vehiculo VARCHAR(10) NOT NULL,
        hora_entrada DATETIME DEFAULT CURRENT_TIMESTAMP,
        hora_salida DATETIME NULL,
        estado_parqueo VARCHAR(10) NOT NULL DEFAULT 'ACTIVO'
            CHECK (estado_parqueo IN ('ACTIVO', 'FINALIZADO', 'MOROSO')),
        FOREIGN KEY (placa_vehiculo) REFERENCES vehiculos(placa)
            ON DELETE RESTRICT ON UPDATE CASCADE,
        CHECK (hora_salida IS NULL OR hora_salida >= hora_entrada)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS pagos (
        id_pago INTEGER PRIMARY KEY AUTOINCREMENT,
        id_estacionamiento INTEGER NOT NULL UNIQUE,
        valor_total DECIMAL(10, 2) NOT NULL CHECK (valor_total > 0),
        estado_pago VARCHAR(9) NOT NULL DEFAULT 'PENDIENTE'
            CHECK (estado_pago IN ('PENDIENTE', 'PAGADO')),
        fecha_pago DATETIME NULL,
        FOREIGN KEY (id_estacionamiento) REFERENCES estacionamientos(id_estacionamiento)
            ON DELETE RESTRICT ON UPDATE RESTRICT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS bitacora_movimientos (
        id_bitacora INTEGER PRIMARY KEY AUTOINCREMENT,
        placa_referencia VARCHAR(10) NOT NULL,
        evento VARCHAR(100) NOT NULL,
        fecha_evento TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_validar_doble_ingreso_activo
    BEFORE INSERT ON estacionamientos
    FOR EACH ROW
    WHEN EXISTS (
        SELECT 1 FROM estacionamientos
        WHERE placa_vehiculo = NEW.placa_vehiculo
          AND estado_parqueo = 'ACTIVO'
    )
    BEGIN
        SELECT RAISE(ABORT, 'Error: El vehiculo ya cuenta con un registro de entrada ACTIVO.');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_validar_doble_ingreso_moroso
    BEFORE INSERT ON estacionamientos
    FOR EACH ROW
    WHEN EXISTS (
        SELECT 1 FROM estacionamientos
        WHERE placa_vehiculo = NEW.placa_vehiculo
          AND estado_parqueo = 'MOROSO'
    ) OR EXISTS (
        SELECT 1 FROM pagos p
        INNER JOIN estacionamientos e ON e.id_estacionamiento = p.id_estacionamiento
        WHERE e.placa_vehiculo = NEW.placa_vehiculo
          AND p.estado_pago = 'PENDIENTE'
    )
    BEGIN
        SELECT RAISE(ABORT, 'Error: El vehiculo registra estado MOROSO o pago PENDIENTE.');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_backfill_hora_entrada
    AFTER INSERT ON estacionamientos
    FOR EACH ROW
    WHEN NEW.hora_entrada IS NULL
    BEGIN
        UPDATE estacionamientos
        SET hora_entrada = CURRENT_TIMESTAMP
        WHERE id_estacionamiento = NEW.id_estacionamiento;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_registrar_bitacora_entrada
    AFTER INSERT ON estacionamientos
    FOR EACH ROW
    BEGIN
        INSERT INTO bitacora_movimientos (placa_referencia, evento)
        VALUES (NEW.placa_vehiculo, 'Ingreso registrado. Estado: ' || NEW.estado_parqueo);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_validar_reversion_finalizado
    BEFORE UPDATE ON estacionamientos
    FOR EACH ROW
    WHEN OLD.estado_parqueo = 'FINALIZADO' AND NEW.estado_parqueo <> 'FINALIZADO'
    BEGIN
        SELECT RAISE(ABORT, 'Error: No se permite revertir un estacionamiento FINALIZADO.');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_validar_cierre_estacionamiento
    BEFORE UPDATE ON estacionamientos
    FOR EACH ROW
    WHEN NEW.estado_parqueo = 'FINALIZADO'
     AND OLD.estado_parqueo <> 'FINALIZADO'
     AND NOT EXISTS (
         SELECT 1 FROM pagos
         WHERE id_estacionamiento = NEW.id_estacionamiento
           AND estado_pago = 'PAGADO'
     )
    BEGIN
        SELECT RAISE(ABORT, 'Error: No se puede finalizar un estacionamiento sin un pago PAGADO.');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_registrar_bitacora_salida_estado
    AFTER UPDATE ON estacionamientos
    FOR EACH ROW
    WHEN OLD.estado_parqueo <> NEW.estado_parqueo
    BEGIN
        INSERT INTO bitacora_movimientos (placa_referencia, evento)
        VALUES (
            NEW.placa_vehiculo,
            'Cambio de estado: de ' || OLD.estado_parqueo || ' a ' || NEW.estado_parqueo
        );
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_auditar_insert_pago
    AFTER INSERT ON pagos
    FOR EACH ROW
    BEGIN
        INSERT INTO bitacora_movimientos (placa_referencia, evento)
        VALUES (
            COALESCE(
                (SELECT placa_vehiculo FROM estacionamientos WHERE id_estacionamiento = NEW.id_estacionamiento LIMIT 1),
                'SIN_PLACA'
            ),
            'Pago #' || NEW.id_pago || ' creado (' || NEW.estado_pago || ') $' || NEW.valor_total
        );
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_proteger_pago_confirmado_update
    BEFORE UPDATE ON pagos
    FOR EACH ROW
    WHEN OLD.estado_pago = 'PAGADO'
    BEGIN
        SELECT RAISE(ABORT, 'Error: No se permite modificar un pago confirmado (PAGADO).');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_auditar_update_pago
    AFTER UPDATE ON pagos
    FOR EACH ROW
    WHEN OLD.estado_pago <> NEW.estado_pago
    BEGIN
        INSERT INTO bitacora_movimientos (placa_referencia, evento)
        VALUES (
            COALESCE(
                (SELECT placa_vehiculo FROM estacionamientos WHERE id_estacionamiento = NEW.id_estacionamiento LIMIT 1),
                'SIN_PLACA'
            ),
            'Pago #' || NEW.id_pago || ' actualizado: ' || OLD.estado_pago || ' a ' || NEW.estado_pago
        );
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_proteger_pago_confirmado_delete
    BEFORE DELETE ON pagos
    FOR EACH ROW
    WHEN OLD.estado_pago = 'PAGADO'
    BEGIN
        SELECT RAISE(ABORT, 'Error: No se permite eliminar un pago confirmado (PAGADO).');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_proteger_bitacora_update
    BEFORE UPDATE ON bitacora_movimientos
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'Error: La bitacora de movimientos es inmutable.');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_proteger_bitacora_delete
    BEFORE DELETE ON bitacora_movimientos
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'Error: La bitacora de movimientos es inmutable.');
    END;
    """,
]


class ParqueaderoTestRunner(DiscoverRunner):
    """Inicializa tablas y triggers equivalentes cuando la BD de pruebas es SQLite."""

    def setup_databases(self, **kwargs):
        old_config = super().setup_databases(**kwargs)
        if connection.vendor == 'sqlite':
            with connection.cursor() as cursor:
                for sentencia in DDL_SQLITE_TABLAS_Y_TRIGGERS:
                    cursor.execute(sentencia)
        return old_config
