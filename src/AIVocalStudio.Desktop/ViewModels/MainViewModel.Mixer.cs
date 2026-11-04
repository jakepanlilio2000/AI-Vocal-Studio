using System.IO;
using System.Text.Json;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    public MixerViewModel Mixer { get; }
    private StudioResult? _lastStudioResult;
    private bool CanPreviewSource() => !IsBusy && MediaReady && File.Exists(SelectedPath);
    private bool CanOpenCurrentMixer() => !IsBusy && _lastStudioResult?.DurableJobId is not null;
    public bool ConfirmMixerClose() => _disposed || !Mixer.Dirty || _dialogs.Confirm("Close unsaved mixer", "Close without saving current mixer settings? Existing source audio, exports and saved projects remain.");

    public async Task ImportMixerPathsAsync(IEnumerable<string> paths)
    {
        var files = paths.Take(2).ToArray();
        if (files.Length == 0) return;
        if (files.Length != 1 || !File.Exists(files[0])) { ErrorMessage = "Open one existing song for the shared studio. Use Batch Processing for a folder or multiple songs.";return; }
        if (IsBusy) return;
        if (Mixer.Working) { ErrorMessage = "Wait for the audio operation or cancel it before replacing the studio source.";return; }
        await Mixer.OpenSourceAsync(files[0], new(Mixer.StreamIndex, AllowMediaContainers, DownmixMultichannel));
        if (Mixer.Tracks.Any(t => t.IsOriginal && t.Available && Path.GetFullPath(t.Reference.Path) == Path.GetFullPath(files[0])))
        { ImportPath(files[0]);AudioStreams.Clear();SelectedAudioStream = null; }
    }
    [RelayCommand(CanExecute = nameof(CanPreviewSource))]
    private Task PreviewOriginalAsync()
    {
        if (Mixer.Tracks.Any(t => t.IsOriginal && t.Available && Path.GetFullPath(t.Reference.Path) == Path.GetFullPath(SelectedPath))) { Mixer.Audition = "original";return Task.CompletedTask; }
        return Mixer.OpenSourceAsync(SelectedPath, new(SelectedAudioStream?.Index, AllowMediaContainers, DownmixMultichannel));
    }
    [RelayCommand(CanExecute = nameof(CanOpenCurrentMixer))]
    private Task OpenCurrentInMixerAsync() => GuardAsync(async () =>
    { SelectedDestination = Destinations[2];await OpenMixerJobCoreAsync(_lastStudioResult!.DurableJobId!); });
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task OpenJobInMixerAsync(string? jobId) => GuardAsync(async () =>
    { if (jobId is null) throw new EngineException("RESULT_SELECTION", "Select a completed result first.");SelectedDestination = Destinations[2];await OpenMixerJobCoreAsync(jobId); });
    [RelayCommand(CanExecute = nameof(CanOpenCurrentMixer))]
    private Task PreviewVerifiedStemAsync(string? path) => GuardAsync(async () =>
    {
        var result = _lastStudioResult!;var id = result.Stems.FirstOrDefault(s => s.Value.Path == path).Key;
        if (id is null) throw new EngineException("RESULT_SELECTION", "Select a declared verified stem.");
        if (Mixer.ResultJobId != result.DurableJobId) await OpenMixerJobCoreAsync(result.DurableJobId!);
        Mixer.Audition = id;
    });
    private async Task OpenMixerJobCoreAsync(string jobId) => await Mixer.OpenResultAsync(await ReadMixerJobCoreAsync(jobId));


    [RelayCommand(CanExecute=nameof(CanConnect))]
    private Task CompareHistoryAsync(HistoryEntry? entry) => GuardAsync(async()=>
    {
        if(entry?.HasResult!=true)throw new EngineException("COMPARISON_RESULT","Select a completed result for B.");
        if(!Mixer.HasAudio)throw new EngineException("COMPARISON_SOURCE","Open result A in Studio first, choose its A/B stem targets, then select a compatible History result for B.");
        var project=await ReadMixerJobCoreAsync(entry.JobId);SelectedDestination=Destinations[2];await Mixer.PrepareExternalComparisonAsync(project);
        if(Mixer.ComparisonReady&&Mixer.Error.Length==0){_comparisonAJob=Mixer.ResultJobId;_comparisonBJob=entry.JobId;_comparisonTarget=Mixer.ComparisonBusA==Mixer.ComparisonBusB?Mixer.ComparisonBusA:null;}
    });
    [RelayCommand(CanExecute=nameof(CanConnect))]
    private async Task OpenSavedMixerProjectsAsync() { SelectedDestination=Destinations[2];await Mixer.RefreshProjectsCommand.ExecuteAsync(null); }

    [RelayCommand(CanExecute=nameof(CanConnect))]
    private Task HistoryDetailsAsync(HistoryEntry? entry) => GuardAsync(async()=>
    {
        if(entry is null||_history is null)return;
        var details=await _history.OperateAsync(HistoryPython,"job_details",new{job_id=entry.JobId});
        HistoryDetailText=JsonSerializer.Serialize(details,new JsonSerializerOptions{WriteIndented=true});
    });
    [CommunityToolkit.Mvvm.ComponentModel.ObservableProperty] private string historyDetailText="Select Details to inspect frozen processing settings, warnings and attempts without hashing audio.";

    private async Task<MixerProject> ReadMixerJobCoreAsync(string jobId)
    {
        if (_history is null) throw new EngineException("RESULT_HISTORY", "A durable result record is required; no unverified stem layout was invented.");
        var validation = await _history.OperateAsync(HistoryPython, "validate_result", new { job_id = jobId });
        if (!validation.GetProperty("valid").GetBoolean()) throw new EngineException("RESULT_CHANGED", validation.GetProperty("message").GetString()!);
        var result = validation.GetProperty("result").Deserialize<StudioResult>(MixerProjectFormat.Json)!;
        StemContractValidation.ValidateResult(result.OutputContract!, result, false);
        var details = await _history.OperateAsync(HistoryPython, "job_details", new { job_id = jobId });var spec = details.GetProperty("spec");
        var source = spec.GetProperty("source");var options = spec.GetProperty("options");
        var tracks = new List<MixerProjectTrack> { new("original", "Original", true, source.GetProperty("path").GetString()!, source.GetProperty("sha256").GetString()!, result.Input!.Normalized.Frames, result.Input.Normalized.SampleRate,
            options.GetProperty("stream_index").ValueKind == JsonValueKind.Null ? null : options.GetProperty("stream_index").GetInt32(), options.GetProperty("allow_media_containers").GetBoolean(), options.GetProperty("downmix_multichannel").GetBoolean()) };
        foreach (var declaration in result.OutputContract!.Stems)
        { var stem = result.Stems[declaration.Id];tracks.Add(new(declaration.Id, declaration.DisplayName, false, stem.Path, stem.Sha256, stem.Frames, stem.SampleRate)); }
        var project = new MixerProject(2, Guid.NewGuid().ToString("N"), Path.GetFileNameWithoutExtension(source.GetProperty("path").GetString()!), "", "", tracks.ToArray(), new(tracks.Select(t => new TrackMix(t.Id)).ToArray()),
            jobId, result.DurableAttemptId, result.ModelId, result.RevisionId, result.ManifestSha256, result.EffectiveDevice);
        return project;
    }
}
