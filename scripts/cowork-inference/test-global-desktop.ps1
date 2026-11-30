param([Parameter(Mandatory)][string]$OutputDirectory)

# Provisions this commit with the real Intune script as SYSTEM, then runs Cowork inference as the
# signed-in user against the machine-wide Desktop policy only.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'Run on a disposable GitHub Actions runner' }
foreach ($name in 'UG_E2E_WORKSPACE', 'UG_E2E_CLIENT_ID', 'UG_E2E_CLIENT_SECRET', 'UG_E2E_REF') {
    if (-not [Environment]::GetEnvironmentVariable($name)) { throw "$name is required" }
}
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
. "$PSScriptRoot/diagnostics.ps1"

$workspace = $env:UG_E2E_WORKSPACE.TrimEnd('/')
$clientSecret = $env:UG_E2E_CLIENT_SECRET
$secrets = [Collections.Generic.List[string]]::new()
$secrets.Add($clientSecret)
function Protect-Text([string]$Text) {
    foreach ($secret in $secrets) { if ($secret) { $Text = $Text.Replace($secret, '[REDACTED]') } }
    return (Protect-DiagnosticText $Text).Replace($workspace, '[WORKSPACE]')
}

$prefix = Join-Path $env:ProgramW6432 'UnityGateway'
$policyKey = 'SOFTWARE\Policies\Claude'
$hive = [Microsoft.Win32.RegistryKey]::OpenBaseKey(
    [Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
function Read-Policy {
    $values = @{}
    $key = $hive.OpenSubKey($policyKey)
    if ($key) {
        try { foreach ($name in $key.GetValueNames()) { $values[$name] = $key.GetValue($name) } }
        finally { $key.Dispose() }
    }
    return $values
}
function Get-Token([string]$Scope) {
    $basic = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(
        "$($env:UG_E2E_CLIENT_ID):$clientSecret"))
    $response = Invoke-RestMethod -UseBasicParsing -Method Post -Uri "$workspace/oidc/v1/token" `
        -Headers @{ Authorization = "Basic $basic" } -ContentType 'application/x-www-form-urlencoded' `
        -Body @{ grant_type = 'client_credentials'; scope = $Scope }
    if (-not $response.access_token) { throw 'No access token returned' }
    $secrets.Add($response.access_token)
    return $response
}

$report = [ordered]@{ passed = $false }
$taskName = "ug-e2e-provision-$([Guid]::NewGuid().ToString('N'))"
$taskRoot = Join-Path $env:ProgramData $taskName
try {
    if ((Read-Policy).Count) { throw 'Existing Claude Desktop machine policy' }
    if (Test-Path -LiteralPath $prefix) { throw "Existing shared installation: $prefix" }

    # Intune runs provisioning as SYSTEM, which decides the ACLs of uv's cache and installed files.
    New-Item -ItemType Directory -Path $taskRoot | Out-Null
    & "$env:SystemRoot\System32\icacls.exe" $taskRoot /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not protect the provisioning task folder' }
    @{ workspace = $workspace; clientId = $env:UG_E2E_CLIENT_ID; clientSecret = $clientSecret } |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $taskRoot 'input.json')
    $provision = (Resolve-Path "$PSScriptRoot/../mdm/windows-provision.ps1").Path
    $log = Join-Path $taskRoot 'provision.log'
    $exit = Join-Path $taskRoot 'exit.txt'
    @"
`$ErrorActionPreference = 'Stop'
`$in = Get-Content -Raw -LiteralPath '$taskRoot\input.json' | ConvertFrom-Json
Remove-Item -LiteralPath '$taskRoot\input.json'
`$code = 1
try {
  & '$provision' -Workspace `$in.workspace -ClientId `$in.clientId -ClientSecret `$in.clientSecret -UgRef '$($env:UG_E2E_REF)' *>> '$log'
  `$code = 0
} catch { (`$_ | Out-String) | Add-Content -LiteralPath '$log' }
Set-Content -LiteralPath '$exit' -Value `$code
"@ | Set-Content -LiteralPath (Join-Path $taskRoot 'run.ps1')
    $action = New-ScheduledTaskAction -Execute (Join-Path $PSHOME 'pwsh.exe') `
        -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$taskRoot\run.ps1`""
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 35)
    Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Settings $settings | Out-Null
    Start-ScheduledTask -TaskName $taskName
    $deadline = [DateTime]::UtcNow.AddMinutes(35)
    while (-not (Test-Path -LiteralPath $exit)) {
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Provisioning as SYSTEM timed out' }
        Start-Sleep -Seconds 5
    }
    $provisionLog = if (Test-Path -LiteralPath $log) { Get-Content -Raw -LiteralPath $log } else { '' }
    Protect-Text $provisionLog | Set-Content -LiteralPath (Join-Path $OutputDirectory 'provision.log')
    if ((Get-Content -LiteralPath $exit).Trim() -ne '0') { throw 'Provisioning as SYSTEM failed; see provision.log' }
    $report.provisionedAsSystem = $true
    $report.desktopWarning = [bool]($provisionLog -match 'Could not configure Claude Desktop')

    $python = Join-Path $prefix 'tools\unity-gateway\Scripts\python.exe'
    $report.ugPackageLinkCount = [int](& $python -I -c 'import os, ucode.agents.desktop.mdm as m; print(os.stat(m.__file__).st_nlink)')

    $policy = Read-Policy
    $report.policyNames = @($policy.Keys | Sort-Object)
    if ($policy.inferenceProvider -ne 'gateway') { throw 'Provisioning did not publish the Desktop gateway policy' }
    $runtime = Join-Path $prefix 'claude-desktop-mdm\runtime.py'
    if (-not (Test-Path -LiteralPath $runtime)) { throw 'Desktop runtime launcher is missing' }
    $plugin = Join-Path $env:ProgramW6432 'Claude\org-plugins\ug\.claude-plugin\plugin.json'
    $report.organizationPlugin = Test-Path -LiteralPath $plugin
    $report.desktopPublished = $true

    # A token in the user's own Databricks CLI cache stands in for their first browser sign-in.
    $helperArgs = @($policy.inferenceCredentialHelperArgs | ConvertFrom-Json)
    $userProfile = $helperArgs[$helperArgs.IndexOf('--profile') + 1]
    $report.userProfile = $userProfile
    $token = Get-Token 'ai-gateway unity-catalog'
    # The CLI otherwise keeps tokens in Windows Credential Manager and ignores the file cache.
    @('[__settings__]', 'auth_storage = plaintext', '', "[$userProfile]", "host = $workspace", 'auth_type = databricks-cli') |
        Add-Content -LiteralPath (Join-Path $env:USERPROFILE '.databrickscfg')
    $entry = [ordered]@{
        access_token = $token.access_token
        token_type = 'Bearer'
        refresh_token = ''
        expiry = [DateTime]::UtcNow.AddSeconds([int]$token.expires_in - 120).ToString('o')
        expires_in = [int]$token.expires_in
    }
    $cacheDir = Join-Path $env:USERPROFILE '.databricks'
    New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null
    @{ version = 1; tokens = @{ $userProfile = $entry; $workspace = $entry } } | ConvertTo-Json -Depth 5 |
        Set-Content -LiteralPath (Join-Path $cacheDir 'token-cache.json')

    # The exact command Desktop runs, as this user, before involving the UI.
    $helper = $policy.inferenceCredentialHelper
    $helperOutput = & $helper @helperArgs 2>&1 | Out-String
    $report.helperExitCode = $LASTEXITCODE
    $report.helperReturnedToken = $helperOutput.Contains($token.access_token)
    if (-not $report.helperReturnedToken) {
        $cli = Join-Path $prefix 'bin\databricks.exe'
        $cliOutput = & $cli auth token --host $workspace --profile $userProfile --output json 2>&1 | Out-String
        Protect-Text $cliOutput | Set-Content -LiteralPath (Join-Path $OutputDirectory 'cli-token-error.txt')
        Protect-Text $helperOutput | Set-Content -LiteralPath (Join-Path $OutputDirectory 'helper-error.txt')
        throw 'Desktop credential helper did not return the user token'
    }

    $models = @($policy.inferenceModels | ConvertFrom-Json)
    $target = @($models | Where-Object { $_.name -match 'haiku' }) + @($models) | Select-Object -First 1
    if (-not $target) { throw 'The Desktop policy lists no models' }
    $label = if ($target.labelOverride) { $target.labelOverride } else { $target.name }
    @{ targetModel = $target.name; targetModelLabel = $label } | ConvertTo-Json |
        Set-Content -LiteralPath (Join-Path $OutputDirectory 'configuration.json')
    $report.targetModel = $target.name

    & (Join-Path $PSHOME 'pwsh.exe') -NoProfile -STA -File "$PSScriptRoot/test-inference.ps1" -OutputDirectory $OutputDirectory
    $report.inferenceExitCode = $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { throw 'Cowork inference through the machine-wide policy failed; see native-launch.json' }
    $report.passed = $true
} catch {
    $report.error = Protect-Text $_.Exception.Message
} finally {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force -LiteralPath $taskRoot -ErrorAction SilentlyContinue
    $hive.Dispose()
    Protect-Text ($report | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath (Join-Path $OutputDirectory 'result.json')
}
Get-Content -LiteralPath (Join-Path $OutputDirectory 'result.json')
if (-not $report.passed) { throw 'Windows Desktop global E2E failed; see result.json' }
