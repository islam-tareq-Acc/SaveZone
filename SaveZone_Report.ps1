# Read-only diagnostics. Writes only the report beside this script.
$ErrorActionPreference = 'Continue'
$report = Join-Path $PSScriptRoot 'SaveZone-report.txt'
& {
    'SaveZone machine report - no process is stopped or setting changed'
    Get-Date -Format o
    'Windows: ' + [Environment]::OSVersion.VersionString
    'PowerShell: ' + $PSVersionTable.PSVersion.ToString()
    '--- Listener on 18743 ---'
    try {
        $listeners = @(Get-NetTCPConnection -LocalPort 18743 -State Listen -ErrorAction Stop)
        foreach ($listener in $listeners) {
            $listener | Select-Object LocalAddress, LocalPort, State, OwningProcess | Format-List
            Get-Process -Id $listener.OwningProcess -ErrorAction Continue | Select-Object Id, ProcessName, Path | Format-List
        }
    } catch { $_.Exception.Message; netstat.exe -ano -p tcp | Select-String ':18743' }
    '--- Direct IPv4 TCP connection (no proxy) ---'
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $pending = $tcp.BeginConnect('127.0.0.1', 18743, $null, $null)
        if (-not $pending.AsyncWaitHandle.WaitOne(3000)) { 'TCP TIMEOUT (not proof of an occupied port)' }
        else { $tcp.EndConnect($pending); 'TCP CONNECTED' }
    } catch { $_.Exception.ToString() } finally { $tcp.Close() }
    '--- HTTP /ping (proxy disabled) ---'
    try {
        $request = [System.Net.HttpWebRequest]::Create('http://127.0.0.1:18743/ping')
        $request.Proxy = $null
        $request.Timeout = 5000
        $response = $request.GetResponse()
        'HTTP ' + [int]$response.StatusCode
        $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
        $text = $reader.ReadToEnd()
        $text.Substring(0, [Math]::Min(2048, $text.Length))
        $reader.Close(); $response.Close()
    } catch { $_.Exception.Message }
    $data = Join-Path $env:LOCALAPPDATA 'SaveZone'
    '--- Runtime directory ---'
    $data
    foreach ($name in @('runtime.json', 'engine.alert', 'supervisor.log', 'engine.log')) {
        '--- ' + $name + ' (last 100 lines) ---'
        $path = Join-Path $data $name
        if (Test-Path -LiteralPath $path) { Get-Content -LiteralPath $path -Tail 100 -ErrorAction Continue }
        else { 'Not present' }
    }
} 2>&1 | Out-File -LiteralPath $report -Encoding utf8 -Width 220
Write-Host 'Report saved. Send this text file back:'
Write-Host $report
