CREATE DATABASE IF NOT EXISTS parqueadero_inteligente
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;
USE parqueadero_inteligente;

CREATE TABLE IF NOT EXISTS vehiculos (
    placa VARCHAR(10) PRIMARY KEY,
    tipo_vehiculo VARCHAR(20) NOT NULL,
    marca VARCHAR(30) NOT NULL,
    id_usuario INT NULL,
    INDEX idx_vehiculos_usuario (id_usuario),
    CONSTRAINT chk_vehiculos_placa_len CHECK (CHAR_LENGTH(TRIM(placa)) >= 6),
    CONSTRAINT chk_vehiculos_tipo_no_vacio CHECK (CHAR_LENGTH(TRIM(tipo_vehiculo)) > 0),
    CONSTRAINT chk_vehiculos_marca_no_vacia CHECK (CHAR_LENGTH(TRIM(marca)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS estacionamientos (
    id_estacionamiento INT AUTO_INCREMENT PRIMARY KEY,
    placa_vehiculo VARCHAR(10) NOT NULL,
    hora_entrada DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    hora_salida DATETIME NULL,
    estado_parqueo ENUM('ACTIVO', 'FINALIZADO', 'MOROSO') NOT NULL DEFAULT 'ACTIVO',
    INDEX idx_estacionamientos_placa_estado (placa_vehiculo, estado_parqueo),
    CONSTRAINT fk_estacionamientos_vehiculo
        FOREIGN KEY (placa_vehiculo) REFERENCES vehiculos(placa)
        ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT chk_estacionamientos_fechas
        CHECK (hora_salida IS NULL OR hora_salida >= hora_entrada)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pagos (
    id_pago INT AUTO_INCREMENT PRIMARY KEY,
    id_estacionamiento INT NOT NULL,
    valor_total DECIMAL(10,2) NOT NULL,
    estado_pago ENUM('PENDIENTE', 'PAGADO') NOT NULL DEFAULT 'PENDIENTE',
    fecha_pago DATETIME NULL,
    CONSTRAINT uq_pagos_estacionamiento UNIQUE (id_estacionamiento),
    CONSTRAINT fk_pagos_estacionamiento
        FOREIGN KEY (id_estacionamiento) REFERENCES estacionamientos(id_estacionamiento)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT chk_pagos_valor_positivo CHECK (valor_total > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS bitacora_movimientos (
    id_bitacora INT AUTO_INCREMENT PRIMARY KEY,
    placa_referencia VARCHAR(10) NOT NULL,
    evento VARCHAR(100) NOT NULL,
    fecha_evento TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_bitacora_placa_fecha (placa_referencia, fecha_evento)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DELIMITER //

-- Trigger A: Impedir doble entrada ACTIVO y bloquear reingreso si existe deuda MOROSO/PENDIENTE
DROP TRIGGER IF EXISTS trg_validar_doble_ingreso //
CREATE TRIGGER trg_validar_doble_ingreso
BEFORE INSERT ON estacionamientos
FOR EACH ROW
BEGIN
    DECLARE activos INT DEFAULT 0;
    DECLARE morosos INT DEFAULT 0;
    DECLARE pendientes INT DEFAULT 0;

    IF NEW.hora_entrada IS NULL THEN
        SET NEW.hora_entrada = CURRENT_TIMESTAMP;
    END IF;

    IF NEW.estado_parqueo IS NULL OR NEW.estado_parqueo = '' THEN
        SET NEW.estado_parqueo = 'ACTIVO';
    END IF;

    SELECT COUNT(*) INTO activos
    FROM estacionamientos
    WHERE placa_vehiculo = NEW.placa_vehiculo
      AND estado_parqueo = 'ACTIVO';

    IF activos > 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: El vehiculo ya cuenta con un registro de entrada ACTIVO.';
    END IF;

    SELECT COUNT(*) INTO morosos
    FROM estacionamientos
    WHERE placa_vehiculo = NEW.placa_vehiculo
      AND estado_parqueo = 'MOROSO';

    SELECT COUNT(*) INTO pendientes
    FROM pagos p
    INNER JOIN estacionamientos e ON e.id_estacionamiento = p.id_estacionamiento
    WHERE e.placa_vehiculo = NEW.placa_vehiculo
      AND p.estado_pago = 'PENDIENTE';

    IF morosos > 0 OR pendientes > 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: El vehiculo registra estado MOROSO o pago PENDIENTE.';
    END IF;
END //

-- Trigger B: Registrar el ingreso en la bitácora automáticamente
DROP TRIGGER IF EXISTS trg_registrar_bitacora_entrada //
CREATE TRIGGER trg_registrar_bitacora_entrada
AFTER INSERT ON estacionamientos
FOR EACH ROW
BEGIN
    INSERT INTO bitacora_movimientos (placa_referencia, evento)
    VALUES (
        NEW.placa_vehiculo,
        LEFT(CONCAT('Ingreso registrado. Estado: ', NEW.estado_parqueo), 100)
    );
END //

-- Trigger C0: Validar integridad de cierre y exigir pago PAGADO antes de FINALIZADO
DROP TRIGGER IF EXISTS trg_validar_cierre_estacionamiento //
CREATE TRIGGER trg_validar_cierre_estacionamiento
BEFORE UPDATE ON estacionamientos
FOR EACH ROW
BEGIN
    DECLARE pagos_confirmados INT DEFAULT 0;

    IF NEW.placa_vehiculo <> OLD.placa_vehiculo THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: No se permite modificar la placa de un estacionamiento existente.';
    END IF;

    IF NOT (NEW.hora_entrada <=> OLD.hora_entrada) THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: No se permite alterar la hora_entrada registrada por el motor.';
    END IF;

    IF NEW.hora_salida IS NOT NULL AND NEW.hora_salida < NEW.hora_entrada THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: La hora de salida no puede ser anterior a la hora de entrada.';
    END IF;

    IF OLD.estado_parqueo = 'FINALIZADO' AND NEW.estado_parqueo <> 'FINALIZADO' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: No se permite revertir un estacionamiento FINALIZADO.';
    END IF;

    IF NEW.estado_parqueo = 'FINALIZADO' AND OLD.estado_parqueo <> 'FINALIZADO' THEN
        SELECT COUNT(*) INTO pagos_confirmados
        FROM pagos
        WHERE id_estacionamiento = NEW.id_estacionamiento
          AND estado_pago = 'PAGADO';

        IF pagos_confirmados = 0 THEN
            SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'Error: No se puede finalizar un estacionamiento sin un pago PAGADO.';
        END IF;

        IF NEW.hora_salida IS NULL THEN
            SET NEW.hora_salida = CURRENT_TIMESTAMP;
        END IF;
    END IF;
END //

-- Trigger C: Registrar en la bitácora cada salida o cambio de estado
DROP TRIGGER IF EXISTS trg_registrar_bitacora_salida_estado //
CREATE TRIGGER trg_registrar_bitacora_salida_estado
AFTER UPDATE ON estacionamientos
FOR EACH ROW
BEGIN
    IF OLD.estado_parqueo <> NEW.estado_parqueo THEN
        INSERT INTO bitacora_movimientos (placa_referencia, evento)
        VALUES (
            NEW.placa_vehiculo,
            LEFT(CONCAT('Cambio de estado: de ', OLD.estado_parqueo, ' a ', NEW.estado_parqueo), 100)
        );
    END IF;
END //

-- Trigger D1: Validar valor positivo al insertar pago y fijar fecha_pago si nace PAGADO
DROP TRIGGER IF EXISTS trg_validar_insert_pago //
CREATE TRIGGER trg_validar_insert_pago
BEFORE INSERT ON pagos
FOR EACH ROW
BEGIN
    IF NEW.valor_total IS NULL OR NEW.valor_total <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: El valor total del pago debe ser numerico y mayor que cero.';
    END IF;

    IF NEW.estado_pago IS NULL OR NEW.estado_pago = '' THEN
        SET NEW.estado_pago = 'PENDIENTE';
    END IF;

    IF NEW.estado_pago = 'PAGADO' AND NEW.fecha_pago IS NULL THEN
        SET NEW.fecha_pago = CURRENT_TIMESTAMP;
    END IF;
END //

-- Trigger D2: Auditar creación de pagos en bitácora
DROP TRIGGER IF EXISTS trg_auditar_insert_pago //
CREATE TRIGGER trg_auditar_insert_pago
AFTER INSERT ON pagos
FOR EACH ROW
BEGIN
    DECLARE v_placa VARCHAR(10) DEFAULT 'SIN_PLACA';

    SELECT placa_vehiculo INTO v_placa
    FROM estacionamientos
    WHERE id_estacionamiento = NEW.id_estacionamiento
    LIMIT 1;

    INSERT INTO bitacora_movimientos (placa_referencia, evento)
    VALUES (
        COALESCE(v_placa, 'SIN_PLACA'),
        LEFT(CONCAT('Pago #', NEW.id_pago, ' creado (', NEW.estado_pago, ') $', NEW.valor_total), 100)
    );
END //

-- Trigger E1: Impedir alterar pagos confirmados (PAGADO) y validar actualizaciones de PENDIENTE
DROP TRIGGER IF EXISTS trg_proteger_pago_confirmado_update //
CREATE TRIGGER trg_proteger_pago_confirmado_update
BEFORE UPDATE ON pagos
FOR EACH ROW
BEGIN
    IF OLD.estado_pago = 'PAGADO' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: No se permite modificar un pago confirmado (PAGADO).';
    END IF;

    IF NEW.valor_total IS NULL OR NEW.valor_total <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: El valor total del pago debe ser numerico y mayor que cero.';
    END IF;

    IF NEW.id_estacionamiento <> OLD.id_estacionamiento THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: No se permite cambiar el estacionamiento asociado a un pago.';
    END IF;

    IF NEW.estado_pago = 'PAGADO' AND NEW.fecha_pago IS NULL THEN
        SET NEW.fecha_pago = CURRENT_TIMESTAMP;
    END IF;
END //

-- Trigger E2: Auditar transición de estado de pagos en bitácora
DROP TRIGGER IF EXISTS trg_auditar_update_pago //
CREATE TRIGGER trg_auditar_update_pago
AFTER UPDATE ON pagos
FOR EACH ROW
BEGIN
    DECLARE v_placa VARCHAR(10) DEFAULT 'SIN_PLACA';

    IF OLD.estado_pago <> NEW.estado_pago THEN
        SELECT placa_vehiculo INTO v_placa
        FROM estacionamientos
        WHERE id_estacionamiento = NEW.id_estacionamiento
        LIMIT 1;

        INSERT INTO bitacora_movimientos (placa_referencia, evento)
        VALUES (
            COALESCE(v_placa, 'SIN_PLACA'),
            LEFT(CONCAT('Pago #', NEW.id_pago, ' actualizado: ', OLD.estado_pago, ' a ', NEW.estado_pago), 100)
        );
    END IF;
END //

-- Trigger E3: Impedir eliminación de pagos confirmados (PAGADO)
DROP TRIGGER IF EXISTS trg_proteger_pago_confirmado_delete //
CREATE TRIGGER trg_proteger_pago_confirmado_delete
BEFORE DELETE ON pagos
FOR EACH ROW
BEGIN
    IF OLD.estado_pago = 'PAGADO' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: No se permite eliminar un pago confirmado (PAGADO).';
    END IF;
END //

-- Triggers F: Inmutabilidad de la bitácora de auditoría
DROP TRIGGER IF EXISTS trg_proteger_bitacora_update //
CREATE TRIGGER trg_proteger_bitacora_update
BEFORE UPDATE ON bitacora_movimientos
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Error: La bitacora de movimientos es inmutable.';
END //

DROP TRIGGER IF EXISTS trg_proteger_bitacora_delete //
CREATE TRIGGER trg_proteger_bitacora_delete
BEFORE DELETE ON bitacora_movimientos
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Error: La bitacora de movimientos es inmutable.';
END //

DELIMITER ;
