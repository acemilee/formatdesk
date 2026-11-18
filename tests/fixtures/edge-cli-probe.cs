using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;

static class EdgeCliProbe
{
    static int Main(string[] args)
    {
        string location = Assembly.GetExecutingAssembly().Location;
        string log = Path.Combine(Path.GetDirectoryName(location), "edge-invocations.txt");
        if (args.Any(arg => arg.StartsWith("--remote-debugging-port=")))
        {
            File.AppendAllText(log, "CDP unavailable" + Environment.NewLine);
            return 64;
        }

        File.AppendAllText(log, "Edge printing" + Environment.NewLine);
        string arguments = String.Join(" ", args.Select(arg => "\"" + arg + "\""));
        string edge = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            @"Microsoft\Edge\Application\msedge.exe");
        using (Process process = Process.Start(new ProcessStartInfo(edge, arguments) { UseShellExecute = false }))
        {
            process.WaitForExit();
            return process.ExitCode;
        }
    }
}
