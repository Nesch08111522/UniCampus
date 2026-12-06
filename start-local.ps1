$ErrorActionPreference = "Stop"

$ProjectRoot = $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot

function New-RandomHex {
    param([int]$ByteCount = 32)

    $bytes = New-Object byte[] $ByteCount
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    }
    finally {
        $rng.Dispose()
    }
    return (-join ($bytes | ForEach-Object { $_.ToString("x2") }))
}

function Set-EnvSetting {
    param(
        [string]$Content,
        [string]$Name,
        [string]$Value,
        [string[]]$Placeholders = @()
    )

    $pattern = "(?m)^" + [regex]::Escape($Name) + "=(?<value>[^\r\n]*)"
    $match = [regex]::Match($Content, $pattern)
    if ($match.Success) {
        $current = $match.Groups["value"].Value.Trim()
        if (-not [string]::IsNullOrWhiteSpace($current) -and $current -notin $Placeholders) {
            return $Content
        }
        $replacement = $Name + "=" + $Value
        return $Content.Substring(0, $match.Index) + $replacement + $Content.Substring($match.Index + $match.Length)
    }

    if (-not $Content.EndsWith("`n")) {
        $Content += "`r`n"
    }
    return $Content + $Name + "=" + $Value + "`r`n"
}

$docker = Get-Command docker -ErrorAction SilentlyContinue
if ($null -eq $docker) {
    throw "No se encontró Docker. Instala e inicia Docker Desktop con soporte para Docker Compose v2."
}
& docker compose version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Docker Compose v2 no está disponible. Actualiza o inicia Docker Desktop."
}
& docker info --format '{{.ServerVersion}}' *> $null
if ($LASTEXITCODE -ne 0) {
    throw "Docker Desktop está instalado, pero el motor no responde. Inícialo y vuelve a ejecutar este archivo."
}

$envPath = Join-Path $ProjectRoot ".env"
$createdEnv = $false
if (-not (Test-Path -LiteralPath $envPath)) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot ".env.example") -Destination $envPath
    $createdEnv = $true
    Write-Host "Se creó .env para desarrollo local."
}

$envText = [System.IO.File]::ReadAllText($envPath)
$envText = Set-EnvSetting -Content $envText -Name "UNIFOOD_SECRET_KEY" `
    -Value (New-RandomHex -ByteCount 32) `
    -Placeholders @("replace-with-a-random-secret-before-use")
if ($createdEnv) {
    $envText = Set-EnvSetting -Content $envText -Name "POSTGRES_ADMIN_PASSWORD" `
        -Value (New-RandomHex -ByteCount 32) -Placeholders @("local-admin-change-me")
    $envText = Set-EnvSetting -Content $envText -Name "UNIFOOD_APP_PASSWORD" `
        -Value (New-RandomHex -ByteCount 32) -Placeholders @("local-app-change-me")
}
$envText = Set-EnvSetting -Content $envText -Name "UNIFOOD_MIGRATION_PASSWORD" `
    -Value (New-RandomHex -ByteCount 32) -Placeholders @("local-migration-change-me")
$envText = Set-EnvSetting -Content $envText -Name "POSTGRES_PORT" `
    -Value "55433" -Placeholders @("5433")
if ($createdEnv) {
    $envText = Set-EnvSetting -Content $envText -Name "UNIFOOD_DEMO_SEED" -Value "true"
}
$utf8WithoutBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($envPath, $envText, $utf8WithoutBom)

$portMatch = [regex]::Match($envText, "(?m)^UNIFOOD_PORT=(?<port>[^\r\n]*)")
$port = 8000
if ($portMatch.Success -and -not [string]::IsNullOrWhiteSpace($portMatch.Groups["port"].Value)) {
    $parsedPort = 0
    if (-not [int]::TryParse($portMatch.Groups["port"].Value.Trim(), [ref]$parsedPort) -or $parsedPort -lt 1 -or $parsedPort -gt 65535) {
        throw "UNIFOOD_PORT debe ser un número entre 1 y 65535."
    }
    $port = $parsedPort
}
$baseUrl = "http://127.0.0.1:$port"

Write-Host "Construyendo e iniciando UniFood Campus; la primera ejecución puede tardar varios minutos..."
& docker compose up --build -d
if ($LASTEXITCODE -ne 0) {
    & docker compose logs --tail 80 api postgres
    throw "Docker Compose no pudo iniciar. Revisa los registros mostrados arriba."
}

$healthy = $false
for ($attempt = 0; $attempt -lt 90; $attempt++) {
    try {
        $response = Invoke-RestMethod -Uri "$baseUrl/api/v1/health" -TimeoutSec 4
        if ($response.status -eq "ok") {
            $healthy = $true
            break
        }
    }
    catch {
        Start-Sleep -Seconds 2
    }
}

if (-not $healthy) {
    & docker compose logs --tail 100 api postgres
    throw "La API no respondió en $baseUrl/api/v1/health. Revisa los registros mostrados arriba."
}

Write-Host "UniFood Campus está respondiendo en $baseUrl"
Start-Process $baseUrl
