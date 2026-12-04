# Run as administrator or SYSTEM in 64-bit PowerShell.
[CmdletBinding()]
param(
  [switch]$DryRun,
  [switch]$PurgeAgentSettings,
  [switch]$SkipRevert,
  [switch]$RemoveMdmTools,
  [string[]]$User,
  [switch]$AllUsers,
  [string]$Prefix = $(if ($env:ProgramW6432) { Join-Path $env:ProgramW6432 'UnityGateway' } else { 'C:\Program Files\UnityGateway' })
)

$ErrorActionPreference = 'Stop'
if (-not [Environment]::Is64BitProcess) { throw 'Run this script in 64-bit PowerShell.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) -and
    $identity.User.Value -ne 'S-1-5-18') { throw 'Run this script as administrator or SYSTEM.' }
if ($AllUsers -and $User) { throw 'Use -User or -AllUsers, not both.' }
if (-not [IO.Path]::IsPathRooted($Prefix)) { throw 'Prefix must be an absolute directory.' }
$Prefix = [IO.Path]::GetFullPath($Prefix).TrimEnd('\')
if (-not [IO.Path]::IsPathRooted($Prefix) -or $Prefix -eq [IO.Path]::GetPathRoot($Prefix).TrimEnd('\')) {
  throw 'Prefix must be an absolute non-root directory.'
}
$programFiles = if ($env:ProgramW6432) { $env:ProgramW6432 } else { 'C:\Program Files' }
$protectedPrefixes = @(
  $programFiles, $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:SystemRoot,
  $env:ProgramData, (Join-Path $env:SystemDrive 'Users'), $env:USERPROFILE
) | Where-Object { $_ } | ForEach-Object { [IO.Path]::GetFullPath($_).TrimEnd('\') }
foreach ($protected in $protectedPrefixes) {
  if ($Prefix.Equals($protected, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to use shared system directory as Prefix: $Prefix"
  }
}
$bin = Join-Path $Prefix 'bin'
$node = Join-Path $Prefix 'node'
$npm = Join-Path $Prefix 'npm'
$warnings = 0
$failures = 0
function Warn($Message) { $script:warnings++; Write-Warning $Message }
function Failed($Message) { $script:failures++; Warn $Message }
function Has-LinkInPath($Path) {
  $part = $Path
  while ($part) {
    if (Test-Path -LiteralPath $part) {
      $item = Get-Item -LiteralPath $part -Force
      if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $true }
    }
    $parent = Split-Path -Parent $part
    if ($parent -eq $part) { break }
    $part = $parent
  }
  return $false
}
function Grant-AdminOwnership($Path) {
  $oldAction = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    & icacls.exe $Path /setowner '*S-1-5-32-544' /L 2>$null | Out-Null
    & icacls.exe $Path /grant '*S-1-5-32-544:F' /L 2>$null | Out-Null
  } finally { $ErrorActionPreference = $oldAction }
}
function Remove-ItemWithAclFallback($Path, [switch]$IsDir) {
  try {
    if ($IsDir) { [IO.Directory]::Delete($Path, $false) }
    else { [IO.File]::Delete($Path) }
    return
  } catch {}
  try {
    $attrs = [IO.File]::GetAttributes($Path)
    if (-not ($attrs -band [IO.FileAttributes]::ReparsePoint) -and ($attrs -band [IO.FileAttributes]::ReadOnly)) {
      [IO.File]::SetAttributes($Path, ($attrs -band (-bnot [IO.FileAttributes]::ReadOnly)))
      if ($IsDir) { [IO.Directory]::Delete($Path, $false) }
      else { [IO.File]::Delete($Path) }
      return
    }
  } catch {}
  Grant-AdminOwnership $Path
  try {
    if ($IsDir) { [IO.Directory]::Delete($Path, $false) }
    else { [IO.File]::Delete($Path) }
  } catch { Failed "Could not remove ${Path}: $_" }
}
function Remove-TreeSafely($Root) {
  $stack = New-Object 'System.Collections.Generic.Stack[string]'
  $dirs = New-Object 'System.Collections.Generic.Stack[string]'
  $stack.Push($Root)
  while ($stack.Count -gt 0) {
    $current = $stack.Pop()
    try { $attrs = [IO.File]::GetAttributes($current) }
    catch {
      Grant-AdminOwnership $current
      try { $attrs = [IO.File]::GetAttributes($current) }
      catch { Failed "Could not inspect ${current}: $_"; continue }
    }
    $isDir = [bool]($attrs -band [IO.FileAttributes]::Directory)
    if ($attrs -band [IO.FileAttributes]::ReparsePoint) {
      Remove-ItemWithAclFallback $current -IsDir:$isDir
      continue
    }
    if (-not $isDir) {
      Remove-ItemWithAclFallback $current
      continue
    }
    $dirs.Push($current)
    try {
      foreach ($entry in [IO.Directory]::GetFileSystemEntries($current)) { $stack.Push($entry) }
    } catch {
      Grant-AdminOwnership $current
      try {
        foreach ($entry in [IO.Directory]::GetFileSystemEntries($current)) { $stack.Push($entry) }
      } catch { Failed "Could not enumerate ${current}: $_" }
    }
  }
  while ($dirs.Count -gt 0) {
    $dir = $dirs.Pop()
    if (Test-Path -LiteralPath $dir) { Remove-ItemWithAclFallback $dir -IsDir }
  }
}
function Remove-Owned($Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return }
  if (Has-LinkInPath $Path) { Failed "Leaving linked path $Path"; return }
  if ($DryRun) { Write-Output "[dry run] Remove $Path"; return }
  Remove-TreeSafely $Path
}
function Remove-Pattern($Directory, $Pattern) {
  if (-not (Test-Path -LiteralPath $Directory)) { return }
  if (Has-LinkInPath $Directory) { Failed "Leaving linked directory $Directory"; return }
  foreach ($item in @(Get-ChildItem -LiteralPath $Directory -Filter $Pattern -Force)) { Remove-Owned $item.FullName }
}
function Strip-Profile($Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return }
  if (Has-LinkInPath $Path) { Failed "Leaving linked profile $Path"; return }
  $reader = New-Object IO.StreamReader($Path, $true)
  try { $text = $reader.ReadToEnd(); $encoding = $reader.CurrentEncoding } finally { $reader.Dispose() }
  $begin = [regex]::Matches($text, '(?m)^# BEGIN unity-gateway[^\r\n]*\r?$').Count
  $end = [regex]::Matches($text, '(?m)^# END unity-gateway\r?$').Count
  $pattern = '(?ms)^# BEGIN unity-gateway[^\r\n]*\r?\n.*?^# END unity-gateway\r?\n?'
  $matches = [regex]::Matches($text, $pattern).Count
  if ($begin -ne $end -or $begin -ne $matches) { Failed "Malformed markers in $Path; left unchanged."; return }
  if ($matches) {
    if ($DryRun) { Write-Output "[dry run] Strip unity-gateway block from $Path" }
    else { [IO.File]::WriteAllText($Path, [regex]::Replace($text, $pattern, ''), $encoding) }
  }
}

$profileRecords = @(Get-CimInstance Win32_UserProfile | Where-Object {
  -not $_.Special -and $_.LocalPath -and (Test-Path -LiteralPath $_.LocalPath) -and
  (Split-Path -Leaf $_.LocalPath) -notin @('Public', 'Default', 'Default User', 'All Users')
})
$requestedSids = @()
if ($User) {
  foreach ($name in $User) {
    try { $requestedSids += (New-Object Security.Principal.NTAccount($name)).Translate([Security.Principal.SecurityIdentifier]).Value }
    catch { Failed "Cannot resolve user $name." }
  }
} elseif (-not $AllUsers) {
  if ($identity.User.Value -ne 'S-1-5-18') { $requestedSids += $identity.User.Value }
  else {
    foreach ($process in @(Get-CimInstance Win32_Process -Filter "Name = 'explorer.exe'")) {
      try {
        $owner = Invoke-CimMethod -InputObject $process -MethodName GetOwner
        if ($owner.User) { $requestedSids += (New-Object Security.Principal.NTAccount($owner.Domain, $owner.User)).Translate([Security.Principal.SecurityIdentifier]).Value }
      } catch { Warn "Could not resolve an interactive user: $_" }
    }
  }
}
$usersRoot = Join-Path $env:SystemDrive 'Users'
$selected = @($profileRecords | Where-Object {
  if ($AllUsers) { $_.LocalPath.StartsWith($usersRoot + '\', [StringComparison]::OrdinalIgnoreCase) }
  else { $_.SID -in $requestedSids }
})
foreach ($sid in @($requestedSids | Select-Object -Unique)) {
  if (-not ($selected | Where-Object { $_.SID -eq $sid })) { Failed "No local profile found for $sid." }
}
if (-not $selected.Count) { Warn 'No target users found; specify -User or -AllUsers to clean profiles.' }

$fallback = $false
$ug = Join-Path $bin 'ug.exe'
if (-not (Test-Path -LiteralPath $ug) -or (Has-LinkInPath $ug)) {
  $ug = $null
  if ($identity.User.Value -ne 'S-1-5-18') {
    $cmd = Get-Command ug.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and -not (Has-LinkInPath $cmd.Source)) { $ug = $cmd.Source }
  }
}
if ($SkipRevert) { Warn 'Revert skipped; shared agent settings may still reference ug.' }
elseif ($DryRun) {
  Write-Output "[dry run] Run ug revert elevated ($ug); on failure or if missing, delete shared managed settings."
} elseif (-not $ug) { Warn 'ug not found; using manual fallback.'; $fallback = $true }
else {
  $previous = $env:UG_SKIP_OS_SETTINGS
  try {
    $env:UG_SKIP_OS_SETTINGS = $null
    $null | & $ug revert
    if ($LASTEXITCODE -ne 0) { Warn "ug revert failed ($LASTEXITCODE); using manual fallback."; $fallback = $true }
  } catch { Warn "ug revert failed: $_; using manual fallback."; $fallback = $true }
  finally { $env:UG_SKIP_OS_SETTINGS = $previous }
}
if ($fallback) { Warn 'Fallback deletes shared managed agent files and cannot remove ug entries from shared per-user settings; inspect them manually.' }
if ($selected | Where-Object { $_.SID -ne $identity.User.Value }) {
  Warn 'Other users are cleaned directly, not reverted; shared settings and their uv tool registrations may need manual cleanup.'
}

$task = 'com.databricks.ug-codex-otel'
if ($DryRun) { Write-Output "[dry run] End and delete scheduled task $task" }
else {
  $previousAction = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    & schtasks.exe /Query /TN $task 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
      & schtasks.exe /End /TN $task 2>$null | Out-Null
      & schtasks.exe /Delete /TN $task /F 2>$null | Out-Null
      if ($LASTEXITCODE -ne 0) { Failed "Could not delete scheduled task $task." }
    }
  } catch { Failed "Could not inspect or delete scheduled task ${task}: $_" }
  finally { $ErrorActionPreference = $previousAction }
}
foreach ($userProfile in $selected) {
  $userHome = $userProfile.LocalPath
  Write-Output "Cleaning profile $userHome"
  foreach ($name in @('.ucode', '.claude\ucode-settings.json', '.claude.json.ug.lock',
      '.codex\ucode.config.toml', '.copilot\ucode.env', '.copilot\ucode-mcp-config.json', '.gemini\ucode.env')) {
    Remove-Owned (Join-Path $userHome $name)
  }
  Remove-Pattern (Join-Path $userHome '.copilot') 'ug-providers-*.json'
  if ($PurgeAgentSettings) {
    foreach ($name in @('.claude\settings.json', '.claude\settings.local.json', '.claude\skills', '.claude.json',
        'AppData\Local\Claude-3p', '.codex\config.toml', '.copilot\mcp-config.json',
        '.gemini\config\skills.json', '.gemini\config\mcp_config.json', '.cursor\mcp.json', '.agents\skills')) {
      Remove-Owned (Join-Path $userHome $name)
    }
    foreach ($name in @('.vscode\extensions', '.vscode-insiders\extensions')) {
      Remove-Pattern (Join-Path $userHome $name) 'databricks.unity-gateway-*'
    }
    if ($userProfile.SID -eq $identity.User.Value) {
      $code = Get-Command code.cmd -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
      if ($code) {
        if ($DryRun) { Write-Output '[dry run] Uninstall VS Code extension for current user' }
        else { & $code.Source --uninstall-extension databricks.unity-gateway; if ($LASTEXITCODE -ne 0) { Warn 'VS Code extension uninstall failed.' } }
      }
    } else { Warn "VS Code CLI not run for $userHome; extension directories are swept directly." }
  }
}

