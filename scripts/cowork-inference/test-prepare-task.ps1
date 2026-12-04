$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/diagnostics.ps1"
. "$PSScriptRoot/prepare-task.ps1"
. "$PSScriptRoot/model-picker.ps1"

$logPath = [IO.Path]::GetTempFileName()
$python = (Get-Command python -ErrorAction Stop).Source
try {
    $arguments = @('-c', 'import sys; print("{\"outcome\":\"success\"}"); print("harmless warning", file=sys.stderr)', '--json')
    $result = Invoke-CoworkPluginCommand -Executable $python -Arguments $arguments -LogPath $logPath
    if ($result.outcome -ne 'success') { throw 'Stderr warning prevented parsing successful JSON' }
    if ((Get-Content $logPath -Raw) -notmatch 'harmless warning') { throw 'Stderr missing from diagnostics' }

    foreach ($code in @(
        'import sys; print("{}"); sys.exit(1)',
        'print("{\"outcome\":\"failed\"}")',
        'print("invalid JSON")'
    )) {
        $rejected = $false
        try {
            Invoke-CoworkPluginCommand -Executable $python -Arguments @('-c', $code, '--json') -LogPath $logPath | Out-Null
        } catch { $rejected = $true }
        if (-not $rejected) { throw 'Plugin command failure was accepted' }
    }

    $pluginId = 'cowork-probe@cowork-probe-marketplace'
    foreach ($payload in @(
        '[{"id":"cowork-probe@cowork-probe-marketplace","enabled":true,"installPath":"fixture"}]',
        '{"plugins":[{"pluginId":"cowork-probe@cowork-probe-marketplace","enabled":true,"installPath":"fixture"}]}',
        '{"result":{"plugins":[{"name":"cowork-probe","marketplace":"cowork-probe-marketplace","enabled":true,"installPath":"fixture"}]}}'
    )) {
        $installedPlugins = @(Find-CoworkPlugin -Payload ($payload | ConvertFrom-Json) -PluginId $pluginId)
        if ($installedPlugins.Count -ne 1 -or $installedPlugins[0].installPath -ne 'fixture' -or -not $installedPlugins[0].enabled) {
            throw 'Could not locate plugin installation in native CLI JSON'
        }
    }
    $unrelated = '{"plugins":[{"id":"another-plugin","enabled":true}]}' | ConvertFrom-Json
    if (@(Find-CoworkPlugin -Payload $unrelated -PluginId $pluginId).Count) {
        throw 'Unrelated plugin matched the fixture'
    }
} finally {
    Remove-Item -LiteralPath $logPath
}

foreach ($case in @(
    @{ Name = 'Claude Sonnet 4.6'; Match = $true },
    @{ Name = 'Claude Sonnet 4.6 1M'; Match = $true },
    @{ Name = 'Claude Sonnet 4.60'; Match = $false },
    @{ Name = 'Claude Haiku 4.5'; Match = $false }
)) {
    if ((Test-ModelOptionLabel -Name $case.Name -Label 'Claude Sonnet 4.6') -ne $case.Match) {
        throw "Incorrect model-option match for $($case.Name)"
    }
}
$sonnet = [pscustomobject]@{ name = 'system.ai.claude-sonnet-4-6'; labelOverride = 'Claude Sonnet 4.6' }
$haiku = [pscustomobject]@{ name = 'system.ai.claude-haiku-4-5'; labelOverride = 'Claude Haiku 4.5' }
Assert-CoworkModelLabel -Models @($sonnet, $haiku) -Label 'Claude Sonnet 4.6'
Assert-CoworkModelLabel -Models @([pscustomobject]@{ name = 'custom-model' }) -Label 'custom-model'
foreach ($case in @(
    @{ Models = @($haiku) },
    @{ Models = @($sonnet, [pscustomobject]@{ name = 'other'; labelOverride = 'Claude Sonnet 4.6 1M' }) }
)) {
    $rejected = $false
    try { Assert-CoworkModelLabel -Models $case.Models -Label 'Claude Sonnet 4.6' }
    catch { $rejected = $true }
    if (-not $rejected) { throw 'Missing or ambiguous model label was accepted' }
}
