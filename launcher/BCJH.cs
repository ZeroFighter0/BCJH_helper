using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

internal static class Program
{
    [DllImport("kernel32.dll")]
    private static extern bool FreeConsole();

    private static int Main(string[] args)
    {
        try { Console.OutputEncoding = Encoding.UTF8; }
        catch { }

        string dir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
        string scriptsDir = Path.Combine(dir, ".venv" + Path.DirectorySeparatorChar + "Scripts");
        bool useGui = args.Length == 0;
        string python = Path.Combine(scriptsDir, useGui ? "pythonw.exe" : "python.exe");
        if (!File.Exists(python))
        {
            python = Path.Combine(scriptsDir, "python.exe");
        }

        if (!File.Exists(python))
        {
            Console.Error.WriteLine("找不到虚拟环境: " + python);
            Console.Error.WriteLine("请先在项目目录执行: python -m venv .venv");
            Pause();
            return 2;
        }

        StringBuilder sb = new StringBuilder();
        sb.Append('"').Append(Path.Combine(dir, "main.py")).Append('"');
        for (int i = 0; i < args.Length; i++)
        {
            sb.Append(' ').Append(args[i]);
        }

        ProcessStartInfo psi = new ProcessStartInfo();
        psi.FileName = python;
        psi.Arguments = sb.ToString();
        psi.WorkingDirectory = dir;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = useGui;
        psi.EnvironmentVariables["PYTHONUTF8"] = "1";
        psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";

        try
        {
            if (useGui)
            {
                FreeConsole();
                Process.Start(psi);
                return 0;
            }
            Process p = Process.Start(psi);
            p.WaitForExit();
            if (p.ExitCode != 0)
            {
                Pause();
            }
            return p.ExitCode;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("启动失败: " + ex.Message);
            Pause();
            return 1;
        }
    }

    private static void Pause()
    {
        Console.WriteLine();
        Console.Write("按回车退出…");
        try { Console.ReadLine(); }
        catch { }
    }
}
