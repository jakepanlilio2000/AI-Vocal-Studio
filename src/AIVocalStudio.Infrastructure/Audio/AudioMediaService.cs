using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

/// <summary>Independent preview decode using the selected pair and the existing normalized media/encoder policy.</summary>
public sealed class AudioMediaService(AudioCache cache, IMediaProcessRunner? runner = null)
{
    public const int Rate = 44100;
    public const long MaximumFrames = Rate * 1800L;
    private readonly IMediaProcessRunner _runner = runner ?? new MediaProcessRunner();
    private sealed record PcmRecord(int Version, string SourceSha256, string PcmSha256, long Frames);
    private static readonly string[] InputFlags = ["-protocol_whitelist", "file,pipe", "-format_whitelist", string.Join(',', AudioFormats.Demuxers())];

    public static async Task VerifyToolsAsync(ValidatedMediaTools tools, CancellationToken token)
    {
        if (tools.SchemaVersion != 1 || tools.PolicyId != "media-tools-v1") throw new EngineException("MEDIA_CONFIGURATION", "Validate media tools in Settings before preview or export.");
        foreach (var executable in new[] { tools.Ffmpeg, tools.Ffprobe })
        {
            await using var stream = new FileStream(AudioCache.LocalPath(executable.Path), FileMode.Open, FileAccess.Read, FileShare.Read, 65536, true);
            if (stream.Length != executable.SizeBytes || !Convert.ToHexString(await SHA256.HashDataAsync(stream, token).ConfigureAwait(false)).Equals(executable.Sha256, StringComparison.OrdinalIgnoreCase))
                throw new EngineException("MEDIA_CONFIGURATION", "The selected media executable changed. Revalidate the matching pair in Settings.");
        }
    }

    public Task<PcmAudio> PrepareAsync(string path, ValidatedMediaTools tools, AudioInputOptions options,
        CancellationToken token, string? expectedSha256 = null, long? expectedFrames = null) =>
        Task.Run(() => PrepareCoreAsync(path, tools, options, token, expectedSha256, expectedFrames), token);

