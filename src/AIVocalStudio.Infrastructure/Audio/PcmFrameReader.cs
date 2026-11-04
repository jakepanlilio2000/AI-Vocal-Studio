using System.Runtime.InteropServices;
using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

/// <summary>Background/offline PCM reader; no I/O is performed by the playback callback.</summary>
public sealed class PcmFrameReader : IAudioRenderSource
{
    private readonly FileStream _file;
    public long Frames { get; }
    public int SampleRate { get; }
    public PcmFrameReader(PcmAudio audio)
    {
        _file = new FileStream(AudioCache.LocalPath(audio.Path), FileMode.Open, FileAccess.Read, FileShare.Read, 65536, FileOptions.RandomAccess);
        Frames = audio.Frames;SampleRate = audio.SampleRate;
        if (_file.Length != Frames * 8) { _file.Dispose();throw new EngineException("PCM_CHANGED", "Decoded audio changed; reopen and validate it."); }
    }
    public int Read(long frame, Span<float> samples)
    {
        if (frame < 0 || frame > Frames || samples.Length % 2 != 0) throw new ArgumentOutOfRangeException(nameof(frame));
        var count = (int)Math.Min(samples.Length, (Frames - frame) * 2);
        _file.Position = checked(frame * 8);
        _file.ReadExactly(MemoryMarshal.AsBytes(samples[..count]));
        return count;
    }
    public void Dispose() => _file.Dispose();
}
