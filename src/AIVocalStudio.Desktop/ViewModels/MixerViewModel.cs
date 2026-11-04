using System.Collections.ObjectModel;
using System.IO;
using System.Text.Json;
using System.Windows;
using AIVocalStudio.Core;
using AIVocalStudio.Infrastructure;
using AIVocalStudio.Desktop.Services;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Serilog;

namespace AIVocalStudio.Desktop.ViewModels;

/// <summary>Workspace orchestration only. Audio timing, rendering, media I/O and cache work live in services.</summary>
public partial class MixerViewModel : ObservableObject, IAsyncDisposable
{
    private readonly Func<ValidatedMediaTools?> _tools;
    private readonly Func<string> _output;
    private readonly IStudioDialogs _dialogs;
    private readonly ILogger _log;
    private readonly IMixerProjectStore? _projects;
    private readonly IAudioTransport _transport;
    private readonly string _cacheRoot;
    private AudioMediaService? _media;
    private WaveformService? _waves;
    private AudioCache? _pcmCache, _waveCache;
    private AlignedMixer? _renderer;
    private MixerProject? _project;
    private readonly CancellationTokenSource _pollCancellation = new();
    private CancellationTokenSource? _operationCancellation;
    private Task? _operation, _pollTask;
    private bool _loading, _restoring, _disposed, _cancellable;

    public MixerViewModel(Func<ValidatedMediaTools?> tools, Func<string> output, IStudioDialogs dialogs,
        ILogger log, string cacheRoot, IMixerProjectStore? projects = null, IAudioTransport? transport = null)
    { _tools = tools;_output = output;_dialogs = dialogs;_log = log;_cacheRoot = cacheRoot;_projects = projects;_transport = transport ?? new AudioTransport(); }
    public ObservableCollection<MixerTrackViewModel> Tracks { get; } = [];
    public ObservableCollection<AudioDeviceChoice> Devices { get; } = [];
    public ObservableCollection<MixerProjectSummary> Projects { get; } = [];
    public ObservableCollection<string> AuditionChoices { get; } = ["mix"];
    public ObservableCollection<string> ExportFormats { get; } = [];
    [ObservableProperty] private MixerTrackViewModel? selectedTrack;
    [ObservableProperty] private MixerProjectSummary? selectedProject;
    [ObservableProperty] private AudioDeviceChoice? selectedAudioDevice;
    [ObservableProperty] private string projectName = "Untitled mixer";
    [ObservableProperty] private string sessionSummary = "Open a song, a verified History result or a saved mixer project.";
    [ObservableProperty] private string provenance = "No model identity is claimed for a source preview.";
    [ObservableProperty] private string state = "empty";
    [ObservableProperty] private string activity = "Audio playback is independent of inference. No GPU is required.";
    [ObservableProperty] private string error = "";
    [ObservableProperty] private string warning = "";
    [ObservableProperty] private string audition = "mix";
    [ObservableProperty] private string exportFormat = "wav";
    [ObservableProperty] private string lastExportDirectory = "";
    [ObservableProperty] private bool working;
    [ObservableProperty] private bool dirty;
    [ObservableProperty] private double masterGain = 1;
    [ObservableProperty] private bool masterMuted;
    [ObservableProperty] private double masterPeak;
    [ObservableProperty] private long clippedSamples;
    [ObservableProperty] private double positionSeconds;
    [ObservableProperty] private double durationSeconds;
    [ObservableProperty] private double seekSeconds;
    [ObservableProperty] private double zoom = 1;
    [ObservableProperty] private double pan;
    [ObservableProperty] private int? streamIndex;
    public string TimeLabel => $"{TimeSpan.FromSeconds(Math.Max(0, PositionSeconds)):hh\\:mm\\:ss} / {TimeSpan.FromSeconds(Math.Max(0, DurationSeconds)):hh\\:mm\\:ss}";
    public string ClipLabel => ComparisonSide != "Mixer" ? (ClippedSamples>0?$"A/B CLIP · {ClippedSamples:N0} samples":"A/B master peak · track meters idle") : ClippedSamples > 0 ? $"CLIP · {ClippedSamples:N0} samples hard clipped" : "No clipping observed";
    public string ProjectId => _project?.ProjectId ?? "";
    public string? ResultJobId => _project?.JobId;
    public bool HasAudio => _renderer is not null && Tracks.Any(t => t.Available);
    public bool HasTracks => Tracks.Count > 0;
    public bool CanPlay => !_loading && HasAudio && (Audition == "mix" ? Tracks.All(t => t.IsOriginal || !t.Enabled || t.Available) : Tracks.Any(t => t.Id == Audition && t.Available));
    public bool CanOpen => !Working && !_disposed && _tools() is not null;
    public bool CanExport => CanPlay && !Working && ExportFormats.Contains(ExportFormat);
    public bool CanPersist => !Working && _projects is not null && _project is not null && HasTracks;
    public bool CanReadProjects => !Working && _projects is not null;
    public bool CanOpenProject => CanReadProjects && CanOpen && SelectedProject is not null;
    public bool CanDeleteProject => CanReadProjects && SelectedProject is not null;
    public bool CanSelectStem => CanExport && SelectedTrack is { Available:true };
    public bool CanRelink => !Working && _tools() is not null && SelectedTrack is not null;
    public bool CanExportStems => CanExport && Tracks.Any(t => !t.IsOriginal && t.Available);
    public bool CanPlayback => CanPlay && Devices.Count > 0;
    public bool CanOpenFolder => LastExportDirectory.Length > 0;
    public bool CanCancelAudio => Working && _cancellable;

