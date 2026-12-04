#requires -Version 7.0

param([switch]$WhatIf)

$ErrorActionPreference = 'Stop'
$taskName = 'OperationsIntelligencePublicRefresh'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$docker = (Get-Command docker -ErrorAction Stop).Source

$action = New-ScheduledTaskAction -Execute $docker -Argument 'exec operations-intelligence-core python -m operations_brain.public_refresh --plan /app/data/public_refresh_plan.json --apply --max-queries 1' -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -Daily -At 07:15
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew

if ($WhatIf) {
    [pscustomobject]@{
        task = $taskName
        frequency = 'daily at 07:15 local time, when this user is signed in'
        executable = $docker
        container = 'operations-intelligence-core (released image, not the mutable repository)'
        cost = 'no paid service; the computer and Docker must be running'
    } | ConvertTo-Json -Compress
    exit 0
}

if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    throw "Task $taskName already exists; inspect it before changing the schedule."
}

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description 'Refresh only approved public registry queries into the review queue; never auto-promote.' | Out-Null
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State,TaskPath
