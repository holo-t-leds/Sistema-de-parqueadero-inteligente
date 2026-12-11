<#
.SYNOPSIS
    Restaura una copia de seguridad MySQL/MariaDB y verifica tablas, registros y triggers.
.DESCRIPTION
    Verifica la existencia del archivo .sql y su suma SHA-256 (si existe archivo .sha256),
    restaura por defecto en una base de datos de prueba (<DB_NAME>_restore_test) para
    no sobrescribir producción sin confirmación explícita (-AllowOverwriteProduction),
    y valida que las 4 tablas principales y los triggers críticos queden operativos.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupFile,
    [string]$TargetDatabase = "",
    [switch]$AllowOverwriteProduction,
    [string]$EnvFile = "",
    [string]$MysqlBinDir = "",
    [string]$RestoreUser = "",
    [string]$RestorePassword = "",
    [string]$LogFile = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if (-not $EnvFile) {
    $EnvFile = Join-Path $ProjectRoot ".env"
}

function Write-Log {
    param([string]$Message)
    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $line = "[$stamp] $Message"
    Write-Output $line
    if ($LogFile) {
        $logParent = Split-Path -Parent $LogFile
        if ($logParent -and -not (Test-Path $logParent)) {
            New-Item -ItemType Directory -Path $logParent -Force | Out-Null
        }
        Add-Content -Path $LogFile -Value $line -Encoding UTF8
    }
}

function Import-DotEnv {
    param([string]$Path)
    $vars = @{}
    if (-not (Test-Path $Path)) {
        return $vars
    }
    foreach ($rawLine in (Get-Content -Path $Path -Encoding UTF8)) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith("#") -or ($line -notmatch "=")) {
            continue
        }
        $parts = $line.Split("=", 2)
        $key = $parts[0].Trim()
        $val = $parts[1].Trim().Trim('"').Trim("'")
        if ($key) {
            $vars[$key] = $val
        }
    }
    return $vars
}

function Get-ConfigValue {
    param(
        [hashtable]$EnvMap,
        [string]$Key,
        [string]$Default = ""
    )
    $envVal = [Environment]::GetEnvironmentVariable($Key)
    if (-not [string]::IsNullOrWhiteSpace($envVal)) {
        return $envVal.Trim()
    }
    if ($EnvMap.ContainsKey($Key) -and -not [string]::IsNullOrWhiteSpace($EnvMap[$Key])) {
        return $EnvMap[$Key]
    }
    return $Default
}

function Resolve-MysqlBinary {
    param(
        [string]$BinaryName,
        [string]$CustomBinDir
    )
    if ($CustomBinDir) {
        $candidate = Join-Path $CustomBinDir "$BinaryName.exe"
        if (Test-Path $candidate) { return $candidate }
        $candidateUnix = Join-Path $CustomBinDir $BinaryName
        if (Test-Path $candidateUnix) { return $candidateUnix }
    }
    $cmd = Get-Command $BinaryName -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $xamppPath = "C:\xampp\mysql\bin\$BinaryName.exe"
    if (Test-Path $xamppPath) { return $xamppPath }

    throw "No se encontró el ejecutable '$BinaryName'. Indique -MysqlBinDir o agréguelo al PATH."
}

if (-not (Test-Path $BackupFile)) {
    throw "No existe el archivo de respaldo '$BackupFile'."
}
$backupItem = Get-Item $BackupFile
if ($backupItem.Length -le 0) {
    throw "El archivo de respaldo '$BackupFile' está vacío."
}

$hashFile = "$($backupItem.FullName).sha256"
if (Test-Path $hashFile) {
    $expectedHash = ((Get-Content -Path $hashFile -Encoding UTF8 | Select-Object -First 1).Trim() -split "\s+")[0].ToLowerInvariant()
    $actualHash = (Get-FileHash -Path $backupItem.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expectedHash -ne $actualHash) {
        throw "Verificación SHA-256 fallida para '$($backupItem.FullName)'. Esperado: $expectedHash, Real: $actualHash."
    }
    Write-Log "Integridad SHA-256 verificada correctamente ($actualHash)."
}
else {
    Write-Log "Aviso: no se encontró archivo .sha256 adjunto; se omite comprobación de hash."
}

$envMap = Import-DotEnv -Path $EnvFile
$prodDb = Get-ConfigValue -EnvMap $envMap -Key "DB_NAME" -Default "parqueadero_inteligente"
$dbHost = Get-ConfigValue -EnvMap $envMap -Key "DB_HOST" -Default "127.0.0.1"
$dbPort = Get-ConfigValue -EnvMap $envMap -Key "DB_PORT" -Default "3306"

if (-not $TargetDatabase) {
    $TargetDatabase = "${prodDb}_restore_test"
}
if ($TargetDatabase -notmatch "^[A-Za-z0-9_]+$") {
    throw "Nombre de base de datos destino inválido: '$TargetDatabase'."
}
if ($TargetDatabase -eq $prodDb -and -not $AllowOverwriteProduction) {
    throw "Restaurar directamente sobre '$prodDb' requiere el parámetro -AllowOverwriteProduction."
}

$userExplicit = $PSBoundParameters.ContainsKey("RestoreUser")
$pwdExplicit = $PSBoundParameters.ContainsKey("RestorePassword")

