// Windows service host for CPU Load Keeper. PROTECTED: the AI agent cannot modify this file.
//
// Runs as LocalSystem from boot (before anyone signs in), starts the Python engine
// (`python -m cpuloadkeeper service`), restarts it when it exits with 75 or crashes, and stops the
// service when the engine exits with 0 (the user chose "stop protection").
// On Windows shutdown it tells the engine (local API, internal secret) so the engine records a clean
// shutdown marker - a power-button shutdown never reaches this code, which is how freezes are told apart.
//
// Built by install.ps1 with the C# compiler that ships with Windows:
//   csc /target:exe /r:System.ServiceProcess.dll CpuLoadKeeperService.cs
// Service command line: CpuLoadKeeperService.exe "<python.exe>" "<app dir>"
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.ServiceProcess;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

public class KeeperService : ServiceBase
{
    readonly string python, appDir, dataDir, logPath;
    readonly string secret = Guid.NewGuid().ToString("N");
    readonly object logLock = new object();
    Process child;
    volatile bool stopping;

    public KeeperService(string python, string appDir)
    {
        ServiceName = "CpuLoadKeeper";
        CanStop = true;
        CanShutdown = true;
        AutoLog = true;
        this.python = python;
        this.appDir = appDir;
        dataDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "CpuLoadKeeper");
        logPath = Path.Combine(dataDir, "service.log");
    }

    protected override void OnStart(string[] args)
    {
        Directory.CreateDirectory(dataDir);
        stopping = false;
        new Thread(Supervise) { IsBackground = true, Name = "supervisor" }.Start();
    }

    void Supervise()
    {
        int backoff = 2;
        while (!stopping)
        {
            DateTime started = DateTime.UtcNow;
            int code;
            try { code = RunEngine(); }
            catch (Exception ex) { Log("could not start the engine: " + ex.Message); code = -1; }
            if (stopping) break;
            if (code == 0)
            {
                Log("engine asked to stay stopped (user stopped protection)");
                stopping = true;
                ThreadPool.QueueUserWorkItem(delegate { try { Stop(); } catch (Exception) { } });
                break;
            }
            if (code == 75) backoff = 1;
            else if ((DateTime.UtcNow - started).TotalMinutes > 5) backoff = 2;
            else backoff = Math.Min(60, backoff * 2);
            Log("engine exited with code " + code + "; restarting in " + backoff + " s");
            Thread.Sleep(backoff * 1000);
        }
    }

    int RunEngine()
    {
        var psi = new ProcessStartInfo(python, "-m cpuloadkeeper service")
        {
            WorkingDirectory = appDir,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        psi.EnvironmentVariables["CPULOADKEEPER_INTERNAL"] = secret;
        psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
        psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        child = new Process { StartInfo = psi };
        child.OutputDataReceived += (s, e) => { if (e.Data != null) Log(e.Data); };
        child.ErrorDataReceived += (s, e) => { if (e.Data != null) Log(e.Data); };
        child.Start();
        child.BeginOutputReadLine();
        child.BeginErrorReadLine();
        Log("engine started (pid " + child.Id + ")");
        child.WaitForExit();
        return child.ExitCode;
    }

    // Tell the engine what is happening, through its local API.
    void Notify(string reason)
    {
        try
        {
            string json = File.ReadAllText(Path.Combine(dataDir, "api.json"));
            Match m = Regex.Match(json, "\"port\"\\s*:\\s*(\\d+)");
            if (!m.Success) return;
            var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + m.Groups[1].Value + "/api/internal/shutdown");
            req.Method = "POST";
            req.Timeout = 3000;
            req.ContentType = "application/json";
            req.Headers["X-Internal"] = secret;
            byte[] body = Encoding.UTF8.GetBytes("{\"reason\":\"" + reason + "\"}");
            req.ContentLength = body.Length;
            using (Stream s = req.GetRequestStream()) s.Write(body, 0, body.Length);
            using (req.GetResponse()) { }
        }
        catch (Exception ex) { Log("notify '" + reason + "' failed: " + ex.Message); }
    }

    protected override void OnShutdown()
    {
        Log("Windows is shutting down");
        Notify("os_shutdown");     // clean marker; the engine keeps the load until the very end
        stopping = true;
        KillEngine(1500);
    }

    protected override void OnStop()
    {
        if (stopping) { KillEngine(3000); return; }
        stopping = true;
        Log("service stop requested");
        Notify("service_stopped");
        KillEngine(8000);
    }

    void KillEngine(int waitMs)
    {
        try
        {
            if (child == null || child.HasExited) return;
            if (child.WaitForExit(waitMs)) return;
            var tk = Process.Start(new ProcessStartInfo("taskkill", "/T /F /PID " + child.Id) { CreateNoWindow = true, UseShellExecute = false });
            if (tk != null) tk.WaitForExit(5000);
        }
        catch (Exception) { }
    }

    void Log(string line)
    {
        lock (logLock)
        {
            try
            {
                var fi = new FileInfo(logPath);
                if (fi.Exists && fi.Length > 5 * 1024 * 1024)
                {
                    File.Copy(logPath, logPath + ".1", true);
                    File.WriteAllText(logPath, "");
                }
                File.AppendAllText(logPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + line + Environment.NewLine);
            }
            catch (Exception) { }
        }
    }

    public static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            Console.Error.WriteLine("usage: CpuLoadKeeperService.exe <python.exe> <app dir>   (run by the Service Control Manager)");
            return 2;
        }
        ServiceBase.Run(new KeeperService(args[0], args[1]));
        return 0;
    }
}
