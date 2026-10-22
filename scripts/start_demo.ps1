$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $taskRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    py -3.13 -m venv .venv
    & $taskPython -m pip install -r requirements.txt
}
if (-not (Test-Path -LiteralPath 'runtime\llama.cpp\llama-server.exe')) {
    & $taskPython scripts\download_runtime.py
}
if (-not (Test-Path -LiteralPath 'storage\orders.db')) { & $taskPython -m agent_app seed }
New-Item -ItemType Directory -Path reports -Force | Out-Null
$taskProcesses = @{}
try { $null = Invoke-RestMethod 'http://127.0.0.1:8092/health' -TimeoutSec 2 }
catch {
    $taskServer = Start-Process -FilePath (Join-Path $taskRoot 'runtime\llama.cpp\llama-server.exe') -ArgumentList '-m runtime/qwen2.5-1.5b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 8092 -c 4096 -t 4 --parallel 1 --alias qwen2.5-1.5b-instruct --jinja' -WorkingDirectory $taskRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $taskRoot 'reports\llama-server.stdout.log') -RedirectStandardError (Join-Path $taskRoot 'reports\llama-server.stderr.log') -PassThru
    $taskProcesses.model = $taskServer.Id
    for ($taskAttempt=0; $taskAttempt -lt 30; $taskAttempt++) {
        try { $null=Invoke-RestMethod 'http://127.0.0.1:8092/health' -TimeoutSec 1; break }
        catch { Start-Sleep -Milliseconds 500 }
    }
}
try { $null = Invoke-RestMethod 'http://127.0.0.1:8093/health' -TimeoutSec 2 }
catch {
    $taskApi = Start-Process -FilePath $taskPython -ArgumentList '-m agent_app serve --port 8093' -WorkingDirectory $taskRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $taskRoot 'reports\agent-server.stdout.log') -RedirectStandardError (Join-Path $taskRoot 'reports\agent-server.stderr.log') -PassThru
    $taskProcesses.api = $taskApi.Id
}
$taskProcesses | ConvertTo-Json | Set-Content -LiteralPath 'reports\server.pid' -Encoding UTF8
Write-Output 'Open http://127.0.0.1:8093/ to use the real local LLM analytics demo.'