    private async Task<PcmAudio> PrepareCoreAsync(string path, ValidatedMediaTools tools, AudioInputOptions options,
        CancellationToken token, string? expectedSha256, long? expectedFrames)
    {
        path = AudioCache.LocalPath(path);
        await using var original = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, true);
        var hash = Convert.ToHexString(await SHA256.HashDataAsync(original, token).ConfigureAwait(false)).ToLowerInvariant();
        if (expectedSha256 is not null && hash != expectedSha256) throw new EngineException("AUDIO_CHANGED", "Audio content differs from its verified reference. Restore the file or explicitly choose another source.");
        var key = AudioCache.Key($"pcm-stereo-v1|{hash}|{options.StreamIndex}|{options.AllowMediaContainers}|{options.DownmixMultichannel}|{Rate}|{tools.ConfigurationId}");
        var pcm = Path.Combine(cache.Root, key + ".pcm");var metadata = Path.Combine(cache.Root, key + ".json");
        using var gate = await cache.LockAsync(token).ConfigureAwait(false);
        if (File.Exists(pcm) != File.Exists(metadata))
        {
            // Interrupted cache publication: only these exact derived names belong to this key.
            AudioCache.LocalPath(pcm);AudioCache.LocalPath(metadata);File.Delete(pcm);File.Delete(metadata);
        }
        if (File.Exists(pcm) && File.Exists(metadata))
        {
            AudioCache.LocalPath(metadata);AudioCache.LocalPath(pcm);
            try
            {
                if (new FileInfo(metadata).Length > 2048) throw new InvalidDataException();
                var record = JsonSerializer.Deserialize<PcmRecord>(await File.ReadAllTextAsync(metadata, token).ConfigureAwait(false));
                var proof = await ValidatePcmAsync(pcm, token).ConfigureAwait(false);
                if (record?.Version != 1 || record.SourceSha256 != hash || record.PcmSha256 != proof.Hash || record.Frames != proof.Frames) throw new InvalidDataException("Cached PCM integrity differs.");
                CheckFrames(proof.Frames, expectedFrames);
                return Lease(pcm, path, hash, proof.Hash, proof.Frames);
            }
            catch (Exception ex) when (ex is JsonException or InvalidDataException)
            { throw new EngineException("PCM_CACHE_CHANGED", "Cached audio is corrupt. Close audio and clear the managed cache explicitly before retrying. " + ex.Message); }
        }
        await VerifyToolsAsync(tools, token).ConfigureAwait(false);
        var probeArgs = new List<string> { "-v", "error", "-show_streams", "-show_format", "-of", "json" };probeArgs.AddRange(InputFlags);probeArgs.Add(path);
        var probe = await _runner.RunAsync(tools.Ffprobe.Path, probeArgs, TimeSpan.FromSeconds(20), token).ConfigureAwait(false);
        using var document = JsonDocument.Parse(probe.Output);
        var streams = document.RootElement.GetProperty("streams").EnumerateArray().ToArray();
        if (!options.AllowMediaContainers && streams.Any(s => s.GetProperty("codec_type").GetString() == "video" && (!s.TryGetProperty("disposition", out var disposition) || !disposition.TryGetProperty("attached_pic", out var attached) || attached.GetInt32() != 1)))
            throw new EngineException("MEDIA_NOT_ALLOWED", "Enable audio from video containers explicitly.");
        var audio = streams.Where(s => s.GetProperty("codec_type").GetString() == "audio").ToArray();
        var selected = options.StreamIndex is { } index ? audio.Where(s => s.GetProperty("index").GetInt32() == index).ToArray() : audio;
        if (selected.Length != 1) throw new EngineException("AUDIO_STREAM", "Select one actual audio stream index. Available audio stream indices: " + string.Join(", ", audio.Select(s => s.GetProperty("index").GetInt32())) + ".");
        var stream = selected[0];var channels = stream.GetProperty("channels").GetInt32();
        var layout = stream.TryGetProperty("channel_layout", out var l) ? l.GetString() : "";
        var pan = channels switch
        {
            1 => "pan=stereo|c0=c0|c1=c0", 2 => "anull",
            _ when !options.DownmixMultichannel => throw new EngineException("DOWNMIX_REQUIRED", "Multichannel preview needs explicit stereo downmix approval."),
            _ => layout switch
            {
                "5.1" => "pan=stereo|FL<FL+0.707*FC+0.707*BL|FR<FR+0.707*FC+0.707*BR",
                "5.1(side)" => "pan=stereo|FL<FL+0.707*FC+0.707*SL|FR<FR+0.707*FC+0.707*SR",
                "7.1" => "pan=stereo|FL<FL+0.707*FC+0.5*BL+0.5*SL|FR<FR+0.707*FC+0.5*BR+0.5*SR",
                _ => throw new EngineException("CHANNEL_LAYOUT", "This channel layout has no reviewed stereo matrix.")
            }
        };
        var durationText = stream.TryGetProperty("duration", out var d) ? d.GetString() : document.RootElement.GetProperty("format").TryGetProperty("duration", out d) ? d.GetString() : null;
        if (!double.TryParse(durationText, CultureInfo.InvariantCulture, out var duration) || !double.IsFinite(duration) || duration <= 0 || duration > 1800)
            throw new EngineException("AUDIO_DURATION", "Preview accepts a known positive duration of at most 30 minutes; inspect/select a supported stream.");
        cache.Reserve((long)Math.Ceiling(duration * Rate) * 8 + 1024 * 1024);
        var temporary = Path.Combine(cache.Root, ".decode-" + Guid.NewGuid().ToString("N") + ".pcm");
        try
        {
            var args = new List<string> { "-v", "error", "-nostdin", "-n", "-xerror" };args.AddRange(InputFlags);
            args.AddRange(["-i", path, "-map", "0:" + stream.GetProperty("index").GetInt32(), "-vn", "-sn", "-dn", "-map_metadata", "-1",
                "-af", pan + $",aresample={Rate}:resampler=swr", "-ac", "2", "-ar", Rate.ToString(CultureInfo.InvariantCulture),
                "-t", "1800.01", "-fs", (MaximumFrames * 8 + 8).ToString(CultureInfo.InvariantCulture), "-c:a", "pcm_f32le", "-f", "f32le", temporary]);
            await _runner.RunAsync(tools.Ffmpeg.Path, args, TimeSpan.FromHours(1), token).ConfigureAwait(false);
            var proof = await ValidatePcmAsync(temporary, token).ConfigureAwait(false);
            CheckFrames(proof.Frames, expectedFrames);
            if (Math.Abs(proof.Frames / (double)Rate - duration) > Math.Max(.5, duration * .01)) throw new EngineException("AUDIO_TRUNCATED", "Decoded duration differs from the selected stream; no preview was admitted.");
            token.ThrowIfCancellationRequested();
            File.Move(temporary, pcm, false);
            using (var output = new FileStream(metadata, FileMode.CreateNew, FileAccess.Write, FileShare.Read))
            { JsonSerializer.Serialize(output, new PcmRecord(1, hash, proof.Hash, proof.Frames));output.Flush(true); }
            return Lease(pcm, path, hash, proof.Hash, proof.Frames);
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }
    private static void CheckFrames(long frames, long? expected)
    { if (expected is not null && Math.Abs(frames - expected.Value) > 1) throw new EngineException("AUDIO_ALIGNMENT", "Decoded frames differ from the verified stem contract."); }
    private static PcmAudio Lease(string pcm, string source, string hash, string pcmHash, long frames) =>
        new(pcm, source, hash, pcmHash, frames, Rate, new FileStream(pcm, FileMode.Open, FileAccess.Read, FileShare.Read));

