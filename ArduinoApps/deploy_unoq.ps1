<#
.SYNOPSIS
  DriveGuard Q — one-command UNO Q deploy for Hùng (C), the single deployment owner.

.DESCRIPTION
  Stages ArduinoApps/driveguard-q + driveguard_ui into one folder, pushes it to the board,
  sets up adb port forwards, and starts/stops the app cleanly.

  Actions:
    deploy   (default) stage -> stop -> push -> forward -> start
    stage    assemble the complete app locally without connecting to the board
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
    [ValidateSet('deploy', 'stage', 'push', 'forward', 'start', 'stop', 'logs', 'status')]
    [string]$Action = 'deploy',
    [string]$Model = '',       # path to driveguard-imu .eim -> pushed to models/ and DRIVEGUARD_IMU_EIM set
    [switch]$WithEnv,          # push repo-root .env next to main.py (secrets stay off Git)
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$AppName    = 'driveguard-q'
$AppId      = "user:$AppName"
$RemoteRoot = '/home/arduino/ArduinoApps'
$RemoteApp  = "$RemoteRoot/$AppName"
$Ports      = @(8080, 8071, 8070, 8443)   # dashboard+phone UI, sensor inbox, webcam stream, HTTPS phone cam

$AppsDir  = $PSScriptRoot
$RepoRoot = Split-Path $AppsDir -Parent
$AppDir   = Join-Path $AppsDir $AppName
$UiDir    = Join-Path $RepoRoot 'driveguard_ui'
$CameraSource = Join-Path $RepoRoot 'dataset_tests'
$Stage    = Join-Path $AppsDir ".build\$AppName"

$script:AdbExe = 'adb'

function Resolve-Adb {
    $cmd = Get-Command adb -CommandType Application -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $adbRoot = Join-Path $env:LOCALAPPDATA 'Arduino15\packages\arduino\tools\adb'
    $arduinoAdb = Get-ChildItem -LiteralPath $adbRoot -Recurse -Filter 'adb.exe' -File -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($arduinoAdb) { return $arduinoAdb.FullName }
    return $null
}

function Invoke-Adb {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$AdbArgs)
    Write-Host "  > adb $($AdbArgs -join ' ')" -ForegroundColor DarkGray
    if ($DryRun) { return }
    & $script:AdbExe @AdbArgs
    if ($LASTEXITCODE -ne 0) { throw "adb $($AdbArgs -join ' ') failed (exit $LASTEXITCODE)" }
}

function Assert-Board {
    if ($DryRun) { return }
    $resolved = Resolve-Adb
    if (-not $resolved) {
        throw 'adb not found on PATH or in Arduino15\packages\arduino\tools\adb\. Install Android platform-tools or Arduino App Lab.'
    }
    $script:AdbExe = $resolved
    $devices = (& $script:AdbExe devices) | Select-Object -Skip 1 | Where-Object { $_ -match '\tdevice$' }
    if ($LASTEXITCODE -ne 0) { throw "adb devices failed (exit $LASTEXITCODE)" }
    if (-not $devices) { throw "No UNO Q detected. Check the USB-C DATA cable, then run: & '$script:AdbExe' devices" }
    if (@($devices).Count -gt 1 -and -not $env:ANDROID_SERIAL) {
        throw 'Multiple ADB devices detected. Set ANDROID_SERIAL to the UNO Q serial from adb devices.'
    }
}

