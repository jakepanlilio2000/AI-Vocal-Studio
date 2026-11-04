using System.Runtime.InteropServices;
using System.Security.Cryptography;
using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

/// <summary>Bounded stereo min/max pyramid from actual PCM. UI receives only this reduced representation.</summary>
public sealed class WaveformService(AudioCache cache)
{
    private const int BaseWindow = 512, MaximumBytes = 16 * 1024 * 1024;
    public Task<WaveformData> GetAsync(PcmAudio audio, CancellationToken token) => Task.Run(async () =>
    {
        var key = AudioCache.Key("wave-stereo-v1-512|" + audio.PcmSha256);
        var path = Path.Combine(cache.Root, key + ".wave");
        using var gate = await cache.LockAsync(token).ConfigureAwait(false);
        if (File.Exists(path))
        {
            AudioCache.LocalPath(path);
            try { var cached = Read(await File.ReadAllBytesAsync(Bounded(path), token).ConfigureAwait(false), key, audio);File.SetLastWriteTimeUtc(path, DateTime.UtcNow);return cached; }
            catch (Exception ex) when (ex is InvalidDataException or EndOfStreamException) { File.Delete(path); }
        }
        var count = checked((int)((audio.Frames + BaseWindow - 1) / BaseWindow));
        var points = new float[count * 4];
        for (var i = 0; i < count; i++) { points[i * 4] = points[i * 4 + 2] = float.PositiveInfinity;points[i * 4 + 1] = points[i * 4 + 3] = float.NegativeInfinity; }
        using (var reader = new PcmFrameReader(audio))
        {
            var buffer = new float[8192];long frame = 0;
            while (frame < audio.Frames)
            {
                token.ThrowIfCancellationRequested();var samples = reader.Read(frame, buffer);
                for (var i = 0; i < samples / 2; i++)
                {
                    var bucket = (int)((frame + i) / BaseWindow) * 4;var left = buffer[i * 2];var right = buffer[i * 2 + 1];
                    points[bucket] = Math.Min(points[bucket], left);points[bucket + 1] = Math.Max(points[bucket + 1], left);
                    points[bucket + 2] = Math.Min(points[bucket + 2], right);points[bucket + 3] = Math.Max(points[bucket + 3], right);
                }
                frame += samples / 2;
            }
        }
        var levels = new List<WaveformLevel> { new(BaseWindow, points) };var window = BaseWindow;
        while (points.Length > 4)
        {
            var next = new float[((points.Length / 4 + 1) / 2) * 4];
            for (var i = 0; i < next.Length / 4; i++)
                for (var channel = 0; channel < 2; channel++)
                {
                    var a = i * 8 + channel * 2;var z = Math.Min(i * 8 + 4, points.Length - 4) + channel * 2;
                    next[i * 4 + channel * 2] = Math.Min(points[a], points[z]);next[i * 4 + channel * 2 + 1] = Math.Max(points[a + 1], points[z + 1]);
                }
            window = checked(window * 2);levels.Add(new(window, next));points = next;
        }
        var result = new WaveformData(key, audio.Frames, audio.SampleRate, levels.ToArray());
        using var content = new MemoryStream();using (var writer = new BinaryWriter(content, System.Text.Encoding.UTF8, true))
        {
            writer.Write(0x41565357);writer.Write(1);writer.Write(key);writer.Write(audio.Frames);writer.Write(audio.SampleRate);writer.Write(levels.Count);
            foreach (var level in levels) { writer.Write(level.FramesPerBucket);writer.Write(level.MinMax.Length);writer.Write(MemoryMarshal.AsBytes(level.MinMax.Span)); }
        }
        if (content.Length > MaximumBytes) throw new EngineException("WAVEFORM_BUDGET", "Waveform metadata exceeds its memory budget.");
        var bytes = content.ToArray();cache.Reserve(bytes.Length + 32);
        var temporary = Path.Combine(cache.Root, ".wave-" + Guid.NewGuid().ToString("N") + ".partial");
        try
        {
            await using (var output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            { await output.WriteAsync(bytes, token).ConfigureAwait(false);await output.WriteAsync(SHA256.HashData(bytes), token).ConfigureAwait(false);output.Flush(true); }
            token.ThrowIfCancellationRequested();File.Move(temporary, path, false);return result;
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }, token);
    private static string Bounded(string path)
    { if (new FileInfo(path).Length > MaximumBytes + 32) throw new InvalidDataException("Waveform cache too large.");return path; }
    private static WaveformData Read(byte[] bytes, string key, PcmAudio audio)
    {
        if (bytes.Length < 64 || !CryptographicOperations.FixedTimeEquals(SHA256.HashData(bytes.AsSpan(0, bytes.Length - 32)), bytes.AsSpan(bytes.Length - 32))) throw new InvalidDataException("Waveform checksum differs.");
        using var memory = new MemoryStream(bytes, 0, bytes.Length - 32);using var reader = new BinaryReader(memory);
        if (reader.ReadInt32() != 0x41565357 || reader.ReadInt32() != 1 || reader.ReadString() != key || reader.ReadInt64() != audio.Frames || reader.ReadInt32() != audio.SampleRate) throw new InvalidDataException("Waveform identity differs.");
        var count = reader.ReadInt32();if (count is < 1 or > 24) throw new InvalidDataException();
        var levels = new WaveformLevel[count];var window = BaseWindow;long total = 0;
        for (var i = 0; i < count; i++)
        {
            var declared = reader.ReadInt32();var length = reader.ReadInt32();var expected = checked((int)((audio.Frames + window - 1) / window) * 4);
            if (declared != window || length != expected || (total += (long)length * 4) > MaximumBytes) throw new InvalidDataException();
            var data = new float[length];reader.BaseStream.ReadExactly(MemoryMarshal.AsBytes(data.AsSpan()));
            for (var n = 0; n < data.Length; n += 2) if (!float.IsFinite(data[n]) || !float.IsFinite(data[n + 1]) || data[n] > data[n + 1]) throw new InvalidDataException();
            levels[i] = new(window, data);window = checked(window * 2);
        }
        if (memory.Position != memory.Length || levels[^1].Buckets != 1) throw new InvalidDataException();
        return new(key, audio.Frames, audio.SampleRate, levels);
    }
}