    public static async Task<(long Frames, string Hash)> ValidatePcmAsync(string path, CancellationToken token)
    {
        await using var file = new FileStream(AudioCache.LocalPath(path), FileMode.Open, FileAccess.Read, FileShare.Read, 65536, true);
        if (file.Length == 0 || file.Length % 8 != 0 || file.Length / 8 > MaximumFrames) throw new InvalidDataException("PCM length exceeds its bounded aligned contract.");
        var buffer = new byte[65536];int count;
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        while ((count = await file.ReadAsync(buffer, token).ConfigureAwait(false)) > 0)
        {
            if (count % 4 != 0) throw new InvalidDataException("PCM sample is truncated.");
            hash.AppendData(buffer, 0, count);
            foreach (var sample in MemoryMarshal.Cast<byte, float>(buffer.AsSpan(0, count)))
                if (!float.IsFinite(sample)) throw new InvalidDataException("Audio contains non-finite samples.");
        }
        return (file.Length / 8, Convert.ToHexString(hash.GetHashAndReset()).ToLowerInvariant());
    }

    internal static async Task<AudioExportFile> ValidateEncodedAsync(string path, string trackId, string verificationPcm,
        ValidatedMediaTools tools, long expectedFrames, CancellationToken token, IMediaProcessRunner runner)
    {
        var probeArgs = new List<string> { "-v", "error", "-show_streams", "-of", "json" };probeArgs.AddRange(InputFlags);probeArgs.Add(path);
        using var probe = JsonDocument.Parse((await runner.RunAsync(tools.Ffprobe.Path, probeArgs, TimeSpan.FromSeconds(20), token).ConfigureAwait(false)).Output);
        var streams = probe.RootElement.GetProperty("streams").EnumerateArray().Where(s => s.GetProperty("codec_type").GetString() == "audio").ToArray();
        if (streams.Length != 1 || streams[0].GetProperty("channels").GetInt32() != 2 || streams[0].GetProperty("sample_rate").GetString() != Rate.ToString(CultureInfo.InvariantCulture))
            throw new EngineException("EXPORT_FORMAT", "Encoded audio has the wrong stream/rate/channel contract.");
        var args = new List<string> { "-v", "error", "-nostdin", "-n", "-xerror" };args.AddRange(InputFlags);
        args.AddRange(["-i", path, "-map", "0:a:0", "-map_metadata", "-1", "-fs", ((expectedFrames + 2) * 8).ToString(CultureInfo.InvariantCulture), "-c:a", "pcm_f32le", "-f", "f32le", verificationPcm]);
        await runner.RunAsync(tools.Ffmpeg.Path, args, TimeSpan.FromHours(1), token).ConfigureAwait(false);
        var proof = await ValidatePcmAsync(verificationPcm, token).ConfigureAwait(false);CheckFrames(proof.Frames, expectedFrames);
        await using var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 65536, true);
        return new(trackId, Path.GetFileName(path), Convert.ToHexString(await SHA256.HashDataAsync(file, token).ConfigureAwait(false)).ToLowerInvariant(), proof.Frames, Rate, 2);
    }
}
