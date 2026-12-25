using System.Diagnostics;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using Avalonia.Threading;

namespace OpCoreSimplify.Gui;

public sealed class BackendException(string message, string? detail = null, bool cancelled = false) : Exception(message)
{
    public string? Detail { get; } = detail;
    public bool Cancelled { get; } = cancelled;
}

/// <summary>Runs Scripts/gui_bridge.py and talks to it with JSON lines (protocol described in that file).</summary>
public sealed class Backend : IDisposable
{
    Process? proc;
    TaskCompletionSource<JsonNode?>? pending;
    int pendingId, nextId;

    public string Root { get; private set; } = "";
    public Action<string>? Log;
    public Action<JsonObject>? Progress;
    public Func<JsonObject, Task<string?>>? Prompt;

    /// <summary>Release build: unpack the embedded payload to %LOCALAPPDATA%\OpCoreSimplify (~/Library/Application Support on macOS). Dev build: the repo and the python on PATH.</summary>
    static (string python, string root) Locate()
    {
        using var payload = typeof(Backend).Assembly.GetManifestResourceStream("payload.zip");
        if (payload is null)
        {
            var dir = new DirectoryInfo(AppContext.BaseDirectory);
            while (dir is not null && !File.Exists(Path.Combine(dir.FullName, "OpCore-Simplify.py")))
                dir = dir.Parent;
            if (dir is null)
                throw new BackendException("No se encontró el código de OpCore Simplify. Usa la aplicación que generan gui/build.ps1 o gui/build-mac.sh.");
            return (OperatingSystem.IsWindows() ? "python" : "python3", dir.FullName);
        }

        // Results/, SysReport/, USBMap/ and OCK_Files/ live next to the code, so they survive new versions of the .exe.
        var root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "OpCoreSimplify");
        var stampPath = Path.Combine(root, ".payload");
        var hash = Convert.ToHexString(SHA256.HashData(payload));
        if (!File.Exists(stampPath) || File.ReadAllText(stampPath) != hash)
        {
            // shortcut: files removed in a newer version stay on disk; harmless while the code only adds files.
            payload.Position = 0;
            Directory.CreateDirectory(root);
            var oldPython = Path.Combine(root, "python");
            // macOS kills a program whose file was overwritten in place after running it: its signature stays cached.
            if (OperatingSystem.IsMacOS() && Directory.Exists(oldPython)) Directory.Delete(oldPython, recursive: true);
            ZipFile.ExtractToDirectory(payload, root, overwriteFiles: true);
            File.WriteAllText(stampPath, hash);
        }
        return (OperatingSystem.IsWindows() ? Path.Combine(root, "python", "python.exe") : Path.Combine(root, "python", "bin", "python3"), root);
    }

    public async Task StartAsync()
    {
        var (python, root) = await Task.Run(Locate);
        Root = root;
        var psi = new ProcessStartInfo(python)
        {
            WorkingDirectory = root,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            StandardInputEncoding = new UTF8Encoding(false), // a BOM would break the first JSON line
        };
        psi.ArgumentList.Add("-u");
        psi.ArgumentList.Add(Path.Combine(root, "Scripts", "gui_bridge.py"));
        psi.Environment["PYTHONUTF8"] = "1";
        try
        {
            proc = Process.Start(psi) ?? throw new BackendException("No se pudo iniciar Python.");
        }
        catch (System.ComponentModel.Win32Exception e)
        {
            throw new BackendException($"No se pudo iniciar Python ({python}).", e.Message);
        }

        var ready = new TaskCompletionSource();
        _ = Task.Run(async () =>
        {
            var buffer = new char[4096];
            int n;
            while ((n = await proc.StandardError.ReadAsync(buffer)) > 0)
            {
                var text = new string(buffer, 0, n);
                Dispatcher.UIThread.Post(() => Log?.Invoke(text));
            }
        });
        _ = Task.Run(async () =>
        {
            string? line;
            while ((line = await proc.StandardOutput.ReadLineAsync()) is not null)
            {
                JsonObject? e = null;
                try { e = JsonNode.Parse(line)?.AsObject(); } catch (System.Text.Json.JsonException) { }
                var raw = line;
                Dispatcher.UIThread.Post(() => { if (e is null) Log?.Invoke(raw + "\n"); else OnEvent(e, ready); });
            }
            Dispatcher.UIThread.Post(() =>
            {
                var error = new BackendException("El proceso de Python se cerró. Revisa el registro y vuelve a abrir la aplicación.");
                ready.TrySetException(error);
                pending?.TrySetException(error);
                pending = null;
            });
        });
        await ready.Task;
    }

    async void OnEvent(JsonObject e, TaskCompletionSource ready)
    {
        switch ((string?)e["event"])
        {
            case "ready":
                ready.TrySetResult();
                break;
            case "progress":
                Progress?.Invoke(e);
                break;
            case "prompt":
                var answer = Prompt is null ? null : await Prompt(e);
                Send(answer is null ? new JsonObject { ["cancel"] = true } : new JsonObject { ["answer"] = answer });
                break;
            case "result" when (int?)e["id"] == pendingId:
                Finish(p => p.TrySetResult(e["data"]?.DeepClone()));
                break;
            case "error" when (int?)e["id"] == pendingId:
                Finish(p => p.TrySetException(new BackendException(
                    (string?)e["message"] ?? "Error", (string?)e["detail"], (bool?)e["cancelled"] ?? false)));
                break;
        }
    }

    void Finish(Action<TaskCompletionSource<JsonNode?>> complete)
    {
        var p = pending;
        pending = null;
        if (p is not null) complete(p);
    }

    void Send(JsonObject message)
    {
        if (proc is null || proc.HasExited) return;
        proc.StandardInput.WriteLine(message.ToJsonString());
        proc.StandardInput.Flush();
    }

    /// <summary>One command at a time: the window blocks its controls while a call runs.</summary>
    public Task<JsonNode?> Call(string cmd, JsonObject? args = null)
    {
        if (proc is null || proc.HasExited) throw new BackendException("Python no está en marcha.");
        if (pending is not null) throw new InvalidOperationException("Ya hay una orden en curso.");
        pendingId = ++nextId;
        pending = new TaskCompletionSource<JsonNode?>();
        var task = pending.Task;
        Send(new JsonObject { ["id"] = pendingId, ["cmd"] = cmd, ["args"] = args ?? new JsonObject() });
        return task;
    }

    public void Dispose()
    {
        try { if (proc is { HasExited: false }) proc.Kill(entireProcessTree: true); }
        catch (InvalidOperationException) { }
    }
}
