using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Win32;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

public sealed class RuntimeDiscoveryService(string engineDirectory, string applicationDirectory,
    string managedRoot, ILogger logger, Func<IEnumerable<PythonCandidate>>? candidateOverride = null, IMediaToolDiscoveryService? mediaDiscovery = null) : IRuntimeDiscoveryService
{
    private static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, PropertyNameCaseInsensitive = true };
    public string DiagnosticsPath => Path.Combine(managedRoot, "diagnostics", "runtime-discovery.json");
    public static string? FindRepository(string start)
    {
        for (var d = new DirectoryInfo(start); d is not null; d = d.Parent)
            if (File.Exists(Path.Combine(d.FullName, "AI-Vocal-Studio.slnx"))) return d.FullName;
        return null;
    }
    private static IEnumerable<string> PathExecutables(string name)
    {
        foreach (var entry in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator).Take(128))
        {
            string? path = null;
            try { if (Path.IsPathFullyQualified(entry)) path = Path.Combine(entry, name); } catch (ArgumentException) { }
            if (path is not null && File.Exists(path) && !path.Contains("WindowsApps", StringComparison.OrdinalIgnoreCase)) yield return path;
        }
    }
    private static IEnumerable<PythonCandidate> Registered()
    {
        if (!OperatingSystem.IsWindows()) yield break;
        foreach (var hive in new[] { RegistryHive.CurrentUser, RegistryHive.LocalMachine })
        foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
        {
            var found = new List<PythonCandidate>();
            try
            {
                using var hiveKey = RegistryKey.OpenBaseKey(hive, view);
                using var root = hiveKey.OpenSubKey(@"Software\Python");
                if (root is null) continue;
                foreach (var vendor in root.GetSubKeyNames().Take(16))
                {
                    using var company = root.OpenSubKey(vendor);
                    foreach (var tag in company?.GetSubKeyNames().Take(16) ?? [])
                    {
                        using var install = company!.OpenSubKey(tag + @"\InstallPath");
                        var path = install?.GetValue("ExecutablePath") as string;
                        if (path is null && install?.GetValue(null) is string directory) path = Path.Combine(directory, "python.exe");
                        if (path is not null) found.Add(new(path, "Windows registry"));
                    }
                }
            }
            catch (Exception ex) when (ex is UnauthorizedAccessException or System.Security.SecurityException or IOException) { }
            foreach (var item in found) yield return item;
        }
    }
    private IEnumerable<PythonCandidate> LocalCandidates(string? preferred)
    {
        if (!string.IsNullOrWhiteSpace(preferred)) yield return new(preferred, "Explicit/saved selection");
        yield return new(Path.Combine(applicationDirectory, "runtime", "cpu", "python.exe"), "Bundled runtime");
        var repo = FindRepository(applicationDirectory);
        if (repo is not null) yield return new(Path.Combine(repo, ".venv-cpu", "Scripts", "python.exe"), "Repository .venv-cpu");
        var environments = Path.Combine(managedRoot, "environments");
        if (Directory.Exists(environments) && !File.GetAttributes(environments).HasFlag(FileAttributes.ReparsePoint))
        {
            foreach (var d in Directory.EnumerateDirectories(environments).OrderDescending(StringComparer.Ordinal).Take(16))
                if (File.Exists(Path.Combine(d, "runtime-ready.json")) && !File.GetAttributes(d).HasFlag(FileAttributes.ReparsePoint))
                    yield return new(Path.Combine(d, "Scripts", "python.exe"), "Application-managed runtime");
        }
        foreach (var item in Registered()) yield return item;
    }

    public async Task<RuntimeDiscoveryResult> DetectAsync(string? preferred, CancellationToken cancellationToken = default)
    {
        var candidates = candidateOverride?.Invoke().ToList() ?? LocalCandidates(preferred).ToList();
        if (candidateOverride is null)
        {
            var launcher = new[] { Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "py.exe") }
                .Concat(PathExecutables("py.exe")).FirstOrDefault(File.Exists);
            if (launcher is not null)
            {
                try
                {
                    var value = await RunBoundedAsync(launcher, ["-0p"], TimeSpan.FromSeconds(5), cancellationToken);
                    foreach (Match match in Regex.Matches(value, @"[A-Za-z]:\\[^\r\n]*?python(?:w)?\.exe", RegexOptions.IgnoreCase))
                        candidates.Add(new(match.Value, "Windows Python Launcher"));
                }
                catch (Exception ex) when (ex is EngineException or IOException or System.ComponentModel.Win32Exception) { }
            }
            candidates.AddRange(PathExecutables("python.exe").Select(x => new PythonCandidate(x, "PATH")));
            if (FindRepository(applicationDirectory) is string repo)
                candidates.Add(new(Path.Combine(repo, ".tools", "python", "python.exe"), "Reviewed repository base (repair only)"));
        }
        var results = new List<RuntimeCandidateResult>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var candidate in candidates.Take(64))
        {
            cancellationToken.ThrowIfCancellationRequested();
            string path;
            try { path = Path.GetFullPath(candidate.Path); }
            catch (Exception ex) when (ex is ArgumentException or NotSupportedException) { continue; }
            if (!seen.Add(path)) continue;
            if (results.Count >= 32) break;
            RuntimeValidation validation;
            try
            {
                if (!Path.IsPathFullyQualified(candidate.Path) || !File.Exists(path)) throw new EngineException("PYTHON_NOT_FOUND", "Interpreter path is stale or missing.");
                var value = await RunBoundedAsync(path, ["-I", "-B", Path.Combine(engineDirectory, "runtime_probe.py"), "cpu"], TimeSpan.FromSeconds(25), cancellationToken);
                validation = JsonSerializer.Deserialize<RuntimeValidation>(value, Json) ?? throw new EngineException("RUNTIME_PROBE", "No runtime capability response.");
                if (validation.SchemaVersion != 1) throw new EngineException("RUNTIME_PROBE", "Unknown runtime capability schema.");
            }
            catch (Exception ex) when (ex is EngineException or IOException or JsonException or System.ComponentModel.Win32Exception)
            {
                validation = new(1, null, "cpu", false, null, 0, null, path, null, null, [ex.Message], [], false, false);
            }
            results.Add(new(new(path, candidate.Origin), validation));
            logger.Information("Runtime candidate {Path} ({Origin}): Python {Version}, {Type}, ready={Ready}; {Issue}",
                Redact(path), candidate.Origin, validation.PythonVersion, validation.EnvironmentType, validation.RuntimeReady,
                validation.RuntimeReady ? "validated dependency profile and native imports; model compute is separate" : string.Join("; ", (validation.Issues ?? []).Take(3)).Replace(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "%USERPROFILE%", StringComparison.OrdinalIgnoreCase));
        }
        var sharedMedia = mediaDiscovery ?? new FfmpegDiscoveryService(engineDirectory, applicationDirectory, managedRoot, logger);
        var media = sharedMedia.LastResult ?? await sharedMedia.DetectAsync(null, null, cancellationToken: cancellationToken);
        var selected = results.FirstOrDefault(x => x.Validation.RuntimeReady && x.Validation.Backend == "cpu" && !x.Candidate.Origin.EndsWith("(repair only)", StringComparison.Ordinal));
        if (candidateOverride is null)
        {
            foreach (var backend in new[] { "directml", "cuda" })
            {
            var optional = new List<string?> { Environment.GetEnvironmentVariable("AVS_" + backend.ToUpperInvariant() + "_PYTHON_PATH"), Path.Combine(applicationDirectory, "runtime", backend, "python.exe") };
            if (FindRepository(applicationDirectory) is string repository) optional.Add(Path.Combine(repository, ".venv-" + backend, "Scripts", "python.exe"));
            foreach (var path in optional.Where(x => !string.IsNullOrWhiteSpace(x)).Distinct(StringComparer.OrdinalIgnoreCase))
            {
                if (!File.Exists(path)) continue;
                try
                {
                    var value = await RunBoundedAsync(path!, ["-I", "-B", Path.Combine(engineDirectory, "runtime_probe.py"), backend], TimeSpan.FromSeconds(25), cancellationToken);
                    var validation = JsonSerializer.Deserialize<RuntimeValidation>(value, Json);
                    if (validation is not null) results.Add(new(new(path!, "Separate optional " + backend + " environment"), validation));
                    if (validation?.RuntimeReady == true) break;
                }
                catch (Exception ex) when (ex is EngineException or IOException or JsonException or System.ComponentModel.Win32Exception) { }
            }
        }
            }
        var result = new RuntimeDiscoveryResult(1, selected, results, media.Selected?.Ffmpeg.Path, media.Selected?.Ffprobe.Path, media.Summary);
        Directory.CreateDirectory(Path.GetDirectoryName(DiagnosticsPath)!);
        var temporary = DiagnosticsPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
        await File.WriteAllTextAsync(temporary, JsonSerializer.Serialize(result, Json), cancellationToken);
        File.Move(temporary, DiagnosticsPath, true);
        return result;
    }

    public static string Redact(string path) => path.Replace(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "%USERPROFILE%", StringComparison.OrdinalIgnoreCase);

    public static async Task<string> RunBoundedAsync(string executable, IEnumerable<string> arguments, TimeSpan timeout, CancellationToken token)
    {
        var start = new ProcessStartInfo(executable) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true };
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        start.Environment["PYTHONUTF8"] = "1";
        using var process = new Process { StartInfo = start };
        if (!process.Start()) throw new EngineException("RUNTIME_PROBE", "Interpreter could not start.");
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token); deadline.CancelAfter(timeout);
        async Task<string> ReadBounded(StreamReader stream)
        {
            var output = new StringBuilder(); var buffer = new char[2048]; int length;
            while ((length = await stream.ReadAsync(buffer.AsMemory(), deadline.Token)) != 0)
            {
                if (output.Length + length > 65536) throw new EngineException("RUNTIME_PROBE", "Probe output exceeds its limit.");
                output.Append(buffer, 0, length);
            }
            return output.ToString();
        }
        var stdout = ReadBounded(process.StandardOutput); var stderr = ReadBounded(process.StandardError);
        try
        {
            var combined = Task.WhenAll(process.WaitForExitAsync(deadline.Token), stdout, stderr);
            await combined.WaitAsync(deadline.Token);
            if (process.ExitCode != 0) throw new EngineException("RUNTIME_PROBE", $"Probe exited {process.ExitCode}: {(await stderr)[..Math.Min(500, (await stderr).Length)]}");
            return await stdout;
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested) { throw new EngineException("RUNTIME_PROBE_TIMEOUT", "Runtime probe timed out; candidate rejected."); }
        finally
        {
            if (!process.HasExited) process.Kill(entireProcessTree: true);
            try { await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(5)); } catch (TimeoutException) { }
            try { await Task.WhenAll(stdout, stderr).WaitAsync(TimeSpan.FromSeconds(5)); } catch (Exception ex) when (ex is OperationCanceledException or EngineException or IOException or TimeoutException) { }
        }
    }
}
