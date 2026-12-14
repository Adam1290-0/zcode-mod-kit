# Long-running safety net for leaked MCP duplicate sets.
#
# Runs as a hidden background loop: no scheduled task, no visible window, no
# console flash. Started by the ZCode zombie-cleanup module at install time
# through launch-hidden.vbs (WScript.Shell.Run with window style 0) and kept
# alive by a lock file.
#
# Launcher history, all measured on a real machine:
#   powershell -WindowStyle Hidden      -> 1 visible window, ~5s, every run
#   conhost --headless powershell       -> 0 windows, but the child died
#                                          immediately under a job-owned parent
#   wscript + launch-hidden.vbs         -> 0 windows, survives the parent
#
# Cleanup cadence is deliberately slow (30 min) - it only prunes duplicate MCP
# sets that accumulate while ZCode keeps running. The main trigger is still the
# ZCode shutdown hook.
#
# Every start and every sweep is logged so "is the daemon actually alive?" can
# be answered from disk instead of guessing from a process list.

param(
    [int]$IntervalMinutes = 30,
    [string]$LogTag = 'daemon'
)

$ErrorActionPreference = 'SilentlyContinue'

$lock = Join-Path $env:TEMP 'zcode-mcp-daemon.lock'
$script = Join-Path $PSScriptRoot 'cleanup_mcp_zombies.ps1'
$reports = Join-Path $PSScriptRoot 'reports'
if (-not (Test-Path $reports)) { New-Item -ItemType Directory -Path $reports -Force | Out-Null }
$daemonLog = Join-Path $reports 'daemon.log'

function Daemon-Log([string]$msg) {
    $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' | pid=' + $PID + ' | ' + $msg
    Add-Content -Path $daemonLog -Value $line -Encoding UTF8
}

# ---- single instance ------------------------------------------------------
# A stale lock (holder died, or the PID now belongs to something else) must not
# block a fresh daemon forever, so the holder is verified, not just read.
if (Test-Path $lock) {
    $other = Get-Content $lock -ErrorAction SilentlyContinue
    if ($other) {
        $alive = Get-Process -Id ([int]$other) -ErrorAction SilentlyContinue
        if ($alive -and $alive.ProcessName -eq 'powershell') {
            Daemon-Log ('already running as ' + $other + ', exiting')
            exit 0
        }
        Daemon-Log ('stale lock from ' + $other + ', taking over')
    }
}
Set-Content -Path $lock -Value $PID -Encoding Ascii
Daemon-Log ('start interval=' + $IntervalMinutes + 'm script=' + $script)

try {
    while ($true) {
        if (Test-Path $script) {
            Daemon-Log 'sweep begin'
            & $script -Trigger running -Tag $LogTag | Out-Null
            Daemon-Log 'sweep end'
        } else {
            Daemon-Log ('cleanup script missing: ' + $script)
        }
        Start-Sleep -Seconds ($IntervalMinutes * 60)
    }
}
finally {
    Remove-Item $lock -Force -ErrorAction SilentlyContinue
    Daemon-Log 'exit'
}
