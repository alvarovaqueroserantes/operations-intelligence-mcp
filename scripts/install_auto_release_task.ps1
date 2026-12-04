#requires -Version 7.0

param([switch]$WhatIf)

$ErrorActionPreference = 'Stop'
$taskName = 'OperationsIntelligenceCoreUpdate'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = (Get-Command python -ErrorAction Stop).Source
$script = (Resolve-Path (Join-Path $PSScriptRoot 'auto_release_core.py')).Path
$arguments = '"' + $script + '" --apply'

$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $repoRoot
$triggers = @(
    (New-ScheduledTaskTrigger -Daily -At 08:30),
    (New-ScheduledTaskTrigger -Daily -At 18:30)
)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew

if ($WhatIf) {
    [pscustomobject]@{
        task = $taskName
        frequency = 'daily at 08:30 and 18:30 local time, when this user is signed in'
        executable = $python
        argument = $arguments
        policy = 'exact successful main CI, clean fast-forward, approved core diff, backup and smoke-test rollback'
        cost = 'no paid service; the computer, Docker and GitHub CLI must be available'
    } | ConvertTo-Json -Compress
    exit 0
}

if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    throw "Task $taskName already exists; inspect it before changing the schedule."
}

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Principal $principal `
    -Settings $settings -Description 'CI-gated updates of the private loopback MCP core; security-sensitive changes require manual release.' | Out-Null
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State,TaskPath
