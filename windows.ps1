# SaveZone Windows entry point. Compatible with Windows PowerShell 5.1.
[CmdletBinding()]
param(
    [ValidateSet('Setup', 'Start', 'Stop', 'Doctor', 'Install', 'Uninstall')]
    [string]$Action = 'Start',
    [switch]$NoSetup,
    [switch]$Service
)
$ErrorActionPreference = 'Stop'
$Project = $PSScriptRoot
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$DataDir = Join-Path $env:LOCALAPPDATA 'SaveZone'
$VenvDir = Join-Path $DataDir 'runtime'
$Python = Join-Path $VenvDir 'Scripts\python.exe'
$Requirements = Join-Path $Project 'requirements-windows.txt'
$Stamp = Join-Path $VenvDir 'savezone-requirements.sha256'
$Supervisor = Join-Path $Project 'windows_supervisor.py'
$Startup = [Environment]::GetFolderPath('Startup')
$Shortcut = Join-Path $Startup 'SaveZone Engine.lnk'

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
            & $Python -B (Join-Path $Project 'windows_check.py') --quick 2>$null | Out-Host
            return ($LASTEXITCODE -eq 0)
        } finally { Pop-Location }
    } catch { return $false }
}

function Setup-Runtime {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
    if (-not (Test-Path -LiteralPath $Python)) {
        $base = Find-BasePython
        Write-Host ('Creating an isolated Python environment using: ' + $base)
        & $base -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment. Repair your Python installation and try again.' }
    }
    Write-Host 'Installing the locked engine dependencies. Internet is required on first setup.'
    & $Python -m pip install --disable-pip-version-check --require-hashes -r $Requirements
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check the network/proxy and the error above. Run SETUP_Windows.cmd again to retry.' }
    Push-Location -LiteralPath $Project
    try {
        & $Python -B (Join-Path $Project 'windows_check.py')
        if ($LASTEXITCODE -ne 0) { throw 'Engine self-check failed. Read the error above.' }
    } finally { Pop-Location }
    (Get-FileHash -LiteralPath $Requirements -Algorithm SHA256).Hash | Set-Content -LiteralPath $Stamp -Encoding ASCII
    Write-Host 'SETUP COMPLETE. Load the extension folder in Chrome/Edge, then run START_SaveZone.cmd.' -ForegroundColor Green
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
            $link.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
            $entry = Join-Path $Project 'windows.ps1'
            $link.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $entry + '" -Action Start -NoSetup -Service'
            $link.WorkingDirectory = $Project
            $link.WindowStyle = 7
            $link.Description = 'SaveZone local engine (current user, starts minimized at sign-in)'
            $link.Save()
            Write-Host 'Enabled for your next Windows sign-in, with a minimized window. No administrator rights needed.'
            Write-Host 'Use START_SaveZone.cmd if you also want to start it now. Keep this project folder in place.'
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
            Write-Host 'Start at sign-in disabled. Downloads, settings and runtime were kept.'
            Write-Host 'Use STOP_SaveZone.cmd to stop a running engine.'
        }
    }
    exit 0
} catch {
    Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host 'No administrator rights should be needed. Do not disable your antivirus.'
    exit 1
}
