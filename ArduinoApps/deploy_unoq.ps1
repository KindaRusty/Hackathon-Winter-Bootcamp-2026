<#
.SYNOPSIS
  DriveGuard Q — one-command UNO Q deploy for Hùng (C), the single deployment owner.

.DESCRIPTION
  Stages ArduinoApps/driveguard-q + driveguard_ui into one folder, pushes it to the board,
  sets up adb port forwards, and starts/stops the app cleanly.

  Actions:
    deploy   (default) stop -> stage -> push -> forward -> start
    push     stage + push only (no restart)
    forward  adb forward 8080 / 8071 / 8070
    start    arduino-app-cli app start
    stop     arduino-app-cli app stop   (ALWAYS run this when you finish testing)
    logs     follow app logs
    status   adb devices + running apps

.EXAMPLE
  .\ArduinoApps\deploy_unoq.ps1                              # full redeploy
  .\ArduinoApps\deploy_unoq.ps1 -Model C:\dl\driveguard-imu.eim   # also push Hưng's IMU model
  .\ArduinoApps\deploy_unoq.ps1 -WithEnv                     # also push repo .env (Telegram keys)
  .\ArduinoApps\deploy_unoq.ps1 stop
  .\ArduinoApps\deploy_unoq.ps1 -DryRun                      # print adb commands, run nothing
#>
[CmdletBinding()]
param(
    [ValidateSet('deploy', 'push', 'forward', 'start', 'stop', 'logs', 'status')]
    [string]$Action = 'deploy',
    [string]$Model = '',       # path to driveguard-imu .eim -> pushed to models/ and DRIVEGUARD_IMU_EIM set
    [switch]$WithEnv,          # push repo-root .env next to main.py (secrets stay off Git)
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$AppName    = 'driveguard-q'
$RemoteRoot = '/home/arduino/ArduinoApps'
$RemoteApp  = "$RemoteRoot/$AppName"
$Ports      = @(8080, 8071, 8070, 8443)   # dashboard+phone UI, sensor inbox, webcam stream, HTTPS phone cam

$AppsDir  = $PSScriptRoot
$RepoRoot = Split-Path $AppsDir -Parent
$AppDir   = Join-Path $AppsDir $AppName
$UiDir    = Join-Path $RepoRoot 'driveguard_ui'
$Stage    = Join-Path $AppsDir ".build\$AppName"

function Invoke-Adb {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$AdbArgs)
    Write-Host "  > adb $($AdbArgs -join ' ')" -ForegroundColor DarkGray
    if ($DryRun) { return }
    & adb @AdbArgs
    if ($LASTEXITCODE -ne 0) { throw "adb $($AdbArgs -join ' ') failed (exit $LASTEXITCODE)" }
}

function Assert-Board {
    if ($DryRun) { return }
    if (-not (Get-Command adb -ErrorAction SilentlyContinue)) {
        throw 'adb not found on PATH. Install Android platform-tools (or use the adb bundled with Arduino App Lab) and reopen the terminal.'
    }
    $devices = (& adb devices) | Select-Object -Skip 1 | Where-Object { $_ -match '\tdevice$' }
    if (-not $devices) { throw 'No UNO Q detected. Check the USB-C DATA cable, then run: adb devices' }
}

