using System.Text.Json;

namespace AIVocalStudio.Core;

/// <summary>Extensions are discovery hints. The worker validates actual streams.</summary>
public static class AudioFormats
{
    private static readonly JsonDocument Registry = JsonDocument.Parse(
        typeof(AudioFormats).Assembly.GetManifestResourceStream("audio-formats.json")!);
    public static IReadOnlyList<string> Extensions(bool includeMedia = false) =>
        Registry.RootElement.GetProperty("audio_extensions").EnumerateArray().Select(x => x.GetString()!)
            .Concat(includeMedia ? Registry.RootElement.GetProperty("media_extensions").EnumerateArray().Select(x => x.GetString()!) : [])
            .ToArray();
    public static bool IsCandidate(string path, bool includeMedia = false) =>
        Extensions(includeMedia).Contains(Path.GetExtension(path), StringComparer.OrdinalIgnoreCase);
    public static string[] Demuxers() => Registry.RootElement.GetProperty("demuxers").EnumerateArray().Select(x => x.GetString()!).ToArray();
    public static string PickerFilter(bool includeMedia = false) =>
        "Audio files|" + string.Join(';', Extensions(includeMedia).Select(x => "*" + x)) + "|All files (probe contents)|*.*";
}

public sealed record AudioStreamInfo(int Index, string Codec, int SampleRate, int Channels,
    string ChannelLayout, double? DurationSeconds, string Language, string Title)
{
    public string DisplayName => $"Stream {Index} · {Codec} · {SampleRate:N0} Hz · {Channels} ch · {Language} {Title}".Trim();
}

public sealed record AudioInputOptions(int? StreamIndex = null, bool AllowMediaContainers = false,
    bool DownmixMultichannel = false, string? FfprobePath = null, string OutputFormat = "wav", bool AllowCpuFallback = false,
    int ThreadCount = 4);