foreach ($path in @((Join-Path $env:ProgramData 'UnityGateway'),
    (Join-Path $programFiles 'ClaudeCode\ucode-plugins'), (Join-Path $programFiles 'Claude\org-plugins\ug'))) { Remove-Owned $path }
if ($fallback -or $PurgeAgentSettings -or $SkipRevert) {
  foreach ($path in @((Join-Path $programFiles 'ClaudeCode\managed-settings.json'),
      (Join-Path $env:ProgramData 'OpenAI\Codex\requirements.toml'),
      (Join-Path $env:ProgramData 'OpenAI\Codex\config.toml'),
      (Join-Path $env:ProgramData 'OpenAI\Codex\managed_config.toml'),
      (Join-Path $env:ProgramData 'OpenAI\Codex\ug-model-catalog.json'))) { Remove-Owned $path }
}
foreach ($path in @((Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\profile.ps1'),
    (Join-Path $programFiles 'PowerShell\7\profile.ps1'))) { Strip-Profile $path }

$uv = Join-Path $bin 'uv.exe'
if ((Test-Path -LiteralPath $uv) -and -not (Has-LinkInPath $uv)) {
  $oldTool = $env:UV_TOOL_DIR; $oldBin = $env:UV_TOOL_BIN_DIR; $oldPython = $env:UV_PYTHON_INSTALL_DIR; $oldAction = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    $env:UV_TOOL_DIR = Join-Path $Prefix 'tools'; $env:UV_TOOL_BIN_DIR = $bin; $env:UV_PYTHON_INSTALL_DIR = Join-Path $Prefix 'python'
    $installed = @(& $uv tool list 2>$null)
    foreach ($package in @('unity-gateway', 'ucode')) {
      if ($installed | Where-Object { $_ -match "^$([regex]::Escape($package))\s" }) {
        if ($DryRun) { Write-Output "[dry run] Run uv tool uninstall $package in $Prefix\tools" }
        else { & $uv tool uninstall $package 2>$null | Out-Null }
      }
    }
  } finally { $env:UV_TOOL_DIR = $oldTool; $env:UV_TOOL_BIN_DIR = $oldBin; $env:UV_PYTHON_INSTALL_DIR = $oldPython; $ErrorActionPreference = $oldAction }
}
foreach ($userProfile in $selected) {
  if ($userProfile.SID -ne $identity.User.Value) { continue }
  $userUv = Get-Command uv.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($userUv) {
    $oldTool = $env:UV_TOOL_DIR; $oldBin = $env:UV_TOOL_BIN_DIR; $oldPython = $env:UV_PYTHON_INSTALL_DIR; $oldAction = $ErrorActionPreference
    try {
      $ErrorActionPreference = 'Continue'
      $env:UV_TOOL_DIR = $null; $env:UV_TOOL_BIN_DIR = $null; $env:UV_PYTHON_INSTALL_DIR = $null
      $installed = @(& $userUv.Source tool list 2>$null)
      foreach ($package in @('unity-gateway', 'ucode')) {
        if ($installed | Where-Object { $_ -match "^$([regex]::Escape($package))\s" }) {
          if ($DryRun) { Write-Output "[dry run] Uninstall $package from current user uv tools" }
          else { & $userUv.Source tool uninstall $package; if ($LASTEXITCODE -ne 0) { Warn "User uv could not uninstall $package." } }
        }
      }
    } finally { $env:UV_TOOL_DIR = $oldTool; $env:UV_TOOL_BIN_DIR = $oldBin; $env:UV_PYTHON_INSTALL_DIR = $oldPython; $ErrorActionPreference = $oldAction }
  } else { Warn 'uv not found for current user; user tool registrations may remain.' }
}
foreach ($path in @((Join-Path $bin 'ug.exe'), (Join-Path $bin 'ucode.exe'), (Join-Path $Prefix 'tools'),
    (Join-Path $Prefix 'python'), (Join-Path $Prefix 'claude-desktop-mdm'),
    (Join-Path $Prefix 'windows-provision.ps1'), (Join-Path $Prefix 'provisioned.json'))) { Remove-Owned $path }
