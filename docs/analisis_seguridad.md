# Análisis y Diseño Seguro del Sistema — ParkPulse (Sistema de Parqueadero Inteligente)

Este documento consolida el análisis de datos sensibles, la identificación de amenazas y vulnerabilidades, los controles bajo la tríada **Confidencialidad, Integridad y Disponibilidad (CIA)** y el procedimiento operativo de despliegue seguro en **XAMPP (MariaDB 10.4+ / MySQL 8.0+)**.

---

## 1. Identificación y Clasificación de Datos Sensibles (Criterio 1)

| Categoría | Datos administrados | Ubicación en el sistema | Clasificación | Riesgo de exposición | Controles implementados |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Datos personales (PII)** | Nombre completo, identificación/cédula (`username`), correo electrónico (`email`), rol (`is_staff`) | `auth_user` (`django.contrib.auth.models.User`), `app_parqueadero/forms.py`, `app_parqueadero/web_views.py` | **Confidencial / Sensible** | Suplantación de identidad, correlación de usuarios con desplazamientos vehiculares, spam o phishing | Acceso autenticado (`@login_required` / JWT `IsAuthenticated`), validación estricta en `RegistroUsuarioForm`, bloqueo de registro privilegiado (`is_staff=False, is_superuser=False`), cierre de IDOR por propietario |
| **Credenciales y secretos** | Contraseñas, tokens JWT (`access`, `refresh`), `SECRET_KEY`, credenciales de BD (`DB_USER`, `DB_PASSWORD`, `DB_BACKUP_PASSWORD`) | `auth_user.password`, `proyecto_principal/settings.py`, `.env` (excluido en `.gitignore`) | **Crítico / Secreto** | Compromiso total de cuentas, falsificación de tokens JWT con rol `admin`, acceso directo a MySQL | Hash PBKDF2-SHA256 con sal + `ValidadorContrasenaRobusta` (`8+` chars, mayúscula, minúscula, número y carácter especial), expiración/rotación JWT (`SIMPLE_JWT`), lectura obligatoria de `.env` sin secretos quemados, usuario MySQL de mínimo privilegio (`parqueadero_app`) |
| **Datos vehiculares y trazabilidad** | Placa (`placa`), tipo de vehículo, marca, propietario (`id_usuario`), historial de entradas/salidas (`hora_entrada`, `hora_salida`, `estado_parqueo`) y bitácora (`bitacora_movimientos`) | `vehiculos`, `estacionamientos`, `bitacora_movimientos`, `app_parqueadero/models.py` | **Confidencial / Operativo** | Rastreo de hábitos y horarios de conductores (IDOR), alteración de registros de permanencia | Control de propiedad `Vehiculos.pertenece_a(user)` en `/cliente/` y `/api/estacionamientos/estado/<placa>/`, exclusión de placas reales en `landing_view`, bitácora inmutable protegida por triggers y permisos |
| **Datos financieros** | Monto liquidado (`valor_total`), estado de pago (`PENDIENTE`/`PAGADO`), fecha de pago (`fecha_pago`), recaudo acumulado | `pagos`, `app_parqueadero/services.py`, `app_parqueadero/web_views.py`, `app_parqueadero/admin.py` | **Crítico / Financiero** | Fraude, cobros dobles, alteración o borrado de comprobantes confirmados, fuga de ingresos | Cálculo exclusivo en servidor/reloj de BD (`$3.000 COP/hora`), `CHECK (valor_total > 0)`, `UNIQUE (id_estacionamiento)`, inmutabilidad de pagos `PAGADO` en modelo/admin/triggers, ocultamiento del recaudo en portada pública |

---

## 2. Matriz de Amenazas y Vulnerabilidades (Criterio 2)

