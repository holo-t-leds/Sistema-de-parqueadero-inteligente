# Evidencias y Registros de Pruebas (Criterio 33)

Esta carpeta almacena los registros reales de ejecución de pruebas automatizadas, validaciones de despliegue y comprobaciones de respaldo/recuperación del sistema.

## Evidencias generadas en este entorno

| Archivo | Contenido | Resultado |
| :--- | :--- | :--- |
| [01_django_tests.log](01_django_tests.log) | Ejecución completa de `.\venv\bin\python.exe manage.py test app_parqueadero -v 2` sobre SQLite `:memory:` con triggers equivalentes (criterios 1.1–2.4, seguridad Fase 2, plantillas/tarifas Fase 3 y evaluación criterios 28–31 Fase 4) | **29/29 pruebas `OK`** |
| [02_django_check_deploy.log](02_django_check_deploy.log) | Verificación de `ImproperlyConfigured` al faltar `.env` (sin secretos quemados) + `manage.py check --deploy` con `DEBUG=False` y variables válidas | **`0 issues (0 silenced)`** |
| [03_validacion_scripts_ps1.log](03_validacion_scripts_ps1.log) | Validación sintáctica AST de `scripts/backup_mysql.ps1` y `scripts/restore_mysql.ps1` | **`0 syntax errors`** |

---

## Evidencias pendientes por capturar en el XAMPP del SENA

Una vez iniciado MySQL en XAMPP del SENA y creado el archivo `.env`, ejecute los siguientes comandos desde la raíz del proyecto para generar los **3 logs restantes** en esta misma carpeta:

1. **Pruebas SQL de triggers y restricciones (`04_pruebas_triggers_mysql.log`):**
   ```powershell
   C:\xampp\mysql\bin\mysql.exe -h 127.0.0.1 -u root --default-character-set=utf8mb4 -t -e "SOURCE C:/ruta/al/proyecto/database/02_pruebas_triggers.sql;" | Tee-Object -FilePath .\docs\evidencias_pruebas\04_pruebas_triggers_mysql.log
   ```
2. **Copia de seguridad consistente con verificación SHA-256 (`backup_mysql.log`):**
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\backup_mysql.ps1 -LogFile .\docs\evidencias_pruebas\backup_mysql.log
   ```
3. **Restauración y verificación de tablas/registros/triggers (`restore_mysql.log`):**
   ```powershell
   $ultimoBackup = (Get-ChildItem .\backups\backup_*.sql | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
   powershell -ExecutionPolicy Bypass -File .\scripts\restore_mysql.ps1 -BackupFile $ultimoBackup -RestoreUser root -RestorePassword "" -LogFile .\docs\evidencias_pruebas\restore_mysql.log
   ```
