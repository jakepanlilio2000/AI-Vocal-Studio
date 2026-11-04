namespace AIVocalStudio.Core;

/// <summary>Immutable, disk-backed stereo float PCM. The lease prevents cache eviction while in use.</summary>
public sealed class PcmAudio(string path, string sourcePath, string sourceSha256, string pcmSha256,
    long frames, int sampleRate, IDisposable lease) : IDisposable
{
    public string Path { get; } = path;
    public string SourcePath { get; } = sourcePath;
    public string SourceSha256 { get; } = sourceSha256;
    public string PcmSha256 { get; } = pcmSha256;
    public long Frames { get; } = frames;
    public int SampleRate { get; } = sampleRate;
    public int Channels => 2;
    public double DurationSeconds => Frames / (double)SampleRate;
    public void Dispose() => lease.Dispose();
}

/// <summary>Read on a background producer, never on the device callback. Position is in stereo frames.</summary>
public interface IAudioRenderSource : IDisposable
{
    long Frames { get; }
    int SampleRate { get; }
    int Read(long frame, Span<float> interleavedStereo);
}
public sealed record AudioDeviceChoice(string Id, string Name);
public sealed record TransportSnapshot(string State, long PositionFrames, long TotalFrames, int SampleRate,
    string DeviceId, string Diagnosis, long Underruns)
{
    public double PositionSeconds => PositionFrames / (double)SampleRate;
    public double DurationSeconds => TotalFrames / (double)SampleRate;
}
public interface IAudioTransport : IAsyncDisposable
{
    Task<IReadOnlyList<AudioDeviceChoice>> DevicesAsync();
    Task LoadAsync(IAudioRenderSource source);
    Task UnloadAsync();
    Task PlayAsync(string? deviceId = null);
    Task PauseAsync();
    Task StopAsync();
    Task SeekAsync(long frame);
    Task SelectDeviceAsync(string? deviceId);
    TransportSnapshot Snapshot();
}
public interface IAudioReconfigurableTransport : IAudioTransport
{
    /// <summary>Stop the producer, preserve its device position, update routing, optionally resume, under the same control gate as play/seek/device changes.</summary>
    Task ReconfigureAsync(Action update, bool resume);
}

public sealed record WaveformLevel(int FramesPerBucket, ReadOnlyMemory<float> MinMax)
{
    public int Buckets => MinMax.Length / 4; // left min/max, right min/max
}
public sealed record WaveformData(string ContentKey, long Frames, int SampleRate, WaveformLevel[] Levels)
{
    public double DurationSeconds => Frames / (double)SampleRate;
    public long MemoryBytes => Levels.Sum(x => (long)x.MinMax.Length * sizeof(float));
}
public static class WaveformViewport
{
    public static (double Start, double Span) Window(double duration, double zoom, double pan)
    {
        var span = duration / (double.IsFinite(zoom) ? Math.Clamp(zoom, 1, 128) : 1);
        return (Math.Clamp(double.IsFinite(pan) ? pan : 0, 0, Math.Max(0, duration - span)), span);
    }
    public static double TimeAt(double duration, double zoom, double pan, double fraction)
    { var window = Window(duration, zoom, pan);return window.Start + Math.Clamp(fraction, 0, 1) * window.Span; }
}

public sealed record TrackMix(string Id, double Gain = 1, bool Muted = false, bool Solo = false, bool Enabled = true);
public sealed record MixerSettings(TrackMix[] Tracks, double MasterGain = 1, bool MasterMuted = false,
    string Audition = "mix", string Policy = "mix-f64-hardclip-v1", bool SourceOnly = false);
public sealed record MixerAudioTrack(string Id, bool IsOriginal, PcmAudio Audio);
public sealed record MixerMeters(float[] TrackPeaks, float MasterPeak, long ClippedSamples);
public sealed record AudioExportProgress(string Stage, long CompletedFrames, long TotalFrames);
public sealed record AudioExportFile(string TrackId, string Filename, string Sha256, long Frames, int SampleRate, int Channels);
public sealed record AudioMixExport(string ExportId, string OutputDirectory, AudioExportFile[] Files,
    string DspPolicy, long ClippedSamples, double WallSeconds);
public static class AudioExportPolicy
{
    private static readonly byte[] Bytes = Load();
    private static readonly System.Text.Json.JsonDocument Policy = System.Text.Json.JsonDocument.Parse(Bytes);
    private static byte[] Load() { using var source = typeof(AudioExportPolicy).Assembly.GetManifestResourceStream("audio-export-policy.json")!;using var buffer = new MemoryStream();source.CopyTo(buffer);return buffer.ToArray(); }
    public static string Sha256 => Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(Bytes)).ToLowerInvariant();
    public static string[] Arguments(string format) => Policy.RootElement.GetProperty("formats").GetProperty(format).EnumerateArray().Select(x => x.GetString()!).ToArray();
}