| ID | Amenaza / Vulnerabilidad | Categoría OWASP / STRIDE | Impacto | Controles mitigadores implementados | Archivos clave |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A-01** | Escalación de privilegios o acceso de conductores a funciones administrativas en la API REST | OWASP A01 Broken Access Control / *Elevation of Privilege* | **Crítico** | Permiso `EsAdministrador` (`is_staff` + claim `role == 'admin'` en JWT) en listado/registro de vehículos, entradas, estacionamientos y bitácora | `app_parqueadero/permissions.py`, `app_parqueadero/views.py` |
| **A-02** | Consulta o apropiación de placas e historiales de terceros (IDOR) | OWASP A01 Broken Access Control / *Information Disclosure* | **Alto** | Campo `id_usuario` en `vehiculos`, validación `Vehiculos.pertenece_a(request.user)` en `vista_cliente_view` y `ConsultaEstadoVehiculoView` (`403 Forbidden`), bloqueo de reapropiación | `app_parqueadero/models.py`, `app_parqueadero/web_views.py`, `app_parqueadero/views.py` |
| **A-03** | Falsificación de JWT y exposición de credenciales de BD en el código fuente | OWASP A02 Cryptographic Failures | **Crítico** | Retiro de `SECRET_KEY` y fallbacks `root` en `settings.py`; carga obligatoria vía `_requerir_env()` desde `.env`; `DEBUG=False` por defecto; expiración corta de tokens JWT (`30 min`) | `proyecto_principal/settings.py`, `.env.example`, `.gitignore` |
| **A-04** | Inyección SQL y Cross-Site Scripting (XSS) | OWASP A03 Injection / *Tampering* | **Crítico** | Consultas SQL parametrizadas con `%s` y ORM Django; validación estricta de placas/marcas/nombres (`RegistroUsuarioForm`, `validar_formato_por_tipo`); auto-escape en plantillas Django y `HttpOnly` en cookies | `app_parqueadero/models.py`, `app_parqueadero/services.py`, `app_parqueadero/forms.py` |
| **A-05** | Doble cobro, cierre sin pago, reingreso de evasores y alteración de pagos confirmados | OWASP A04 Insecure Design / *Tampering & Repudiation* | **Crítico** | `UNIQUE (id_estacionamiento)`, `CHECK (valor_total > 0)`, `transaction.atomic()` + `select_for_update()`, triggers `trg_validar_doble_ingreso`, `trg_validar_cierre_estacionamiento`, `trg_proteger_pago_confirmado_update`/`delete`, validación `accion in ('pagar','evasion')` | `database/01_esquema_y_triggers.sql`, `app_parqueadero/services.py`, `app_parqueadero/models.py`, `app_parqueadero/web_views.py` |
| **A-06** | Ataques de fuerza bruta contra inicio de sesión Web y token JWT | OWASP A07 Identification & Authentication Failures | **Alto** | Bloqueo temporal de 5 minutos (`HTTP 429`) tras 5 intentos fallidos en `login_view` (`LocMemCache`); `ScopedRateThrottle` (`login`, `anon`, `user`) en DRF | `app_parqueadero/web_views.py`, `app_parqueadero/auth_api.py`, `proyecto_principal/settings.py` |
| **A-07** | Eliminación accidental o maliciosa en cascada y manipulación de bitácora | OWASP A08/A09 Integrity & Logging Failures | **Alto** | Reemplazo de `ON DELETE CASCADE` por `ON DELETE RESTRICT` (`models.PROTECT`); triggers de inmutabilidad en `bitacora_movimientos`; `has_delete_permission = False` en `/admin/`; usuario `parqueadero_app` sin `DELETE` ni `DROP` en tablas de negocio | `database/01_esquema_y_triggers.sql`, `database/03_usuarios_y_permisos.sql`, `app_parqueadero/admin.py` |
| **A-08** | Cross-Site Request Forgery (CSRF) en cierre de sesión y acciones administrativas | OWASP A01/A05 Security Misconfiguration | **Medio** | `@require_POST` en `logout_view` y `saldar_moroso_view`; formularios `POST` con `{% csrf_token %}` en todas las plantillas; `CSRF_COOKIE_HTTPONLY = True` y `SameSite = 'Lax'` | `app_parqueadero/web_views.py`, `app_parqueadero/templates/app_parqueadero/*.html` |
| **A-09** | Pérdida de disponibilidad o corrupción de datos sin recuperación | *Denial of Service / Availability* | **Alto** | Scripts de respaldo consistente (`mysqldump --single-transaction --routines --triggers`) con hash SHA-256 y restauración verificada (`backup_mysql.ps1`, `restore_mysql.ps1`), paginación y límite `<= 200` en bitácora | `scripts/backup_mysql.ps1`, `scripts/restore_mysql.ps1`, `app_parqueadero/services.py` |

---

## 3. Controles de Confidencialidad, Integridad y Disponibilidad — Tríada CIA (Criterio 5)

### 3.1 Confidencialidad
- **Autenticación y sesiones:** `@login_required`, cookies con `HttpOnly=True`, `SameSite='Lax'`, y `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` / `SECURE_SSL_REDIRECT` / `HSTS` activados automáticamente cuando `DEBUG=False` y `not TESTING`.
- **Autorización por rol y propiedad:** separación entre `admin` (`is_staff=True`) y `cliente` (`is_staff=False`) en servidor y token JWT; protección contra IDOR en API y vista web mediante `vehiculos.id_usuario`; portada pública (`landing_view`) libre de datos financieros y placas reales.
- **Gestión de secretos:** variables obligatorias en `.env` (excluido del control de versiones) y usuario de BD dedicado (`parqueadero_app`) en lugar de `root`.