function Build-Stage {
    Write-Host "[stage] $Stage" -ForegroundColor Cyan
    if ($DryRun) { return }
    if (-not (Test-Path $UiDir)) { throw "driveguard_ui not found at $UiDir" }
    if ($WithEnv -and -not (Test-Path -LiteralPath (Join-Path $RepoRoot '.env') -PathType Leaf)) {
        throw '-WithEnv requires a repo-root .env (copy .env.example)'
    }
    if ($Model -and -not (Test-Path -LiteralPath $Model -PathType Leaf)) { throw "Model not found: $Model" }
    if (Test-Path -LiteralPath $Stage) {
        $stageItem = Get-Item -LiteralPath $Stage -Force
        $stageParent = Get-Item -LiteralPath (Split-Path $Stage -Parent) -Force
        if ($stageItem.FullName -ne [IO.Path]::GetFullPath($Stage) -or
            ($stageItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            ($stageParent.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Unexpected staging path: $Stage"
        }
        Remove-Item -LiteralPath $Stage -Recurse -Force
    }
    New-Item -ItemType Directory -Path $Stage -Force | Out-Null

    foreach ($item in 'app.yaml', 'sketch', 'python') {
        Copy-Item (Join-Path $AppDir $item) -Destination $Stage -Recurse
    }
    # Dashboard package must sit next to main.py inside the board container.
    Copy-Item $UiDir -Destination (Join-Path $Stage 'python\driveguard_ui') -Recurse
    $stagedPython = Join-Path $Stage 'python'
    $stagedCamera = Join-Path $stagedPython 'camera'
    $runtimeFiles = @('driver_vision.py', 'eye_features.py', 'eye_state.py', 'person.py',
                      'onnx_landmarks.py', 'camera_profile.json')
    if (-not (Test-Path -LiteralPath (Join-Path $stagedCamera 'driver_vision.py') -PathType Leaf)) {
        New-Item -ItemType Directory -Path $stagedCamera -Force | Out-Null
        foreach ($item in ($runtimeFiles + 'models')) {
            Copy-Item -LiteralPath (Join-Path $CameraSource $item) -Destination $stagedCamera -Recurse
        }
    }
    foreach ($item in 'benchmark_vision.py', 'benchmark_face.jpg') {
        if (-not (Test-Path -LiteralPath (Join-Path $stagedCamera $item) -PathType Leaf)) {
            Copy-Item -LiteralPath (Join-Path $CameraSource $item) -Destination $stagedCamera
        }
    }
    $modelFiles = @('models/detector.onnx', 'models/face_landmark.onnx',
                    'models/eye_state.onnx', 'models/person.onnx')
    foreach ($item in ($runtimeFiles + $modelFiles + 'benchmark_vision.py' + 'benchmark_face.jpg')) {
        $file = Get-Item -LiteralPath (Join-Path $stagedCamera $item) -ErrorAction SilentlyContinue
        if (-not $file -or $file.PSIsContainer -or $file.Length -eq 0) {
            throw "Incomplete staged camera: missing or empty $item. Check the camera handoff or dataset_tests."
        }
    }

    $envLines = @()
    if ($WithEnv) {
        $envFile = Join-Path $RepoRoot '.env'
        $envLines += Get-Content -LiteralPath $envFile -Encoding UTF8
    }
    if ($Model) {
        New-Item -ItemType Directory -Path (Join-Path $stagedPython 'models') -Force | Out-Null
        Copy-Item -LiteralPath $Model -Destination (Join-Path $stagedPython 'models\driveguard-imu.eim')
        $envLines = @($envLines | Where-Object { $_ -notmatch '^\s*DRIVEGUARD_IMU_EIM\s*=' })
        $envLines += 'DRIVEGUARD_IMU_EIM=models/driveguard-imu.eim'
        [IO.File]::AppendAllText((Join-Path $stagedPython 'requirements.txt'), "`nedge_impulse_linux`n")
    }
    if ($envLines.Count -gt 0) {
        # LF line endings + no BOM so the Linux side parses it cleanly.
        $text = ($envLines -join "`n") + "`n"
        [System.IO.File]::WriteAllText((Join-Path $Stage 'python\.env'), $text, (New-Object System.Text.UTF8Encoding $false))
        Write-Host '[stage] wrote python/.env (not tracked by Git)' -ForegroundColor Yellow
    }

    Get-ChildItem -LiteralPath $Stage -Recurse -File -Filter '*.pyc' | Remove-Item -Force
}

function Push-App {
    Write-Host "[push] -> $RemoteApp" -ForegroundColor Cyan
    Invoke-Adb shell "mkdir -p $RemoteRoot"   # quoted: PowerShell would swallow a bare -p
    Invoke-Adb push $Stage "$RemoteRoot/"
    if ($Model) { Invoke-Adb shell chmod +x "$RemoteApp/python/models/driveguard-imu.eim" }
}

function Set-Forwards {
    Write-Host '[forward] ports' -ForegroundColor Cyan
    foreach ($p in $Ports) { Invoke-Adb forward "tcp:$p" "tcp:$p" }
    Write-Host '  Dashboard : http://localhost:8080/' -ForegroundColor Green
    Write-Host '  Phone UI  : http://localhost:8080/phone' -ForegroundColor Green
    Write-Host '  Phone Cam : https://localhost:8443/phone (or https://<UNOQ_IP>:8443/phone)' -ForegroundColor Green
    Write-Host '  Sensor in : tcp://localhost:8071 (feed_sensors.py / record_imu.py)' -ForegroundColor Green
}

function Stop-App {
    Write-Host '[stop]' -ForegroundColor Cyan
    if ($Action -eq 'stop') {
        Invoke-Adb shell arduino-app-cli app stop $AppId
        return
    }
    Write-Host "  > adb shell arduino-app-cli app stop $AppId" -ForegroundColor DarkGray
    if (-not $DryRun) {
        # First deployment has no running app: never let that error abort the deploy.
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & $script:AdbExe shell arduino-app-cli app stop $AppId 2>&1 | ForEach-Object { "$_" } | Out-Host
        } finally {
            $ErrorActionPreference = $prevEap
        }
        $global:LASTEXITCODE = 0
    }
}

function Start-App {
    Write-Host '[start]' -ForegroundColor Cyan
    Invoke-Adb shell arduino-app-cli app start $AppId
}

if ($Action -ne 'stage') { Assert-Board }
switch ($Action) {
    'deploy'  { Build-Stage; Stop-App; Push-App; Set-Forwards; Start-App
                if (-not $DryRun) { Write-Host "`nDeployed. When done testing: .\ArduinoApps\deploy_unoq.ps1 stop" -ForegroundColor Yellow } }
    'stage'   { Build-Stage }
    'push'    { Build-Stage; Push-App }
    'forward' { Set-Forwards }
    'start'   { Start-App }
    'stop'    { Stop-App }
    'logs'    { Invoke-Adb -AdbArgs @('shell', 'arduino-app-cli', 'app', 'logs', $AppId, '--follow') }
    'status'  { Invoke-Adb devices; Invoke-Adb shell arduino-app-cli app list }
}
