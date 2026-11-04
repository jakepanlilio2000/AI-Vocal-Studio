namespace AIVocalStudio.Core;

public sealed record MediaExecutable(string Path, string Sha256, string Version, string Architecture, long SizeBytes);
public sealed record MediaCodecCapability(string Id, string Label, string[] Extensions,
    bool DecoderAvailable, bool DecoderTested, bool EncoderAvailable, bool EncoderTested,
    string? OutputFormat, string Diagnosis);
public sealed record ValidatedMediaTools(int SchemaVersion, string PolicyId, string ConfigurationId,
    MediaExecutable Ffmpeg, MediaExecutable Ffprobe, MediaCodecCapability[] Codecs,
    string[] DecoderNames, string[] EncoderNames, string Provenance, string ValidatedUtc);
public sealed record MediaToolCandidate(string Origin, int Priority, string FfmpegPath, string? FfprobePath = null,
    bool RequiresReviewedPayload = false);
public sealed record MediaToolCandidateResult(MediaToolCandidate Candidate, bool Valid, string Code,
    string Message, string? ConfigurationId = null);
public sealed record MediaToolDiscoveryResult(int SchemaVersion, ValidatedMediaTools? Selected,
    IReadOnlyList<MediaToolCandidateResult> Candidates, string Summary, string DiagnosticsPath);

public interface IMediaToolDiscoveryService
{
    string DiagnosticsPath { get; }
    MediaToolDiscoveryResult? LastResult { get; }
    Task<MediaToolDiscoveryResult> DetectAsync(string? preferredFfmpeg, string? preferredFfprobe,
        bool useRecommended = false, bool force = false, CancellationToken cancellationToken = default);
}
public interface IMediaToolSettingsStore
{
    Task<ValidatedMediaTools?> LoadMediaToolsAsync();
    Task SaveMediaToolsAsync(ValidatedMediaTools configuration);
}
public interface IMediaConfiguredEngineClient
{
    void ConfigureMediaTools(ValidatedMediaTools? configuration);
}
