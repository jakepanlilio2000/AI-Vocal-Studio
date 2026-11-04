using System.Collections.ObjectModel;
using System.IO;
using AIVocalStudio.Core;
using AIVocalStudio.Desktop.Services;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private readonly IStudioDialogs _dialogs;
    private IStudioInferenceService? _studio;
    private CancellationTokenSource? _separationCancellation;
    private string _preferredDevice = "cpu";
    private IReadOnlyList<StudioDevice> _runtimeDevices = [];

    public IReadOnlyList<StudioDestination> Destinations { get; } = [
        new(StudioSection.Dashboard, "Dashboard", "\uE80F", "Your local audio workspace"),
        new(StudioSection.VocalRemover, "Vocal Remover", "\uE8D6", "Separate vocals and instrumental"),
        new(StudioSection.MultiStemStudio, "Multi-Stem Studio", "\uE90F", "Work with the stems a model provides"),
        new(StudioSection.BatchProcessing, "Batch Processing", "\uE8FD", "Sequential queue workspace"),
        new(StudioSection.ModelManager, "Model Manager", "\uE7B8", "Browse reviewed revisions and offline inventory"),
        new(StudioSection.ProcessingHistory, "Processing History", "\uE81C", "Persistent jobs, attempts and verified results"),
        new(StudioSection.Settings, "Settings", "\uE713", "Local runtime and output preferences")];

    [ObservableProperty] private StudioDestination selectedDestination;
    [ObservableProperty] private string modelDirectory;
    [ObservableProperty] private string outputDirectory;
    [ObservableProperty] private StudioModel? selectedModel;
    [ObservableProperty] private StudioDevice? selectedDevice;
    [ObservableProperty] private bool runtimeReady;
    [ObservableProperty] private string runtimeSummary = "Connect the local worker to check the CPU engine.";
    [ObservableProperty] private string resultDirectory = "";
    [ObservableProperty] private string separationState = "Ready";
    [ObservableProperty] private string elapsedSummary = "";
    [ObservableProperty] private bool hasResults;
    [ObservableProperty] private string hardwareSummary = "Refresh to inspect local hardware and installed providers. Discovery does not prove acceleration.";

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task RefreshHardwareAsync() => GuardAsync(async () =>
    {
        if (_engine is null || !_engine.IsConnected) await ConnectCoreAsync();
        HardwareSummary = await (_studio ?? throw new EngineException("ENGINE_UNAVAILABLE", "Connect the worker first.")).GetHardwareCapabilitiesAsync();
        Status = "Hardware discovery complete · review availability and test status";
    });

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(CancelCommand))]
    private bool isSeparating;

    public ObservableCollection<StudioModel> Models { get; } = [];
    public ObservableCollection<StudioDevice> Devices { get; } = [];
    public ObservableCollection<OutputItem> Outputs { get; } = [];
    public ObservableCollection<SessionResult> SessionResults { get; } = [];
    public string PageTitle => SelectedDestination.Label;
    public string PageDescription => IsVocalRemover && SelectedModel?.OutputContract is { } contract
        ? "Separate " + string.Join(" · ", contract.Stems.Select(x => x.DisplayName)) : SelectedDestination.Description;
    public bool IsDashboard => SelectedDestination.Section == StudioSection.Dashboard;
    public bool IsVocalRemover => SelectedDestination.Section == StudioSection.VocalRemover;
    public bool IsMultiStem => SelectedDestination.Section == StudioSection.MultiStemStudio;
    public bool IsBatch => SelectedDestination.Section == StudioSection.BatchProcessing;
    public bool IsModelManager => SelectedDestination.Section == StudioSection.ModelManager;
    public bool IsHistory => SelectedDestination.Section == StudioSection.ProcessingHistory;
    public bool IsSettings => SelectedDestination.Section == StudioSection.Settings;
    public string SupportedRuntimeModels => "Model/backend contracts: " + string.Join("; ", Models.Select(m => m.DisplayName + " [" + string.Join(", ", m.SupportedDevices) + "]")) + ". GPU execution is qualified separately on the current device.";
    public string ModelSummary => SelectedModel?.AvailabilitySummary ?? "Choose a model folder in Settings, then refresh.";
    public string DeviceSummary => SelectedDevice?.Reason ?? "CPU processing keeps the same selected model. Auto requires matching local benchmark evidence to use GPU.";
    public string ResultCount => SessionResults.Count == 1 ? "1 separation this session" : $"{SessionResults.Count} separations this session";
    public string SeparationHint => IsSeparating ? "Processing locally. You can navigate while the worker runs."
        : !MediaReady ? "Validate FFmpeg and FFprobe in Settings before processing."
        : !RuntimeReady ? RuntimeSummary
        : SelectedModel?.IsVerified != true ? ModelSummary
        : SelectedDevice?.Available != true ? "Select CPU or a configured optional backend."
        : string.IsNullOrEmpty(SelectedPath) ? "Import an audio file to begin."
        : AudioStreams.Count > 1 && SelectedAudioStream is null ? "Choose an audio stream before separation."
        : string.IsNullOrWhiteSpace(OutputDirectory) ? "Choose an output folder."
        : "Creates a new result folder and preserves your source audio.";

    partial void OnSelectedDestinationChanged(StudioDestination value)
    {
        foreach (var name in new[] { nameof(PageTitle), nameof(PageDescription), nameof(IsDashboard), nameof(IsVocalRemover),
                     nameof(IsMultiStem), nameof(IsBatch), nameof(IsModelManager), nameof(IsHistory), nameof(IsSettings) })
            OnPropertyChanged(name);
    }

    partial void OnSelectedModelChanged(StudioModel? value)
    {
        if (!_applyingInventory && value is not null)
        {
            _modelSelection = value.Identity;
            _selectionSave = SaveSelectionAsync(_modelSelection, _selectionSave);
        }
        OnPropertyChanged(nameof(ModelSummary));
        OnPropertyChanged(nameof(SelectedRevisionSummary));
        OnPropertyChanged(nameof(PageDescription));
        ApplyModelDevices();
        UpdateSeparationAvailability();
    }
    partial void OnSelectedDeviceChanged(StudioDevice? value)
    {
        if (value is not null) _preferredDevice = value.Id;
        OnPropertyChanged(nameof(DeviceSummary));
        UpdateSeparationAvailability();
    }
    partial void OnRuntimeReadyChanged(bool value) => UpdateSeparationAvailability();
    partial void OnRuntimeSummaryChanged(string value) => OnPropertyChanged(nameof(SeparationHint));
    partial void OnOutputDirectoryChanged(string value) => UpdateSeparationAvailability();
    partial void OnModelDirectoryChanged(string value)
    {
        _applyingInventory = true;
        Models.Clear(); InstalledModels.Clear(); SelectedModel = null; CatalogPreview = null;
        ModelStorageSummary = "Refresh lifecycle to measure this storage root.";
        _applyingInventory = false;
        RefreshCatalogFilter();
        OnPropertyChanged(nameof(SelectedRevisionSummary));
        RefreshModelsCommand.NotifyCanExecuteChanged();
    }
    partial void OnResultDirectoryChanged(string value) => OpenOutputFolderCommand.NotifyCanExecuteChanged();

    private void UpdateSeparationAvailability()
    {
        SeparateCommand.NotifyCanExecuteChanged();
        UpdateBatchCommands();
        OnPropertyChanged(nameof(SeparationHint));
    }

    private bool CanSeparate() => !IsBusy && !BatchRunning && !BatchNativeActive && RuntimeReady && MediaReady && OutputFormats.Contains(SelectedOutputFormat) && SelectedModel?.IsVerified == true
        && SelectedDevice?.Available == true && SelectedDevice.Id is "cpu" or "auto" or "cuda" or "directml"
        && (SelectedDevice.Id == "auto" || SelectedModel.SupportedDevices.Contains(SelectedDevice.Id))
        && !string.IsNullOrEmpty(SelectedPath) && (AudioStreams.Count <= 1 || SelectedAudioStream is not null)
        && !string.IsNullOrWhiteSpace(OutputDirectory);
    private bool CanRefreshModels() => !IsBusy && !string.IsNullOrWhiteSpace(ModelDirectory);
    private bool CanOpenOutput() => !string.IsNullOrEmpty(ResultDirectory);
    private RuntimeSettings CurrentSettings() => new((_engine?.IsConnected == true ? ActivePythonPath : PythonPath).Trim(), AppliedFfprobePath,
        ModelDirectory.Trim(), OutputDirectory.Trim(), SelectedDevice?.Id ?? _preferredDevice, AllowCpuFallback, ProcessingThreadCount,
        string.IsNullOrWhiteSpace(LifecycleOperationId) ? null : LifecycleOperationId);

    [RelayCommand] private void Navigate(StudioDestination? destination) { if (destination is not null) SelectedDestination = destination; }
    [RelayCommand] private void GoToVocalRemover() => SelectedDestination = Destinations[1];
    [RelayCommand] private void GoToSettings() => SelectedDestination = Destinations[6];
    [RelayCommand] private void DismissError() => ErrorMessage = "";

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task ImportAsync() => IsBatch ? ImportBatchPathsAsync(_dialogs.ChooseAudio(_mediaTools?.Codecs.Where(c => c.DecoderTested).SelectMany(c => c.Extensions).Distinct().ToArray() ?? [], AllowMediaContainers))
        : IsMultiStem ? ImportMixerPathsAsync(_dialogs.ChooseAudio(_mediaTools?.Codecs.Where(c => c.DecoderTested).SelectMany(c => c.Extensions).Distinct().ToArray() ?? [], AllowMediaContainers))
        : ImportPathsAsync(_dialogs.ChooseAudio(_mediaTools?.Codecs.Where(c => c.DecoderTested).SelectMany(c => c.Extensions).Distinct().ToArray() ?? [], AllowMediaContainers));
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private void ChooseModelDirectory() { if (_dialogs.ChooseDirectory("Select the folder containing the verified model") is string path) ModelDirectory = path; }
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private void ChooseOutputDirectory() { if (_dialogs.ChooseDirectory("Select your separation output folder") is string path) OutputDirectory = path; }
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private void ChoosePython() { if (_dialogs.ChooseExecutable("python.exe") is string path) PythonPath = path; }
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private void ChooseFfprobe() { if (_dialogs.ChooseExecutable("ffprobe.exe") is string path) FfprobePath = path; }

    [RelayCommand(CanExecute = nameof(CanOpenOutput))]
    private void OpenOutputFolder()
    {
        try { _dialogs.OpenDirectory(ResultDirectory); }
        catch (Exception ex) { ErrorMessage = ex.Message; _log.Error(ex, "Opening the result folder failed"); }
    }

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task ShowSessionResultAsync(SessionResult? result) => GuardAsync(async () =>
    {
        if (result is null) return;
        Outputs.Clear(); HasResults = false; ResultDirectory = "";
        var sourceExists = await Task.Run(() =>
        {
            if (result.Result.Stems.Values.Any(stem => !File.Exists(stem.Path)))
                throw new EngineException("RESULT_MISSING", "A result file has moved or was removed. The original separation remains recorded in this session.");
            return File.Exists(result.InputPath);
        });
        SelectedPath = sourceExists ? result.InputPath : "";
        _currentInspection = null; AudioStreams.Clear(); SelectedAudioStream = null; SelectedImportedFile = null;
        FileName = result.FileName;
        FileSummary = result.InputPath + (sourceExists ? "" : " · original file unavailable");
        MetadataSummary = "Viewing a stored session result. Inspect the original to read its metadata again.";
        Sha256 = "Inspect the original to calculate its checksum.";
        ProgressPercent = 0;
        ProgressSummary = "Viewing session result";
        DisplayResult(result.Result);
        SeparationState = "Completed";
        Status = $"Viewing {result.FileName} · {result.ModelName} · verified on completion";
        SelectedDestination = Destinations[1];
    });

    [RelayCommand(CanExecute = nameof(CanRefreshModels))]
    private Task RefreshModelsAsync() => GuardAsync(async () =>
    {
        if (_engine is null || !_engine.IsConnected) await ConnectCoreAsync();
        else await RefreshStudioCoreAsync(forceVerify: true);
        await _settings.SaveAsync(CurrentSettings());
        Status = "Model and CPU engine checked";
    });

    private async Task RefreshStudioCoreAsync(bool forceVerify = false)
    {
        if (_studio is null) { RuntimeReady = false; RuntimeSummary = "This worker does not provide inference operations. Choose the current CPU worker."; return; }
        var health = await _studio.GetHealthAsync();
        RuntimeReady = health.RuntimeReady;
        RuntimeSummary = health.RuntimeReady ? "CPU engine ready · local processing" : "CPU setup needed: " + string.Join("; ", health.Issues);
        _runtimeDevices = await _studio.GetDevicesAsync();
        ApplyModelDevices();
        IReadOnlyList<StudioModel> models;
        try { models = await _studio.GetModelsAsync(ModelDirectory, forceVerify); }
        catch
        {
            RuntimeReady = false;
            RuntimeSummary = "Catalog unavailable or invalid. Refresh after repair; the exact selection is preserved.";
            throw;
        }
        await ApplyInventoryAsync(models);
        OnPropertyChanged(nameof(SupportedRuntimeModels));
        OnPropertyChanged(nameof(ModelSummary));
    }

    private void ApplyModelDevices()
    {
        if (_runtimeDevices.Count == 0) return;
        var preference = _preferredDevice;
        Devices.Clear();
        foreach (var device in _runtimeDevices)
        {
            var supported = SelectedModel is null || device.Id == "auto" || SelectedModel.SupportedDevices.Contains(device.Id);
            Devices.Add(supported ? device : device with { Available = false,
                Reason = "This model revision supports CPU only. GPU evidence for another model does not apply." });
        }
        SelectedDevice = Devices.FirstOrDefault(device => device.Id == preference) ?? Devices.FirstOrDefault(device => device.Id == "cpu");
    }

    [RelayCommand(CanExecute = nameof(CanSeparate))]
    private Task SeparateAsync() => GuardAsync(async () =>
    {
        var openMixerAfter = IsMultiStem;
        if (_engine is null || !_engine.IsConnected) await ConnectCoreAsync();
        var model = SelectedModel ?? throw new EngineException("MODEL_MISSING", "Refresh the installed model first.");
        var studio = _studio ?? throw new EngineException("ENGINE_UNAVAILABLE", "Connect the CPU engine in Settings.");
        var inputName = FileName;
        var inputPath = SelectedPath;
        await _settings.SaveAsync(CurrentSettings());
        _separationCancellation = new CancellationTokenSource();
        IsSeparating = true;
        Outputs.Clear(); HasResults = false; ResultDirectory = "";
        SeparationState = "Preparing";
        ElapsedSummary = "";
        Status = "Preparing local separation…";
        var progress = CreateProcessingSink();
        try
        {
            var result = await studio.SeparateAsync(model.ModelId, ModelDirectory, inputPath, OutputDirectory,
                SelectedDevice?.Id ?? "cpu", progress, _separationCancellation.Token,
                new AudioInputOptions(SelectedAudioStream?.Index ?? (openMixerAfter ? Mixer.StreamIndex : null), AllowMediaContainers, DownmixMultichannel,
                    AppliedFfprobePath, SelectedOutputFormat, AllowCpuFallback, ProcessingThreadCount), revisionId: model.RevisionId);
            DisplayResult(result);
            SessionResults.Insert(0, new SessionResult(DateTimeOffset.Now, inputName, inputPath, model.DisplayName, result.OutputDirectory, result));
            while (SessionResults.Count > 40) SessionResults.RemoveAt(SessionResults.Count - 1);
            OnPropertyChanged(nameof(ResultCount));
            SeparationState = "Completed";
            Status = result.FallbackReason is null ? $"Separation complete · {result.Stems.Count} outputs verified" : "Completed on CPU after GPU fallback · see notification";
            if (result.FallbackReason is not null) ErrorMessage = result.FallbackReason;
            AddActivity($"Separated {inputName} with {model.DisplayName} on {result.EffectiveDevice}. Output files verified.");
            if (openMixerAfter && result.DurableJobId is not null) await OpenMixerJobCoreAsync(result.DurableJobId);
        }
        catch (OperationCanceledException)
        {
            SeparationState = ProcessingHealth.StartsWith("Canceled",StringComparison.Ordinal)?"Canceled":ProcessingHealth.StartsWith("Completed",StringComparison.Ordinal)?"Completed · open History":"Cancellation requested · check History";
            Status = SeparationState+" · History retains the authoritative outcome";
            AddActivity("Cancellation handled; verify the retained attempt/result in History before retrying.");
        }
        catch
        {
            SeparationState = ProcessingHealth.StartsWith("Failed",StringComparison.Ordinal)?"Failed":ProcessingHealth.StartsWith("Worker disconnected",StringComparison.Ordinal)?"Worker disconnected":"Action failed · verify History";
            throw;
        }
        finally
        {
            IsSeparating = false;
            _separationCancellation.Dispose();
            _separationCancellation = null;
            await RefreshHistoryCoreAsync();
        }
    });

    private void DisplayResult(StudioResult result)
    {
        _lastStudioResult = result;OpenCurrentInMixerCommand.NotifyCanExecuteChanged();PreviewVerifiedStemCommand.NotifyCanExecuteChanged();
        Outputs.Clear();
        foreach (var declaration in (result.OutputContract ?? StemContractValidation.Legacy()).Stems)
        {
            var stem = result.Stems[declaration.Id];
            Outputs.Add(new OutputItem(declaration.DisplayName,
                stem.Path, $"{Path.GetExtension(stem.Filename).TrimStart('.').ToUpperInvariant()} · {stem.SampleRate:N0} Hz · {stem.Channels} channels · {stem.DurationSeconds:N1} sec", stem.Sha256));
        }
        ResultDirectory = result.OutputDirectory;
        HasResults = Outputs.Count > 0;
        ElapsedSummary = $"{result.ElapsedSeconds:N1} sec processing · {result.EffectiveDevice.ToUpperInvariant()}";
    }
}