function Build-Stage {
    Write-Host "[stage] $Stage" -ForegroundColor Cyan
    if (-not (Test-Path $UiDir)) { throw "driveguard_ui not found at $UiDir" }
    if (-not (Test-Path (Join-Path $AppDir 'python\camera\driver_vision.py'))) {
        Write-Warning "python/camera/ missing - unzip Kien's DriveGuard-camera-*.zip into ArduinoApps/driveguard-q/python/. App will run IMU-only."
    }
    if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
    New-Item -ItemType Directory -Path $Stage -Force | Out-Null

    foreach ($item in 'app.yaml', 'sketch', 'python') {
        Copy-Item (Join-Path $AppDir $item) -Destination $Stage -Recurse
    }
    # Dashboard package must sit next to main.py inside the board container.
    Copy-Item $UiDir -Destination (Join-Path $Stage 'python\driveguard_ui') -Recurse

    $envLines = @()
    if ($WithEnv) {
        $envFile = Join-Path $RepoRoot '.env'
        if (-not (Test-Path $envFile)) { throw "-WithEnv given but $envFile does not exist (copy .env.example)" }
        $envLines += Get-Content $envFile
    }
    if ($Model) {
        if (-not (Test-Path $Model)) { throw "Model not found: $Model" }
        $modelName = Split-Path $Model -Leaf
        New-Item -ItemType Directory -Path (Join-Path $Stage 'models') -Force | Out-Null
        Copy-Item $Model -Destination (Join-Path $Stage "models\$modelName")
        $envLines = @($envLines | Where-Object { $_ -notmatch '^\s*DRIVEGUARD_IMU_EIM\s*=' })
        $envLines += "DRIVEGUARD_IMU_EIM=$RemoteApp/models/$modelName"
    }
    if ($envLines.Count -gt 0) {
        # LF line endings + no BOM so the Linux side parses it cleanly.
        $text = ($envLines -join "`n") + "`n"
        [System.IO.File]::WriteAllText((Join-Path $Stage 'python\.env'), $text, (New-Object System.Text.UTF8Encoding $false))
        Write-Host '[stage] wrote python/.env (not tracked by Git)' -ForegroundColor Yellow
    }

    Get-ChildItem $Stage -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
    Get-ChildItem $Stage -Recurse -File -Include '*.jsonl', '*.pyc' | Remove-Item -Force
}

function Push-App {
    Build-Stage
    Write-Host "[push] -> $RemoteApp" -ForegroundColor Cyan
    Invoke-Adb shell "mkdir -p $RemoteRoot"   # quoted: PowerShell would swallow a bare -p
    Invoke-Adb push $Stage "$RemoteRoot/"
    if ($Model) { Invoke-Adb shell chmod +x "$RemoteApp/models/$(Split-Path $Model -Leaf)" }
}

function Set-Forwards {
    Write-Host '[forward] ports' -ForegroundColor Cyan
    foreach ($p in $Ports) { Invoke-Adb forward "tcp:$p" "tcp:$p" }
    Write-Host '  Dashboard : http://localhost:8080/' -ForegroundColor Green
    Write-Host '  Phone UI  : http://localhost:8080/phone' -ForegroundColor Green
    Write-Host '  Phone Cam : https://localhost:8443/phone (or https://<UNOQ_IP>:8443/phone)' -ForegroundColor Green
    Write-Host '  Sensor in : tcp://localhost:8071 (Kiên vision JSON / feed_sensors.py)' -ForegroundColor Green
}

function Stop-App {
    Write-Host '[stop]' -ForegroundColor Cyan
    Write-Host "  > adb shell arduino-app-cli app stop $RemoteApp" -ForegroundColor DarkGray
    if (-not $DryRun) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & adb shell arduino-app-cli app stop $RemoteApp 2>&1 | ForEach-Object { "$_" } | Out-Host
        } finally {
            $ErrorActionPreference = $prevEap
        }
        $global:LASTEXITCODE = 0
    }
}

function Start-App {
    Write-Host '[start]' -ForegroundColor Cyan
    Invoke-Adb shell arduino-app-cli app start $RemoteApp
}

Assert-Board
switch ($Action) {
    'deploy'  { Stop-App; Push-App; Set-Forwards; Start-App
                Write-Host "`nDeployed. When done testing: .\ArduinoApps\deploy_unoq.ps1 stop" -ForegroundColor Yellow }
    'push'    { Push-App }
    'forward' { Set-Forwards }
    'start'   { Start-App }
    'stop'    { Stop-App }
    'logs'    { Invoke-Adb shell arduino-app-cli app logs $RemoteApp }
    'status'  { Invoke-Adb devices; Invoke-Adb shell arduino-app-cli app list }
}
