# Sistema de Parqueadero Inteligente (ParkPulse)

Sistema web y API REST para gestionar vehículos, entradas, salidas, liquidación de tarifas, detección de evasión (`MOROSO`) y trazabilidad inmutable mediante **Django 4.2 LTS**, **Django REST Framework + SimpleJWT** y **MySQL / MariaDB (XAMPP 10.4+)**.

---

## Reglas de negocio cubiertas

1. **Bloqueo de doble ingreso y deuda pendiente:** `trg_validar_doble_ingreso` impide registrar dos entradas `ACTIVO` simultáneas para la misma placa y bloquea nuevos ingresos si el vehículo presenta estado `MOROSO` o pago `PENDIENTE`.
2. **Cálculo tarifario en servidor y reloj del motor:** tarifa unificada de **`$3.000 COP`** por hora o fracción (`TIMESTAMPDIFF(MINUTE, hora_entrada, NOW())`) y detección de estadía vencida (`> 24 horas`).
3. **Control de salida sin pago (evasión):** la salida sin confirmación marca el estacionamiento como `MOROSO` y genera un registro `PENDIENTE` (sin cerrar como `FINALIZADO` ni permitir reingreso hasta regularizar).
4. **Bitácora inmutable y protección de pagos:** 11 triggers en MySQL/MariaDB registran ingresos, salidas, cambios de estado y operaciones de pago en `bitacora_movimientos`, impidiendo alterar o borrar pagos confirmados (`PAGADO`) y registros de bitácora.
5. **Consistencia transaccional:** operaciones compuestas protegidas con `transaction.atomic()` y `select_for_update()`.

---

## Stack técnico y configuración segura

- **Backend:** Python 3.12+, Django 4.2 LTS (`>=4.2,<5.0`), Django REST Framework, SimpleJWT, PyMySQL.
- **Base de datos:** MariaDB 10.4+ (XAMPP) / MySQL 8.0+ en ejecución normal (`_requerir_env()` obliga configurar `.env`).
- **Modo pruebas automatizadas:** al ejecutar `manage.py test`, [settings.py](proyecto_principal/settings.py) activa automáticamente SQLite `:memory:` y [test_runner.py](app_parqueadero/test_runner.py) aprovisiona las tablas `managed = False` y triggers equivalentes sin depender de XAMPP.

### Variables de entorno (`.env`)

Copie [.env.example](.env.example) como `.env` (ignorado en `.gitignore`) y configure valores reales antes de ejecutar el servidor:

- `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`
- `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` (usar el usuario de mínimo privilegio `parqueadero_app`, **no `root`**)
- `TARIFA_HORA=3000.00`, `MAX_HORAS_ESTADIA=24`
- `DB_BACKUP_USER`, `DB_BACKUP_PASSWORD`

---

## API protegida con JWT y control de acceso por rol

Los roles se calculan únicamente en el servidor (`is_staff=True` → `admin`; cualquier otro usuario autenticado → `cliente`). Todos los endpoints restringidos validan el rol y/o la propiedad del vehículo (`vehiculos.id_usuario`):

| Endpoint | Método(s) | Permiso requerido | Descripción |
| :--- | :--- | :--- | :--- |
| `/api/auth/token/` | `POST` | Público (con *throttling* `login`) | Emite tokens `access` y `refresh` con claim `role` |
| `/api/auth/token/refresh/` | `POST` | Token `refresh` | Renueva y rota token `access` |
| `/api/auth/me/` | `GET` | `IsAuthenticated` | Retorna identidad y rol del usuario actual |
| `/api/vehiculos/` | `GET`, `POST` | `EsAdministrador` | Lista y registra vehículos con validación estricta |
| `/api/estacionamientos/` | `GET` | `EsAdministrador` | Lista estacionamientos (filtrable por `estado`) y reloj del motor |
| `/api/estacionamientos/entrada/` | `POST` | `EsAdministrador` | Registra entrada automática con `CURRENT_TIMESTAMP` |
| `/api/estacionamientos/estado/<placa>/` | `GET` | `IsAuthenticated` (`admin` o propietario) | Consulta estado actual, hora del motor e historial sin IDOR |
| `/api/bitacora/` | `GET` | `EsAdministrador` | Consulta auditoría inmutable (`limite` entre 1 y 200) |

Formato de cabecera:

```text
Authorization: Bearer <access>
```

---

## Documentación, Scripts y Evidencias

- **Análisis de seguridad, amenazas y guía de despliegue en XAMPP:** [docs/analisis_seguridad.md](docs/analisis_seguridad.md)
- **Diagrama de clases UML y mapeo relacional MySQL:** [docs/diagramas/diagrama_clases.md](docs/diagramas/diagrama_clases.md) · [clases.png](docs/diagramas/clases.png) · [diagrama_clases.mmd](docs/diagramas/diagrama_clases.mmd) · [caso_uso_p.png](docs/diagramas/caso_uso_p.png)
- **Registro de errores y correcciones aplicadas:** [docs/errores_y_correcciones.md](docs/errores_y_correcciones.md)
- **Scripts SQL (esquema, migración, permisos y pruebas de triggers):**
  - [database/01_esquema_y_triggers.sql](database/01_esquema_y_triggers.sql)
  - [database/01b_migrar_esquema_existente.sql](database/01b_migrar_esquema_existente.sql)
  - [database/03_usuarios_y_permisos.sql](database/03_usuarios_y_permisos.sql)
  - [database/02_pruebas_triggers.sql](database/02_pruebas_triggers.sql)
- **Scripts de copias de seguridad y recuperación:**
  - [scripts/backup_mysql.ps1](scripts/backup_mysql.ps1)
  - [scripts/restore_mysql.ps1](scripts/restore_mysql.ps1)
- **Evidencias y registros de pruebas:** [docs/evidencias_pruebas/README.md](docs/evidencias_pruebas/README.md)

---

## Ejecución rápida de pruebas automatizadas

```powershell
.\venv\bin\python.exe manage.py test app_parqueadero -v 2
```
