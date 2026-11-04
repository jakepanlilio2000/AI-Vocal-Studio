using System.IO;
using System.Windows;
using AIVocalStudio.Infrastructure;
using AIVocalStudio.Desktop.ViewModels;
using Serilog;
using Serilog.Formatting.Json;

namespace AIVocalStudio.Desktop;

public partial class App : System.Windows.Application
{
    public static string DataDirectory { get; private set; } = "";

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
#if DEBUG
        const string profile = "Development";
#else
        const string profile = "Production";
#endif
        try
        {
            DataDirectory = Environment.GetEnvironmentVariable("AVS_DATA_DIRECTORY") is { Length: > 0 } dataOverride
                ? Path.GetFullPath(dataOverride)
                : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AIVocalStudio", profile);
            Directory.CreateDirectory(DataDirectory);
            Environment.SetEnvironmentVariable("AVS_DATABASE_PATH", Path.Combine(DataDirectory, "studio.db"));
            if (string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("AVS_REFERENCE_REGISTRY_ROOT")))
                Environment.SetEnvironmentVariable("AVS_REFERENCE_REGISTRY_ROOT", Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AIVocalStudio", "ModelReferences"));
            if (string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("AVS_STATE_DIRECTORY")))
                Environment.SetEnvironmentVariable("AVS_STATE_DIRECTORY", Path.Combine(DataDirectory, "Recovery"));
            Log.Logger = new LoggerConfiguration().MinimumLevel.Information()
                .WriteTo.File(new JsonFormatter(), Path.Combine(DataDirectory, "logs", "studio-.jsonl"),
                    rollingInterval: RollingInterval.Day, retainedFileCountLimit: int.TryParse(Environment.GetEnvironmentVariable("AVS_LOG_RETENTION_FILES"),out var logFiles) && logFiles is >=1 and <=140 ? logFiles : 14, retainedFileTimeLimit: TimeSpan.FromDays(
                        int.TryParse(Environment.GetEnvironmentVariable("AVS_LOG_RETENTION_DAYS"),out var logDays) && logDays is >=1 and <=365 ? logDays : 14), fileSizeLimitBytes: 10_000_000,
                    rollOnFileSizeLimit: true).CreateLogger();
            Log.Information("Starting {Profile} application; no GPU runtime is required", profile);
            var defaultPython = FindDefaultPython();
            var media = new FfmpegDiscoveryService(Path.Combine(AppContext.BaseDirectory,"engine"), AppContext.BaseDirectory,
                Path.Combine(DataDirectory,"MediaTools"), Log.Logger);
            var model = new MainViewModel(new SettingsStore(Path.Combine(DataDirectory, "studio.db")),
                python => new PythonWorkerClient(python, Path.Combine(AppContext.BaseDirectory, "engine", "worker.py"), Log.Logger),
                defaultPython, Environment.GetEnvironmentVariable("AVS_FFPROBE_PATH"), Log.Logger,
                defaultModelDirectory: FindModelDirectory(),
                defaultOutputDirectory: Environment.GetEnvironmentVariable("AVS_OUTPUT_DIRECTORY"),
                runtimeDiscovery: new RuntimeDiscoveryService(Path.Combine(AppContext.BaseDirectory, "engine"),
                    AppContext.BaseDirectory, Path.Combine(DataDirectory, "ManagedRuntimes"), Log.Logger, mediaDiscovery: media), mediaDiscovery: media);
            var window = new MainWindow(model);
            MainWindow = window;
            window.Show();
        }
        catch (Exception ex)
        {
            Log.Fatal(ex, "Application startup failed");
            MessageBox.Show($"AI Vocal Studio could not start.\n{ex.Message}", "Startup error", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown(1);
        }
    }

    private static string FindDefaultPython()
    {
        var configured = Environment.GetEnvironmentVariable("AVS_PYTHON_PATH");
        if (!string.IsNullOrWhiteSpace(configured)) return configured;
        for (var directory = new DirectoryInfo(AppContext.BaseDirectory); directory is not null; directory = directory.Parent)
        {
            if (!File.Exists(Path.Combine(directory.FullName, "AI-Vocal-Studio.slnx"))) continue;
            var venv = Path.Combine(directory.FullName, ".venv-cpu", "Scripts", "python.exe");
            if (File.Exists(venv)) return venv;
        }
        return Path.Combine(AppContext.BaseDirectory, "runtime", "cpu", "python.exe");
    }

    private static string FindModelDirectory()
    {
        var configured = Environment.GetEnvironmentVariable("AVS_MODEL_DIRECTORY");
        if (!string.IsNullOrWhiteSpace(configured)) return configured;
        for (var directory = new DirectoryInfo(AppContext.BaseDirectory); directory is not null; directory = directory.Parent)
            if (File.Exists(Path.Combine(directory.FullName, "AI-Vocal-Studio.slnx")))
                return Path.Combine(directory.FullName, "models-cache");
        return Path.Combine(DataDirectory, "Models");
    }

    protected override void OnExit(ExitEventArgs e)
    {
        Log.Information("Application stopped with code {ExitCode}", e.ApplicationExitCode);
        Log.CloseAndFlush();
        base.OnExit(e);
    }
}
