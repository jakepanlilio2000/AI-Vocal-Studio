using System.Collections.ObjectModel;
using System.IO;
using System.Text.Json;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private IModelLifecycleService _lifecycle = null!;
    private ModelLifecycleInfo? _lifecycleInfo;
    private CancellationTokenSource? _lifecycleCancellation;
    private string _lifecycleKind = "";
    private Task? _lifecycleTask;
    public ObservableCollection<StudioModel> InstalledModels { get; } = [];
    [ObservableProperty] private string lifecycleSummary = "Select an exact revision and refresh lifecycle details.";
    [ObservableProperty] private string lifecycleUsage = "Installed disk usage has not been checked.";
    [ObservableProperty] private string modelStorageSummary = "Refresh lifecycle to measure managed model storage.";
    [ObservableProperty] private string lifecycleUpdateSummary = "Refresh to check the reviewed local update policy.";
    [ObservableProperty] private string lifecycleOperationId = "";
    [ObservableProperty] private string lifecycleDiagnostics = "No recovery pass in this session. Existing owned diagnostics remain on disk.";
    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(CancelCommand))]
    private bool isLifecycleBusy;

    private void UpdateLifecycleCommands()
    {
        RefreshLifecycleCommand.NotifyCanExecuteChanged(); RemoveRevisionCommand.NotifyCanExecuteChanged();
        RelocateStorageCommand.NotifyCanExecuteChanged(); ResumeLifecycleCommand.NotifyCanExecuteChanged();
        RecoverStagesCommand.NotifyCanExecuteChanged(); UnloadProcessingModelCommand.NotifyCanExecuteChanged();
        PreviewApprovedUpdateCommand.NotifyCanExecuteChanged(); ViewInstalledRevisionCommand.NotifyCanExecuteChanged(); OpenRecoveryDiagnosticsCommand.NotifyCanExecuteChanged();
    }
    partial void OnLifecycleOperationIdChanged(string value) => ResumeLifecycleCommand.NotifyCanExecuteChanged();
    private void InvalidateLifecycle()
    {
        _lifecycleInfo = null;
        LifecycleSummary = "Select Refresh lifecycle to check active use, exact disk usage and approved updates.";
        LifecycleUsage = "No current disk usage measurement for this preview.";
        LifecycleUpdateSummary = "Update status needs refresh.";
        UpdateLifecycleCommands();
    }
    private bool CanLifecycle() => !IsBusy && _engine?.IsConnected == true && CatalogPreview is not null;
    private bool CanRemoveRevision() => CanLifecycle() && _lifecycleInfo?.CanRemove == true && _lifecycleInfo.ModelId == CatalogPreview?.ModelId && _lifecycleInfo.RevisionId == CatalogPreview?.RevisionId;
    private bool CanRelocateStorage() => !IsBusy && _engine?.IsConnected == true && InstalledModels.Count > 0;
    private bool CanResumeLifecycle() => !IsBusy && _engine?.IsConnected == true && Guid.TryParseExact(LifecycleOperationId, "N", out _);
    private bool CanRecoverStages() => !IsBusy && _engine?.IsConnected == true;
    private bool CanPreviewApprovedUpdate() => CanLifecycle() && _lifecycleInfo?.ApprovedUpdates.Length > 0;

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private void ViewInstalledRevision(StudioModel? model) { if (model is not null) CatalogPreview = model; }
    [RelayCommand(CanExecute = nameof(CanLifecycle))]
    private Task RefreshLifecycleAsync() => GuardAsync(RefreshLifecycleCoreAsync);
    private async Task RefreshLifecycleCoreAsync()
    {
        if (CatalogPreview is not { } model) return;
        var directory=ModelDirectory;var python=ActivePythonPath;
        _lifecycleInfo=null;UpdateLifecycleCommands();
        var info=await _lifecycle.DescribeAsync(python,directory,model.Identity);
        var storage=await _lifecycle.StorageSummaryAsync(python,directory);
        if (_disposed || CatalogPreview?.Identity!=model.Identity || ModelDirectory!=directory || ActivePythonPath!=python) return;
        _lifecycleInfo = info;
        LifecycleSummary = info.Notice + (info.InUse ? " Unload this instance's idle model, or finish work in the other instance." : "") +
            (info.PendingTransfer ? " Pending/resumable transfers must finish first." : "") + " Saved exact selections are retained when a revision is removed.";
        LifecycleUsage = $"Selected managed revision snapshot: {info.InstalledBytes:N0} logical bytes (includes installation marker). Available storage: {info.FreeStorageBytes?.ToString("N0") ?? "unknown"} bytes.";
        ModelStorageSummary=storage is null ? "Storage totals are unavailable from this lifecycle provider."
            : $"Verified managed revisions: {storage.VerifiedRevisions} · {storage.VerifiedBytes:N0} logical bytes. Corrupt managed revisions: {storage.CorruptRevisions} · {storage.CorruptBytes:N0} bytes. Unmeasured/in-use revisions: {storage.UnmeasuredRevisions}. {storage.Scope}";
        LifecycleUpdateSummary = info.UpdateMessage + (info.ApprovedUpdates.Length > 0 ? " " + string.Join(", ", info.ApprovedUpdates.Select(x => x.GetProperty("revision_id").GetString())) : "");
        UpdateLifecycleCommands();
    }
    [RelayCommand(CanExecute = nameof(CanPreviewApprovedUpdate))]
    private void PreviewApprovedUpdate()
    {
        var revision = _lifecycleInfo!.ApprovedUpdates[^1];
        CatalogPreview = Models.FirstOrDefault(m => m.ModelId == revision.GetProperty("model_id").GetString() && m.RevisionId == revision.GetProperty("revision_id").GetString())
            ?? throw new EngineException("UPDATE_UNAVAILABLE", "Refresh the catalog to preview this exact approved revision.");
        Status = "Approved revision previewed. Download it, then explicitly choose Use selected revision; processing selection is unchanged.";
    }
    [RelayCommand(CanExecute = nameof(CanRecoverStages))]
    private Task UnloadProcessingModelAsync() => GuardAsync(async () =>
    {
        if (_engine is not IInferenceProtocolClient protocol) return;
        await protocol.RequestInferenceAsync(InferenceOperation.UnloadModel, new { });
        await RefreshLifecycleCoreAsync();
        Status = "This instance's idle model unloaded; other instance leases remain protected.";
    });
    [RelayCommand(CanExecute = nameof(CanRemoveRevision))]
    private Task RemoveRevisionAsync() => _lifecycleTask = GuardAsync(async () =>
    {
        var model = CatalogPreview ?? throw new EngineException("UNKNOWN_MODEL", "Preview the exact revision first.");
        var plan = await _lifecycle.PlanRemovalAsync(ActivePythonPath, ModelDirectory, model.Identity);
        if (!_dialogs.Confirm("Remove exact model revision", $"Remove {plan.ModelId} / {plan.RevisionId}?\n\n{plan.Bytes:N0} logical bytes.\n{plan.Notice}\nActive inference, pending transfers and retained job/result/project references block removal. Other revisions, downloads, user audio and results are preserved.")) return;
        LifecycleOperationId = plan.OperationId;await _settings.SaveAsync(CurrentSettings());
        await RunLifecycleCoreAsync("remove", plan.OperationId, plan.ConfirmationToken);
        await RefreshStudioCoreAsync(forceVerify: true);await RefreshLifecycleCoreAsync();
        Status = "Confirmed revision removed; exact saved model selection retained.";
    });
    [RelayCommand(CanExecute = nameof(CanRelocateStorage))]
    private Task RelocateStorageAsync() => _lifecycleTask = GuardAsync(async () =>
    {
        if (_dialogs.ChooseDirectory("Choose empty storage for a verified model copy") is not string destination) return;
        if (!_dialogs.Confirm("Relocate model storage", $"Copy and verify installed managed revisions to:\n{destination}\n\nThe current cache and exact model selection are preserved. Storage switches only after verification. Source files remain for rollback and separate, explicit removal.")) return;
        var plan = await _lifecycle.PrepareRelocationAsync(ActivePythonPath, ModelDirectory, destination);
        LifecycleOperationId = plan.GetProperty("operation_id").GetString()!;await _settings.SaveAsync(CurrentSettings());
        await ApplyRelocationCoreAsync(LifecycleOperationId);
    });
    [RelayCommand(CanExecute = nameof(CanResumeLifecycle))]
    private Task ResumeLifecycleAsync() => _lifecycleTask = GuardAsync(async () =>
    {
        var operation = await _lifecycle.OperationDetailsAsync(ActivePythonPath, LifecycleOperationId);
        if (operation.GetProperty("kind").GetString() == "relocate") { await ApplyRelocationCoreAsync(LifecycleOperationId); return; }
        var mid = operation.GetProperty("model_id").GetString();var revision = operation.GetProperty("revision_id").GetString();
        if (!_dialogs.Confirm("Resume exact revision removal", $"Resume removal of {mid} / {revision}?\nOnly the authenticated operation's remaining files are removed. The exact selection remains unavailable until reinstalled.")) return;
        await RunLifecycleCoreAsync("remove", LifecycleOperationId, operation.GetProperty("confirmation_token").GetString());
        await RefreshStudioCoreAsync(forceVerify: true);await RefreshLifecycleCoreAsync();
    });
    private async Task ApplyRelocationCoreAsync(string operation)
    {
        var result = await RunLifecycleCoreAsync("relocate", operation, null);
        var destination = result.GetProperty("destination_root").GetString()!;
        var previous = CurrentSettings();
        var preview=CatalogPreview?.Identity;
        try
        {
            await _settings.SaveAsync(previous with { ModelDirectory = destination });
            await _lifecycle.AcknowledgeRelocationAsync(ActivePythonPath, operation, destination);
            ModelDirectory = destination;
        }
        catch
        {
            await _settings.SaveAsync(previous);
            ModelDirectory = previous.ModelDirectory ?? ModelDirectory;
            throw;
        }
        await RefreshStudioCoreAsync(forceVerify: true);
        CatalogPreview=Models.FirstOrDefault(m=>m.Identity==preview) ?? SelectedModel;
        await RefreshLifecycleCoreAsync();
        Status = "Verified storage selected. Source cache retained for rollback; exact revision selection preserved.";
    }
    [RelayCommand(CanExecute = nameof(CanRecoverStages))]
    private Task RecoverStagesAsync() => _lifecycleTask = GuardAsync(async () =>
    {
        var result = await RunLifecycleCoreAsync("recover", null, null);
        LifecycleDiagnostics=JsonSerializer.Serialize(result,new JsonSerializerOptions { WriteIndented=true });
        LifecycleSummary = $"Recovery examined {result.GetProperty("records_examined").GetInt32()} records and reclaimed {result.GetProperty("reclaimed_bytes").GetInt64():N0} logical bytes. Live, unrecognized or uncertain stages were retained. Model downloads and user output folders are excluded.";
        Status = "Bounded owned-stage recovery complete";
    });
    private bool CanOpenRecoveryDiagnostics() => !IsBusy && Directory.Exists(_lifecycle.DiagnosticsDirectory);
    [RelayCommand(CanExecute = nameof(CanOpenRecoveryDiagnostics))]
    private void OpenRecoveryDiagnostics()
    {
        try { if (_lifecycle.DiagnosticsDirectory is { } path) _dialogs.OpenDirectory(path); }
        catch (Exception ex) { ErrorMessage=ex.Message; }
    }
    private async Task<JsonElement> RunLifecycleCoreAsync(string kind, string? operation, string? confirmation)
    {
        _lifecycleKind = kind;_lifecycleCancellation = new CancellationTokenSource();IsLifecycleBusy = true;
        try
        {
            var progress = new Progress<string>(text => { LifecycleSummary = text; Status = "Model lifecycle · " + text; });
            var result = await _lifecycle.RunAsync(ActivePythonPath, kind, operation, confirmation, progress, _lifecycleCancellation.Token);
            if (kind != "remove") _lifecycleCancellation.Token.ThrowIfCancellationRequested();
            return result;
        }
        finally { IsLifecycleBusy = false;_lifecycleCancellation.Dispose();_lifecycleCancellation = null;_lifecycleKind = ""; }
    }
}
