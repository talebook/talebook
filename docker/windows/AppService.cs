using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

// SCM runs the service and every child as NetworkService. Only the image-owned
// controller can start or stop it. The job ensures descendants cannot outlive Stop.
public sealed class AppService : ServiceBase
{
    const string Debug = @"C:\calibre\calibre-debug.exe";
    const string Launcher = @" -e C:\talebook\start.py";
    IntPtr job;

    public AppService() { ServiceName = "TalebookUpgradeApp"; }
    public static void Main() { Run(new AppService()); }

    protected override void OnStart(string[] args)
    {
        if (args.Length < 1 || args.Length > 2 || (args.Length == 2 && args[1] != "initialize") ||
            !Regex.IsMatch(args[0], @"\AC:/(?:talebook|talebook-updates/releases/[0-9a-f]{40})\z"))
            throw new InvalidOperationException("Unexpected application release path.");
        Environment.SetEnvironmentVariable("CALIBRE_CONFIG_DIRECTORY", @"C:\talebook-data\calibre");
        Environment.SetEnvironmentVariable("PATH", @"C:\calibre;" + Environment.GetEnvironmentVariable("PATH"));
        Environment.SetEnvironmentVariable("TALEBOOK_UPGRADE_MODE", "spa");
        Environment.SetEnvironmentVariable("TALEBOOK_SERVER_DIR", "C:/talebook");
        job = CreateJobObject(IntPtr.Zero, null);
        if (job == IntPtr.Zero) ThrowWin32();
        try
        {
            var limits = new ExtendedLimits();
            limits.Basic.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            Check(SetInformationJobObject(job, 9, ref limits, Marshal.SizeOf(limits)));
            if (args.Length == 2)
            {
                RequestAdditionalTime(40000);
                IntPtr setup = StartApp(" -- --syncdb");
                try
                {
                    int result;
                    if (WaitForSingleObject(setup, 35000) != 0 ||
                        !GetExitCodeProcess(setup, out result) || result != 0)
                        throw new InvalidOperationException("Talebook database initialization failed.");
                }
                finally { CloseHandle(setup); }
            }
            Environment.SetEnvironmentVariable("TALEBOOK_SERVER_DIR", args[0]);
            CloseHandle(StartApp(""));
        }
        catch
        {
            CloseHandle(job);
            job = IntPtr.Zero;
            throw;
        }
    }

    IntPtr StartApp(string args)
    {
        var startup = new Startup { Size = Marshal.SizeOf(typeof(Startup)) };
        var command = new StringBuilder(Debug + Launcher + args);
        ProcessInfo child;
        Check(CreateProcess(Debug, command, IntPtr.Zero, IntPtr.Zero, false, 0x08000004,
            IntPtr.Zero, @"C:\talebook", ref startup, out child)); // CREATE_NO_WINDOW | CREATE_SUSPENDED
        try
        {
            Check(AssignProcessToJobObject(job, child.Process));
            Check(ResumeThread(child.Thread) != uint.MaxValue);
            return child.Process;
        }
        catch
        {
            TerminateProcess(child.Process, 1);
            CloseHandle(child.Process);
            throw;
        }
        finally { CloseHandle(child.Thread); }
    }

    protected override void OnStop()
    {
        if (job == IntPtr.Zero) return;
        RequestAdditionalTime(20000);
        try
        {
            Check(TerminateJobObject(job, 1));
            for (int attempt = 0; attempt < 150; attempt++)
            {
                Accounting count;
                Check(QueryInformationJobObject(job, 1, out count, Marshal.SizeOf(typeof(Accounting)), IntPtr.Zero));
                if (count.Active == 0) return;
                Thread.Sleep(100);
            }
            throw new InvalidOperationException("Talebook processes did not stop.");
        }
        finally { CloseHandle(job); job = IntPtr.Zero; }
    }

    static void ThrowWin32() { throw new Win32Exception(Marshal.GetLastWin32Error()); }
    static void Check(bool ok) { if (!ok) ThrowWin32(); }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct Startup
    {
        public int Size;
        public string Reserved, Desktop, Title;
        public int X, Y, Width, Height, Column, Row, Fill, Flags;
        public short Show, ReservedSize;
        public IntPtr ReservedBytes, Input, Output, Error;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct ProcessInfo { public IntPtr Process, Thread; public int ProcessId, ThreadId; }
    [StructLayout(LayoutKind.Sequential)]
    struct BasicLimits
    {
        public long ProcessTime, JobTime;
        public int LimitFlags;
        public UIntPtr Minimum, Maximum;
        public int ProcessLimit;
        public UIntPtr Affinity;
        public int Priority, Scheduling;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct ExtendedLimits
    {
        public BasicLimits Basic;
        public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;
        public UIntPtr ProcessMemory, JobMemory, PeakProcess, PeakJob;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct Accounting
    {
        public long User, Kernel, PeriodUser, PeriodKernel;
        public uint Faults, Total, Active, Terminated;
    }

    [DllImport("kernel32", SetLastError=true)] static extern IntPtr CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32", SetLastError=true)] static extern bool SetInformationJobObject(IntPtr job, int kind, ref ExtendedLimits value, int length);
    [DllImport("kernel32", SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr job, int kind, out Accounting value, int length, IntPtr returned);
    [DllImport("kernel32", SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32", SetLastError=true)] static extern bool TerminateJobObject(IntPtr job, int code);
    [DllImport("kernel32", SetLastError=true)] static extern bool TerminateProcess(IntPtr process, int code);
    [DllImport("kernel32", SetLastError=true)] static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32")] static extern int WaitForSingleObject(IntPtr handle, int timeout);
    [DllImport("kernel32")] static extern bool GetExitCodeProcess(IntPtr handle, out int code);
    [DllImport("kernel32")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool CreateProcess(string app, StringBuilder command, IntPtr processSecurity, IntPtr threadSecurity,
        bool inherit, int flags, IntPtr env, string cwd, ref Startup startup, out ProcessInfo child);
}
