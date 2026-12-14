# Long-running safety net for leaked MCP duplicate sets.
#
# Runs as a hidden background loop: no scheduled task, no visible window, no
# console flash. Started by the ZCode zombie-cleanup module at install time and
# kept alive by a lightweight lock file.
#
# Why not a scheduled task: `powershell -WindowStyle Hidden` still creates the
# console window before applying the style, so a Task Scheduler entry flashes a
# window every interval (measured: 1 visible window, ~5s). Running through
# `conhost.exe --headless` was verified at 0 visible windows, and a resident
# loop removes the Task Scheduler trace entirely.
#
# Cleanup cadence is deliberately slow (30 min) - it only prunes duplicate MCP
# sets that accumulate while ZCode keeps running. The main trigger is still the
# ZCode shutdown hook.

param(
    [int]$IntervalMinutes = 30,
    [string]$LogTag = 'daemon'
)

$ErrorActionPreference = 'SilentlyContinue'

$lock = Join-Path $env:TEMP 'zcode-mcp-daemon.lock'
$script = Join-Path $PSScriptRoot 'cleanup_mcp_zombies.ps1'

# ---- single instance ------------------------------------------------------
if (Test-Path $lock) {
    $other = Get-Content $lock -ErrorAction SilentlyContinue
    if ($other) {
        $alive = Get-Process -Id ([int]$other) -ErrorAction SilentlyContinue
        if ($alive -and $alive.ProcessName -eq 'powershell') {
            exit 0
        }
    }
}
Set-Content -Path $lock -Value $PID -Encoding Ascii

try {
    while ($true) {
        if (Test-Path $script) {
            & $script -Trigger running -Tag $LogTag | Out-Null
        }
        Start-Sleep -Seconds ($IntervalMinutes * 60)
    }
}
finally {
    Remove-Item $lock -Force -ErrorAction SilentlyContinue
}
