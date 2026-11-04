using System.IO;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private IMediaToolDiscoveryService _mediaDiscovery = null!;
    private ValidatedMediaTools? _mediaTools;
    private string? AppliedFfprobePath => _mediaTools?.Ffprobe.Path;
    [ObservableProperty] private string ffmpegPath = Environment.GetEnvironmentVariable("AVS_FFMPEG_PATH") ?? "";
    [ObservableProperty] private bool mediaReady;
    [ObservableProperty] private string mediaSummary = "Media tools have not been validated.";
    [ObservableProperty] private string mediaDiagnostics = "";
    partial void OnMediaReadyChanged(bool value) { InspectCommand.NotifyCanExecuteChanged(); PreviewOriginalCommand.NotifyCanExecuteChanged();Mixer?.RefreshAvailability();UpdateSeparationAvailability(); }

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private void ChooseFfmpeg() { if (_dialogs.ChooseExecutable("ffmpeg.exe") is string path) FfmpegPath = path; }

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task ValidateEnvironmentAsync() => GuardAsync(ConnectCoreAsync);

    private async Task SelectMediaToolsAsync()
    {
        Status = "Validating FFmpeg, FFprobe and codec operations…";
        var result = await _mediaDiscovery.DetectAsync(FfmpegPath, FfprobePath, _recommendRuntime, force: true);
        MediaDiagnostics = string.Join("\n", result.Candidates.Select(x => $"{x.Candidate.Origin}: {x.Code} · {x.Message}"));
        if (result.Selected is null && _mediaTools is { } previous)
        {
            result = await _mediaDiscovery.DetectAsync(previous.Ffmpeg.Path, previous.Ffprobe.Path, force: true);
            MediaDiagnostics += "\nPrevious selection revalidation: " + result.Summary;
        }
        if (result.Selected is not { } selected)
        {
            // Keep the saved selection for recovery; do not use a stale in-memory validation.
            _mediaTools = null; MediaReady = false; OutputFormats.Clear(); MediaSummary = result.Summary;
            return;
        }
        _mediaTools = selected;
        if (_settings is IMediaToolSettingsStore store) await store.SaveMediaToolsAsync(selected);
        FfmpegPath = selected.Ffmpeg.Path; FfprobePath = selected.Ffprobe.Path;
        OutputFormats.Clear();
        foreach (var codec in selected.Codecs.Where(c => c.EncoderTested && c.OutputFormat is not null)) OutputFormats.Add(codec.OutputFormat!);
        if (!OutputFormats.Contains(SelectedOutputFormat)) SelectedOutputFormat = OutputFormats.FirstOrDefault() ?? "";
        MediaReady = true;
        MediaSummary = result.Summary + "\n" + $"FFmpeg {selected.Ffmpeg.Version} · {selected.Ffmpeg.Architecture}\n{selected.Ffmpeg.Path}\n" +
            $"FFprobe {selected.Ffprobe.Version} · {selected.Ffprobe.Architecture}\n{selected.Ffprobe.Path}\nActual probe / decode / export validation passed. {selected.Provenance}\n" +
            string.Join("\n", selected.Codecs.Select(c => $"{c.Label}: decoder available={c.DecoderAvailable}, tested={c.DecoderTested}; encoder available={c.EncoderAvailable}, tested={c.EncoderTested}. {c.Diagnosis}"));
        MediaDiagnostics += "\nConfiguration: " + selected.ConfigurationId + "\nDiagnostics: " + result.DiagnosticsPath;
    }
}
