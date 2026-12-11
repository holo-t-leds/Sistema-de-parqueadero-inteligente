-- Suite automatizada de pruebas SQL para restricciones, triggers e integridad.
-- Se ejecuta en una base de datos temporal aislada (`parqueadero_inteligente_test`)
-- sin modificar los datos reales de `parqueadero_inteligente`.

DROP DATABASE IF EXISTS parqueadero_inteligente_test;
CREATE DATABASE parqueadero_inteligente_test
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;
USE parqueadero_inteligente_test;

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

CREATE TABLE resultados_pruebas (
    id_prueba INT PRIMARY KEY,
    descripcion VARCHAR(120) NOT NULL,
    estado VARCHAR(10) NOT NULL,
    detalle VARCHAR(255) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DELIMITER //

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

CREATE TRIGGER trg_proteger_pago_confirmado_delete
BEFORE DELETE ON pagos
FOR EACH ROW
BEGIN
    IF OLD.estado_pago = 'PAGADO' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: No se permite eliminar un pago confirmado (PAGADO).';
    END IF;
END //

CREATE TRIGGER trg_proteger_bitacora_update
BEFORE UPDATE ON bitacora_movimientos
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Error: La bitacora de movimientos es inmutable.';
END //

CREATE TRIGGER trg_proteger_bitacora_delete
BEFORE DELETE ON bitacora_movimientos
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Error: La bitacora de movimientos es inmutable.';
END //

CREATE PROCEDURE sp_ejecutar_pruebas_seguridad()
BEGIN
    DECLARE v_hubo_error INT DEFAULT 0;
    DECLARE v_msg VARCHAR(255) DEFAULT '';
    DECLARE v_id_est INT DEFAULT 0;
    DECLARE v_id_pago INT DEFAULT 0;
    DECLARE v_id_bit INT DEFAULT 0;
    DECLARE v_cnt INT DEFAULT 0;
    DECLARE v_hora DATETIME DEFAULT NULL;
    DECLARE v_estado VARCHAR(20) DEFAULT '';
    DECLARE v_fecha_pago DATETIME DEFAULT NULL;
    DECLARE v_err1 INT DEFAULT 0;
    DECLARE v_err2 INT DEFAULT 0;

    DECLARE CONTINUE HANDLER FOR SQLEXCEPTION
    BEGIN
        SET v_hubo_error = 1;
        GET DIAGNOSTICS CONDITION 1 v_msg = MESSAGE_TEXT;
    END;

    -- Caso 1: Registro válido de vehículo + entrada automática + bitácora
    SET v_hubo_error = 0; SET v_msg = '';
    INSERT INTO vehiculos (placa, tipo_vehiculo, marca) VALUES ('ABC12D', 'Moto', 'Yamaha');
    INSERT INTO estacionamientos (placa_vehiculo) VALUES ('ABC12D');
    SET v_id_est = LAST_INSERT_ID();
    SELECT hora_entrada, estado_parqueo INTO v_hora, v_estado
    FROM estacionamientos WHERE id_estacionamiento = v_id_est;
    SELECT COUNT(*) INTO v_cnt
    FROM bitacora_movimientos
    WHERE placa_referencia = 'ABC12D' AND evento = 'Ingreso registrado. Estado: ACTIVO';

    IF v_hubo_error = 0 AND v_hora IS NOT NULL AND v_estado = 'ACTIVO' AND v_cnt = 1 THEN
        INSERT INTO resultados_pruebas VALUES (1, 'Registro vehiculo + entrada automatica + bitacora', 'PASS', CONCAT('ID=', v_id_est, ', hora_entrada=', v_hora));
    ELSE
        INSERT INTO resultados_pruebas VALUES (1, 'Registro vehiculo + entrada automatica + bitacora', 'FAIL', COALESCE(v_msg, 'Datos inesperados'));
    END IF;

    -- Caso 2: Bloqueo de doble entrada ACTIVO
    SET v_hubo_error = 0; SET v_msg = '';
    INSERT INTO estacionamientos (placa_vehiculo) VALUES ('ABC12D');
    IF v_hubo_error = 1 THEN
        INSERT INTO resultados_pruebas VALUES (2, 'Bloqueo de doble entrada ACTIVO (trg_validar_doble_ingreso)', 'PASS', LEFT(v_msg, 255));
    ELSE
        INSERT INTO resultados_pruebas VALUES (2, 'Bloqueo de doble entrada ACTIVO (trg_validar_doble_ingreso)', 'FAIL', 'Permitió doble entrada ACTIVO');
    END IF;

    -- Caso 3: Bloqueo de cierre FINALIZADO sin pago PAGADO
    SET v_hubo_error = 0; SET v_msg = '';
    UPDATE estacionamientos SET estado_parqueo = 'FINALIZADO' WHERE id_estacionamiento = v_id_est;
    IF v_hubo_error = 1 THEN
        INSERT INTO resultados_pruebas VALUES (3, 'Bloqueo de cierre FINALIZADO sin pago PAGADO', 'PASS', LEFT(v_msg, 255));
    ELSE
        INSERT INTO resultados_pruebas VALUES (3, 'Bloqueo de cierre FINALIZADO sin pago PAGADO', 'FAIL', 'Permitió cerrar sin pago PAGADO');
    END IF;

    -- Caso 4: Bloqueo de pago con valor 0 o negativo
    SET v_hubo_error = 0; SET v_msg = '';
    INSERT INTO pagos (id_estacionamiento, valor_total, estado_pago) VALUES (v_id_est, 0.00, 'PENDIENTE');
    SET v_err1 = v_hubo_error;
    SET v_hubo_error = 0; SET v_msg = '';
    INSERT INTO pagos (id_estacionamiento, valor_total, estado_pago) VALUES (v_id_est, -500.00, 'PENDIENTE');
    SET v_err2 = v_hubo_error;
    IF v_err1 = 1 AND v_err2 = 1 THEN
        INSERT INTO resultados_pruebas VALUES (4, 'Bloqueo de pago con valor_total <= 0', 'PASS', LEFT(v_msg, 255));
    ELSE
        INSERT INTO resultados_pruebas VALUES (4, 'Bloqueo de pago con valor_total <= 0', 'FAIL', 'Permitió valor <= 0');
    END IF;

    -- Caso 5: Salida sin pago (PENDIENTE + MOROSO) + bloqueo de reingreso de MOROSO
    SET v_hubo_error = 0; SET v_msg = '';
    INSERT INTO pagos (id_estacionamiento, valor_total, estado_pago) VALUES (v_id_est, 3000.00, 'PENDIENTE');
    SET v_id_pago = LAST_INSERT_ID();
    UPDATE estacionamientos SET hora_salida = NOW(), estado_parqueo = 'MOROSO' WHERE id_estacionamiento = v_id_est;
    SET v_err1 = v_hubo_error;
    SET v_hubo_error = 0; SET v_msg = '';
    INSERT INTO estacionamientos (placa_vehiculo) VALUES ('ABC12D');
    IF v_err1 = 0 AND v_hubo_error = 1 THEN
        INSERT INTO resultados_pruebas VALUES (5, 'Salida MOROSO + bloqueo de reingreso con deuda', 'PASS', LEFT(v_msg, 255));
    ELSE
        INSERT INTO resultados_pruebas VALUES (5, 'Salida MOROSO + bloqueo de reingreso con deuda', 'FAIL', COALESCE(v_msg, 'No bloqueó reingreso'));
    END IF;

    -- Caso 6: Bloqueo de pago duplicado para el mismo id_estacionamiento
    SET v_hubo_error = 0; SET v_msg = '';
    INSERT INTO pagos (id_estacionamiento, valor_total, estado_pago) VALUES (v_id_est, 3000.00, 'PAGADO');
    IF v_hubo_error = 1 THEN
        INSERT INTO resultados_pruebas VALUES (6, 'Bloqueo de pago duplicado (uq_pagos_estacionamiento)', 'PASS', LEFT(v_msg, 255));
    ELSE
        INSERT INTO resultados_pruebas VALUES (6, 'Bloqueo de pago duplicado (uq_pagos_estacionamiento)', 'FAIL', 'Permitió segundo pago');
    END IF;

    -- Caso 7: Confirmación de pago (PENDIENTE -> PAGADO) + cierre MOROSO -> FINALIZADO
    SET v_hubo_error = 0; SET v_msg = '';
    UPDATE pagos SET estado_pago = 'PAGADO' WHERE id_pago = v_id_pago;
    UPDATE estacionamientos SET estado_parqueo = 'FINALIZADO' WHERE id_estacionamiento = v_id_est;
    SELECT fecha_pago INTO v_fecha_pago FROM pagos WHERE id_pago = v_id_pago;
    SELECT estado_parqueo INTO v_estado FROM estacionamientos WHERE id_estacionamiento = v_id_est;
    IF v_hubo_error = 0 AND v_fecha_pago IS NOT NULL AND v_estado = 'FINALIZADO' THEN
        INSERT INTO resultados_pruebas VALUES (7, 'Confirmacion de pago + cierre FINALIZADO + fecha_pago', 'PASS', CONCAT('fecha_pago=', v_fecha_pago));
    ELSE
        INSERT INTO resultados_pruebas VALUES (7, 'Confirmacion de pago + cierre FINALIZADO + fecha_pago', 'FAIL', COALESCE(v_msg, 'Estado no actualizado'));
    END IF;

    -- Caso 8: Bloqueo de modificación y eliminación sobre pago PAGADO
    SET v_hubo_error = 0; SET v_msg = '';
    UPDATE pagos SET valor_total = 100.00 WHERE id_pago = v_id_pago;
    SET v_err1 = v_hubo_error;
    SET v_hubo_error = 0; SET v_msg = '';
    DELETE FROM pagos WHERE id_pago = v_id_pago;
    SET v_err2 = v_hubo_error;
    IF v_err1 = 1 AND v_err2 = 1 THEN
        INSERT INTO resultados_pruebas VALUES (8, 'Bloqueo de modificacion y eliminacion de pago PAGADO', 'PASS', LEFT(v_msg, 255));
    ELSE
        INSERT INTO resultados_pruebas VALUES (8, 'Bloqueo de modificacion y eliminacion de pago PAGADO', 'FAIL', 'Permitió alterar/borrar pago PAGADO');
    END IF;

    -- Caso 9: Bloqueo de modificación y eliminación sobre bitacora_movimientos
    SELECT MIN(id_bitacora) INTO v_id_bit FROM bitacora_movimientos;
    SET v_hubo_error = 0; SET v_msg = '';
    UPDATE bitacora_movimientos SET evento = 'ALTERADO' WHERE id_bitacora = v_id_bit;
    SET v_err1 = v_hubo_error;
    SET v_hubo_error = 0; SET v_msg = '';
    DELETE FROM bitacora_movimientos WHERE id_bitacora = v_id_bit;
    SET v_err2 = v_hubo_error;
    IF v_err1 = 1 AND v_err2 = 1 THEN
        INSERT INTO resultados_pruebas VALUES (9, 'Inmutabilidad de bitacora_movimientos (UPDATE/DELETE)', 'PASS', LEFT(v_msg, 255));
    ELSE
        INSERT INTO resultados_pruebas VALUES (9, 'Inmutabilidad de bitacora_movimientos (UPDATE/DELETE)', 'FAIL', 'Permitió alterar/borrar bitácora');
    END IF;

    -- Caso 10: Bloqueo de borrado en cascada al intentar DELETE FROM vehiculos
    SET v_hubo_error = 0; SET v_msg = '';
    DELETE FROM vehiculos WHERE placa = 'ABC12D';
    IF v_hubo_error = 1 THEN
        INSERT INTO resultados_pruebas VALUES (10, 'Bloqueo de borrado en cascada de vehiculo con historial', 'PASS', LEFT(v_msg, 255));
    ELSE
        INSERT INTO resultados_pruebas VALUES (10, 'Bloqueo de borrado en cascada de vehiculo con historial', 'FAIL', 'Permitió eliminar vehículo con historial');
    END IF;
END //

DELIMITER ;

CALL sp_ejecutar_pruebas_seguridad();

SELECT id_prueba, descripcion, estado, detalle
FROM resultados_pruebas
ORDER BY id_prueba;

SELECT id_bitacora, placa_referencia, evento, fecha_evento
FROM bitacora_movimientos
ORDER BY id_bitacora;

DROP DATABASE IF EXISTS parqueadero_inteligente_test;
