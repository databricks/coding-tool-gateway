param(
  [string]$UninstallScript = (Join-Path $PSScriptRoot '../../scripts/mdm/windows-uninstall.ps1')
)
$ErrorActionPreference = 'Stop'
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
  (Resolve-Path $UninstallScript), [ref]$null, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }

# Load only pure helpers; never run the uninstaller or modify machine settings in this test
$helpers = @(
  'Test-AllowedPrefix', 'Update-MachinePathValue', 'Warn', 'Failed',
  'Has-LinkInPath', 'Test-TrustedElevatedBinary', 'Grant-AdminOwnership',
  'Remove-ItemWithAclFallback', 'Remove-TreeSafely', 'Strip-Profile',
  'Remove-DesktopMdmPolicy'
)
foreach ($node in $ast.FindAll({ param($n)
  $n -is [System.Management.Automation.Language.FunctionDefinitionAst]
}, $true)) {
  if ($node.Name -in $helpers) { Invoke-Expression $node.Extent.Text }
}

function Assert-Equal($Actual, $Expected) {
  if ($Actual -cne $Expected) { throw "Expected '$Expected', got '$Actual'" }
}
function Assert-True($Value, $Message) {
  if (-not $Value) { throw "Expected true: $Message" }
}
function Assert-False($Value, $Message) {
  if ($Value) { throw "Expected false: $Message" }
}

$warnings = 0
$failures = 0
$DryRun = $false

