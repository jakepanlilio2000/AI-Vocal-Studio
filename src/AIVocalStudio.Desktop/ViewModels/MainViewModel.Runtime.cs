using System.IO;
using AIVocalStudio.Core;
using AIVocalStudio.Infrastructure;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private IRuntimeDiscoveryService _runtimeDiscovery = null!;
    private RuntimeDiscoveryResult? _runtimeDiscoveryResult;
    private bool _recommendRuntime;
    private CancellationTokenSource? _repairCancellation;
    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(CancelCommand))]
    private bool isRepairing;
    [ObservableProperty] private string activePythonPath = "No validated runtime selected";
    [ObservableProperty] private string runtimeDiagnostics = "Detect a compatible inference runtime. No global packages are changed.";
    [ObservableProperty] private string runtimeProfileSummary = "No verified runtime profile";

    private bool CanRepairManagedRuntime() => !IsBusy && _runtimeDiscoveryResult?.Candidates.Any(x => x.Validation.Backend == "cpu" && x.Validation.InterpreterCompatible && File.Exists(x.Validation.BaseInterpreter)) == true;

    [RelayCommand(CanExecute = nameof(CanRepairManagedRuntime))]
    private Task RepairManagedRuntimeAsync() => GuardAsync(async () =>
    {
        var candidate = _runtimeDiscoveryResult?.Candidates.FirstOrDefault(x => x.Validation.Backend == "cpu" && x.Validation.InterpreterCompatible && File.Exists(x.Validation.BaseInterpreter))
            ?? throw new EngineException("REPAIR_BASE_UNAVAILABLE", "A reviewed base interpreter is required. Detect runtimes first.");
        var managedRoot = Directory.GetParent(Path.GetDirectoryName(_runtimeDiscovery.DiagnosticsPath)!)!.FullName;
        if (!_dialogs.Confirm("Repair managed CPU environment", "Create and validate a new isolated CPU environment in application storage? Existing and global environments stay unchanged. The reviewed hash lock may download wheels from PyPI and download.pytorch.org. Existing runtime license restrictions still apply. The current runtime stays selected until validation succeeds.")) return;
        _repairCancellation = new CancellationTokenSource();
        IsRepairing = true;
        Status = "Creating a new managed CPU environment… Cancel preserves the current runtime.";
        try
        {
            var replacement = await new RuntimeRepairService(Path.Combine(AppContext.BaseDirectory, "engine")).RepairAsync(
                candidate.Validation.BaseInterpreter!, managedRoot, Environment.GetEnvironmentVariable("AVS_RUNTIME_WHEELHOUSE"), _repairCancellation.Token);
            _repairCancellation.Token.ThrowIfCancellationRequested();
            PythonPath = replacement;
            await ConnectCoreAsync();
            Status = "Managed CPU runtime validated and selected";
        }
        catch (OperationCanceledException) { Status = "Runtime repair canceled; previous runtime preserved"; }
        finally { IsRepairing = false; _repairCancellation.Dispose(); _repairCancellation = null; }
    });

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task DetectRuntimeAsync() => GuardAsync(ConnectCoreAsync);

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task UseRecommendedRuntimeAsync() => GuardAsync(async () =>
    {
        _recommendRuntime = true;
        try { await ConnectCoreAsync(); } finally { _recommendRuntime = false; }
    });

    [RelayCommand]
    private void OpenRuntimeDiagnostics()
    {
        try { _dialogs.OpenDirectory(Directory.GetParent(Path.GetDirectoryName(_runtimeDiscovery.DiagnosticsPath)!)!.Parent!.FullName); }
        catch (Exception ex) { ErrorMessage = "Run Detect Again first. " + ex.Message; }
    }

    private async Task<bool> SelectRuntimeAsync()
    {
        Status = "Detecting compatible runtimes…";
        _runtimeDiscoveryResult = await _runtimeDiscovery.DetectAsync(_recommendRuntime ? null : PythonPath);
        RepairManagedRuntimeCommand.NotifyCanExecuteChanged();
        RuntimeDiagnostics = string.Join("\n\n", _runtimeDiscoveryResult.Candidates.Select(x =>
            $"{x.Candidate.Origin}: {x.Candidate.Path}\nPython {x.Validation.PythonVersion ?? "unavailable"} · {x.Validation.ArchitectureBits} bit · {x.Validation.EnvironmentType ?? "unknown"}\n" +
            (x.Validation.RuntimeReady ? $"Validated {x.Validation.ProfileId}; providers {string.Join(", ", x.Validation.Providers ?? [])}. Model compute is tested separately."
                : string.Join("; ", (x.Validation.Issues ?? []).Take(6))))) + "\n\n" + _runtimeDiscoveryResult.MediaStatus;
        if (_runtimeDiscoveryResult.Selected is not { } selected)
        {
            RuntimeReady = false;
            RuntimeProfileSummary = "No compatible inference environment found";
            RuntimeSummary = "No validated runtime is available. Choose Python, Detect Again, or explicitly repair an application-managed environment. Global Python is never modified.";
            Status = "Runtime recovery needed · Settings remain available";
            return false;
        }
        PythonPath = selected.Candidate.Path;
        ActivePythonPath = selected.Candidate.Path;
        RuntimeProfileSummary = selected.Validation.ProfileId + " · " + selected.Validation.PythonVersion + " · " + selected.Validation.EnvironmentType + " · " + selected.Validation.ArchitectureBits + " bit · native imports passed";
        if (_runtimeDiscoveryResult.Candidates.FirstOrDefault(x => x.Validation.Backend == "directml" && x.Validation.RuntimeReady) is { } directml)
            Environment.SetEnvironmentVariable("AVS_DIRECTML_PYTHON_PATH", directml.Candidate.Path);
        return true;
    }
}
