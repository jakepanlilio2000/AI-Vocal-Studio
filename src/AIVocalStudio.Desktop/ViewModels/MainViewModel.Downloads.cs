using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private readonly IModelTransferService _transfers;
    private CancellationTokenSource? _downloadCancellation;
    private Task? _downloadTask;
    private Task _transferRestoreTask = Task.CompletedTask;
    private long _transferRestoreSequence;
    private readonly SemaphoreSlim _transferRestoreGate = new(1);
    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(CancelDownloadCommand))]
    [NotifyCanExecuteChangedFor(nameof(CancelCommand))]
    private bool isDownloading;
    [ObservableProperty] private ModelTransferStatus? transferStatus;
    [ObservableProperty] private string transferNotice = "Downloads are explicit. An owned interrupted transfer is validated before resuming. Internet is required only for downloading.";
    public string TransferSummary => TransferStatus?.Summary ?? "No transfer in this session";
    public string TransferMetrics => TransferStatus?.Metrics ?? "Bytes, rate and ETA appear only when measurable.";
    public double TransferPercent => TransferStatus?.Percent ?? 0;
    public bool TransferIndeterminate => IsDownloading && TransferStatus?.Stage is not "downloading";

    partial void OnTransferStatusChanged(ModelTransferStatus? value)
    {
        foreach (var name in new[] { nameof(TransferSummary), nameof(TransferMetrics), nameof(TransferPercent), nameof(TransferIndeterminate) })
            OnPropertyChanged(name);
        RetryDownloadCommand.NotifyCanExecuteChanged();
    }
    partial void OnIsDownloadingChanged(bool value) => OnPropertyChanged(nameof(TransferIndeterminate));

    private bool CanDownloadModel() => !IsBusy && CatalogPreview is { InstallationApproved: true, SizeBytes: > 0 }
        && CatalogPreview.SizeBytes <= 512L * 1024 * 1024
        && CatalogPreview.Sha256.Length == 64
        && ((CatalogPreview.Family == "mdx_net" && CatalogPreview.RequiredAdapter == "audio-separator-mdx-cpu / 1")
            || (CatalogPreview.Family == "open_unmix" && CatalogPreview.RequiredAdapter == "open-unmix-umxhq-cpu / 1"))
        && CatalogPreview.InventoryState is "available_for_download" or "missing";
    private bool CanCancelDownload() => IsDownloading && _downloadCancellation is not null;
    private bool CanRetryDownload() => CanDownloadModel() && TransferStatus?.Stage is "failed" or "canceled" or "interrupted"
        && CatalogPreview?.ModelId == TransferStatus.ModelId && CatalogPreview?.RevisionId == TransferStatus.RevisionId;

    [RelayCommand(CanExecute = nameof(CanDownloadModel))]
    private Task DownloadModelAsync() => _downloadTask = GuardAsync(async () =>
    {
        var item = CatalogPreview ?? throw new EngineException("UNKNOWN_MODEL", "Select a reviewed revision first.");
        var identity = item.Identity;
        var directory = ModelDirectory;
        _downloadCancellation = new CancellationTokenSource();
        IsDownloading = true;
        TransferStatus = null;
        TransferNotice = "Preparing reviewed download; existing revisions and model selection are preserved.";
        var progress = new Progress<ModelTransferStatus>(value =>
        {
            if (!IsDownloading) return;
            TransferStatus = value;
            Status = $"Model download · {value.Stage}";
        });
        try
        {
            var result = await _transfers.DownloadAsync(ActivePythonPath, directory, identity, progress, _downloadCancellation.Token);
            TransferStatus = result;
            TransferNotice = result.Stage switch
            {
                "installed" => "Verified revision installed. Offline inventory refreshed; processing selection is unchanged.",
                "canceled" => "Canceled. Owned partial retained; Retry validates it before resuming.",
                "interrupted" => "Interrupted. Check the connection and choose Retry; partial files are never installed.",
                _ => "Installation failed. Review the error and retry only after resolving it."
            };
            if (result.Error is not null) TransferNotice += $" {result.Error.Code}: {result.Error.Message}";
            if (result.Warning is not null) TransferNotice += $" Warning: {result.Warning.Code}: {result.Warning.Message}";
            AddActivity($"Model {identity.ModelId}/{identity.RevisionId}: {result.Stage}");
            if (!_disposed && _studio is not null) await RefreshStudioCoreAsync(forceVerify: true);
            Status = $"Model transfer {result.Stage}";
        }
        catch (Exception ex)
        {
            TransferNotice = "Transfer stopped. Retry checks the persisted partial and immutable identity. " + ex.Message;
            TransferStatus = new ModelTransferStatus(1, TransferStatus?.TransferId ?? Guid.NewGuid().ToString("N"), identity.ModelId, identity.RevisionId,
                TransferStatus?.Sequence ?? 0, "interrupted", TransferStatus?.BytesTransferred ?? 0, item.SizeBytes ?? 1,
                TransferStatus?.ElapsedSeconds ?? 0, null, null, TransferStatus?.LastProgressUtc,
                new TransferError(ex is EngineException error ? error.Code : "TRANSFER_INTERRUPTED", ex.Message));
            throw;
        }
        finally
        {
            IsDownloading = false;
            _downloadCancellation.Dispose();
            _downloadCancellation = null;
        }
    });

    [RelayCommand(CanExecute = nameof(CanRetryDownload))]
    private Task RetryDownloadAsync() => DownloadModelAsync();

    [RelayCommand(CanExecute = nameof(CanCancelDownload))]
    private void CancelDownload()
    {
        _downloadCancellation?.Cancel();
        TransferNotice = "Cancellation requested; waiting for owned file/network cleanup.";
    }

    private async Task RestoreTransferAsync()
    {
        var sequence = ++_transferRestoreSequence;
        if (IsDownloading) return;
        TransferStatus = null;
        if (CatalogPreview is not { InstallationApproved: true } item)
        {
            TransferNotice = "Select an admitted exact revision to inspect its saved transfer.";
            return;
        }
        var identity=item.Identity;var directory=ModelDirectory;var python=ActivePythonPath;
        bool Current() => !_disposed && !IsDownloading && sequence==_transferRestoreSequence
            && CatalogPreview?.Identity==identity && ModelDirectory==directory && ActivePythonPath==python;
        if (!System.IO.File.Exists(python)) { TransferNotice="Detect a compatible local runtime to inspect or install this revision.";return; }
        TransferNotice="Checking the selected revision's saved transfer…";
        try
        {
            await _transferRestoreGate.WaitAsync();
            ModelTransferStatus? saved;
            try
            {
                if (!Current()) return;
                saved=await _transfers.ReadSavedAsync(python,directory,identity);
            }
            finally { _transferRestoreGate.Release(); }
            if (!Current()) return;
            TransferStatus=saved;
            TransferNotice=saved is null ? "No saved transfer for this exact revision. Downloads are explicit."
                : saved.Stage=="installed" ? "Previous transfer installed this exact revision; inventory determines current availability."
                : "Previous transfer: "+saved.Stage+". Choose Download or Retry to validate the owned partial; nothing resumes automatically.";
            if (saved?.Error is not null) TransferNotice += $" {saved.Error.Code}: {saved.Error.Message}";
        }
        catch (Exception ex)
        {
            if (!Current()) return;
            TransferNotice="Stored transfer unavailable: "+ex.Message;
            _log.Warning(ex,"Reading persisted transfer failed; inference settings preserved");
        }
    }
}
