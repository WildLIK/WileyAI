# Real NSIS install/upgrade/uninstall on a disposable GitHub-hosted Windows VM.
param([ValidateRange(1, 60)][int]$Pairs = 30)
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or !$env:RUNNER_TEMP) {
    throw 'This installer test is only for a disposable GitHub-hosted Windows VM.'
}

$root = Join-Path $env:RUNNER_TEMP 'wileyai-installed-mcp'
$install = Join-Path $root 'Установка Уайли'
$application = Join-Path $install 'WileyAI.exe'
$probe = 'scripts/probe-installed-mcp.mjs'
$python = '.venv/Scripts/python.exe'
$version = (Get-Content 'release-version.json' -Raw | ConvertFrom-Json).version
$candidate = (Resolve-Path -LiteralPath "local/releases/WileyAI-Setup-$version-x64.exe").Path
$previousFile = 'WileyAI-Setup-0.14.60-x64.exe'
$prior = Join-Path $root $previousFile
$manifest = Join-Path $root 'wiley-update-v2.json'
$baseLink = 'https://github.com/WildLIK/WileyAI/releases/download/v0.14.60'
if (Test-Path -LiteralPath $root) { throw 'Expected a fresh installation test directory.' }
New-Item -ItemType Directory -Path $root | Out-Null

function Assert-Exit([string]$Action) {
    if ($LASTEXITCODE -ne 0) { throw "$Action failed ($LASTEXITCODE)" }
}

function Invoke-NsisInstall([string]$Executable) {
    # NSIS requires /D= as the final unquoted argument, including in Unicode paths.
    $process = Start-Process -FilePath $Executable -ArgumentList "/S /D=$install" -WindowStyle Hidden -PassThru
    try {
        if (!$process.WaitForExit(180000) -or $process.ExitCode -ne 0 -or !(Test-Path -LiteralPath $application)) {
            throw 'NSIS did not complete successfully.'
        }
    } finally { $process.Dispose() }
}

function Invoke-NsisUninstall {
    $uninstaller = Join-Path $install 'Uninstall WileyAI.exe'
    if (Test-Path -LiteralPath $uninstaller) {
        Start-Process -FilePath $uninstaller -ArgumentList '/S' -Wait -WindowStyle Hidden
    }
    if (Test-Path -LiteralPath $application) { throw 'Application or installer process retained its executable.' }
    $remaining = Get-CimInstance Win32_Process | Where-Object {
        $_.ExecutablePath -and $_.ExecutablePath.StartsWith($install + '\', [StringComparison]::OrdinalIgnoreCase)
    }
    if ($remaining) { throw 'A process from the test installation survived uninstall.' }
}

# The old release is independently authenticated with the existing source trust
# pin. The new installer comes from this workflow job and its exact source SHA.
Invoke-WebRequest "$baseLink/$previousFile" -OutFile $prior -TimeoutSec 120 -MaximumRetryCount 2
Invoke-WebRequest "$baseLink/wiley-update-v2.json" -OutFile $manifest -TimeoutSec 40 -MaximumRetryCount 2
& $python scripts/verify-release-download.py --tag v0.14.60 --manifest $manifest $prior
Assert-Exit 'Baseline signed manifest'
try {
    Invoke-NsisInstall $candidate
    node $probe $application $root clean
    Assert-Exit 'Clean installation and packaged Core'
} finally {
    Invoke-NsisUninstall
}
Invoke-NsisInstall $prior
node $probe $application $root seed
Assert-Exit 'Initial fixture in real baseline installation'

try {
    Invoke-NsisInstall $candidate
    & $python -c "import runpy,sys; from pathlib import Path; print('Checked installed files:',runpy.run_path('scripts/audit-release-assets.py')['windows_assets'](Path(sys.argv[1])))" $install
    Assert-Exit 'Installed worker checksum, notices and asset inventory'
    node $probe $application $root probe $Pairs
    Assert-Exit 'Installed research, fallback, restart, and paired measurements'
} finally {
    Invoke-NsisUninstall
    if (!(Test-Path -LiteralPath (Join-Path $root 'Стенд Уайли'))) {
        throw 'Uninstall unexpectedly removed the isolated data directory.'
    }
}
Write-Output 'Uninstalled the test application and found no remaining process from its directory.'
