param([Parameter(Mandatory=$true)][string]$PipeName)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# Closing this task's job kills every descendant, including an agent that outlives its launcher.
Add-Type @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
public static class MdmProcessJob {
    [StructLayout(LayoutKind.Sequential)] struct Basic {
        public long ProcessTime, JobTime;
        public uint Flags;
        public UIntPtr MinWorkingSet, MaxWorkingSet;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint Priority, Scheduling;
    }
    [StructLayout(LayoutKind.Sequential)] struct Io {
        public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;
    }
    [StructLayout(LayoutKind.Sequential)] struct Limits {
        public Basic Basic;
        public Io Io;
        public UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }
    [DllImport("kernel32.dll", SetLastError=true)] static extern IntPtr CreateJobObject(IntPtr a, string n);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool SetInformationJobObject(IntPtr j, int c, ref Limits l, uint s);
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr j, IntPtr p);
    static IntPtr job;
    public static void Attach() {
        job = CreateJobObject(IntPtr.Zero, null);
        var limits = new Limits();
        limits.Basic.Flags = 0x2000;
        if (job == IntPtr.Zero || !SetInformationJobObject(job, 9, ref limits, (uint)Marshal.SizeOf(limits)) ||
            !AssignProcessToJobObject(job, System.Diagnostics.Process.GetCurrentProcess().Handle))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        // Keep the handle open for the worker lifetime. Windows closes it when the task exits.
    }
}
public static class MdmOutputCapture {
    // Line-by-line capture: an incomplete ReadToEnd cannot be harvested, so this keeps whatever
    // the child printed before a timeout or an orphaned descendant holding the redirected handles.
    public static System.Threading.Tasks.Task Capture(
        System.IO.StreamReader reader,
        System.Collections.Concurrent.ConcurrentQueue<string> lines) {
        return System.Threading.Tasks.Task.Run(delegate {
            string line;
            while ((line = reader.ReadLine()) != null) lines.Enqueue(line);
        });
    }
}
'@

$pipe = New-Object IO.Pipes.NamedPipeClientStream('.', $PipeName, [IO.Pipes.PipeDirection]::InOut)
$reader = $null
$writer = $null
$secrets = @()
function Protect-Output([string]$Text) {
  foreach ($secret in $secrets) { if ($secret) { $Text = $Text.Replace($secret, '[redacted]') } }
  [regex]::Replace($Text, 'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}', '[redacted]')
}
try {
  $pipe.Connect(30000)
  $reader = New-Object IO.StreamReader($pipe)
  $writer = New-Object IO.StreamWriter($pipe)
  $writer.AutoFlush = $true
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  $principal = New-Object Security.Principal.WindowsPrincipal($identity)
  $writer.WriteLine((@{ pid = $PID; sid = $identity.User.Value; admin = $principal.IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator); home = $env:USERPROFILE } | ConvertTo-Json -Compress))
  $request = $reader.ReadLine() | ConvertFrom-Json
  $secrets = @($request.secrets)
  [MdmProcessJob]::Attach()

  $start = New-Object Diagnostics.ProcessStartInfo
  $start.FileName = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
  $start.Arguments = $request.arguments
  $start.WorkingDirectory = $request.directory
  $start.UseShellExecute = $false
  $start.CreateNoWindow = $true
  $start.RedirectStandardInput = $true
  $start.RedirectStandardOutput = $true
  $start.RedirectStandardError = $true
  $start.EnvironmentVariables.Clear()
  foreach ($name in @('SystemRoot', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'USERPROFILE', 'APPDATA',
      'LOCALAPPDATA', 'HOMEDRIVE', 'HOMEPATH', 'ProgramData', 'ProgramFiles', 'ProgramW6432',
      'ProgramFiles(x86)', 'PATHEXT', 'OS', 'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS',
      'SystemDrive', 'USERNAME', 'USERDOMAIN', 'COMPUTERNAME', 'ALLUSERSPROFILE', 'PUBLIC',
      'CommonProgramFiles', 'CommonProgramFiles(x86)', 'CommonProgramW6432', 'PSModulePath')) {
    if (Test-Path "Env:$name") { $start.EnvironmentVariables[$name] = (Get-Item "Env:$name").Value }
  }
  $start.EnvironmentVariables['Path'] = [Environment]::GetEnvironmentVariable('Path', 'Machine')
  foreach ($property in $request.environment.PSObject.Properties) {
    $start.EnvironmentVariables[$property.Name] = [string]$property.Value
  }
  $process = New-Object Diagnostics.Process
  $process.StartInfo = $start
  if (-not $process.Start()) { throw 'Child process did not start.' }
  $process.StandardInput.Close()
  $stdoutLines = New-Object System.Collections.Concurrent.ConcurrentQueue[string]
  $stderrLines = New-Object System.Collections.Concurrent.ConcurrentQueue[string]
  $stdoutTask = [MdmOutputCapture]::Capture($process.StandardOutput, $stdoutLines)
  $stderrTask = [MdmOutputCapture]::Capture($process.StandardError, $stderrLines)
  if ($request.readyFile) {
    $startupDeadline = [DateTime]::UtcNow.AddSeconds($request.startupTimeout)
    while (-not (Test-Path -LiteralPath $request.readyFile -PathType Leaf)) {
      if ($process.HasExited) { throw 'Child process exited before the timeout fixture was ready.' }
      if ([DateTime]::UtcNow -ge $startupDeadline) { throw 'Timeout fixture did not become ready.' }
      Start-Sleep -Milliseconds 100
    }
  }
  $deadline = [DateTime]::UtcNow.AddSeconds($request.timeout)
  $streamGrace = $null
  while (-not ($process.HasExited -and $stdoutTask.IsCompleted -and $stderrTask.IsCompleted)) {
    $now = [DateTime]::UtcNow
    if ($now -ge $deadline) { throw 'Child process timed out; terminating task job.' }
    if ($process.HasExited) {
      # A descendant that inherited the redirected handles can keep the streams open after the
      # child exits; do not spend the whole task budget waiting for it.
      if (-not $streamGrace) { $streamGrace = $now.AddSeconds(30) }
      elseif ($now -ge $streamGrace) { break }
    }
    Start-Sleep -Milliseconds 100
  }
  $stdoutText = ($stdoutLines.ToArray() -join "`n")
  $stderrText = ($stderrLines.ToArray() -join "`n")
  if (-not ($stdoutTask.IsCompleted -and $stderrTask.IsCompleted)) {
    $stderrText = "$stderrText`n[mdm-e2e] output incomplete: a descendant still held the streams."
  }
  $writer.WriteLine((@{
    code = $process.ExitCode
    stdout = Protect-Output $stdoutText
    stderr = Protect-Output $stderrText
  } | ConvertTo-Json -Compress))
} catch {
  if ($writer) {
    $partialOut = ''
    if ($stdoutLines -and $stdoutLines.Count) { $partialOut = ($stdoutLines.ToArray() -join "`n") }
    $partialErr = Protect-Output $_.Exception.Message
    if ($stderrLines -and $stderrLines.Count) {
      $extraErr = Protect-Output ($stderrLines.ToArray() -join "`n")
      $partialErr = "$partialErr`n$extraErr"
    }
    $writer.WriteLine((@{ code = -1; stdout = Protect-Output $partialOut; stderr = $partialErr } | ConvertTo-Json -Compress))
  }
  exit 1
} finally {
  $secrets = @()
  if ($writer) { $writer.Dispose() }
  if ($reader) { $reader.Dispose() }
  $pipe.Dispose()
}
