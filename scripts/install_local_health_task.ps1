#requires -Version 7.0

param([switch]$WhatIf)

$ErrorActionPreference = 'Stop'
$taskName = 'OperationsIntelligenceLocalHealth'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = (Get-Command python -ErrorAction Stop).Source
$script = (Resolve-Path (Join-Path $PSScriptRoot 'local_health_report.py')).Path
$arguments = '"' + $script + '"'

if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    throw "Task $taskName already exists; inspect it before changing the schedule."
}

$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Days 3650)
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $repoRoot
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 3) -MultipleInstances IgnoreNew

if ($WhatIf) {
    [pscustomobject]@{
        task = $taskName
        frequency = 'every 30 minutes while this user is signed in'
        output = 'work/local-health-report.json'
        behavior = 'read-only probes; aggregate storage only; no cleanup or external notifications'
        cost = 'no paid service; uses the existing local core, gateway and task scheduler'
    } | ConvertTo-Json -Compress
    exit 0
}

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description 'Read-only health and retention report for the private Operations Intelligence pilot.' | Out-Null
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State,TaskPath
