$ErrorActionPreference = 'Stop'
if (-not ('System.Windows.Automation.ElementNotAvailableException' -as [type])) {
    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    } else {
        Add-Type 'namespace System.Windows.Automation { public class ElementNotAvailableException : System.Exception {} }'
    }
}
if (-not ('System.Windows.Automation.ElementNotAvailableException' -as [type])) {
    throw 'UI Automation element exception type is unavailable'
}
$diagnosticsSource = Get-Content -LiteralPath "$PSScriptRoot/diagnostics.ps1" -Raw
$taskSource = Get-Content -LiteralPath "$PSScriptRoot/test-task.ps1" -Raw
if (($diagnosticsSource + $taskSource) -match '\[Windows\.Automation\.ElementNotAvailableException\]') {
    throw 'UI Automation exception catches must use the fully qualified type'
}
$readyIndex = $taskSource.IndexOf('Wait-CoworkVmReady -Deadline $deadline')
$approvalIndex = $taskSource.IndexOf('Invoke-Control $allow')
if ($readyIndex -lt 0 -or $approvalIndex -le $readyIndex) {
    throw 'Tool permission must follow the VM readiness wait'
}
. "$PSScriptRoot/diagnostics.ps1"
if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
    if (-not ('CoworkForegroundWindow' -as [type])) {
        throw 'The foreground helper must be compiled before the first UI observation'
    }
    Add-Type -AssemblyName System.Windows.Forms, UIAutomationClient, UIAutomationTypes
    $activationPath = [IO.Path]::GetTempFileName()
    $form = [Windows.Forms.Form]::new()
    $button = [Windows.Forms.Button]::new()
    $button.Text = 'private-prompt-not-for-artifacts'
    $form.Controls.Add($button)
    try {
        $form.Show()
        [Windows.Forms.Application]::DoEvents()
        $control = [Windows.Automation.AutomationElement]::FromHandle($button.Handle)
        try {
            Save-CoworkFolderActivation -OutputPath $activationPath -Phase button-before -Control $control
            throw [InvalidOperationException]::new('controlled native test failure')
        } catch [InvalidOperationException] {
            if ($_.Exception.Message -ne 'controlled native test failure') { throw }
        } finally {
            Save-CoworkFolderActivation -OutputPath $activationPath -Phase button-after -Control $control
        }
        $records = @(Get-Content -LiteralPath $activationPath | Where-Object { $_ } | ForEach-Object { $_ | ConvertFrom-Json })
        if ($records.Count -ne 2 -or $records[0].phase -ne 'button-before' -or $records[1].phase -ne 'button-after' -or
            $records[0].controlProcess -ne $PID -or $records[0].controlType -ne 'ControlType.Button' -or
            $records[0].patterns -notcontains 'InvokePatternIdentifiers.Pattern' -or -not $records[0].at) {
            throw 'Native folder activation metadata must survive a controlled failure'
        }
        $allowed = @('at', 'phase', 'runId', 'runAttempt', 'job', 'commit', 'eventCommit', 'foregroundHandle', 'foregroundProcess',
            'controlProcess', 'controlType', 'enabled', 'offscreen', 'focused', 'patterns', 'controlReadError')
        if (@($records | ForEach-Object { $_.PSObject.Properties.Name } | Where-Object { $_ -notin $allowed }).Count -or
            (Get-Content -LiteralPath $activationPath -Raw).Contains($button.Text)) {
            throw 'Folder activation evidence must contain only bounded metadata, never control text'
        }
        Save-CoworkFolderActivation -OutputPath $activationPath -Phase choice-before -Control $null
        $partial = Get-Content -LiteralPath $activationPath -Tail 1 | ConvertFrom-Json
        if (-not $partial.controlReadError -or $null -eq $partial.foregroundHandle) {
            throw 'Unavailable controls must retain foreground observations and an explicit read error'
        }
        $captureOutput = @(& {
            $ErrorActionPreference = 'Continue'
            Save-CoworkFolderActivation -OutputPath (Join-Path $activationPath 'missing.jsonl') -Phase button-before -Control $control
        } 2>&1 3>&1)
        if ($captureOutput.Count -ne 1 -or $captureOutput[0] -isnot [System.Management.Automation.WarningRecord] -or
            $captureOutput[0].Message -notlike 'Folder activation capture failed:*' -or
            $captureOutput[0].Message.Contains($activationPath)) {
            throw 'Artifact write failures must emit only a metadata warning, independent of caller error preferences'
        }
        $identityPath = [IO.Path]::GetTempFileName()
        try {
            $powershell = (Get-Process -Id $PID).Path
            & $powershell -NoProfile -NonInteractive -Command {
                param($Diagnostics, $Output)
                $ErrorActionPreference = 'Stop'
                $env:GITHUB_SHA = 'different-event-revision'
                . $Diagnostics
                Save-CoworkFolderActivation -OutputPath $Output -Phase button-before -Control $null
            } "$PSScriptRoot/diagnostics.ps1" $identityPath
            if ($LASTEXITCODE -ne 0) { throw 'Checkout identity child check failed' }
            $identity = Get-Content -LiteralPath $identityPath | ConvertFrom-Json
            $git = (Get-Command git -CommandType Application -ErrorAction Stop).Source
            $expectedCommit = & $git -C $PSScriptRoot rev-parse HEAD
            if ($LASTEXITCODE -ne 0 -or $identity.commit -cne $expectedCommit -or
                $identity.eventCommit -cne 'different-event-revision' -or $identity.commit -ceq $identity.eventCommit) {
                throw 'Folder evidence must identify the real checkout independently of the event revision'
            }
        } finally { Remove-Item -LiteralPath $identityPath -Force }
    } finally {
        $form.Dispose()
        Remove-Item -LiteralPath $activationPath -Force
    }
}
$savedBearer = $env:DATABRICKS_BEARER
$savedOAuthToken = $env:CLAUDE_CODE_OAUTH_TOKEN
$savedClientSecret = $env:DATABRICKS_CLIENT_SECRET
try {
    $env:DATABRICKS_BEARER = 'known-fixture-token'
    $env:CLAUDE_CODE_OAUTH_TOKEN = 'known-oauth-fixture'
    $env:DATABRICKS_CLIENT_SECRET = 'known-client-secret'
    # Built at runtime so the fixture never looks like a committed token.
    $fakePat = 'dapi' + ('0' * 32) + '-2'
    $cases = @(
        @{ input = 'error: known-fixture-token'; expected = 'error: [REDACTED]' },
        @{ input = 'relay known-oauth-fixture'; expected = 'relay [REDACTED]' },
        @{ input = 'secret known-client-secret'; expected = 'secret [REDACTED]' },
        @{ input = 'token sk-ant-oat01-unrelated_token'; expected = 'token [REDACTED]' },
        @{ input = "pat $fakePat end"; expected = 'pat [REDACTED] end' },
        @{ input = 'Authorization: Bearer unrelated-token'; expected = 'Authorization: Bearer [REDACTED]' },
        @{ input = 'token=eyJhbGci.eyJzdWI.signature'; expected = 'token=[REDACTED]' },
        @{ input = 'callback ?code=synthetic-code&state=synthetic-state'; expected = 'callback ?code=[REDACTED]&state=[REDACTED]' },
        @{ input = 'Claude responded: 48213'; expected = 'Claude responded: 48213' },
        @{ input = ''; expected = '' }
    )
    foreach ($case in $cases) {
        if ((Protect-DiagnosticText $case.input) -cne $case.expected) {
            throw 'Diagnostic redaction assertion failed'
        }
    }
    $env:DATABRICKS_BEARER = 'overlap'
    $env:DATABRICKS_CLIENT_SECRET = 'overlap-long"\\secret'
    $value = Protect-DiagnosticText "prefix $($env:DATABRICKS_CLIENT_SECRET) suffix"
    $encoded = @{ value = $value } | ConvertTo-Json
    if ($value -cne 'prefix [REDACTED] suffix' -or $encoded -match 'overlap|secret') {
        throw 'UI values must redact overlapping credentials before JSON serialization'
    }
    $escaped = @{ authorization = $env:DATABRICKS_CLIENT_SECRET } | ConvertTo-Json -Compress
    if ((Protect-DiagnosticText $escaped) -match 'overlap|secret') {
        throw 'JSON-escaped credentials must be redacted from captured transcripts'
    }
    $env:DATABRICKS_BEARER = 'known-fixture-token'
    $responseError = 'Claude responded: API Error: Request rejected (429)'
    if ((Get-CoworkResponseError @('Start task', "$responseError known-fixture-token")) -cne "$responseError [REDACTED]") {
        throw 'Cowork API error must retain the provider status and redact credentials'
    }
    foreach ($name in @('Claude responded: 48213', 'You said: Claude responded: API Error: 429', 'API Error: 429')) {
        if ($null -ne (Get-CoworkResponseError @($name))) {
            throw 'Only an assistant API error may stop inference'
        }
    }
    if ($null -ne (Get-CoworkResponseError @())) {
        throw 'An empty conversation has no API error'
    }
    $vmLog = [IO.Path]::GetTempFileName()
    try {
        Set-Content -LiteralPath $vmLog -Value '[VM:start] Startup complete, total time: 1ms' -Encoding utf8
        $checkpoint = Get-CoworkLogCheckpoint -LogPath $vmLog
        $offset = $checkpoint.offset
        $prefixHash = $checkpoint.prefixHash
        if ($offset -le 0 -or -not $prefixHash) { throw 'Existing VM log checkpoint must preserve its prefix' }
        if (Test-CoworkVmReady -LogPath $vmLog -Offset $offset -PrefixHash $prefixHash) { throw 'An earlier VM startup is not current readiness' }
        Add-Content -LiteralPath $vmLog -Value '[VM:steps] download_and_sdk_prepare started' -Encoding utf8
        if (Test-CoworkVmReady -LogPath $vmLog -Offset $offset -PrefixHash $prefixHash) { throw 'An unfinished VM startup is not ready' }
        Add-Content -LiteralPath $vmLog -Value '[startVM] VM already connected' -Encoding utf8
        if (-not (Test-CoworkVmReady -LogPath $vmLog -Offset $offset -PrefixHash $prefixHash)) { throw 'A fresh VM reconnect must be ready' }
        Add-Content -LiteralPath $vmLog -Value '[VM:start] Startup complete, total time: 100ms' -Encoding utf8
        if (-not (Test-CoworkVmReady -LogPath $vmLog -Offset $offset -PrefixHash $prefixHash)) { throw 'Completed VM startup must be ready' }
        Set-Content -LiteralPath $vmLog -Value '[VM:start] Startup complete' -Encoding utf8
        if (-not (Test-CoworkVmReady -LogPath $vmLog -Offset $offset -PrefixHash $prefixHash)) { throw 'A rotated log must still show readiness' }
        Set-Content -LiteralPath $vmLog -Value ('[VM:start] Startup complete' + ('x' * 200)) -Encoding utf8
        if (-not (Test-CoworkVmReady -LogPath $vmLog -Offset $offset -PrefixHash $prefixHash)) { throw 'A longer replacement must still show readiness' }
    } finally { Remove-Item -LiteralPath $vmLog -Force }
    $sourceLog = [IO.Path]::GetTempFileName()
    $savedLog = [IO.Path]::GetTempFileName()
    try {
        [IO.File]::WriteAllText($sourceLog, "startup known-fixture-token`nready`n")
        Save-CoworkLogTail -LogPath $sourceLog -OutputPath $savedLog
        $captured = [IO.File]::ReadAllText($savedLog)
        if ($captured -notmatch 'startup \[REDACTED\]' -or $captured -notmatch 'ready' -or $captured -match 'known-fixture-token') {
            throw 'VM log evidence must preserve state while redacting credentials'
        }
    } finally { Remove-Item -LiteralPath $sourceLog, $savedLog -Force }
    $proxyRoot = Join-Path ([IO.Path]::GetTempPath()) ('cowork-proxy-' + [Guid]::NewGuid().ToString())
    $proxyDir = Join-Path $proxyRoot 'session'
    New-Item -ItemType Directory -Path $proxyDir -Force | Out-Null
    try {
        foreach ($name in @('backend.log', 'transport.log', 'transport.log.1', 'unrelated.log')) {
            Set-Content -LiteralPath (Join-Path $proxyDir $name) -Value "$name known-fixture-token"
        }
        $outputRoot = Join-Path $proxyRoot 'evidence'
        $proxyFiles = @(Get-CoworkProxyLogs -Root $proxyRoot)
        Save-CoworkDiagnosticLogs -Logs $proxyFiles -HomePath $proxyRoot -OutputDirectory $outputRoot
        $savedFiles = @(Get-ChildItem -LiteralPath $outputRoot -File)
        if ($savedFiles.Count -ne 3 -or @($savedFiles | Where-Object { $_.Name.StartsWith('.') }).Count -ne 0) {
            throw 'Proxy evidence must be visible to artifact uploads'
        }
        $proxyText = Get-Content -LiteralPath $savedFiles[0].FullName -Raw
        if ($proxyText -notmatch 'log' -or $proxyText -notmatch '\[REDACTED\]' -or $proxyText -match 'known-fixture-token') {
            throw 'Proxy evidence must include redacted log content'
        }
        Remove-Item -LiteralPath $outputRoot -Recurse -Force
        $names = @((Get-CoworkProxyLogs -Root $proxyRoot | ForEach-Object Name) | Sort-Object)
        if (($names -join ',') -cne 'backend.log,transport.log,transport.log.1') {
            throw 'Proxy evidence must retain backend, current transport and one rotated log only'
        }
    } finally { Remove-Item -LiteralPath $proxyRoot -Recurse -Force }
    $raceLog = [IO.Path]::GetTempFileName()
    function Test-Path {
        param([string]$LiteralPath)
        if ($LiteralPath -eq $raceLog) {
            Remove-Item -LiteralPath $LiteralPath -Force
            return $true
        }
        Microsoft.PowerShell.Management\Test-Path -LiteralPath $LiteralPath
    }
    try {
        if (Test-CoworkVmReady -LogPath $raceLog -Offset 0 -PrefixHash '') {
            throw 'A disappearing VM log is not ready'
        }
        [IO.File]::WriteAllText($raceLog, 'old')
        $checkpoint = Get-CoworkLogCheckpoint -LogPath $raceLog
        if ($checkpoint.offset -ne 0 -or $checkpoint.prefixHash -ne '') {
            throw 'A disappearing VM log must use an empty checkpoint'
        }
    } finally {
        Remove-Item Function:\Test-Path
        Remove-Item -LiteralPath $raceLog -Force -ErrorAction SilentlyContinue
    }
    $lockedLog = [IO.Path]::GetTempFileName()
    $exclusive = [IO.File]::Open($lockedLog, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    try {
        if (Test-CoworkVmReady -LogPath $lockedLog -Offset 0 -PrefixHash '') {
            throw 'An exclusively locked VM log is not ready'
        }
    } finally { $exclusive.Dispose(); Remove-Item -LiteralPath $lockedLog -Force }
    foreach ($events in @(
        @('ready', 'permission'),
        @('permission', 'ready')
    )) {
        $script:eventIndex = 0
        $script:readyObserved = $false
        Wait-CoworkVmReady -Deadline ([DateTime]::UtcNow.AddSeconds(5)) -IsReady {
            $event = $events[$script:eventIndex++]
            if ($event -eq 'ready') { $script:readyObserved = $true }
            return $script:readyObserved
        }
        if (-not $script:readyObserved) { throw 'Permission cannot be granted before VM readiness' }
        if ($events[0] -eq 'permission' -and $script:eventIndex -ne 2) {
            throw 'An early permission prompt must not release the readiness wait'
        }
    }
    $expiredReleased = $false
    try {
        Wait-CoworkVmReady -Deadline ([DateTime]::UtcNow.AddSeconds(-1)) -IsReady { $true }
        $expiredReleased = $true
    } catch {
        if ($_.Exception.Message -notmatch 'task deadline') { throw }
    }
    if ($expiredReleased) { throw 'VM readiness cannot release an expired task deadline' }
    $script:classReads = 0
    $controls = @(
        [pscustomobject]@{ Name = 'Project'; AutomationId = ''; NativeWindowHandle = $null; ControlType = [pscustomobject]@{ ProgrammaticName = 'ControlType.Pane' }; IsEnabled = $true; IsOffscreen = $false; HasKeyboardFocus = $false },
        [pscustomobject]@{ Name = 'Empty'; AutomationId = '1152'; NativeWindowHandle = $null; ControlType = [pscustomobject]@{ ProgrammaticName = 'ControlType.Pane' }; IsEnabled = $true; IsOffscreen = $false; HasKeyboardFocus = $false },
        [pscustomobject]@{ Name = 'Folder'; AutomationId = '1152'; NativeWindowHandle = 66102; ControlType = [pscustomobject]@{ ProgrammaticName = 'ControlType.Pane' }; IsEnabled = $true; IsOffscreen = $false; HasKeyboardFocus = $true }
    )
    $rows = @($controls | ForEach-Object {
        Convert-CoworkUiControl -Current $_ -Value '' -GetClass { param($Handle) $script:classReads++; 'Edit' }
    })
    if ($rows.Count -ne 3 -or $rows[0].ContainsKey('nativeHandle') -or $rows[1].ContainsKey('nativeHandle') -or
        $rows[2].nativeHandle -ne 66102 -or $rows[2].handleClass -cne 'Edit' -or $script:classReads -ne 1) {
        throw 'UI snapshots must tolerate null handles and classify only a real folder field'
    }
    $stale = Convert-CoworkUiControl -Current $controls[2] -Value '' -GetClass {
        param($Handle) throw [ComponentModel.Win32Exception]::new(1400)
    }
    if ($stale.nativeHandle -ne 66102 -or $stale.handleClassError -ne 1400) {
        throw 'A stale folder handle must remain visible in the UI snapshot'
    }
    $script:uiaReads = 0
    $script:uiaWrites = 0
    $uiaField = Set-CoworkFolderInput -ReadEdit {
        $script:uiaReads++
        if ($script:uiaReads -eq 1) { throw [System.Windows.Automation.ElementNotAvailableException]::new() }
        return @{ id = '1152'; type = 'ControlType.Pane'; enabled = $true; handle = 123; class = 'Edit' }
    } -WriteAndRead { param($State, $Value, $Deadline) $script:uiaWrites++; return $Value } `
        -Folder '/tmp/CoworkProbe' -Deadline ([DateTime]::UtcNow.AddSeconds(3))
    if ($script:uiaReads -ne 2 -or $script:uiaWrites -ne 1 -or $uiaField.value -ne '/tmp/CoworkProbe') {
        throw 'A stale UI Automation element must be re-observed before writing once'
    }
    $script:staleReads = 0
    $script:staleWrites = 0
    $field = Set-CoworkFolderInput -ReadEdit {
        $script:staleReads++
        if ($script:staleReads -eq 1) { throw [ComponentModel.Win32Exception]::new(1400) }
        return @{ id = '1152'; type = 'ControlType.Pane'; enabled = $true; handle = 123; class = 'Edit' }
    } -WriteAndRead { param($State, $Value, $Deadline) $script:staleWrites++; return $Value } `
        -Folder '/tmp/CoworkProbe' -Deadline ([DateTime]::UtcNow.AddSeconds(3))
    if ($script:staleReads -ne 2 -or $script:staleWrites -ne 1 -or $field.value -ne '/tmp/CoworkProbe') {
        throw 'A destroyed handle must be re-observed before writing the folder once'
    }
    try {
        Set-CoworkFolderInput -ReadEdit { throw [ComponentModel.Win32Exception]::new(5) } `
            -WriteAndRead { param($State, $Value, $Deadline) return $Value } `
            -Folder '/tmp/CoworkProbe' -Deadline ([DateTime]::UtcNow.AddSeconds(3)) | Out-Null
        throw 'Unrelated Win32 errors must not be hidden'
    } catch [ComponentModel.Win32Exception] {
        if ($_.Exception.NativeErrorCode -ne 5) { throw }
    }
    $script:failedWrites = 0
    try {
        Set-CoworkFolderInput -ReadEdit { @{ id = '1152'; type = 'ControlType.Pane'; enabled = $true; handle = 123; class = 'Edit' } } `
            -WriteAndRead { param($State, $Value, $Deadline) $script:failedWrites++; throw [ComponentModel.Win32Exception]::new(1400) } `
            -Folder '/tmp/CoworkProbe' -Deadline ([DateTime]::UtcNow.AddSeconds(3)) | Out-Null
        throw 'A failed write must not be repeated'
    } catch [ComponentModel.Win32Exception] {
        if ($_.Exception.NativeErrorCode -ne 1400) { throw }
    }
    if ($script:failedWrites -ne 1) { throw 'A stale handle during a write must fail after one write' }
    $script:pickerReads = 0
    $script:fieldWrites = 0
    $picker = {
        $script:pickerReads++
        if ($script:pickerReads -eq 1) { return @{ id = '1152'; type = 'ControlType.Pane'; enabled = $false; handle = 0; class = '' } }
        return @{ id = '1152'; type = 'ControlType.Pane'; enabled = $true; handle = 123; class = 'Edit' }
    }
    $writeAndRead = { param($State, $Value, $Deadline) $script:fieldWrites++; return $Value }
    $field = Set-CoworkFolderInput -ReadEdit $picker -WriteAndRead $writeAndRead -Folder '/tmp/CoworkProbe' `
        -Deadline ([DateTime]::UtcNow.AddSeconds(3))
    if ($script:pickerReads -ne 2 -or $script:fieldWrites -ne 1 -or $field.id -cne '1152' -or $field.value -cne '/tmp/CoworkProbe') {
        throw 'Folder field was not written exactly once after becoming ready'
    }
    $script:fieldWrites = 0
    try {
        Set-CoworkFolderInput -ReadEdit { @{ id = '1152'; type = 'ControlType.Pane'; enabled = $true; handle = 123; class = 'Edit' } } `
            -WriteAndRead { param($State, $Value, $Deadline) $script:fieldWrites++; return 'runneradmin' } `
            -Folder '/tmp/CoworkProbe' -Deadline ([DateTime]::UtcNow.AddSeconds(1)) | Out-Null
        throw 'A stale folder field must fail'
    } catch {
        if ($_.Exception.Message -notmatch 'did not retain') { throw }
    }
    if ($script:fieldWrites -ne 1) { throw 'A failed folder-field write must not be repeated' }
    $script:fieldWrites = 0
    try {
        Set-CoworkFolderInput -ReadEdit { @{ id = '1152'; type = 'ControlType.Pane'; enabled = $true; handle = 123; class = 'Button' } } `
            -WriteAndRead $writeAndRead -Folder '/tmp/CoworkProbe' -Deadline ([DateTime]::UtcNow.AddSeconds(1)) | Out-Null
        throw 'A non-Edit handle must fail'
    } catch {
        if ($_.Exception.Message -notmatch 'class Button') { throw }
    }
    if ($script:fieldWrites -ne 0) { throw 'A non-Edit handle must never receive the path' }
    $selected = $false
    try {
        Set-CoworkFolderInput -ReadEdit { @{ id = '1152'; type = 'ControlType.Pane'; enabled = $true; handle = $null; class = '' } } `
            -WriteAndRead $writeAndRead -Folder '/tmp/CoworkProbe' -Deadline ([DateTime]::UtcNow) | Out-Null
        $selected = $true
    } catch {
        if ($_.Exception.Message -notmatch '1152') { throw }
    }
    if ($selected) { throw 'An unavailable folder field must not be selected' }
    $script:buttonReads = 0
    $button = Wait-CoworkFolderSelect -Deadline ([DateTime]::UtcNow.AddSeconds(3)) -ReadPicker {
        $script:buttonReads++
        if ($script:buttonReads -eq 1) { return @{ address = 'Address: runneradmin'; button = $null } }
        return @{ address = 'Address: runneradmin'; button = 'select-folder' }
    }
    if ($button -ne 'select-folder' -or $script:buttonReads -ne 2) { throw 'Select Folder readiness failed' }
    try {
        Wait-CoworkFolderSelect -Deadline ([DateTime]::UtcNow) -ReadPicker {
            @{ address = 'Address: runneradmin'; button = $null }
        } | Out-Null
        throw 'A missing Select Folder button must fail'
    } catch {
        if ($_.Exception.Message -notmatch 'Address: runneradmin') { throw }
    }
} finally {
    $env:DATABRICKS_BEARER = $savedBearer
    $env:CLAUDE_CODE_OAUTH_TOKEN = $savedOAuthToken
    $env:DATABRICKS_CLIENT_SECRET = $savedClientSecret
}
