-- Script de migración idempotente para bases de datos `parqueadero_inteligente`
-- ya existentes en XAMPP (MariaDB 10.4+) o MySQL 8.0+.
-- Luego de ejecutar este script, vuelva a ejecutar `01_esquema_y_triggers.sql`
-- para actualizar los triggers sin perder los datos existentes.

USE parqueadero_inteligente;

-- 1. Normalización previa de datos legados para cumplir restricciones NOT NULL y CHECK
UPDATE vehiculos
SET marca = 'Sin marca'
WHERE marca IS NULL OR TRIM(marca) = '';

UPDATE estacionamientos
SET hora_entrada = CURRENT_TIMESTAMP
WHERE hora_entrada IS NULL;

UPDATE estacionamientos
SET hora_salida = hora_entrada
WHERE hora_salida IS NOT NULL AND hora_salida < hora_entrada;

UPDATE pagos
SET valor_total = 3000.00
WHERE valor_total IS NULL OR valor_total <= 0;

DELIMITER //

DROP PROCEDURE IF EXISTS sp_migrar_esquema_parqueadero //
CREATE PROCEDURE sp_migrar_esquema_parqueadero()
BEGIN
    DECLARE v_dup_pagos INT DEFAULT 0;
    DECLARE v_cnt INT DEFAULT 0;
    DECLARE v_fk_name VARCHAR(128) DEFAULT NULL;
    DECLARE v_done INT DEFAULT 0;

    DECLARE cur_cascade_fks CURSOR FOR
        SELECT rc.CONSTRAINT_NAME, kcu.TABLE_NAME
        FROM INFORMATION_SCHEMA.REFERENTIAL_CONSTRAINTS rc
        INNER JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
            ON rc.CONSTRAINT_SCHEMA = kcu.CONSTRAINT_SCHEMA
           AND rc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
           AND rc.TABLE_NAME = kcu.TABLE_NAME
        WHERE rc.CONSTRAINT_SCHEMA = DATABASE()
          AND rc.TABLE_NAME IN ('estacionamientos', 'pagos')
          AND rc.DELETE_RULE = 'CASCADE';

    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;

    -- Verificar que no existan pagos duplicados por estacionamiento antes de imponer UNIQUE
    SELECT COUNT(*) INTO v_dup_pagos
    FROM (
        SELECT id_estacionamiento
        FROM pagos
        GROUP BY id_estacionamiento
        HAVING COUNT(*) > 1
    ) AS duplicados;

    IF v_dup_pagos > 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Error: Existen pagos duplicados por estacionamiento; depurar antes de aplicar UNIQUE.';
    END IF;

    -- Columna vehiculos.id_usuario
    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'vehiculos'
      AND COLUMN_NAME = 'id_usuario';
    IF v_cnt = 0 THEN
        ALTER TABLE vehiculos ADD COLUMN id_usuario INT NULL;
    END IF;

    ALTER TABLE vehiculos
        MODIFY COLUMN marca VARCHAR(30) NOT NULL;

    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'vehiculos'
      AND INDEX_NAME = 'idx_vehiculos_usuario';
    IF v_cnt = 0 THEN
        ALTER TABLE vehiculos ADD INDEX idx_vehiculos_usuario (id_usuario);
    END IF;

    -- Columnas e índice en estacionamientos
    ALTER TABLE estacionamientos
        MODIFY COLUMN hora_entrada DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        MODIFY COLUMN estado_parqueo ENUM('ACTIVO', 'FINALIZADO', 'MOROSO') NOT NULL DEFAULT 'ACTIVO';

    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'estacionamientos'
      AND INDEX_NAME = 'idx_estacionamientos_placa_estado';
    IF v_cnt = 0 THEN
        ALTER TABLE estacionamientos ADD INDEX idx_estacionamientos_placa_estado (placa_vehiculo, estado_parqueo);
    END IF;

    -- Columna pagos.fecha_pago
    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'pagos'
      AND COLUMN_NAME = 'fecha_pago';
    IF v_cnt = 0 THEN
        ALTER TABLE pagos ADD COLUMN fecha_pago DATETIME NULL;
    END IF;

    ALTER TABLE pagos
        MODIFY COLUMN valor_total DECIMAL(10,2) NOT NULL,
        MODIFY COLUMN estado_pago ENUM('PENDIENTE', 'PAGADO') NOT NULL DEFAULT 'PENDIENTE';

    -- Bitácora: NOT NULL + índice
    ALTER TABLE bitacora_movimientos
        MODIFY COLUMN fecha_evento TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP;

    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'bitacora_movimientos'
      AND INDEX_NAME = 'idx_bitacora_placa_fecha';
    IF v_cnt = 0 THEN
        ALTER TABLE bitacora_movimientos ADD INDEX idx_bitacora_placa_fecha (placa_referencia, fecha_evento);
    END IF;

    -- Reemplazar FKs ON DELETE CASCADE heredadas
    BEGIN
        DECLARE v_tbl_name VARCHAR(128) DEFAULT NULL;
        OPEN cur_cascade_fks;
        loop_fks: LOOP
            SET v_fk_name = NULL;
            SET v_tbl_name = NULL;
            FETCH cur_cascade_fks INTO v_fk_name, v_tbl_name;
            IF v_done = 1 THEN
                LEAVE loop_fks;
            END IF;
            SET @sql_drop_fk = CONCAT('ALTER TABLE `', v_tbl_name, '` DROP FOREIGN KEY `', v_fk_name, '`');
            PREPARE stmt_drop FROM @sql_drop_fk;
            EXECUTE stmt_drop;
            DEALLOCATE PREPARE stmt_drop;
        END LOOP;
        CLOSE cur_cascade_fks;
    END;

    -- Agregar FK restrictiva en estacionamientos si no existe
    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.REFERENTIAL_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE()
      AND TABLE_NAME = 'estacionamientos'
      AND REFERENCED_TABLE_NAME = 'vehiculos';
    IF v_cnt = 0 THEN
        ALTER TABLE estacionamientos
            ADD CONSTRAINT fk_estacionamientos_vehiculo
            FOREIGN KEY (placa_vehiculo) REFERENCES vehiculos(placa)
            ON DELETE RESTRICT ON UPDATE CASCADE;
    END IF;

    -- Agregar UNIQUE en pagos(id_estacionamiento) si no existe
    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'pagos'
      AND NON_UNIQUE = 0
      AND COLUMN_NAME = 'id_estacionamiento';
    IF v_cnt = 0 THEN
        ALTER TABLE pagos
            ADD CONSTRAINT uq_pagos_estacionamiento UNIQUE (id_estacionamiento);
    END IF;

    -- Agregar FK restrictiva en pagos si no existe
    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.REFERENTIAL_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE()
      AND TABLE_NAME = 'pagos'
      AND REFERENCED_TABLE_NAME = 'estacionamientos';
    IF v_cnt = 0 THEN
        ALTER TABLE pagos
            ADD CONSTRAINT fk_pagos_estacionamiento
            FOREIGN KEY (id_estacionamiento) REFERENCES estacionamientos(id_estacionamiento)
            ON DELETE RESTRICT ON UPDATE RESTRICT;
    END IF;

    -- Agregar CHECK constraints faltantes
    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE()
      AND TABLE_NAME = 'vehiculos'
      AND CONSTRAINT_NAME = 'chk_vehiculos_placa_len';
    IF v_cnt = 0 THEN
        ALTER TABLE vehiculos
            ADD CONSTRAINT chk_vehiculos_placa_len CHECK (CHAR_LENGTH(TRIM(placa)) >= 6);
    END IF;

    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE()
      AND TABLE_NAME = 'vehiculos'
      AND CONSTRAINT_NAME = 'chk_vehiculos_tipo_no_vacio';
    IF v_cnt = 0 THEN
        ALTER TABLE vehiculos
            ADD CONSTRAINT chk_vehiculos_tipo_no_vacio CHECK (CHAR_LENGTH(TRIM(tipo_vehiculo)) > 0);
    END IF;

    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE()
      AND TABLE_NAME = 'vehiculos'
      AND CONSTRAINT_NAME = 'chk_vehiculos_marca_no_vacia';
    IF v_cnt = 0 THEN
        ALTER TABLE vehiculos
            ADD CONSTRAINT chk_vehiculos_marca_no_vacia CHECK (CHAR_LENGTH(TRIM(marca)) > 0);
    END IF;

    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE()
      AND TABLE_NAME = 'estacionamientos'
      AND CONSTRAINT_NAME = 'chk_estacionamientos_fechas';
    IF v_cnt = 0 THEN
        ALTER TABLE estacionamientos
            ADD CONSTRAINT chk_estacionamientos_fechas
            CHECK (hora_salida IS NULL OR hora_salida >= hora_entrada);
    END IF;

    SELECT COUNT(*) INTO v_cnt
    FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE()
      AND TABLE_NAME = 'pagos'
      AND CONSTRAINT_NAME = 'chk_pagos_valor_positivo';
    IF v_cnt = 0 THEN
        ALTER TABLE pagos
            ADD CONSTRAINT chk_pagos_valor_positivo CHECK (valor_total > 0);
    END IF;
END //

DELIMITER ;

CALL sp_migrar_esquema_parqueadero();
DROP PROCEDURE IF EXISTS sp_migrar_esquema_parqueadero;

-- Opcional (ejecutar únicamente DESPUÉS de `python manage.py migrate`):
-- ALTER TABLE vehiculos
--     ADD CONSTRAINT fk_vehiculos_usuario
--     FOREIGN KEY (id_usuario) REFERENCES auth_user(id)
--     ON DELETE SET NULL ON UPDATE CASCADE;
