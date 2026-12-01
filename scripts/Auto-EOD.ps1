[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)]
    [ValidateSet('Install', 'Status', 'Remove', 'Run')]
    [string]$Action,
    [string]$Python,
    [string]$Date,
    [string]$RecoverAudit,
    [PSCredential]$Credential
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$task = 'StrategyPulse NEO Auto EOD'
$recovery = 'StrategyPulse NEO EOD Recovery'
$taskNames = @($task, $recovery)
$module = 'src.data.eod_scanner'

function Resolve-Python {
    if ($Python) {
        return (Get-Command -Name $Python -CommandType Application -ErrorAction Stop).Source
    }
    $projectPython = Join-Path $root '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $projectPython -PathType Leaf) { return $projectPython }
    return (Get-Command python.exe -CommandType Application -ErrorAction Stop).Source
}

switch ($Action) {
    'Status' {
        $registered = Get-ScheduledTask -TaskName $taskNames -ErrorAction SilentlyContinue
        if (!$registered) {
            Write-Output "$task is not registered."
            return
        }
        $registered | Select-Object TaskName, State
        foreach ($item in $registered) {
            Get-ScheduledTaskInfo -InputObject $item |
                Select-Object TaskName, LastRunTime, LastTaskResult, NextRunTime, NumberOfMissedRuns
        }
        $log = Join-Path $root '.eod\events.jsonl'
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 10 }
    }
    'Remove' {
        Get-ScheduledTask -TaskName $taskNames -ErrorAction SilentlyContinue |
            Unregister-ScheduledTask -Confirm:$false
    }
    'Run' {
        if ($RecoverAudit -and !$Date) { throw '-RecoverAudit requires -Date.' }
        $exe = Resolve-Python
        Push-Location -LiteralPath $root
        try {
            $argsForScanner = @('-X', 'utf8', '-B', '-m', $module)
            if ($Date) { $argsForScanner += @('--date', $Date) }
            if ($RecoverAudit) { $argsForScanner += @('--recover-audit', $RecoverAudit) }
            & $exe @argsForScanner
            if ($LASTEXITCODE -ne 0) { throw "EOD failed with exit code $LASTEXITCODE. Check .eod\events.jsonl." }
        } finally {
            Pop-Location
        }
    }
    'Install' {
        if (Get-ScheduledTask -TaskName $taskNames -ErrorAction SilentlyContinue) {
            throw 'EOD tasks already exist. Run Status or Remove before installing again.'
        }
        $exe = Resolve-Python
        if (!(Test-Path -LiteralPath (Join-Path $root '.env') -PathType Leaf)) {
            throw 'Missing project .env.'
        }
        & $exe -B -c 'import requests, dotenv, streamlit'
        if ($LASTEXITCODE -ne 0) { throw 'Selected Python cannot import project dependencies.' }

        if (!$Credential) {
            $current = [Security.Principal.WindowsIdentity]::GetCurrent().Name
            $Credential = Get-Credential -UserName $current -Message 'Windows account for EOD when signed out'
        }
        if (!$Credential) { throw 'Windows task credentials are required.' }

        $escape = { param($value) [Security.SecurityElement]::Escape($value) }
        $xmlUser = & $escape $Credential.UserName
        $xmlPath = & $escape $exe
        $xmlRoot = & $escape $root
        # UTC boundaries keep Vietnam wall times fixed independently of host timezone.
        $utcSlots = '08:15:00', '08:30:00', '08:45:00', '09:00:00', '09:30:00'
        $first = [DateTime]::UtcNow.ToString('yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture)
        $weekly = foreach ($slot in $utcSlots) {
@"
    <CalendarTrigger>
      <StartBoundary>${first}T${slot}Z</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <WeeksInterval>1</WeeksInterval>
        <DaysOfWeek><Monday/><Tuesday/><Wednesday/><Thursday/><Friday/></DaysOfWeek>
      </ScheduleByWeek>
    </CalendarTrigger>
"@
        }
        $recoveryTriggers = @'
    <BootTrigger><Enabled>true</Enabled><Delay>PT1M</Delay></BootTrigger>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>&lt;QueryList&gt;&lt;Query Id="0" Path="Microsoft-Windows-NetworkProfile/Operational"&gt;&lt;Select Path="Microsoft-Windows-NetworkProfile/Operational"&gt;*[System[Provider[@Name='Microsoft-Windows-NetworkProfile'] and EventID=10000]]&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;</Subscription>
      <Delay>PT1M</Delay>
    </EventTrigger>
'@
        function New-TaskXml($triggers, $mode) {
            $xmlArguments = & $escape ('-X utf8 -B -m ' + $module + ' ' + $mode)
            @"
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>StrategyPulse NEO HOSE end-of-day scan</Description></RegistrationInfo>
  <Triggers>
$triggers
  </Triggers>
  <Principals>
    <Principal id="Scanner"><UserId>$xmlUser</UserId><LogonType>Password</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT12M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Scanner">
    <Exec><Command>$xmlPath</Command><Arguments>$xmlArguments</Arguments><WorkingDirectory>$xmlRoot</WorkingDirectory></Exec>
  </Actions>
</Task>
"@
        }
        $scheduledXml = New-TaskXml ($weekly -join [Environment]::NewLine) '--scheduled'
        $recoveryXml = New-TaskXml $recoveryTriggers '--resume'
        $password = $Credential.GetNetworkCredential().Password
        Register-ScheduledTask -TaskName $task -Xml $scheduledXml -User $Credential.UserName `
            -Password $password | Out-Null
        try {
            Register-ScheduledTask -TaskName $recovery -Xml $recoveryXml -User $Credential.UserName `
                -Password $password | Out-Null
        } catch {
            Unregister-ScheduledTask -TaskName $task -Confirm:$false
            throw
        }
        Get-ScheduledTask -TaskName $taskNames | Select-Object TaskName, State
    }
}
