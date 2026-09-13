# Register the lightweight background power query as a Windows scheduled task.
#   1) runs 1 minute after logon  (auto-start on boot)
#   2) repeats every 2 hours, indefinitely
# Safe to re-run: the task is replaced, not duplicated.

$ErrorActionPreference = 'Stop'
$TaskName = 'CyberPower_AutoQuery'
$ScriptDir = $PSScriptRoot
$Target = Join-Path $ScriptDir 'auto_query.py'

Write-Host '========================================'
Write-Host '  Install CyberPower background query'
Write-Host '========================================'
Write-Host ''

if (-not (Test-Path $Target)) {
    Write-Host "[FAIL] auto_query.py not found in: $ScriptDir"
    exit 1
}

# ---- 1. resolve pythonw.exe (no console window) ----
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) {
    Write-Host '[FAIL] python not found in PATH. Install Python first.'
    exit 1
}
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }
Write-Host "[OK] python   : $py"
Write-Host "[OK] pythonw  : $pyw"

& $py -c "import requests" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host '[FAIL] missing dependency: requests. Run: pip install requests'
    exit 1
}
Write-Host '[OK] dependency requests available'

# ---- 2. remove the broken legacy tasks (pointed at a deleted folder) ----
$legacyLeft = @()
foreach ($legacy in @('CyberPower_AM', 'CyberPower_PM')) {
    $existing = Get-ScheduledTask -TaskName $legacy -ErrorAction SilentlyContinue
    if ($existing) {
        $oldScript = ($existing.Actions | Select-Object -First 1).Arguments
        try {
            Unregister-ScheduledTask -TaskName $legacy -Confirm:$false -ErrorAction Stop
            Write-Host "[OK] removed legacy task $legacy (was: $oldScript)"
        } catch {
            $legacyLeft += $legacy
            Write-Host "[SKIP] cannot remove legacy task $legacy - needs an elevated run"
        }
    }
}

# ---- 3. register the new task ----
$Action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$Target`"" -WorkingDirectory $ScriptDir

# start on the next even hour so the 2-hour cadence stays predictable
$now = Get-Date
$start = $now.Date.AddHours($now.Hour + 1).AddMinutes(0)
if ($start.Hour % 2 -ne 0) { $start = $start.AddHours(1) }

$T1 = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$T1.Delay = 'PT1M'
$T2 = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Hours 2)

$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
$Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $T1, $T2 `
    -Settings $Settings -Principal $Principal `
    -Description 'Fetch dorm power balance every 2 hours and store it for the analyzer GUI.' `
    -Force | Out-Null
Write-Host "[OK] registered task: $TaskName"

# ---- 4. verify ----
$task = Get-ScheduledTask -TaskName $TaskName
Write-Host ''
Write-Host '--- triggers ---'
foreach ($t in $task.Triggers) {
    if ($t.Repetition -and $t.Repetition.Interval) {
        $dur = if ($t.Repetition.Duration) { $t.Repetition.Duration } else { 'indefinitely' }
        Write-Host ("  repeat every {0}, for {1}" -f $t.Repetition.Interval, $dur)
    } else {
        Write-Host ("  at logon (delay {0})" -f $t.Delay)
    }
}
Write-Host ''
Write-Host '--- action ---'
$task.Actions | ForEach-Object { Write-Host ("  $($_.Execute) $($_.Arguments)") }
Write-Host ''
Write-Host 'Done. The query also runs right after each logon.'
if ($legacyLeft.Count -gt 0) {
    Write-Host ''
    Write-Host 'NOTE: the 2 leftover legacy tasks (CyberPower_AM / CyberPower_PM) point at a'
    Write-Host '      deleted folder and were created elevated, so they cannot be removed here.'
    Write-Host '      They are harmless. To delete them, re-run the installer .bat as Administrator.'
}
