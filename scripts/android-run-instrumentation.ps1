param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z0-9_]+$')][string]$TestName,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z0-9_.:-]+$')][string]$Serial,
    [ValidateRange(1, 65535)][int]$Port = 5037,
    [switch]$Media,
    [switch]$CheckProductionLaunch,
    [string]$Adb = "$env:LOCALAPPDATA/Android/Sdk/platform-tools/adb.exe"
)
$ErrorActionPreference = 'Stop'
$production = 'ru.wildlik.wileyai.mobile'
$qa = "$production.visqa"
$runner = "$qa.test/$production.StageOneInstrumentation"
$target = @('-P',"$Port",'-s',$Serial)

function Read-ProductionState([string]$Phase) {
    $vis = & $Adb @target shell dumpsys voiceinteraction
    if ($LASTEXITCODE) { throw 'Не удалось прочитать состояние VoiceInteractionService.' }
    $selected = ($vis | Where-Object { $_ -match '^\s*mComponent=' } | Select-Object -First 1)
    $selected = ([string]$selected -replace '^\s*mComponent=', '').Trim()
    $binding = ($vis | Where-Object { $_ -match '^\s*mBound=\S+ mService=' } | Select-Object -First 1)
    $services = & $Adb @target shell dumpsys activity services "$production/.HandsFreeService"
    $pidValue = (& $Adb @target shell pidof $production | Out-String).Trim()
    $result = [pscustomobject]@{
        phase = $Phase
        timestamp = (Get-Date).ToString('o')
        role = $selected
        binder = ($binding -match 'mBound=true mService=\S+' -and $binding -notmatch 'mService=null')
        handsFree = [bool]($services -match 'isForeground=true')
        processId = $pidValue
    }
    $result | ConvertTo-Json -Compress | Write-Host
    return $result
}

$inventory = & $Adb @target shell pm list instrumentation
if ($LASTEXITCODE -or ($inventory -notcontains "instrumentation:$runner (target=$qa)")) {
    throw 'Нужны отдельные APK VIS QA, собранные с -PwileyVisQa. Запуск инструментации над рабочей WileyAI запрещён этим стендом.'
}
$before = Read-ProductionState 'before'
$arguments = $target + @('shell','am','instrument','-w','-r','-e','only',$TestName)
if ($Media) { $arguments += @('-e','media','true') }
$arguments += $runner
$command = [pscustomobject]@{ executable = $Adb; arguments = $arguments }
$job = Start-Job -ArgumentList $command -ScriptBlock {
    param($Spec)
    & $Spec.executable @($Spec.arguments)
    if ($LASTEXITCODE) { throw "adb завершился с кодом $LASTEXITCODE" }
}
try {
    $during = $null
    $output = @()
    $deadline = [DateTime]::UtcNow.AddMinutes(5)
    while ($job.State -in @('NotStarted','Running') -and [DateTime]::UtcNow -lt $deadline) {
        $output += @(Receive-Job $job)
        if ($null -eq $during -and $output -match '^INSTRUMENTATION_STATUS_CODE: 1$') {
            $during = Read-ProductionState 'during'
        }
        Start-Sleep -Milliseconds 200
    }
    if ($job.State -in @('NotStarted','Running')) { throw 'Превышено время выполнения отдельного теста VIS QA.' }
    $output += @(Receive-Job $job)
    $output | Write-Output
    $after = Read-ProductionState 'after'
    if ($CheckProductionLaunch) {
        & $Adb @target shell am start -n "$production/.MainActivity" | Write-Output
        $launch = Read-ProductionState 'after_launch'
        if ($before.binder -and (!$launch.binder -or $launch.role -ne $before.role)) {
            throw 'Состояние рабочего помощника изменилось после открытия приложения.'
        }
    }
    if (($job.State -ne 'Completed') -or
        (($output -join "`n") -notmatch 'WileyAI Android: 1 tests passed') -or
        ($output -match 'INSTRUMENTATION_STATUS_CODE: -[0-9]|INSTRUMENTATION_FAILED|FAILURES!!!')) {
        throw 'Изолированный инструментальный тест не прошёл.'
    }
    if ($TestName -eq 'visLifecycle' -and $null -eq $during) {
        throw 'Отсутствует снимок рабочего помощника во время инструментации.'
    }
    foreach ($state in @($during,$after)) {
        if ($null -eq $state) { continue }
        if ($before.role -ne $state.role -or
            ($before.binder -and (!$state.binder -or $state.processId -ne $before.processId)) -or
            ($before.handsFree -and !$state.handsFree)) {
            throw "Состояние рабочего помощника изменилось в фазе $($state.phase)."
        }
    }
} finally {
    if ($job.State -in @('NotStarted','Running')) { Stop-Job $job }
    Remove-Job $job
}