    partial void OnSelectedTrackChanged(MixerTrackViewModel? value) => UpdateCommands();
    partial void OnSelectedProjectChanged(MixerProjectSummary? value) => UpdateCommands();
    partial void OnWorkingChanged(bool value) => UpdateCommands();
    partial void OnPositionSecondsChanged(double value) => OnPropertyChanged(nameof(TimeLabel));
    partial void OnDurationSecondsChanged(double value) => OnPropertyChanged(nameof(TimeLabel));
    partial void OnClippedSamplesChanged(long value) => OnPropertyChanged(nameof(ClipLabel));
    partial void OnLastExportDirectoryChanged(string value) => UpdateCommands();
    partial void OnMasterGainChanged(double value) => ParametersChanged();
    partial void OnMasterMutedChanged(bool value) => ParametersChanged();
    partial void OnAuditionChanged(string value) => ParametersChanged();
    partial void OnProjectNameChanged(string value) { if (!_restoring && HasTracks) { Dirty = true;SessionSummary = $"{value} · {Tracks.Count} referenced tracks · {DurationSeconds:N2} sec"; } }
    partial void OnZoomChanged(double value) { if (!_restoring && HasTracks) Dirty = true; }
    partial void OnPanChanged(double value) { if (!_restoring && HasTracks) Dirty = true; }
    partial void OnExportFormatChanged(string value) { if (!_restoring && HasTracks) Dirty = true;UpdateCommands(); }
    partial void OnSeekSecondsChanged(double value) { if (!_restoring && HasAudio) _ = AudioActionAsync(() => _transport.SeekAsync((long)(Math.Clamp(value, 0, DurationSeconds) * 44100))); }
    private MixerSettings Parameters(bool availableOnly = false) => new(Tracks.Where(t => !availableOnly || t.Available).Select(t => t.Parameters).ToArray(), MasterGain, MasterMuted, Audition, SourceOnly: _project?.Mix.SourceOnly == true);
    private void ParametersChanged()
    {
        if (_restoring) return;
        if (HasTracks) Dirty = true;
        try
        {
            _router?.UpdateComparisonMaster(MasterGain,MasterMuted);
            if (_renderer is not null && (Audition == "mix" || Tracks.Any(t => t.Id == Audition && t.Available))) _renderer.Update(Parameters(true));
            if (!CanPlay && State == "playing") _ = AudioActionAsync(_transport.PauseAsync);
        }
        catch (Exception ex) { Error = ex.Message; }
        UpdateCommands();
    }
    public void RefreshAvailability()
    {
        ExportFormats.Clear();foreach (var codec in _tools()?.Codecs.Where(c => c.EncoderTested && c.OutputFormat is not null) ?? [])
            if (!ExportFormats.Contains(codec.OutputFormat!)) ExportFormats.Add(codec.OutputFormat!);
        UpdateCommands();
    }
    private void UpdateCommands()
    {
        foreach (var property in new[] { nameof(HasAudio), nameof(HasTracks), nameof(CanPlay), nameof(CanOpen), nameof(CanExport), nameof(CanPersist), nameof(CanReadProjects), nameof(CanOpenProject), nameof(CanDeleteProject), nameof(CanSelectStem), nameof(CanRelink), nameof(CanExportStems), nameof(CanOpenFolder) }) OnPropertyChanged(property);
        OnPropertyChanged(nameof(CanPlayback));PlayCommand.NotifyCanExecuteChanged();TogglePlayCommand.NotifyCanExecuteChanged();PauseCommand.NotifyCanExecuteChanged();StopCommand.NotifyCanExecuteChanged();RestartAudioCommand.NotifyCanExecuteChanged();
        OnPropertyChanged(nameof(CanCancelAudio));RefreshDevicesCommand.NotifyCanExecuteChanged();UseAudioDeviceCommand.NotifyCanExecuteChanged();CancelAudioWorkCommand.NotifyCanExecuteChanged();
        SaveProjectCommand.NotifyCanExecuteChanged();RefreshProjectsCommand.NotifyCanExecuteChanged();OpenProjectCommand.NotifyCanExecuteChanged();DeleteProjectCommand.NotifyCanExecuteChanged();
        ExportMixCommand.NotifyCanExecuteChanged();ExportAllStemsCommand.NotifyCanExecuteChanged();ExportSelectedStemCommand.NotifyCanExecuteChanged();
        EvaluateSessionCommand.NotifyCanExecuteChanged();PrepareComparisonCommand.NotifyCanExecuteChanged();SwitchComparisonACommand.NotifyCanExecuteChanged();SwitchComparisonBCommand.NotifyCanExecuteChanged();ReturnToMixerCommand.NotifyCanExecuteChanged();MarkComparisonCommand.NotifyCanExecuteChanged();
        OpenMixFolderCommand.NotifyCanExecuteChanged();OpenTrackFolderCommand.NotifyCanExecuteChanged();RelinkTrackCommand.NotifyCanExecuteChanged();ClearAudioCacheCommand.NotifyCanExecuteChanged();
    }
    private async Task EnsureServicesAsync()
    {
        if (_media is null)
        {
            await Task.Run(() => { _pcmCache = new(Path.Combine(_cacheRoot, "pcm"), 2L * 1024 * 1024 * 1024);_waveCache = new(Path.Combine(_cacheRoot, "waves"), 64L * 1024 * 1024);_media = new(_pcmCache);_waves = new(_waveCache); });
        }
        RefreshAvailability();_pollTask ??= PollAsync();
        if (Devices.Count == 0) await RefreshDevicesCoreAsync();
    }
    private Task WorkAsync(Func<CancellationToken,Task> action, bool cancelable = true)
    {
        if (Working || _disposed) return Task.CompletedTask;
        _operationCancellation = new();_cancellable = cancelable;Working = true;Error = "";
        return _operation = ExecuteAsync();
        async Task ExecuteAsync()
        {
            try { await action(_operationCancellation.Token); }
            catch (OperationCanceledException) { if (_loading) await CloseSessionAsync();Activity = "Audio operation canceled; source and completed exports were preserved."; }
            catch (Exception ex) { Error = ex.Message;Activity = "Audio action needs attention.";_log.Warning(ex, "Mixer action failed"); }
            finally { _loading = false;_operationCancellation.Dispose();_operationCancellation = null;_cancellable = false;Working = false;UpdateCommands(); }
        }
    }
    private bool CanReplace() => !Dirty || _dialogs.Confirm("Replace unsaved mixer", "Discard unsaved mixer settings and open the selected audio/project? Source files and saved projects remain intact.");

