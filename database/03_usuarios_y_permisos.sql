-- Configuración de usuarios y permisos de mínimo privilegio para MariaDB 10.4+ / MySQL 8.0+.
-- IMPORTANTE: Cambie las contraseñas de ejemplo antes de usar en producción y
-- configúrelas en el archivo local `.env` (nunca en el repositorio).

USE parqueadero_inteligente;

-- 1. Usuario dedicado para la aplicación Django (sin DROP, ALTER, CREATE, SUPER ni DELETE en negocio)
CREATE USER IF NOT EXISTS 'parqueadero_app'@'localhost'
    IDENTIFIED BY 'CambiaEstaClaveSegura#2026';
CREATE USER IF NOT EXISTS 'parqueadero_app'@'127.0.0.1'
    IDENTIFIED BY 'CambiaEstaClaveSegura#2026';

REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'parqueadero_app'@'localhost';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'parqueadero_app'@'127.0.0.1';

-- Tablas operativas: solo SELECT, INSERT, UPDATE (sin DELETE para evitar borrado accidental)
GRANT SELECT, INSERT, UPDATE ON parqueadero_inteligente.vehiculos
    TO 'parqueadero_app'@'localhost', 'parqueadero_app'@'127.0.0.1';
GRANT SELECT, INSERT, UPDATE ON parqueadero_inteligente.estacionamientos
    TO 'parqueadero_app'@'localhost', 'parqueadero_app'@'127.0.0.1';
GRANT SELECT, INSERT, UPDATE ON parqueadero_inteligente.pagos
    TO 'parqueadero_app'@'localhost', 'parqueadero_app'@'127.0.0.1';

-- Bitácora: solo lectura directa; los triggers insertan con privilegios de DEFINER
GRANT SELECT ON parqueadero_inteligente.bitacora_movimientos
    TO 'parqueadero_app'@'localhost', 'parqueadero_app'@'127.0.0.1';

-- Tablas de autenticación/sesiones de Django (se otorgan automáticamente si ya existen tras `migrate`)
DELIMITER //

DROP PROCEDURE IF EXISTS sp_otorgar_permisos_django //
CREATE PROCEDURE sp_otorgar_permisos_django()
BEGIN
    DECLARE v_tabla VARCHAR(64);
    DECLARE v_existe INT DEFAULT 0;
    DECLARE v_done INT DEFAULT 0;

    DECLARE cur_tablas CURSOR FOR
        SELECT 'auth_user' UNION ALL
        SELECT 'auth_group' UNION ALL
        SELECT 'auth_permission' UNION ALL
        SELECT 'auth_group_permissions' UNION ALL
        SELECT 'auth_user_groups' UNION ALL
        SELECT 'auth_user_user_permissions' UNION ALL
        SELECT 'django_content_type' UNION ALL
        SELECT 'django_session' UNION ALL
        SELECT 'django_admin_log' UNION ALL
        SELECT 'django_migrations';

    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;

    OPEN cur_tablas;
    loop_tablas: LOOP
        FETCH cur_tablas INTO v_tabla;
        IF v_done = 1 THEN
            LEAVE loop_tablas;
        END IF;

        SELECT COUNT(*) INTO v_existe
        FROM INFORMATION_SCHEMA.TABLES
        WHERE TABLE_SCHEMA = 'parqueadero_inteligente'
          AND TABLE_NAME = v_tabla;

        IF v_existe > 0 THEN
            SET @sql_grant = CONCAT(
                'GRANT SELECT, INSERT, UPDATE, DELETE ON parqueadero_inteligente.',
                v_tabla,
                ' TO ''parqueadero_app''@''localhost'', ''parqueadero_app''@''127.0.0.1'''
            );
            PREPARE stmt_g FROM @sql_grant;
            EXECUTE stmt_g;
            DEALLOCATE PREPARE stmt_g;
        END IF;
    END LOOP;
    CLOSE cur_tablas;
END //

DELIMITER ;

CALL sp_otorgar_permisos_django();
DROP PROCEDURE IF EXISTS sp_otorgar_permisos_django;

-- 2. Usuario dedicado de solo lectura para copias de seguridad (mysqldump)
CREATE USER IF NOT EXISTS 'parqueadero_backup'@'localhost'
    IDENTIFIED BY 'CambiaEstaClaveBackup#2026';
CREATE USER IF NOT EXISTS 'parqueadero_backup'@'127.0.0.1'
    IDENTIFIED BY 'CambiaEstaClaveBackup#2026';

REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'parqueadero_backup'@'localhost';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'parqueadero_backup'@'127.0.0.1';

GRANT SELECT, SHOW VIEW, TRIGGER, LOCK TABLES, EVENT ON parqueadero_inteligente.*
    TO 'parqueadero_backup'@'localhost', 'parqueadero_backup'@'127.0.0.1';

FLUSH PRIVILEGES;
