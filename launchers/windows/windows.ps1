# SaveZone Windows entry point. Compatible with Windows PowerShell 5.1.
[CmdletBinding()]
param(
    [ValidateSet('Setup', 'Start', 'Background', 'Stop', 'Doctor', 'Install', 'Uninstall', 'RegisterHost', 'DisableAll')]
    [string]$Action = 'Start',
    [switch]$NoSetup,
    [switch]$Service
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Project = $Root
$Tools = Join-Path $Project 'tools'
$Extension = Join-Path $Project 'dist\extension'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$DataDir = Join-Path $env:LOCALAPPDATA 'SaveZone'
$VenvDir = Join-Path $DataDir 'runtime'
$Python = Join-Path $VenvDir 'Scripts\python.exe'
$Requirements = Join-Path $Project 'requirements-windows.txt'
$Stamp = Join-Path $VenvDir 'savezone-requirements.sha256'
$Engine = Join-Path $Project 'src\engine'
$Supervisor = Join-Path $Engine 'windows_supervisor.py'
$Startup = [Environment]::GetFolderPath('Startup')
$Shortcut = Join-Path $Startup 'SaveZone Engine.lnk'
$HiddenLauncher = Join-Path $PSScriptRoot 'hidden_launcher.vbs'
$HostName = 'com.savezone.launcher'
$ExtensionId = 'mbjggcpmibennbgaghcfianjiohopfkd'
# Each element is parenthesized: in PowerShell the comma binds tighter than +,
# so an unparenthesized 'a' + $x, 'b' + $x joins everything into ONE string.
$HostKeys = @(
    ('HKCU:\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\' + $HostName),
    ('HKCU:\Software\Google\Chrome\NativeMessagingHosts\' + $HostName),
    ('HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\' + $HostName)
)

function Wait-Engine([int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri 'http://127.0.0.1:18743/ping' -UseBasicParsing -TimeoutSec 2
            $body = $r.Content | ConvertFrom-Json
            if ($body.status -eq 'ok' -and $body.engine -eq 'savezone') { return $true }
        } catch { }
        Start-Sleep -Milliseconds 700
    }
    return $false
}

function Register-NativeHost {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
    $manifestPath = Join-Path $DataDir ($HostName + '.json')
    $manifest = [ordered]@{
        name = $HostName
        description = 'Starts the SaveZone local engine in the background'
        path = (Join-Path $PSScriptRoot 'native_host.bat')
        type = 'stdio'
        allowed_origins = @('chrome-extension://' + $ExtensionId + '/')
    }
    [System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
    foreach ($key in $HostKeys) {
        New-Item -Path $key -Force | Out-Null
        Set-ItemProperty -Path $key -Name '(default)' -Value $manifestPath
    }
}

function Unregister-NativeHost {
    foreach ($key in $HostKeys) {
        if (Test-Path -LiteralPath $key) { Remove-Item -LiteralPath $key -Force }
    }
}

function Find-BasePython {
    foreach ($candidate in @('py', 'python', 'python3')) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        $prefix = @()
        if ($candidate -eq 'py') { $prefix = @('-3') }
        try {
            $found = & $cmd.Source @prefix -c 'import sys; print(sys.executable); sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>$null
            if ($LASTEXITCODE -eq 0 -and $found) {
                return [string]($found | Select-Object -Last 1)
            }
        } catch { continue }
    }
    throw 'Python 3.10+ was not found. Install 64-bit Python from https://www.python.org/ (3.11+ recommended), enable its launcher/PATH option, then run SETUP_Windows.cmd again.'
}

function Test-Runtime {
    if (-not (Test-Path -LiteralPath $Python)) { return $false }
    if (-not (Test-Path -LiteralPath $Stamp)) { return $false }
    $hash = (Get-FileHash -LiteralPath $Requirements -Algorithm SHA256).Hash
    if ((Get-Content -LiteralPath $Stamp -Raw).Trim() -ne $hash) { return $false }
    try {
        Push-Location -LiteralPath $Project
        try {
            & $Python -B (Join-Path $Engine 'windows_check.py') --quick 2>$null | Out-Host
            return ($LASTEXITCODE -eq 0)
        } finally { Pop-Location }
    } catch { return $false }
}

function Test-VenvPip {
    if (-not (Test-Path -LiteralPath $Python)) { return $false }
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $Python -m pip --version 2>&1 | Out-Null } catch { }
    $ErrorActionPreference = $prev
    return ($LASTEXITCODE -eq 0)
}

function Setup-Runtime {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
    # A half-made or pip-less environment (interrupted setup, or a Python without ensurepip) is rebuilt, not reused.
    if ((Test-Path -LiteralPath $Python) -and -not (Test-VenvPip)) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { & $Python -m ensurepip --upgrade --default-pip 2>&1 | Out-Null } catch { }
        $ErrorActionPreference = $prev
        if (-not (Test-VenvPip)) {
            Write-Host 'The existing Python environment has no pip. Rebuilding it.'
            Remove-Item -LiteralPath $VenvDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    if (-not (Test-Path -LiteralPath $Python)) {
        $base = Find-BasePython
        Write-Host ('Creating an isolated Python environment using: ' + $base)
        & $base -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment. Repair your Python installation and try again.' }
        if (-not (Test-VenvPip)) {
            & $Python -m ensurepip --upgrade --default-pip
            if (-not (Test-VenvPip)) { throw 'This Python has no pip (ensurepip is missing). Install Python 3.11+ from python.org (full installer, keep "pip" ticked), not the Microsoft Store version, then run SETUP_Windows.cmd again.' }
        }
    }
    Write-Host 'Installing the locked engine dependencies. Internet is required on first setup.'
    & $Python -m pip install --disable-pip-version-check --require-hashes -r $Requirements
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check the network/proxy and the error above. Run SETUP_Windows.cmd again to retry.' }
    Push-Location -LiteralPath $Project
    try {
        & $Python -B (Join-Path $Engine 'windows_check.py')
        if ($LASTEXITCODE -ne 0) { throw 'Engine self-check failed. Read the error above.' }
        & $Python -B (Join-Path $Tools 'build_extension.py')
        if ($LASTEXITCODE -ne 0) { throw 'Could not build the extension folder.' }
    } finally { Pop-Location }
    (Get-FileHash -LiteralPath $Requirements -Algorithm SHA256).Hash | Set-Content -LiteralPath $Stamp -Encoding ASCII
    Write-Host 'SETUP COMPLETE.' -ForegroundColor Green
}

try {
    if ($env:OS -ne 'Windows_NT') { throw 'This launcher requires Windows. Use the supplied shell scripts on Linux/macOS.' }
    switch ($Action) {
        'Setup' {
            Setup-Runtime
        }
        'Start' {
            if (-not (Test-Runtime)) {
                if ($NoSetup) { throw 'The runtime needs setup or repair. Run SETUP_Windows.cmd first.' }
                Setup-Runtime
            }
            $arguments = @('-B', $Supervisor, 'run', '--state-dir', $DataDir)
            if ($Service) { $arguments += '--service' }
            & $Python @arguments
            exit $LASTEXITCODE
        }
        'RegisterHost' {
            Register-NativeHost
            Write-Host 'Browser auto-start registered: the extension can start the hidden engine when it is offline. No sign-in entry was added.'
        }
        'DisableAll' {
            if (Test-Path -LiteralPath $Python) { & $Python -B $Supervisor stop --state-dir $DataDir | Out-Host }
            if (Test-Path -LiteralPath $Shortcut) { Remove-Item -LiteralPath $Shortcut -Force }
            Unregister-NativeHost
            Write-Host 'Engine stopped. Sign-in start and browser auto-start are both removed.'
            Write-Host 'Use START_SaveZone.cmd or FIRST_RUN_Brave.cmd to turn background mode on again.'
        }
        'Background' {
            if (-not (Test-Runtime)) {
                if ($NoSetup) { throw 'The runtime needs setup or repair. Run FIRST_RUN_Brave.cmd or SETUP_Windows.cmd first.' }
                Setup-Runtime
            }
            if (-not (Test-Path -LiteralPath (Join-Path $Extension 'manifest.json'))) {
                & $Python -B (Join-Path $Tools 'build_extension.py')
            }
            Register-NativeHost
            if (Wait-Engine 1) {
                Write-Host 'SaveZone is already running in the background.'
            } else {
                Start-Process -FilePath 'wscript.exe' -ArgumentList ('//B //Nologo "' + $HiddenLauncher + '"') -WindowStyle Hidden
                if (Wait-Engine 40) { Write-Host 'SaveZone is running in the background (no window). Stop it with STOP_SaveZone.cmd.' -ForegroundColor Green }
                else { throw 'The engine did not answer within 40 seconds. Run DIAGNOSE_Windows.cmd.' }
            }
            exit 0
        }
        'Stop' {
            if (-not (Test-Path -LiteralPath $Python)) {
                Write-Host 'No SaveZone runtime is installed. No process was stopped.'
            } else {
                & $Python -B $Supervisor stop --state-dir $DataDir
                exit $LASTEXITCODE
            }
        }
        'Doctor' {
            Write-Host 'SaveZone Windows diagnostics (does not install or change anything)'
            Write-Host ('Project: ' + $Project)
            Write-Host ('Runtime/logs: ' + $DataDir)
            Write-Host ('Windows: ' + [Environment]::OSVersion.VersionString)
            Write-Host ('PowerShell: ' + $PSVersionTable.PSVersion.ToString())
            try { Write-Host ('Base Python: ' + (Find-BasePython)) } catch { Write-Host $_.Exception.Message }
            Write-Host ('Runtime valid: ' + (Test-Runtime))
            Write-Host ('Start at sign-in: ' + (Test-Path -LiteralPath $Shortcut))
            if (Test-Path -LiteralPath $Python) {
                & $Python -B $Supervisor doctor --state-dir $DataDir
                exit $LASTEXITCODE
            }
            exit 1
        }
        'Install' {
            if (-not (Test-Runtime)) { Setup-Runtime }
            $shell = New-Object -ComObject WScript.Shell
            $link = $shell.CreateShortcut($Shortcut)
            $link.TargetPath = Join-Path $env:SystemRoot 'System32\wscript.exe'
            $link.Arguments = '//B //Nologo "' + $HiddenLauncher + '"'
            $link.WorkingDirectory = $Project
            $link.WindowStyle = 7
            $link.Description = 'SaveZone local engine (current user, starts hidden at sign-in)'
            $link.Save()
            Register-NativeHost
            Write-Host 'Start at sign-in enabled (hidden, no window).'
            if (Wait-Engine 1) { Write-Host 'The engine is already running.' }
            else {
                Start-Process -FilePath 'wscript.exe' -ArgumentList ('//B //Nologo "' + $HiddenLauncher + '"') -WindowStyle Hidden
                if (Wait-Engine 40) { Write-Host 'The engine is running now, in the background.' -ForegroundColor Green }
                else { Write-Host 'The engine did not answer yet. Run DIAGNOSE_Windows.cmd if the extension still says offline.' -ForegroundColor Yellow }
            }
            Write-Host 'Keep this project folder in place. No administrator rights were needed.'
        }
        'Uninstall' {
            if (Test-Path -LiteralPath $Shortcut) { Remove-Item -LiteralPath $Shortcut -Force }
            # Also remove the exact legacy shortcut created by earlier SaveZone releases.
            $legacy = Join-Path $Startup 'YouTubeAudioEngine.lnk'
            if (Test-Path -LiteralPath $legacy) {
                $shell = New-Object -ComObject WScript.Shell
                $old = $shell.CreateShortcut($legacy)
                if ($old.WorkingDirectory.TrimEnd('\') -eq $Project.TrimEnd('\')) {
                    Remove-Item -LiteralPath $legacy -Force
                }
            }
            Write-Host 'Start at sign-in disabled. The browser extension can still start the engine when needed.'
            Write-Host 'To turn off ALL automatic starting, run DISABLE_AutoStart_Completely.cmd. Downloads and settings were kept.'
        }
    }
    exit 0
} catch {
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host 'No administrator rights should be needed. Do not disable your antivirus.'
    exit 1
}