    public Task OpenSourceAsync(string path, AudioInputOptions options) => WorkAsync(async token =>
    {
        if (!CanReplace()) return;
        await EnsureServicesAsync();_loading = true;await CloseSessionAsync();Activity = "Decoding and verifying original audio…";
        var audio = await _media!.PrepareAsync(path, _tools()!, options, token);
        var reference = new MixerProjectTrack("original", "Original", true, path, audio.SourceSha256, audio.Frames, audio.SampleRate, options.StreamIndex, options.AllowMediaContainers, options.DownmixMultichannel);
        var project = new MixerProject(2, Guid.NewGuid().ToString("N"), Path.GetFileNameWithoutExtension(path), "", "", [reference], new([new("original")], SourceOnly:true));
        try { await PopulateAsync(project, token, audio);Dirty = true; } catch { audio.Dispose();throw; }
    });
    public Task OpenResultAsync(MixerProject project) => WorkAsync(async token =>
    { if (!CanReplace()) return;await EnsureServicesAsync();_loading = true;await CloseSessionAsync();await PopulateAsync(project, token);Dirty = true; });

    private async Task PopulateAsync(MixerProject project, CancellationToken token, PcmAudio? preparedOriginal = null)
    {
        _restoring = true;_project = project;Warning = "";ProjectName = project.Name;MasterGain = project.Mix.MasterGain;MasterMuted = project.Mix.MasterMuted;Audition = project.Mix.Audition;
        Zoom = project.Zoom;Pan = project.Pan;ExportFormat = project.OutputFormat;LastExportDirectory = project.LastExportDirectory ?? "";
        if (project.DeviceId is not null)
        {
            var found = Devices.FirstOrDefault(d => d.Id == project.DeviceId);
            if (found is not null) SelectedAudioDevice = found;else Warning += "Saved output device is unavailable. Review the selected active device before Play.\n";
        }
        try
        {
            for (var i = 0; i < project.Tracks.Length; i++)
            {
                token.ThrowIfCancellationRequested();var reference = project.Tracks[i];var track = new MixerTrackViewModel(reference, project.Mix.Tracks[i], ParametersChanged);Tracks.Add(track);AuditionChoices.Add(reference.Id);
                track.EditableInMix = !reference.IsOriginal || project.Tracks.Length == 1;
                try
                {
                    Activity = $"Verifying {reference.Name} ({i + 1}/{project.Tracks.Length})…";
                    track.Audio = i == 0 && preparedOriginal is not null ? preparedOriginal : await _media!.PrepareAsync(reference.Path, _tools()!, new(reference.StreamIndex, reference.AllowMediaContainers, reference.DownmixMultichannel), token, reference.Sha256, reference.Frames);
                    track.RefreshAvailability();Activity = $"Building sample-derived waveform for {reference.Name}…";track.Waveform = await _waves!.GetAsync(track.Audio, token);
                    track.Diagnosis = $"{track.Audio.SampleRate:N0} Hz · stereo · {track.Audio.Frames:N0} frames · SHA256 verified";
                }
                catch (OperationCanceledException) { throw; }
                catch (Exception ex) { track.Audio?.Dispose();track.Audio = null;track.RefreshAvailability();track.Diagnosis = "Unavailable: " + ex.Message;Warning += reference.Name + ": " + ex.Message + "\n"; }
            }
            SelectedTrack = Tracks.FirstOrDefault(t => !t.IsOriginal) ?? Tracks.FirstOrDefault();DurationSeconds = project.Tracks.Max(t => t.Frames) / 44100d;
            if (Tracks.Any(t => t.Available))
            {
                var available = Tracks.Where(t => t.Available).Select(t => new MixerAudioTrack(t.Id, t.IsOriginal, t.Audio!)).ToArray();
                if (Audition != "mix" && !available.Any(t => t.Id == Audition)) { Audition = "mix";Warning += "Saved audition track is unavailable; playback is blocked until references are restored or explicitly disabled.\n"; }
                var parameters = Parameters(true);_renderer = await Task.Run(() => new AlignedMixer(available, parameters), token);_router = new StudioAudioRouter(_renderer);_router.UpdateComparisonMaster(MasterGain,MasterMuted);await _transport.LoadAsync(_router);await _transport.SeekAsync((long)(project.PositionSeconds * 44100));
            }
            SessionSummary = $"{ProjectName} · {project.Tracks.Length} referenced tracks · {DurationSeconds:N2} sec";
            Provenance = project.ModelId is null ? "Source preview/custom audio · no AI model claimed" : $"{project.ModelId} / {project.RevisionId}\nManifest {project.ManifestSha256}\nActual {project.Backend} · job {project.JobId} · result {project.ResultId}";
            Activity = Warning.Length == 0 ? "Ready. One shared transport; mixer gain changes follow bounded read-ahead." : "Project restored with warnings. Relink exact audio, or explicitly disable a missing stem.";
            ComparisonBusA = project.Tracks.Any(t=>t.IsOriginal)?"original":project.Tracks[0].Id;ComparisonBusB = project.Tracks.Any(t=>t.Id=="vocals")?"vocals":"mix";
            PositionSeconds = Math.Clamp(project.PositionSeconds, 0, DurationSeconds);OnPropertyChanged(nameof(ProjectId));OnPropertyChanged(nameof(ResultJobId));
        }
        finally { _restoring = false;_loading = false;UpdateCommands(); }
    }
    private async Task CloseSessionAsync()
    {
        await _transport.UnloadAsync();ClearComparison();
        foreach (var track in Tracks) track.Audio?.Dispose();Tracks.Clear();SelectedTrack = null;AuditionChoices.Clear();AuditionChoices.Add("mix");_renderer = null;
    }
    private long _transportDisplayVersion;
    private void PresentTransport(TransportSnapshot snapshot)
    {
        PositionSeconds = snapshot.PositionSeconds;State = snapshot.State;
        if (snapshot.Diagnosis.Length > 0) Error = snapshot.Diagnosis;
    }
    private async Task AudioActionAsync(Func<Task> action)
    {
        ++_transportDisplayVersion;
        try
        {
            await action();
            // A completed pause/seek must not wait for the next display poll.
            // Invalidate snapshots sampled before this authoritative action.
            var version=++_transportDisplayVersion;
            var snapshot=await Task.Run(_transport.Snapshot);
            if(version==_transportDisplayVersion)PresentTransport(snapshot);
            UpdateCommands();
        }
        catch (Exception ex) { Error = ex.Message;_log.Warning(ex, "Audio transport action failed"); }
    }
    [RelayCommand(CanExecute = nameof(CanPlayback))] private Task PlayAsync() => AudioActionAsync(() => _transport.PlayAsync(SelectedAudioDevice?.Id));
    [RelayCommand(CanExecute = nameof(CanPlayback))] private Task TogglePlayAsync() => AudioActionAsync(async () => { var snapshot = await Task.Run(_transport.Snapshot);if (snapshot.State == "playing") await _transport.PauseAsync();else await _transport.PlayAsync(SelectedAudioDevice?.Id); });
    [RelayCommand(CanExecute = nameof(HasAudio))] private Task PauseAsync() => AudioActionAsync(_transport.PauseAsync);
    [RelayCommand(CanExecute = nameof(HasAudio))] private Task StopAsync() => AudioActionAsync(_transport.StopAsync);
    [RelayCommand(CanExecute = nameof(CanPlayback))] private Task RestartAudioAsync() => AudioActionAsync(async () => { await _transport.SeekAsync(0);await _transport.PlayAsync(SelectedAudioDevice?.Id); });
    [RelayCommand] private void AuditionTrack(string? id) { if (id is not null && AuditionChoices.Contains(id)) Audition = id; }
    [RelayCommand] private Task SeekToAsync(double seconds) => AudioActionAsync(() => _transport.SeekAsync((long)(Math.Clamp(seconds, 0, DurationSeconds) * 44100)));
    [RelayCommand(CanExecute = nameof(CanOpen))] private Task RefreshDevicesAsync() => AudioActionAsync(RefreshDevicesCoreAsync);
    private async Task RefreshDevicesCoreAsync()
    {
        var old = SelectedAudioDevice?.Id;var found = await _transport.DevicesAsync();Devices.Clear();foreach (var device in found) Devices.Add(device);
        SelectedAudioDevice = Devices.FirstOrDefault(d => d.Id == old) ?? Devices.FirstOrDefault();
        if (Devices.Count == 0) Warning = "No active output device. Waveforms, projects and offline export remain available.";
    }
    [RelayCommand(CanExecute = nameof(HasAudio))] private Task UseAudioDeviceAsync() => AudioActionAsync(() => _transport.SelectDeviceAsync(SelectedAudioDevice?.Id));
    [RelayCommand(CanExecute = nameof(CanCancelAudio))] private void CancelAudioWork() => _operationCancellation?.Cancel();
    private MixerProject Capture()
    {
        var project = _project ?? throw new EngineException("PROJECT_EMPTY", "Open audio or a result first.");
        return project with { Name = ProjectName, Tracks = Tracks.Select(t => t.Reference).ToArray(), Mix = Parameters(), PositionSeconds = PositionSeconds, Zoom = Zoom, Pan = Pan, OutputFormat = ExportFormat, LastExportDirectory = LastExportDirectory.Length == 0 ? null : LastExportDirectory, DeviceId = SelectedAudioDevice?.Id };
    }
    [RelayCommand(CanExecute = nameof(CanPersist))] private Task SaveProjectAsync() => WorkAsync(async _ =>
    { _project = await _projects!.SaveAsync(Capture());Dirty = false;Activity = _project.ModelId is null ? "Source-only project saved. Audio files stay in place; no AI model identity is attached." : "Project saved. Its exact result and model revision remain protected; audio files stay in place.";await RefreshProjectsCoreAsync(); }, cancelable:false);
    [RelayCommand(CanExecute = nameof(CanReadProjects))] private Task RefreshProjectsAsync() => WorkAsync(_ => RefreshProjectsCoreAsync(), cancelable:false);
    private async Task RefreshProjectsCoreAsync() { Projects.Clear();foreach (var project in await _projects!.ListAsync()) Projects.Add(project);SelectedProject = Projects.FirstOrDefault(p => p.ProjectId == _project?.ProjectId); }
    [RelayCommand(CanExecute = nameof(CanOpenProject))] private Task OpenProjectAsync() => WorkAsync(async token =>
    { if (!CanReplace()) return;var project = await _projects!.ReadAsync(SelectedProject!.ProjectId);await EnsureServicesAsync();_loading = true;await CloseSessionAsync();await PopulateAsync(project, token);Dirty = false; });
    [RelayCommand(CanExecute = nameof(CanDeleteProject))] private Task DeleteProjectAsync() => WorkAsync(async _ =>
    {
        var project = SelectedProject!;if (!_dialogs.Confirm("Delete mixer project", $"Delete {project.Name} metadata and release its result/model references? Audio files and exported mixes will remain.")) return;
        await _projects!.DeleteAsync(project.ProjectId, true);if (_project?.ProjectId == project.ProjectId) { _project = Capture() with { ProjectId = Guid.NewGuid().ToString("N"), CreatedUtc = "", UpdatedUtc = "" };Dirty = true; }
        await RefreshProjectsCoreAsync();Activity = "Project metadata removed; audio and other references preserved.";
    }, cancelable:false);
    private Task ExportAsync(string selection) => WorkAsync(async token =>
    {
        var tracks = Tracks.Where(t => t.Available).Select(t => new MixerAudioTrack(t.Id, t.IsOriginal, t.Audio!)).ToArray();var parameters = Parameters(true);
        var progress = new Progress<AudioExportProgress>(p => Activity = p.Stage.StartsWith("rendering", StringComparison.Ordinal)
            ? $"{p.Stage} · {p.CompletedFrames:N0}/{p.TotalFrames:N0} frames" : $"{p.Stage} · render complete; media operation running");
        var result = await new AudioExportService().ExportAsync(tracks, parameters, _tools()!, _output(), ExportFormat, selection, progress, token, _project?.ProjectId, Capture());
        LastExportDirectory = result.OutputDirectory;Dirty = true;Activity = $"Published {result.Files.Length} independently verified files · {result.WallSeconds:N2} sec · {result.ClippedSamples:N0} clipped samples. Export used a frozen settings snapshot.";
    });
    [RelayCommand(CanExecute = nameof(CanExport))] private Task ExportMixAsync() => ExportAsync("mix");
    [RelayCommand(CanExecute = nameof(CanExportStems))] private Task ExportAllStemsAsync() => ExportAsync("all_stems");
    [RelayCommand(CanExecute = nameof(CanSelectStem))] private Task ExportSelectedStemAsync() => ExportAsync(SelectedTrack!.Id);
    [RelayCommand(CanExecute = nameof(CanOpenFolder))] private void OpenMixFolder() { try { _dialogs.OpenDirectory(LastExportDirectory); } catch (Exception ex) { Error = ex.Message; } }
    private bool HasSelectedTrack() => SelectedTrack is not null;
    [RelayCommand(CanExecute = nameof(HasSelectedTrack))] private void OpenTrackFolder() { try { _dialogs.OpenDirectory(Path.GetDirectoryName(SelectedTrack!.Reference.Path)!); } catch (Exception ex) { Error = ex.Message; } }
    [RelayCommand(CanExecute = nameof(CanRelink))] private Task RelinkTrackAsync() => WorkAsync(async token =>
    {
        var selected = SelectedTrack!;var paths = _dialogs.ChooseAudio();if (paths.Length == 0) return;if (paths.Length != 1) throw new EngineException("AUDIO_SELECTION", "Select one exact audio file for this track.");
        using var proof = await _media!.PrepareAsync(paths[0], _tools()!, new(selected.Reference.StreamIndex, selected.Reference.AllowMediaContainers, selected.Reference.DownmixMultichannel), token, selected.Reference.Sha256, selected.Reference.Frames);
        var project = Capture();project = project with { Tracks = project.Tracks.Select(t => t.Id == selected.Id ? t with { Path = paths[0] } : t).ToArray() };
        _loading = true;await CloseSessionAsync();await PopulateAsync(project, token);Dirty = true;
    });
    [RelayCommand(CanExecute = nameof(CanOpen))] private Task ClearAudioCacheAsync() => WorkAsync(async token =>
    {
        if (!_dialogs.Confirm("Clear audio cache", "Close the current audio and evict managed decoded PCM/waveform cache files? Saved projects, sources and exports remain.")) return;
        await CloseSessionAsync();_project = null;Dirty = false;DurationSeconds = PositionSeconds = 0;
        if (_pcmCache is not null) await _pcmCache.ClearAsync(token);if (_waveCache is not null) await _waveCache.ClearAsync(token);
        SessionSummary = "No audio loaded. Open a song, a completed result or a saved project.";Provenance = "No audio session open. Saved project references remain.";Warning = "";Activity = "Managed audio caches cleared; unknown or leased files were retained.";
    });
    private async Task PollAsync()
    {
        try
        {
            while (true)
            {
                await Task.Delay(100, _pollCancellation.Token);var version=_transportDisplayVersion;
                var snapshot = await Task.Run(_transport.Snapshot, _pollCancellation.Token);
                if(version!=_transportDisplayVersion)continue;
                PresentTransport(snapshot);
                if (ComparisonSide != "Mixer" && _router is { } router)
                { foreach(var track in Tracks)track.Peak=0;MasterPeak=router.ComparisonPeak;ClippedSamples=router.ComparisonClippedSamples; }
                else if (_renderer is { } renderer)
                {
                    var meters = renderer.Meters();var available = Tracks.Where(t => t.Available).ToArray();for (var i = 0; i < Math.Min(available.Length, meters.TrackPeaks.Length); i++) available[i].Peak = meters.TrackPeaks[i];MasterPeak = meters.MasterPeak;ClippedSamples = meters.ClippedSamples;
                }
            }
        }
        catch (OperationCanceledException) { }
    }
    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        _disposed = true;_operationCancellation?.Cancel();if (_operation is not null) await _operation;_pollCancellation.Cancel();if (_pollTask is not null) await _pollTask;
        await _transport.DisposeAsync();ClearComparison();foreach (var track in Tracks) track.Audio?.Dispose();Tracks.Clear();
        _pollCancellation.Dispose();
    }
}
