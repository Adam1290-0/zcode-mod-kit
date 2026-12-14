# Cleanup surplus/leaked MCP node processes spawned by ZCode.
#
# Why the old rule never fired
# ---------------------------
# The previous version walked the parent chain and skipped any process that had
# a live ZCode.exe ancestor. ZCode is multi-process, so EVERY MCP process always
# has one - the rule could never match, and the log shows orphans=0 on every
# single run since it was written.
#
# The real leak
# -------------
# MCP servers are per-session children of one app-server. When a session is
# resumed/rebuilt, ZCode spawns a fresh set (filesystem/memory/github/sequential
# plus wigolo) but the previous set stays alive under the same parent. Measured
# on 2026-11-25: 15 MCP node processes, i.e. three full duplicate sets, all
# hanging off the same app-server.
#
# Detection therefore compares SIBLINGS: group MCP processes by (kind, owning
# app-server) and keep only the newest N per group. Everything older in the same
# group is a leftover from a superseded session.
#
# Triggers
# --------
#   -Trigger exit      ZCode is quitting: the whole tree is going away, so only
#                      reap processes whose app-server is already gone.
#   -Trigger running   ZCode keeps running: prune superseded duplicate sets.
#
# Window behaviour
# ----------------
# This script must never be launched with `powershell -WindowStyle Hidden` -
# that switch is applied after the console window is created, so it flashes.
# Launch it through `conhost.exe --headless` (verified 0 visible windows) or
# straight from the Node shutdown hook.

param(
    [switch]$DryRun,
    [string]$Tag = 'manual',
    [ValidateSet('exit', 'running', 'manual')]
    [string]$Trigger = 'manual',
    [int]$KeepPerKind = 1
)

function Log-Line {
    param([int]$Orphans, [int]$Killed, [bool]$Dry, $Candidates, [string]$Who, [string]$Mode)
    $mode = if ($Dry) { "dryrun" } else { "clean" }
    $pids = "none"
    if ($Candidates) {
        $pids = ($Candidates | ForEach-Object { $_.ProcessId }) -join ","
    }
    $line = "{0} | mode={1} trigger={2} orphans={3} killed={4} pids={5} tag={6}" -f `
        (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $mode, $Mode, $Orphans, $Killed, $pids, $Who
    $reportsDir = Join-Path $PSScriptRoot "reports"
    if (-not (Test-Path $reportsDir)) { New-Item -ItemType Directory -Path $reportsDir | Out-Null }
    $logFile = Join-Path $reportsDir "mcp-cleanup.log"
    Add-Content -Path $logFile -Value $line -Encoding Ascii
}

$ErrorActionPreference = 'SilentlyContinue'
$killed = 0
$candidates = @()

# Only ZCode's own MCP servers - a stray node process from another app is not
# ours to kill.
$kinds = [ordered]@{
    'wigolo-patched'             = 'wigolo'
    'server-filesystem'          = 'fs'
    'server-memory'              = 'mem'
    'server-github'              = 'github'
    'server-sequential-thinking' = 'seq'
    'acct.cjs'                   = 'acct'
}

$all = @{}
foreach ($p in (Get-CimInstance Win32_Process)) { $all[[int]$p.ProcessId] = $p }

function Get-Kind {
    param($CommandLine)
    foreach ($pat in $kinds.Keys) {
        if ($CommandLine -match [regex]::Escape($pat)) { return $kinds[$pat] }
    }
    return $null
}

# Walk up to the nearest app-server so processes from different ZCode instances
# are grouped separately (different instances are not duplicates of each other).
function Get-OwnerId {
    param([int]$ProcessId, $Table)
    $cur = $ProcessId
    for ($i = 0; $i -lt 8; $i++) {
        $n = $Table[$cur]
        if (-not $n) { return 0 }
        if ($n.CommandLine -and $n.CommandLine -match 'app-server') { return [int]$cur }
        $nx = [int]$n.ParentProcessId
        if ($nx -le 0) { return 0 }
        $cur = $nx
    }
    return 0
}

# Collect ZCode MCP processes with kind + owner + start time.
$mcp = @()
foreach ($proc in $all.Values) {
    if ($proc.Name -ne 'node.exe') { continue }
    $cmd = $proc.CommandLine
    if (-not $cmd) { continue }
    $kind = Get-Kind -CommandLine $cmd
    if (-not $kind) { continue }
    $mcp += [pscustomobject]@{
        ProcessId  = [int]$proc.ProcessId
        Kind       = $kind
        Owner      = (Get-OwnerId -ProcessId ([int]$proc.ProcessId) -Table $all)
        Started    = $proc.CreationDate
        CommandLine = $cmd
        HasParent  = [bool]$all[[int]$proc.ParentProcessId]
    }
}

if ($Trigger -eq 'exit') {
    # ZCode is going down. Anything whose app-server already vanished is a
    # leftover; anything still attached will be killed by ZCode itself.
    $candidates = @($mcp | Where-Object { $_.Owner -eq 0 })
} else {
    # ZCode still running: within each (kind, owner) group keep the newest
    # KeepPerKind instances and mark the rest as superseded duplicates.
    $candidates = @()
    foreach ($grp in ($mcp | Group-Object -Property Kind, Owner)) {
        $ordered = $grp.Group | Sort-Object Started -Descending
        $candidates += @($ordered | Select-Object -Skip $KeepPerKind)
    }
}

if ($candidates.Count -eq 0) {
    Write-Host ("No surplus MCP processes found (trigger={0}, scanned={1})." -f $Trigger, $mcp.Count)
    Log-Line 0 0 $DryRun $null $Tag $Trigger
    exit 0
}

foreach ($p in $candidates) {
    $cmd = $p.CommandLine
    if ($cmd.Length -gt 100) { $cmd = $cmd.Substring(0, 100) + "..." }
    if ($DryRun) {
        Write-Host ("[DRY-RUN] surplus {0} PID {1} owner={2} started={3}: {4}" -f `
            $p.Kind, $p.ProcessId, $p.Owner, $p.Started, $cmd)
    } else {
        Write-Host ("Killing surplus {0} PID {1} (owner={2})" -f $p.Kind, $p.ProcessId, $p.Owner)
        Stop-Process -Id $p.ProcessId -Force
        $killed++
    }
}

if (-not $DryRun) {
    Write-Host ("Done. Killed {0} surplus MCP process(es)." -f $killed)
} else {
    Write-Host ("Dry-run: {0} process(es) would be killed." -f $candidates.Count)
}
Log-Line $candidates.Count $killed $DryRun $candidates $Tag $Trigger
