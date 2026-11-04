using System.Text.Json;
using System.Text.RegularExpressions;

namespace AIVocalStudio.Core;

public sealed record MixerProjectTrack(string Id, string Name, bool IsOriginal, string Path, string Sha256,
    long Frames, int SampleRate, int? StreamIndex = null, bool AllowMediaContainers = false, bool DownmixMultichannel = false);
public sealed record MixerProject(int SchemaVersion, string ProjectId, string Name, string CreatedUtc, string UpdatedUtc,
    MixerProjectTrack[] Tracks, MixerSettings Mix, string? JobId = null, string? ResultId = null,
    string? ModelId = null, string? RevisionId = null, string? ManifestSha256 = null, string? Backend = null,
    double PositionSeconds = 0, double Zoom = 1, double Pan = 0, string OutputFormat = "wav", string? LastExportDirectory = null, string? DeviceId = null);
public sealed record MixerProjectSummary(string ProjectId, string Name, string UpdatedUtc, string? ModelId);
public interface IMixerProjectStore
{
    Task<MixerProjectSummary[]> ListAsync();
    Task<MixerProject> ReadAsync(string projectId);
    Task<MixerProject> SaveAsync(MixerProject project);
    Task DeleteAsync(string projectId, bool confirmed);
}
public static class MixerProjectFormat
{
    public static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    public static MixerProject Read(string json)
    {
        if (json.Length > 32768) throw new EngineException("PROJECT_BUDGET", "Project metadata exceeds 32 KiB; audio bytes are not project metadata.");
        var project = JsonSerializer.Deserialize<MixerProject>(json, Json) ?? throw new EngineException("PROJECT_FORMAT", "Project is empty.");
        if (project.SchemaVersion is < 1 or > 2) throw new EngineException("PROJECT_VERSION", "Project version is unsupported. It was retained unchanged.");
        project = project with { SchemaVersion = 2 }; // v1 uses the same references; optional fields keep safe defaults.
        if (project.Mix is not null && project.Tracks is { Length:1 } && project.Tracks[0] is { IsOriginal:true } && project.ModelId is null && project.JobId is null)
            project = project with { Mix = project.Mix with { SourceOnly = true } }; // Upgrade earlier source-only documents without changing their audio.
        if (!Regex.IsMatch(project.ProjectId ?? "", "\\A[0-9a-f]{32}\\z") || string.IsNullOrWhiteSpace(project.Name) || project.Name.Length > 120 || project.Name.Any(char.IsControl)
            || project.Tracks is null || project.Tracks.Length is < 1 or > 17 || project.Mix is null || project.Mix.Tracks is null
            || project.Tracks.Any(t => t is null) || project.Mix.Tracks.Any(t => t is null)
            || project.Tracks.Select(t => t.Id).Distinct().Count() != project.Tracks.Length || !project.Mix.Tracks.Select(t => t.Id).SequenceEqual(project.Tracks.Select(t => t.Id))
            || project.Tracks.Any(t => !Regex.IsMatch(t.Id ?? "", "\\A[a-z][a-z0-9_]{0,31}\\z") || !StemContractValidation.IsHash(t.Sha256) || string.IsNullOrWhiteSpace(t.Name) || t.Name.Length > 80 || t.Name.Any(char.IsControl)
                || t.Path is null || !Path.IsPathFullyQualified(t.Path) || t.Path.StartsWith(@"\\", StringComparison.Ordinal) || t.Path.Contains("://", StringComparison.Ordinal)
                || t.Frames is < 1 or > 79380000 || t.SampleRate != 44100 || t.StreamIndex is < 0)
            || !double.IsFinite(project.PositionSeconds) || project.PositionSeconds < 0 || !double.IsFinite(project.Zoom) || project.Zoom is < 1 or > 128 || !double.IsFinite(project.Pan) || project.Pan < 0
            || project.DeviceId is { Length: > 512 } || project.LastExportDirectory is not null && (!Path.IsPathFullyQualified(project.LastExportDirectory) || project.LastExportDirectory.StartsWith(@"\\", StringComparison.Ordinal) || project.LastExportDirectory.Contains("://", StringComparison.Ordinal))
            || project.OutputFormat is not ("wav" or "flac" or "mp3") || project.Mix.Policy != "mix-f64-hardclip-v1"
            || project.Mix.SourceOnly && (project.ModelId is not null || project.JobId is not null || project.Tracks.Length != 1 || !project.Tracks[0].IsOriginal)
            || !double.IsFinite(project.Mix.MasterGain) || project.Mix.MasterGain is < 0 or > 4 || project.Mix.Tracks.Any(t => !double.IsFinite(t.Gain) || t.Gain is < 0 or > 4)
            || project.Mix.Audition != "mix" && !project.Tracks.Any(t => t.Id == project.Mix.Audition))
            throw new EngineException("PROJECT_FORMAT", "Project identity, tracks, timeline or gain policy is invalid. Existing data was retained.");
        return project;
    }
}