Assert-True (Test-AllowedPrefix 'C:\Program Files\UnityGateway' 'C:\Program Files' 'C:\Program Files (x86)' 'C:\Windows' 'C:\ProgramData' 'C:\Users' 'C:\Users\alice') 'default prefix'
Assert-False (Test-AllowedPrefix 'C:\' 'C:\Program Files' 'C:\Program Files (x86)' 'C:\Windows' 'C:\ProgramData' 'C:\Users' 'C:\Users\alice') 'drive root'
Assert-False (Test-AllowedPrefix 'relative\path' 'C:\Program Files' 'C:\Program Files (x86)' 'C:\Windows' 'C:\ProgramData' 'C:\Users' 'C:\Users\alice') 'relative path'
Assert-False (Test-AllowedPrefix 'C:\Program Files' 'C:\Program Files' 'C:\Program Files (x86)' 'C:\Windows' 'C:\ProgramData' 'C:\Users' 'C:\Users\alice') 'Program Files'
Assert-False (Test-AllowedPrefix 'C:\Windows' 'C:\Program Files' 'C:\Program Files (x86)' 'C:\Windows' 'C:\ProgramData' 'C:\Users' 'C:\Users\alice') 'Windows'
Assert-False (Test-AllowedPrefix 'C:\Windows\System32' 'C:\Program Files' 'C:\Program Files (x86)' 'C:\Windows' 'C:\ProgramData' 'C:\Users' 'C:\Users\alice') 'System32 under Windows'
Assert-False (Test-AllowedPrefix 'C:\Users\alice' 'C:\Program Files' 'C:\Program Files (x86)' 'C:\Windows' 'C:\ProgramData' 'C:\Users' 'C:\Users\alice') 'direct user profile'
Write-Output 'PASS: Test-AllowedPrefix rejects unsafe system and profile roots'

$rawPath = '%SystemRoot%\system32;%SystemRoot%;C:\Program Files\UnityGateway\bin\;c:\program files\unitygateway\npm;C:\Tools'
$updated = Update-MachinePathValue $rawPath @(
  'C:\Program Files\UnityGateway\bin',
  'C:\Program Files\UnityGateway\node',
  'C:\Program Files\UnityGateway\npm'
)
Assert-Equal $updated '%SystemRoot%\system32;%SystemRoot%;C:\Tools'
Write-Output 'PASS: Update-MachinePathValue preserves unexpanded %SystemRoot% entries'

$dir = Join-Path ([IO.Path]::GetTempPath()) "ug-uninstall-test-$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $dir | Out-Null
try {
  # UTF-8 without BOM stays UTF-8 without BOM
  $utf8Profile = Join-Path $dir 'profile-utf8.ps1'
  $utf8Text = "# keep`r`n# BEGIN unity-gateway`r`nfunction claude {}`r`n# END unity-gateway`r`n# tail`r`n"
  [IO.File]::WriteAllText($utf8Profile, $utf8Text, (New-Object Text.UTF8Encoding($false)))
  Strip-Profile $utf8Profile
  $rawBytes = [IO.File]::ReadAllBytes($utf8Profile)
  Assert-False ($rawBytes.Length -ge 3 -and $rawBytes[0] -eq 0xEF -and $rawBytes[1] -eq 0xBB -and $rawBytes[2] -eq 0xBF) 'no BOM added'
  Assert-Equal ([Text.Encoding]::UTF8.GetString($rawBytes)) "# keep`r`n# tail`r`n"

  # UTF-8 with BOM (written by Windows PowerShell provisioning) keeps its BOM
  $bomProfile = Join-Path $dir 'profile-bom.ps1'
  [IO.File]::WriteAllText($bomProfile, $utf8Text, (New-Object Text.UTF8Encoding($true)))
  Strip-Profile $bomProfile
  $bomBytes = [IO.File]::ReadAllBytes($bomProfile)
  Assert-True ($bomBytes.Length -ge 3 -and $bomBytes[0] -eq 0xEF -and $bomBytes[1] -eq 0xBB -and $bomBytes[2] -eq 0xBF) 'BOM preserved'
  Assert-Equal ([Text.Encoding]::UTF8.GetString($bomBytes, 3, $bomBytes.Length - 3)) "# keep`r`n# tail`r`n"

  # Malformed markers warn and leave profile untouched
  $badProfile = Join-Path $dir 'profile-bad.ps1'
  $badText = "# BEGIN unity-gateway`r`nfunction claude {}`r`n"
  [IO.File]::WriteAllText($badProfile, $badText, (New-Object Text.UTF8Encoding($false)))
  $beforeFailures = $failures
  Strip-Profile $badProfile
  Assert-True ($failures -eq ($beforeFailures + 1)) 'malformed marker increments failure'
  Assert-Equal ([IO.File]::ReadAllText($badProfile)) $badText
  Write-Output 'PASS: Strip-Profile preserves BOM/no-BOM UTF-8 and rejects malformed markers'

  # Remove-DesktopMdmPolicy preserves foreign Desktop files without ownership.json
  $absentRoot = Join-Path $dir 'absent-desktop-mdm'
  $absentPlugin = Join-Path $dir 'absent-org-plugin'
  Assert-True (Remove-DesktopMdmPolicy $absentRoot $absentPlugin) 'absent Desktop MDM returns true'
  $foreignPlugin = Join-Path $dir 'foreign-org-plugin'
  New-Item -ItemType Directory -Path $foreignPlugin | Out-Null
  Assert-False (Remove-DesktopMdmPolicy $absentRoot $foreignPlugin) 'foreign plugin without ownership.json returns false'

  # Missing registry / pending_registry sections fail validation
  $missingSecRoot = Join-Path $dir 'missing-section-ownership'
  New-Item -ItemType Directory -Path $missingSecRoot | Out-Null
  '{"version":1}' | Set-Content -LiteralPath (Join-Path $missingSecRoot 'ownership.json') -Encoding UTF8
  $beforeFailures = $failures
  Assert-False (Remove-DesktopMdmPolicy $missingSecRoot $absentPlugin) 'missing sections return false'
  Assert-True ($failures -eq ($beforeFailures + 1)) 'missing sections increment failure'

  # Non-numeric kind value in ownership.json reports failure without throwing
  $badOwnerRoot = Join-Path $dir 'bad-ownership'
  New-Item -ItemType Directory -Path $badOwnerRoot | Out-Null
  '{"version":1,"registry":{"inferenceProvider":["databricks","not-a-number"]},"pending_registry":{}}' |
    Set-Content -LiteralPath (Join-Path $badOwnerRoot 'ownership.json') -Encoding UTF8
  $beforeFailures = $failures
  Assert-False (Remove-DesktopMdmPolicy $badOwnerRoot $absentPlugin) 'non-numeric kind returns false without throwing'
  Assert-True ($failures -eq ($beforeFailures + 1)) 'non-numeric kind increments failure'
  Write-Output 'PASS: Remove-DesktopMdmPolicy preserves foreign plugins and handles invalid ownership records safely'

  # Remove-TreeSafely deletes nested tree without following junctions
  $tree = Join-Path $dir 'tree'
  $sub = Join-Path $tree 'sub'
  New-Item -ItemType Directory -Path $sub | Out-Null
  Set-Content -LiteralPath (Join-Path $sub 'file.txt') -Value 'data'
  $external = Join-Path $dir 'external'
  New-Item -ItemType Directory -Path $external | Out-Null
  Set-Content -LiteralPath (Join-Path $external 'keep.txt') -Value 'keep'
  if ($env:OS -eq 'Windows_NT') {
    & cmd.exe /c mklink /J "`"$tree\link`"" "`"$external`"" | Out-Null
  }
  Remove-TreeSafely $tree
  Assert-False (Test-Path -LiteralPath $tree) 'tree removed'
  Assert-True (Test-Path -LiteralPath (Join-Path $external 'keep.txt')) 'external junction target untouched'
  Write-Output 'PASS: Remove-TreeSafely removes tree and junctions without touching target'

  # Test-TrustedElevatedBinary accepts admin-only-writable binaries with Users:RX and rejects user-writable paths
  $userExe = Join-Path $dir 'fake.exe'
  Set-Content -LiteralPath $userExe -Value 'stub'
  Assert-False (Test-TrustedElevatedBinary (Join-Path $dir 'missing.exe')) 'missing binary rejected'
  if ($env:OS -eq 'Windows_NT') {
    Assert-True (Test-TrustedElevatedBinary (Join-Path $env:SystemRoot 'System32\cmd.exe')) 'system binary with Users:RX accepted'
    Assert-False (Test-TrustedElevatedBinary $userExe) 'user-writable temp binary rejected'
  }
  Write-Output 'PASS: Test-TrustedElevatedBinary accepts trusted Users:RX binaries and rejects untrusted paths'
} finally {
  if (Test-Path -LiteralPath $dir) { Remove-Item -Recurse -Force -LiteralPath $dir -ErrorAction SilentlyContinue }
}
