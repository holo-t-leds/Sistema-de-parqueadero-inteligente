<#
.SYNOPSIS
    Genera una copia de seguridad consistente de la base de datos MySQL/MariaDB.
.DESCRIPTION
    Lee las credenciales desde `.env` (priorizando DB_BACKUP_USER/DB_BACKUP_PASSWORD
    y usando DB_USER/DB_PASSWORD como respaldo), ejecuta mysqldump con
    --single-transaction --routines --triggers, valida las tablas y triggers
    exportados, calcula un archivo SHA-256 de integridad y aplica retención.
#>
[CmdletBinding()]
param(
    [string]$EnvFile = "",
    [string]$OutputDir = "",
    [string]$MysqlBinDir = "",
    [int]$RetencionDias = 30,
    [string]$LogFile = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if (-not $EnvFile) {
    $EnvFile = Join-Path $ProjectRoot ".env"
}
if (-not $OutputDir) {
    $OutputDir = Join-Path $ProjectRoot "backups"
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

$envMap = Import-DotEnv -Path $EnvFile

$dbName = Get-ConfigValue -EnvMap $envMap -Key "DB_NAME"
$dbHost = Get-ConfigValue -EnvMap $envMap -Key "DB_HOST" -Default "127.0.0.1"
$dbPort = Get-ConfigValue -EnvMap $envMap -Key "DB_PORT" -Default "3306"

$dbUser = Get-ConfigValue -EnvMap $envMap -Key "DB_BACKUP_USER"
$dbPassword = Get-ConfigValue -EnvMap $envMap -Key "DB_BACKUP_PASSWORD"
if (-not $dbUser) {
    $dbUser = Get-ConfigValue -EnvMap $envMap -Key "DB_USER"
    $dbPassword = Get-ConfigValue -EnvMap $envMap -Key "DB_PASSWORD"
}

if (-not $dbName -or -not $dbUser -or -not $dbPassword) {
    throw "Faltan DB_NAME, usuario o contraseña de respaldo en '$EnvFile' o en variables de entorno."
}

$mysqldumpExe = Resolve-MysqlBinary -BinaryName "mysqldump" -CustomBinDir $MysqlBinDir

if (-not (Test-Path $OutputDir)) {
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
}

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$backupFileName = "backup_${dbName}_${timestamp}.sql"
$backupPath = Join-Path $OutputDir $backupFileName

Write-Log "Iniciando copia de seguridad de '$dbName' en $dbHost`:$dbPort con usuario '$dbUser'..."

$dumpArgs = @(
    "--host=$dbHost",
    "--port=$dbPort",
    "--user=$dbUser",
    "--single-transaction",
    "--routines",
    "--triggers",
    "--events",
    "--hex-blob",
    "--no-tablespaces",
    "--default-character-set=utf8mb4",
    "--result-file=$backupPath",
    $dbName
)

$previousPwd = $env:MYSQL_PWD
try {
    $env:MYSQL_PWD = $dbPassword
    & $mysqldumpExe @dumpArgs
    if ($LASTEXITCODE -ne 0) {
        throw "mysqldump finalizó con código de salida $LASTEXITCODE."
    }
}
finally {
    if ($null -eq $previousPwd) {
        Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
    }
    else {
        $env:MYSQL_PWD = $previousPwd
    }
}

if (-not (Test-Path $backupPath)) {
    throw "No se generó el archivo de respaldo en '$backupPath'."
}

$fileInfo = Get-Item $backupPath
if ($fileInfo.Length -le 0) {
    throw "El archivo de respaldo '$backupPath' está vacío."
}

$dumpText = Get-Content -Path $backupPath -Raw -Encoding UTF8
foreach ($tabla in @("vehiculos", "estacionamientos", "pagos", "bitacora_movimientos")) {
    if ($dumpText -notmatch ("CREATE TABLE.*" + [regex]::Escape($tabla))) {
        throw "El respaldo no contiene la definición esperada para la tabla '$tabla'."
    }
}
if ($dumpText -notmatch "CREATE.*TRIGGER") {
    throw "El respaldo no contiene triggers exportados."
}

$sha256 = (Get-FileHash -Path $backupPath -Algorithm SHA256).Hash.ToLowerInvariant()
$hashFile = "$backupPath.sha256"
Set-Content -Path $hashFile -Value "$sha256  $backupFileName" -Encoding UTF8

Write-Log "Respaldo completado: $backupPath ($($fileInfo.Length) bytes)"
Write-Log "SHA-256 verificado y guardado en: $hashFile ($sha256)"

if ($RetencionDias -gt 0) {
    $limiteFecha = (Get-Date).AddDays(-$RetencionDias)
    $antiguos = Get-ChildItem -Path $OutputDir -Filter "backup_${dbName}_*.sql*" | Where-Object {
        $_.LastWriteTime -lt $limiteFecha
    }
    foreach ($old in $antiguos) {
        Remove-Item -Path $old.FullName -Force
        Write-Log "Respaldo antiguo eliminado por retención (>$RetencionDias días): $($old.Name)"
    }
}