$dbUser = if ($userExplicit) {
    $RestoreUser
}
else {
    $u = Get-ConfigValue -EnvMap $envMap -Key "DB_RESTORE_USER"
    if (-not $u) { $u = Get-ConfigValue -EnvMap $envMap -Key "DB_ADMIN_USER" }
    if (-not $u) { $u = Get-ConfigValue -EnvMap $envMap -Key "DB_USER" }
    $u
}

$dbPassword = if ($pwdExplicit) {
    $RestorePassword
}
else {
    $p = Get-ConfigValue -EnvMap $envMap -Key "DB_RESTORE_PASSWORD"
    if (-not $p) { $p = Get-ConfigValue -EnvMap $envMap -Key "DB_ADMIN_PASSWORD" }
    if (-not $p) { $p = Get-ConfigValue -EnvMap $envMap -Key "DB_PASSWORD" }
    $p
}

if (-not $dbUser) {
    throw "Debe especificar -RestoreUser o configurar las credenciales en '$EnvFile'."
}
if (-not $pwdExplicit -and -not $dbPassword) {
    throw "Falta contraseña para '$dbUser' en '$EnvFile' (o pase -RestorePassword explícitamente)."
}

$mysqlExe = Resolve-MysqlBinary -BinaryName "mysql" -CustomBinDir $MysqlBinDir
$sourcePath = $backupItem.FullName -replace "\\", "/"

Write-Log "Restaurando '$($backupItem.Name)' en base de datos '$TargetDatabase' ($dbHost`:$dbPort) como '$dbUser'..."
Write-Log "Nota: restaurar definiciones de tablas y triggers requiere privilegios DDL en '$TargetDatabase'."

$previousPwd = $env:MYSQL_PWD
try {
    if ($dbPassword) {
        $env:MYSQL_PWD = $dbPassword
    }
    else {
        Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
    }

    $createSql = "CREATE DATABASE IF NOT EXISTS ``$TargetDatabase`` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
    & $mysqlExe "--host=$dbHost" "--port=$dbPort" "--user=$dbUser" "--default-character-set=utf8mb4" "-e" $createSql
    if ($LASTEXITCODE -ne 0) {
        throw "Error creando la base de datos destino '$TargetDatabase' (código $LASTEXITCODE)."
    }

    & $mysqlExe "--host=$dbHost" "--port=$dbPort" "--user=$dbUser" "--default-character-set=utf8mb4" $TargetDatabase "-e" "SOURCE $sourcePath;"
    if ($LASTEXITCODE -ne 0) {
        throw "Error importando el respaldo '$sourcePath' (código $LASTEXITCODE)."
    }

    $tablesOut = & $mysqlExe "--host=$dbHost" "--port=$dbPort" "--user=$dbUser" "--default-character-set=utf8mb4" "-N" "-B" $TargetDatabase "-e" "SHOW TABLES;"
    if ($LASTEXITCODE -ne 0) {
        throw "No se pudo consultar SHOW TABLES en '$TargetDatabase'."
    }
    $tablesList = @($tablesOut | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    foreach ($reqTable in @("vehiculos", "estacionamientos", "pagos", "bitacora_movimientos")) {
        if ($tablesList -notcontains $reqTable) {
            throw "Verificación fallida: falta la tabla '$reqTable' tras la restauración."
        }
    }
    Write-Log ("Tablas verificadas (" + $tablesList.Count + "): " + ($tablesList -join ", "))

    $countsSql = "SELECT 'vehiculos' AS tabla, COUNT(*) AS registros FROM vehiculos UNION ALL SELECT 'estacionamientos', COUNT(*) FROM estacionamientos UNION ALL SELECT 'pagos', COUNT(*) FROM pagos UNION ALL SELECT 'bitacora_movimientos', COUNT(*) FROM bitacora_movimientos;"
    $countsOut = & $mysqlExe "--host=$dbHost" "--port=$dbPort" "--user=$dbUser" "--default-character-set=utf8mb4" "-t" $TargetDatabase "-e" $countsSql
    Write-Log "Conteo de registros restaurados:"
    foreach ($line in $countsOut) {
        Write-Output $line
        if ($LogFile) { Add-Content -Path $LogFile -Value $line -Encoding UTF8 }
    }

    $triggersSql = "SELECT TRIGGER_NAME, ACTION_TIMING, EVENT_MANIPULATION, EVENT_OBJECT_TABLE FROM INFORMATION_SCHEMA.TRIGGERS WHERE TRIGGER_SCHEMA = '$TargetDatabase' ORDER BY EVENT_OBJECT_TABLE, TRIGGER_NAME;"
    $triggersOut = & $mysqlExe "--host=$dbHost" "--port=$dbPort" "--user=$dbUser" "--default-character-set=utf8mb4" "-N" "-B" $TargetDatabase "-e" $triggersSql
    $triggerNames = @($triggersOut | ForEach-Object { ($_ -split "`t")[0].Trim() } | Where-Object { $_ })
    foreach ($reqTrg in @("trg_validar_doble_ingreso", "trg_registrar_bitacora_entrada", "trg_registrar_bitacora_salida_estado")) {
        if ($triggerNames -notcontains $reqTrg) {
            throw "Verificación fallida: falta el trigger '$reqTrg' tras la restauración."
        }
    }
    Write-Log ("Triggers verificados (" + $triggerNames.Count + "): " + ($triggerNames -join ", "))
}
finally {
    if ($null -eq $previousPwd) {
        Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
    }
    else {
        $env:MYSQL_PWD = $previousPwd
    }
}

Write-Log "Restauración y verificación de integridad completadas con éxito en '$TargetDatabase'."