Remove-Pattern $Prefix '.tmp-*'
if ($RemoveMdmTools) { Remove-Owned $Prefix }
elseif (Test-Path -LiteralPath $Prefix) {
  foreach ($dir in @($bin, $node, $npm)) {
    if ((Test-Path -LiteralPath $dir) -and -not (Has-LinkInPath $dir) -and
        -not @(Get-ChildItem -LiteralPath $dir -Force).Count) { Remove-Owned $dir }
  }
  $remaining = @(Get-ChildItem -LiteralPath $Prefix -Force)
  if (-not $remaining.Count) { Remove-Owned $Prefix }
  else { Write-Output "Keeping remaining files in $Prefix (empty directories are removed after cleanup)." }
  if ($DryRun) { Write-Output '[dry run] Remove the prefix and its Machine PATH entries if empty after cleanup.' }
}
if ($RemoveMdmTools -or -not (Test-Path -LiteralPath $Prefix)) {
  $machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
  $dirs = @($bin, $node, $npm)
  $updated = (($machinePath -split ';') | Where-Object { $dirs -notcontains $_.TrimEnd('\') }) -join ';'
  if ($updated -ne $machinePath) {
    if ($DryRun) { Write-Output "[dry run] Remove $bin, $node and $npm from Machine PATH" }
    else { [Environment]::SetEnvironmentVariable('Path', $updated, 'Machine') }
  }
}
Write-Output "Unity Gateway uninstall $(if ($DryRun) { 'previewed' } else { 'finished' }). Warnings: $warnings; failures: $failures."
if ($failures) { exit 1 }
