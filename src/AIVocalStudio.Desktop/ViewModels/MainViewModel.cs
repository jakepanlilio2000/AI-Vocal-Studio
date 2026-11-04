using System.Collections.ObjectModel;
using System.IO;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Serilog;
using AIVocalStudio.Desktop.Services;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel : ObservableObject, IAsyncDisposable
{
    private readonly ISettingsStore _settings;
    private readonly Func<string, IEngineClient> _createClient;
    private readonly ILogger _log;
    private IEngineClient? _engine;
    private CancellationTokenSource? _inspectionCancellation;
    private bool _initialized;
    private bool _disposed;

    public MainViewModel(ISettingsStore settings, Func<string, IEngineClient> createClient,
        string defaultPython, string? defaultFfprobe, ILogger logger, IStudioDialogs? dialogs = null,
        string? defaultModelDirectory = null, string? defaultOutputDirectory = null, IModelTransferService? modelTransferService = null,
        IRuntimeDiscoveryService? runtimeDiscovery = null, IModelLifecycleService? lifecycleService = null, IJobHistoryService? historyService = null, IMediaToolDiscoveryService? mediaDiscovery = null, IBatchQueueService? batchQueue = null,
        IAudioTransport? audioTransport = null, IMixerProjectStore? mixerProjects = null, IStudioPresetStore? presetStore = null)
    {
        _settings = settings;
        _history = historyService ?? (settings is AIVocalStudio.Infrastructure.SettingsStore persistent
            ? new AIVocalStudio.Infrastructure.JobHistoryService(persistent.DatabasePath,logger) : null);
        _batch = batchQueue ?? (settings is AIVocalStudio.Infrastructure.SettingsStore batchStore
            ? new AIVocalStudio.Infrastructure.BatchQueueService(batchStore.DatabasePath,()=>HistoryPython,logger) : null);
        if(_batch is not null)_batch.Activity+=OnBatchActivity;
        _presets = presetStore ?? (settings is AIVocalStudio.Infrastructure.SettingsStore presetSettings ? new AIVocalStudio.Infrastructure.StudioPresetStore(presetSettings.DatabasePath, () => HistoryPython, logger) : null);
        _createClient = createClient;
        _log = logger;
        _lifecycle = lifecycleService ?? new AIVocalStudio.Infrastructure.ModelLifecycleService(logger);
        _mediaDiscovery = mediaDiscovery ?? new AIVocalStudio.Infrastructure.FfmpegDiscoveryService(Path.Combine(AppContext.BaseDirectory,"engine"), AppContext.BaseDirectory,
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"AIVocalStudio","MediaTools"), logger);
        _runtimeDiscovery = runtimeDiscovery ?? new AIVocalStudio.Infrastructure.RuntimeDiscoveryService(
            Path.Combine(AppContext.BaseDirectory, "engine"), AppContext.BaseDirectory,
            Path.Combine(AppContext.BaseDirectory, "managed-runtimes"), logger, mediaDiscovery: _mediaDiscovery);
        _transfers = modelTransferService ?? new AIVocalStudio.Infrastructure.ModelTransferService(logger);
        pythonPath = defaultPython;
        ffprobePath = defaultFfprobe ?? "";
        _dialogs = dialogs ?? new StudioDialogs();
        modelDirectory = defaultModelDirectory ?? Path.Combine(AppContext.BaseDirectory, "models-cache");
        outputDirectory = defaultOutputDirectory ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyMusic), "AI Vocal Studio");
        selectedDestination = Destinations[0];
        var mixerStorage = settings is AIVocalStudio.Infrastructure.SettingsStore mixerStore ? Path.GetDirectoryName(mixerStore.DatabasePath)!
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AIVocalStudio");
        Mixer = new(() => _mediaTools, () => OutputDirectory, _dialogs, logger, Path.Combine(mixerStorage, "AudioCache"),
            mixerProjects ?? (settings is AIVocalStudio.Infrastructure.SettingsStore projectsStore ? new AIVocalStudio.Infrastructure.MixerProjectStore(projectsStore.DatabasePath, () => HistoryPython, logger) : null), audioTransport);
        CatalogModels = new System.Windows.Data.ListCollectionView(Models);
        CatalogModels.Filter = item => item is StudioModel model && ModelCatalogPolicy.Matches(model, CatalogSearch, CatalogArchitecture, CatalogState);
    }

    [ObservableProperty] private string pythonPath;
    [ObservableProperty] private string ffprobePath;
    [ObservableProperty] private string status = "Ready to connect";
    [ObservableProperty] private string engineSummary = "Worker disconnected";
    [ObservableProperty] private string selectedPath = "";
    [ObservableProperty] private string fileName = "No audio selected";
    [ObservableProperty] private string fileSummary = "Drop a WAV, MP3 or FLAC file to get started.";
    [ObservableProperty] private string metadataSummary = "Run an inspection to read file metadata.";
    [ObservableProperty] private string sha256 = "No checksum yet";
    [ObservableProperty] private double progressPercent;
    [ObservableProperty] private string progressSummary = "No job running";
    [ObservableProperty] private string errorMessage = "";

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(ConnectCommand))]
    [NotifyCanExecuteChangedFor(nameof(RestartCommand))]
    [NotifyCanExecuteChangedFor(nameof(InspectCommand))]
    [NotifyCanExecuteChangedFor(nameof(SeparateCommand))]
    [NotifyCanExecuteChangedFor(nameof(RefreshModelsCommand))]
    [NotifyCanExecuteChangedFor(nameof(ImportCommand))]
    [NotifyCanExecuteChangedFor(nameof(ImportFolderCommand))]
    [NotifyCanExecuteChangedFor(nameof(RefreshHardwareCommand))]
    [NotifyCanExecuteChangedFor(nameof(ChooseModelDirectoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(ChooseOutputDirectoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(ChoosePythonCommand))]
    [NotifyCanExecuteChangedFor(nameof(ChooseFfprobeCommand))]
    [NotifyCanExecuteChangedFor(nameof(ChooseFfmpegCommand))]
    [NotifyCanExecuteChangedFor(nameof(DetectRuntimeCommand))]
    [NotifyCanExecuteChangedFor(nameof(UseRecommendedRuntimeCommand))]
    [NotifyCanExecuteChangedFor(nameof(ValidateEnvironmentCommand))]
    [NotifyCanExecuteChangedFor(nameof(ShowSessionResultCommand))]
    [NotifyCanExecuteChangedFor(nameof(UseCatalogRevisionCommand))]
    [NotifyCanExecuteChangedFor(nameof(DownloadModelCommand))]
    [NotifyCanExecuteChangedFor(nameof(RetryDownloadCommand))]
    [NotifyCanExecuteChangedFor(nameof(RefreshHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(NextHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(PreviousHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(ReconcileHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(ValidateHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(OpenHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(RetryHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(ForgetHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(CancelPendingHistoryCommand))]
    [NotifyCanExecuteChangedFor(nameof(SaveRetentionCommand))]
    [NotifyCanExecuteChangedFor(nameof(OpenRecoveryDiagnosticsCommand))]
    private bool isBusy;

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(CancelCommand))]
    private bool isInspecting;

    public ObservableCollection<string> Activity { get; } = [];
    public bool CanConfigure => !IsBusy;
    public bool HasError => !string.IsNullOrEmpty(ErrorMessage);
    partial void OnErrorMessageChanged(string value) => OnPropertyChanged(nameof(HasError));
    partial void OnIsBusyChanged(bool value) { UpdateAdvancedCommands(); OnPropertyChanged(nameof(CanConfigure)); OnPropertyChanged(nameof(SeparationHint)); RepairManagedRuntimeCommand.NotifyCanExecuteChanged(); UpdateLifecycleCommands(); UpdateBatchCommands();PreviewOriginalCommand.NotifyCanExecuteChanged();OpenCurrentInMixerCommand.NotifyCanExecuteChanged();PreviewVerifiedStemCommand.NotifyCanExecuteChanged();OpenJobInMixerCommand.NotifyCanExecuteChanged(); }
    partial void OnSelectedPathChanged(string value) { InspectCommand.NotifyCanExecuteChanged(); SeparateCommand.NotifyCanExecuteChanged(); PreviewOriginalCommand.NotifyCanExecuteChanged();OnPropertyChanged(nameof(SeparationHint)); }
    private bool CanConnect() => !IsBusy;
    private bool CanInspect() => !IsBusy && MediaReady && !string.IsNullOrEmpty(SelectedPath);
    private bool CanCancel() => IsInspecting || IsSeparating || IsDownloading || IsRepairing || IsLifecycleBusy && _lifecycleKind != "remove";

    public async Task InitializeAsync()
    {
        if (_initialized) return;
        _initialized = true;
        await GuardAsync(async () =>
        {
            var saved = await _settings.LoadAsync();
            if (_settings is IModelSelectionStore selections)
                _modelSelection = await selections.LoadModelSelectionAsync();
            if (saved is not null)
            {
                PythonPath = saved.PythonPath;
                FfprobePath = saved.FfprobePath ?? "";
                ModelDirectory = saved.ModelDirectory ?? ModelDirectory;
                OutputDirectory = saved.OutputDirectory ?? OutputDirectory;
                _preferredDevice = saved.Device;
                AllowCpuFallback = saved.AllowCpuFallback;
                ProcessingThreadCount = saved.ProcessingThreadCount;
                LifecycleOperationId = saved.LifecycleOperationId ?? "";
            }
            if (_settings is IMediaToolSettingsStore mediaStore && await mediaStore.LoadMediaToolsAsync() is { } tools)
            { FfmpegPath = tools.Ffmpeg.Path; FfprobePath = tools.Ffprobe.Path; }
            await RefreshHistoryCoreAsync();
            await RefreshPresetsCoreAsync();
            await ConnectCoreAsync();
            await InitializeBatchAsync();
            if (_history is not null)
            {
                try { await _history.OperateAsync(HistoryPython,"reconcile",new { limit=50 });await LoadRetentionAsync();await RefreshHistoryCoreAsync(); }
                catch (Exception ex) { HistorySummary += " Recovery needs attention: " + ex.Message;_log.Warning(ex,"History startup recovery retained uncertain work"); }
            }
        });
    }

    public void ImportPath(string path)
    {
        if (IsBusy) return;
        if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\", StringComparison.Ordinal)
            || path.StartsWith("//", StringComparison.Ordinal) || !File.Exists(path))
        {
            ErrorMessage = "Choose an existing local audio file. Its actual streams will be checked by FFprobe.";
            return;
        }
        ErrorMessage = "";
        _currentInspection = null;
        AudioStreams.Clear();
        SelectedAudioStream = null;
        SelectedPath = Path.GetFullPath(path);
        FileName = Path.GetFileName(path);
        FileSummary = SelectedPath;
        MetadataSummary = "Ready for CPU inspection.";
        Sha256 = "No checksum yet";
        ProgressPercent = 0;
        ProgressSummary = "File imported";
        SeparationState = "Ready";
        ElapsedSummary = "";
        Outputs.Clear();
        HasResults = false;
        ResultDirectory = "";
        Status = "Audio ready";
        AddActivity("Imported one local audio file.");
    }

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task ConnectAsync() => GuardAsync(ConnectCoreAsync);

    private async Task ConnectCoreAsync()
    {
        if (_engine is not null) { await _engine.DisposeAsync(); _engine = null; _studio = null; }
        RuntimeReady = false;
        await SelectMediaToolsAsync();
        if (!await SelectRuntimeAsync()) return;
        Status = "Connecting to CPU worker…";
        EngineSummary = "Connecting…";
        _studio = null;
        RuntimeReady = false;
        RuntimeSummary = "Connect the CPU worker to check its dependencies.";
        Models.Clear();
        SelectedModel = null;
        try { await _transferRestoreTask.WaitAsync(TimeSpan.FromSeconds(15)); }
        catch (Exception ex) { _log.Warning(ex,"Transfer metadata inspection ended during disposal"); }
        if (_engine is not null) await _engine.DisposeAsync();
        await _selectionSave;
        _engine = null;
        ObjectDisposedException.ThrowIf(_disposed, this);
        var settings = CurrentSettings();
        ObjectDisposedException.ThrowIf(_disposed, this);
        _engine = _createClient(settings.PythonPath);
        if (_engine is IMediaConfiguredEngineClient mediaClient) mediaClient.ConfigureMediaTools(_mediaTools);
        var capabilities = await _engine.ConnectAsync();
        await _settings.SaveAsync(settings);
        EngineSummary = $"CPU connected · Python {capabilities.PythonVersion} · engine {capabilities.EngineVersion}";
        Status = "Worker ready";
        _studio = _engine is IInferenceProtocolClient protocol
            ? new AIVocalStudio.Infrastructure.StudioInferenceService(protocol, _engine.StopAsync, _log) : null;
        await RefreshStudioCoreAsync();
        AddActivity("Worker connected. Local audio inspection and available model controls are ready.");
    }

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task RestartAsync() => GuardAsync(async () =>
    {
        if (_engine is null) { await ConnectCoreAsync(); return; }
        Status = "Restarting worker…";
        RuntimeReady = false;
        var capabilities = await _engine.RestartAsync();
        EngineSummary = $"CPU connected · Python {capabilities.PythonVersion} · engine {capabilities.EngineVersion}";
        Status = "Worker restarted";
        await RefreshStudioCoreAsync();
        AddActivity("Worker process replaced and protocol renegotiated.");
    });

    [RelayCommand(CanExecute = nameof(CanInspect))]
    private Task InspectAsync() => GuardAsync(async () =>
    {
        if (_engine is null || !_engine.IsConnected) await ConnectCoreAsync();
        if (_engine?.IsConnected != true)
            throw new EngineException("ENGINE_UNAVAILABLE", "No verified runtime is available. Open Settings to Detect Again, choose Python or repair a managed environment.");
        _inspectionCancellation = new CancellationTokenSource();
        IsInspecting = true;
        ProgressPercent = 0;
        Sha256 = "Computing…";
        Status = "Inspecting audio on CPU…";
        ProgressSummary = "Reading metadata…";
        var progress = new Progress<EngineProgress>(value =>
        {
            ProgressPercent = value.Fraction * 100;
            ProgressSummary = $"Hashing · {value.CompletedBytes:N0} / {value.TotalBytes:N0} bytes";
        });
        try
        {
            var result = await _engine!.InspectAsync(SelectedPath, AppliedFfprobePath,
                progress, _inspectionCancellation.Token, AllowMediaContainers);
            ApplyInspection(result);
            ProgressPercent = 100;
            ProgressSummary = "Inspection complete";
            Status = "Inspection complete";
            AddActivity("Real file metadata/checksum inspected. No separation was performed.");
        }
        catch (OperationCanceledException)
        {
            Sha256 = "Inspection cancelled";
            ProgressSummary = "Cancelled";
            Status = "Inspection cancelled";
            AddActivity("Inspection cancelled. No output files created.");
        }
        catch
        {
            Sha256 = "Inspection failed";
            ProgressSummary = "Failed";
            throw;
        }
        finally
        {
            IsInspecting = false;
            _inspectionCancellation.Dispose();
            _inspectionCancellation = null;
        }
    });

    [RelayCommand(CanExecute = nameof(CanCancel))]
    private void Cancel()
    {
        if (IsRepairing) { _repairCancellation?.Cancel(); Status = "Canceling runtime repair; the current runtime is preserved…"; return; }
        if (IsLifecycleBusy) { _lifecycleCancellation?.Cancel(); Status = "Pausing owned lifecycle operation at a safe boundary…"; return; }
        if (IsDownloading) { CancelDownload(); return; }
        _inspectionCancellation?.Cancel();
        _separationCancellation?.Cancel();
        Status = IsSeparating ? "Cancelling separation…" : "Cancelling inspection…";
    }

    private async Task GuardAsync(Func<Task> action)
    {
        if (IsBusy || _disposed) return;
        IsBusy = true;
        ErrorMessage = "";
        try { await action(); }
        catch (OperationCanceledException) { Status = "Operation canceled or paused; existing source, settings and verified data are preserved."; }
        catch (Exception ex)
        {
            ErrorMessage = ex is EngineException engine ? $"{engine.Code}: {engine.Message}" : ex.Message;
            Status = "Action failed — review the notification";
            if (_engine?.IsConnected != true) EngineSummary = "Worker disconnected · reconnect to recover";
            AddActivity(ErrorMessage);
            _log.Error(ex, "User action failed");
        }
        finally { IsBusy = false; }
    }

    private void AddActivity(string message)
    {
        Activity.Insert(0, $"{DateTimeOffset.Now:HH:mm:ss}  {message}");
        while (Activity.Count > 40) Activity.RemoveAt(Activity.Count - 1);
    }

    public async ValueTask DisposeAsync()
    {
        _disposed = true;
        await Mixer.DisposeAsync();
        _batchPolling.Cancel();_batchImportCancellation?.Cancel();
        if(_batch is not null){_batch.Activity-=OnBatchActivity;await _batch.DisposeAsync();}
        if(_batchPollTask is not null)try{await _batchPollTask;}catch(OperationCanceledException){}
        _inspectionCancellation?.Cancel();
        _separationCancellation?.Cancel();
        _downloadCancellation?.Cancel();
        _repairCancellation?.Cancel();
        _lifecycleCancellation?.Cancel();
        if (_lifecycleTask is { } lifecycleTask)
        {
            try { await lifecycleTask.WaitAsync(TimeSpan.FromSeconds(20)); }
            catch (Exception ex) { _log.Warning(ex, "Lifecycle shutdown retained a journal for deliberate recovery"); }
        }
        if (_downloadTask is { } download)
        {
            try { await download.WaitAsync(TimeSpan.FromSeconds(15)); }
            catch (Exception ex) { _log.Warning(ex, "Transfer shutdown needs recovery on next explicit retry"); }
        }
        try { await _transferRestoreTask.WaitAsync(TimeSpan.FromSeconds(15)); }
        catch (Exception ex) { _log.Warning(ex,"Transfer metadata inspection ended during disposal"); }
        if (_engine is not null) await _engine.DisposeAsync();
        await _selectionSave;
    }
}
