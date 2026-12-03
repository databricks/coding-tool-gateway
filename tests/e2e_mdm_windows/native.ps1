# Native boundaries used only by the disposable-host harness.
Add-Type @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public static class MdmWindows {
    [DllImport("kernel32.dll", SetLastError=true)] static extern bool GetNamedPipeClientProcessId(SafePipeHandle pipe, out uint pid);
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct StartupInfo {
        public uint Size;
        public string Reserved, Desktop, Title;
        public uint X, Y, XSize, YSize, XCountChars, YCountChars, FillAttribute, Flags;
        public ushort ShowWindow, ReservedSize;
        public IntPtr ReservedData, Input, Output, Error;
    }
    [StructLayout(LayoutKind.Sequential)] struct ProcessInfo {
        public IntPtr Process, Thread;
        public uint ProcessId, ThreadId;
    }
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool CreateProcessWithLogonW(string user, string domain, string password, uint logonFlags,
        string application, System.Text.StringBuilder command, uint flags, IntPtr environment,
        string directory, ref StartupInfo startup, out ProcessInfo process);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    public static uint StartUserWorker(string user, string domain, string password, string executable,
        string arguments, string directory) {
        var startup = new StartupInfo();
        startup.Size = (uint)Marshal.SizeOf(startup);
        ProcessInfo process;
        var command = new System.Text.StringBuilder("\"" + executable + "\" " + arguments);
        if (!CreateProcessWithLogonW(user, domain, password, 1, executable, command,
                0x08000000, IntPtr.Zero, directory, ref startup, out process))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        try { return process.ProcessId; }
        finally { CloseHandle(process.Thread); CloseHandle(process.Process); }
    }
    public static uint PipeClient(SafePipeHandle pipe) {
        uint pid;
        if (!GetNamedPipeClientProcessId(pipe, out pid)) throw new Win32Exception(Marshal.GetLastWin32Error());
        return pid;
    }
}
'@