### 3.2 Integridad
- **Integridad transaccional (ACID):** las operaciones compuestas (`registrar_vehiculo_y_entrada`, `liquidar_salida`, `saldar_moroso`, `Pagos.asentar_pago`) ejecutan dentro de `transaction.atomic()` con bloqueo pesimista `select_for_update()` (en MySQL/MariaDB), garantizando *rollback* completo ante cualquier fallo.
- **Reglas en motor de base de datos:** restricciones `NOT NULL`, `ENUM`, `UNIQUE (id_estacionamiento)`, `CHECK (valor_total > 0)`, `CHECK (hora_salida IS NULL OR hora_salida >= hora_entrada)`, `ON DELETE RESTRICT`, reloj centralizado del motor MySQL/MariaDB y 11 triggers que bloquean doble entrada, reingreso con deuda `MOROSO`/`PENDIENTE`, cierres sin pago, alteración/borrado de pagos `PAGADO` y alteración/borrado de `bitacora_movimientos`.
- **Validación en capas:** validación idéntica de placas, tipos y marcas en API/Web, formularios Django en registro, tarifa unificada de `$3.000 COP/hora` y detección de estadías vencidas (`> 24 h`) o fechas futuras.

### 3.3 Disponibilidad
- **Copias de seguridad verificadas:** exportación lógica consistente sin bloquear lecturas (`--single-transaction`) incluyendo rutinas y triggers (`--routines --triggers`), verificación criptográfica SHA-256 y retención automática de 30 días en `scripts/backup_mysql.ps1`.
- **Recuperación probada:** script `scripts/restore_mysql.ps1` con protección frente a sobrescritura accidental (`-AllowOverwriteProduction`) y validación automática post-restauración de las 4 tablas, conteo de registros y triggers en `INFORMATION_SCHEMA.TRIGGERS`.
- **Protección contra abuso:** *throttling* DRF (`anon`, `user`, `login`), bloqueo ante fuerza bruta en `/login/`, paginación de 50 elementos y límite máximo de 200 registros en consultas de bitácora.

---

## 4. Guía Paso a Paso para Despliegue, Permisos y Backups en XAMPP (SENA)

### Requisitos previos
1. Iniciar **MySQL** desde el Panel de Control de XAMPP.
2. Crear `.env` en la raíz del proyecto a partir de `.env.example` definiendo una `SECRET_KEY` aleatoria larga y contraseñas fuertes (que coincidan con las de `database/03_usuarios_y_permisos.sql`).
3. Usar el intérprete del entorno virtual (`.\venv\bin\python.exe` o el creado con Python 3.12 en el equipo).

### Secuencia de comandos en PowerShell

```powershell
# 1. Crear el esquema de BD y los 11 triggers (si es instalación nueva):
C:\xampp\mysql\bin\mysql.exe -h 127.0.0.1 -u root --default-character-set=utf8mb4 -e "SOURCE C:/ruta/al/proyecto/database/01_esquema_y_triggers.sql;"

# (Alternativa si `parqueadero_inteligente` ya existía con datos previos):
# C:\xampp\mysql\bin\mysql.exe -h 127.0.0.1 -u root --default-character-set=utf8mb4 -e "SOURCE C:/ruta/al/proyecto/database/01b_migrar_esquema_existente.sql;"
# C:\xampp\mysql\bin\mysql.exe -h 127.0.0.1 -u root --default-character-set=utf8mb4 -e "SOURCE C:/ruta/al/proyecto/database/01_esquema_y_triggers.sql;"

# 2. Aplicar tablas internas de Django (auth_user, sesiones, admin):
.\venv\bin\python.exe manage.py migrate
.\venv\bin\python.exe manage.py createsuperuser

# 3. Crear usuarios MySQL de mínimo privilegio (`parqueadero_app` y `parqueadero_backup`):
C:\xampp\mysql\bin\mysql.exe -h 127.0.0.1 -u root --default-character-set=utf8mb4 -e "SOURCE C:/ruta/al/proyecto/database/03_usuarios_y_permisos.sql;"

# 4. Ejecutar suite SQL de triggers y capturar evidencia:
C:\xampp\mysql\bin\mysql.exe -h 127.0.0.1 -u root --default-character-set=utf8mb4 -t -e "SOURCE C:/ruta/al/proyecto/database/02_pruebas_triggers.sql;" | Tee-Object -FilePath .\docs\evidencias_pruebas\04_pruebas_triggers_mysql.log

# 5. Ejecutar copia de seguridad y guardar log de evidencia:
powershell -ExecutionPolicy Bypass -File .\scripts\backup_mysql.ps1 -LogFile .\docs\evidencias_pruebas\backup_mysql.log

# 6. Probar recuperación en BD aislada (`parqueadero_inteligente_restore_test`):
$ultimoBackup = (Get-ChildItem .\backups\backup_*.sql | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
powershell -ExecutionPolicy Bypass -File .\scripts\restore_mysql.ps1 -BackupFile $ultimoBackup -RestoreUser root -RestorePassword "" -LogFile .\docs\evidencias_pruebas\restore_mysql.log
```

> **Nota sobre XAMPP SENA:** si el usuario `root` en ese laboratorio tiene contraseña asignada, agregue `-p` en los comandos de `mysql.exe` y reemplace `""` en `-RestorePassword` por la contraseña correspondiente.
