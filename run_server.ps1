# Readout PWA バックグラウンド起動スクリプト (ポート8002)
$ErrorActionPreference = "SilentlyContinue"

$baseDir = "C:\Users\Jun\Documents\Dev\Readout"
$logDir = "$baseDir\data\logs"
if (!(Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}

# AivisSpeech-Engine (ポート10101) を先にヘッドレス起動
$aivisScript = "$baseDir\run_aivisspeech.ps1"
if (Test-Path $aivisScript) {
    & $aivisScript
}

$port8002Active = Get-NetTCPConnection -State Listen -LocalPort 8002 -ErrorAction SilentlyContinue
if (!$port8002Active) {
    $pythonExe = "$baseDir\venv\Scripts\python.exe"
    $startupInfo = New-CimInstance -ClassName Win32_ProcessStartup -Property @{ ShowWindow = [uint16]0 } -ClientOnly
    $cmd = "cmd.exe /c `"set PYTHONUTF8=1&& set PYTHONIOENCODING=utf-8&& `"$pythonExe`" -m uvicorn main:app --app-dir `"$baseDir`" --host 127.0.0.1 --port 8002 >> `"$logDir\uvicorn_stdout.log`" 2>> `"$logDir\uvicorn_stderr.log`"`""
    Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine = $cmd
        CurrentDirectory = $baseDir
        ProcessStartupInformation = $startupInfo
    } | Out-Null
}
