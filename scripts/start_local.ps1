param(
    [switch]$WithEgo,
    [string]$EgoBinary = "C:\Users\1\AppData\Local\Citro Labs\ego lite\Application\0.6.5.39\ego-browser.exe"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
    Copy-Item ".env.example" ".env"
    Write-Host "[JAgent] Copied .env.example -> .env (please fill in your LLM/MCP API keys)" -ForegroundColor Yellow
}

$procs = @()

try {
    if ($WithEgo) {
        if (-not (Test-Path $EgoBinary)) {
            Write-Warning "ego-browser.exe not found at $EgoBinary, skipping ego-mcp"
        } else {
            Write-Host "[JAgent] Starting ego-mcp on http://127.0.0.1:8932 ..." -ForegroundColor Cyan
            $procs += Start-Process -FilePath "uv" -ArgumentList @("run", "python", "-m", "jagent.pes.adapters.ego_mcp", "--host", "127.0.0.1", "--port", "8932", "--binary", $EgoBinary) -PassThru -NoNewWindow
            Start-Sleep -Seconds 2
        }
    }

    Write-Host "[JAgent] Starting PES backend on http://127.0.0.1:8021 ..." -ForegroundColor Cyan
    $procs += Start-Process -FilePath "uv" -ArgumentList @("run", "python", "-m", "jagent.pes") -PassThru -NoNewWindow

    Write-Host "[JAgent] Starting Vite frontend on http://127.0.0.1:5273 ..." -ForegroundColor Cyan
    $procs += Start-Process -FilePath "npm" -ArgumentList @("--prefix", "ui-admin", "run", "dev") -PassThru -NoNewWindow

    Write-Host ""
    Write-Host "JAgent v1.0 is starting:" -ForegroundColor Green
    Write-Host "  Workbench : http://127.0.0.1:5273/"
    Write-Host "  PES API   : http://127.0.0.1:8021/"
    Write-Host "Press Ctrl+C to stop all processes."
    Write-Host ""

    while ($true) {
        Start-Sleep -Seconds 2
        foreach ($p in $procs) {
            if ($p.HasExited) {
                throw "Process $($p.Id) exited unexpectedly with code $($p.ExitCode)"
            }
        }
    }
} finally {
    foreach ($p in $procs) {
        if (-not $p.HasExited) {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
