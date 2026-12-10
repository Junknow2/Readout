# AivisSpeech-Engine ヘッドレス常駐起動スクリプト (ポート10101)
$ErrorActionPreference = "SilentlyContinue"

$baseDir = "C:\Users\Jun\Documents\Dev\Readout"
$logDir = "$baseDir\data\logs"
if (!(Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}

$port10101Active = Get-NetTCPConnection -State Listen -LocalPort 10101 -ErrorAction SilentlyContinue
if (!$port10101Active) {
    $engineDir = "C:\Program Files\AivisSpeech\AivisSpeech-Engine"
    $engineExe = "$engineDir\run.exe"
    if (Test-Path $engineExe) {
        $startupInfo = New-CimInstance -ClassName Win32_ProcessStartup -Property @{ ShowWindow = [uint16]0 } -ClientOnly
        $cmd = "cmd.exe /c `"`"$engineExe`" --host 127.0.0.1 --port 10101 --no-use_gpu --cpu_num_threads 2 --disable_sentry >> `"$logDir\aivisspeech_stdout.log`" 2>> `"$logDir\aivisspeech_stderr.log`"`""
        Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
            CommandLine = $cmd
            CurrentDirectory = $engineDir
            ProcessStartupInformation = $startupInfo
        } | Out-Null
    }
}
