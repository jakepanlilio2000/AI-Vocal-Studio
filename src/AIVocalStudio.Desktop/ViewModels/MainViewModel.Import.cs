using System.Collections.ObjectModel;
using System.IO;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public sealed record ImportedAudio(string Path, InspectionResult Inspection)
{
    public string DisplayName => $"{System.IO.Path.GetFileName(Path)} · {Inspection.SizeBytes:N0} bytes · {Inspection.DurationSeconds:N1} sec";
}

public partial class MainViewModel
{
    private InspectionResult? _currentInspection;
    public ObservableCollection<ImportedAudio> ImportedFiles { get; } = [];
    public ObservableCollection<AudioStreamInfo> AudioStreams { get; } = [];
    [ObservableProperty] private ImportedAudio? selectedImportedFile;
    [ObservableProperty] private AudioStreamInfo? selectedAudioStream;
    [ObservableProperty] private bool allowMediaContainers;
    [ObservableProperty] private bool downmixMultichannel;
    [ObservableProperty] private bool allowCpuFallback;
    [ObservableProperty] private int processingThreadCount = 4;
    public IReadOnlyList<int> ProcessingThreadCounts { get; } = [1, 2, 4];
    [ObservableProperty] private string selectedOutputFormat = "wav";
    public ObservableCollection<string> OutputFormats { get; } = [];
    partial void OnSelectedAudioStreamChanged(AudioStreamInfo? value)
    {
        if (value is not null && _currentInspection is not null)
            MetadataSummary = $"Stream {value.Index} · {value.DurationSeconds:N2} seconds · {value.SampleRate:N0} Hz · {value.Channels} channels · {value.Codec}\n{_currentInspection.SizeBytes:N0} bytes · {value.ChannelLayout}\n{value.Language} {value.Title}";
        UpdateSeparationAvailability();
    }

    partial void OnSelectedImportedFileChanged(ImportedAudio? value)
    {
        if (value is null || IsBusy) return;
        ImportPath(value.Path);
        ApplyInspection(value.Inspection);
    }

    private void ApplyInspection(InspectionResult result)
    {
        _currentInspection = result;
        Sha256 = result.Sha256;
        AudioStreams.Clear();
        foreach (var stream in result.AudioStreams ?? []) AudioStreams.Add(stream);
        SelectedAudioStream = AudioStreams.Count == 1 ? AudioStreams[0] : null;
        UpdateSeparationAvailability();
        MetadataSummary = $"{result.DurationSeconds:N2} seconds · {result.SampleRate:N0} Hz · {result.Channels} channels · {result.Codec}\n{result.SizeBytes:N0} bytes\n{result.MetadataNote}";
    }

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private async Task ImportFolderAsync()
    {
        if (_dialogs.ChooseDirectory("Import audio files from this folder (no subfolders)") is string path)
            await ImportPathsAsync([path]);
    }

    public async Task ImportPathsAsync(IEnumerable<string> paths)
    {
        if (IsBusy) return;
        ImportedAudio? first = null;
        await GuardAsync(async () =>
        {
            var supplied = paths.ToArray();
            if (supplied.Any(path => !Path.IsPathFullyQualified(path) || path.StartsWith(@"\\", StringComparison.Ordinal)
                || path.StartsWith("//", StringComparison.Ordinal) || path.Contains("://", StringComparison.Ordinal)))
                throw new EngineException("INVALID_INPUT", "Choose absolute local audio files or folders. Network paths and URLs are not supported.");
            var includeMedia = AllowMediaContainers;
            var candidates = await Task.Run(() => supplied.SelectMany(path => Directory.Exists(path)
                ? Directory.EnumerateFiles(path, "*", new EnumerationOptions { RecurseSubdirectories = false, IgnoreInaccessible = true,
                    AttributesToSkip = FileAttributes.ReparsePoint }).Where(file => AudioFormats.IsCandidate(file, includeMedia))
                : [path]).Distinct(StringComparer.OrdinalIgnoreCase).Take(501).ToArray());
            if (candidates.Length > 500 || ImportedFiles.Count + candidates.Length > 500)
                throw new EngineException("IMPORT_LIMIT", "Import at most 500 files per session. Restart to clear the import list.");
            if (candidates.Length == 0) { Status = "No matching audio files found"; return; }
            if (_engine is null || !_engine.IsConnected) await ConnectCoreAsync();
            _inspectionCancellation = new CancellationTokenSource();
            IsInspecting = true;
            var failures = new List<string>();
            try
            {
                foreach (var path in candidates)
                {
                    _inspectionCancellation.Token.ThrowIfCancellationRequested();
                    Status = $"Inspecting {Path.GetFileName(path)}…";
                    try
                    {
                        var full = Path.GetFullPath(path);
                        var result = await _engine!.InspectAsync(full, AppliedFfprobePath,
                            null, _inspectionCancellation.Token, includeMedia);
                        var item = new ImportedAudio(full, result);
                        var previous = ImportedFiles.FirstOrDefault(x => x.Path.Equals(full, StringComparison.OrdinalIgnoreCase));
                        if (previous is not null) ImportedFiles.Remove(previous);
                        ImportedFiles.Add(item);
                        first ??= item;
                    }
                    catch (OperationCanceledException) { throw; }
                    catch (Exception ex) { failures.Add($"{Path.GetFileName(path)}: {ex.Message}"); _log.Warning(ex, "Audio import failed"); }
                }
                ErrorMessage = string.Join("\n", failures.Take(5));
                Status = $"Import finished · {candidates.Length - failures.Count} accepted · {failures.Count} rejected";
            }
            catch (OperationCanceledException) { Status = "Import canceled · completed imports retained"; }
            finally
            {
                IsInspecting = false;
                _inspectionCancellation.Dispose();
                _inspectionCancellation = null;
            }
        });
        if (first is not null) { SelectedImportedFile = first; GoToVocalRemover(); }
    }
}
