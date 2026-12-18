param(
    [Parameter(Position = 0)]
    [ValidateSet("up", "smoke", "down")]
    [string]$Action = "smoke",

    [switch]$Migrate,
    [int]$Port = 8000,
    [string]$BindHost = "127.0.0.1",
    [string]$WebhookSecret = "CENTRAL"
)

$ErrorActionPreference = "Continue"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$AppDir   = Join-Path $RepoRoot "product-analyzer\app"
$NeonEnv  = Join-Path $RepoRoot ".env.neon"
$PaEnv    = Join-Path $RepoRoot "product-analyzer\.env"
$PyExe    = "C:\Users\jorge\AppData\Local\Programs\Python\Python312\python.exe"
$BaseUrl  = "http://${BindHost}:${Port}"

function Read-EnvMap {
    param([string]$Path)
    $map = @{}
    if (-not (Test-Path $Path)) { return $map }
    Get-Content $Path | ForEach-Object {
        $line = $_.Trim()
        if (-not $line -or $line.StartsWith("#")) { return }
        if ($line -match "^([A-Za-z0-9_]+)\s*=\s*(.*)$") {
            $map[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'")
        }
    }
    return $map
}

function Stop-CentralPort {
    Get-Job -Name "central-api" -ErrorAction SilentlyContinue | ForEach-Object {
        Stop-Job -Job $_ -ErrorAction SilentlyContinue
        Remove-Job -Job $_ -Force -ErrorAction SilentlyContinue
    }
    Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object {
            if ($_ -and $_ -ne $PID) {
                Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue
            }
        }
}

switch ($Action) {
    "down" {
        Stop-CentralPort
        Write-Host "[OK] Puerto $Port liberado y job 'central-api' detenido."
    }

    "up" {
        Stop-CentralPort
        $neon = Read-EnvMap $NeonEnv
        $pa   = Read-EnvMap $PaEnv

        $rawDsn = if ($neon["DATABASE_URL_UNPOOLED"]) { $neon["DATABASE_URL_UNPOOLED"] } else { $neon["DATABASE_URL"] }
        if (-not $rawDsn) { throw "No se encontro DATABASE_URL_UNPOOLED ni DATABASE_URL en $NeonEnv" }

        $directDsn = $rawDsn -replace "-pooler", ""
        $secret    = if ($pa["TELEGRAM_WEBHOOK_SECRET"]) { $pa["TELEGRAM_WEBHOOK_SECRET"] } else { $WebhookSecret }
        $runMig    = if ($Migrate) { "1" } else { "0" }
        if (-not (Test-Path $PyExe)) { $PyExe = "python" }

        $job = Start-Job -Name "central-api" -ScriptBlock {
            param($py, $dir, $dsn, $tok, $cid, $aid, $sec, $mig, $h, $p)
            $env:PYTHONPATH = $dir
            $env:DATABASE_URL = $dsn
            $env:DATABASE_URL_UNPOOLED = $dsn
            $env:POSTGRES_URL = $dsn
            $env:POSTGRES_URL_NON_POOLING = $dsn
            $env:TELEGRAM_BOT_TOKEN = $tok
            $env:TELEGRAM_CHAT_ID = $cid
            $env:TELEGRAM_ALERT_CHAT_ID = $aid
            $env:TELEGRAM_WEBHOOK_SECRET = $sec
            $env:RUN_DB_MIGRATIONS = $mig
            Set-Location $dir
            & $py -m uvicorn api:app --host $h --port $p 2>&1
        } -ArgumentList $PyExe, $AppDir, $directDsn, $pa["TELEGRAM_BOT_TOKEN"], $pa["TELEGRAM_CHAT_ID"], $pa["TELEGRAM_ALERT_CHAT_ID"], $secret, $runMig, $BindHost, $Port

        $ready = $false
        for ($i = 1; $i -le 25; $i++) {
            Start-Sleep -Seconds 2
            try {
                $r = Invoke-WebRequest -UseBasicParsing -Uri "$BaseUrl/api/v1/health" -TimeoutSec 3
                if ($r.StatusCode -eq 200) { $ready = $true; break }
            } catch {}
        }

        if (-not $ready) {
            Write-Host "[WARN] api:app no respondio 200 en 50s. Ultimas lineas del job:"
            Receive-Job -Job $job -Keep -ErrorAction SilentlyContinue | Select-Object -Last 25
            return
        }
        Write-Host "[OK] Backend arriba en $BaseUrl (Job Id: $($job.Id))."
    }

    "smoke" {
        $pa = Read-EnvMap $PaEnv
        $secret = if ($pa["TELEGRAM_WEBHOOK_SECRET"]) { $pa["TELEGRAM_WEBHOOK_SECRET"] } else { $WebhookSecret }

        $h = Invoke-WebRequest -UseBasicParsing -Uri "$BaseUrl/api/v1/health" -TimeoutSec 5
        Write-Host "[OK] GET /api/v1/health -> $($h.StatusCode) $($h.Content)"

        $payload = @{
            update_id = 990006
            message   = @{
                message_id = 6
                chat       = @{ id = 6008260829; type = "private" }
                text       = "/estado"
            }
        } | ConvertTo-Json -Depth 4

        try {
            $bad = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$BaseUrl/api/v1/telegram/webhook" -ContentType "application/json" -Body $payload -TimeoutSec 5
            Write-Host "[WARN] POST sin secreto devolvio $($bad.StatusCode)"
        } catch {
            $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { "ERR" }
            Write-Host "[OK] POST sin secreto bloqueado -> $code"
        }

        $ok = Invoke-WebRequest -UseBasicParsing -Method Post `
            -Uri "$BaseUrl/api/v1/telegram/webhook" `
            -Headers @{ "X-Telegram-Bot-Api-Secret-Token" = $secret } `
            -ContentType "application/json" `
            -Body $payload -TimeoutSec 10
        Write-Host "[OK] POST /api/v1/telegram/webhook -> $($ok.StatusCode) $($ok.Content)"

        if ($pa["TELEGRAM_BOT_TOKEN"]) {
            $info = Invoke-RestMethod -Uri "https://api.telegram.org/bot$($pa['TELEGRAM_BOT_TOKEN'])/getWebhookInfo" -TimeoutSec 10
            Write-Host "[OK] Telegram getWebhookInfo -> url='$($info.result.url)' pending=$($info.result.pending_update_count)"
        }
    }
}