using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

/// <summary>Ordered float64 accumulation, explicit hard clipping, no normalization. Live and offline share this renderer.</summary>
public sealed class AlignedMixer : IAudioRenderSource
{
    private readonly MixerAudioTrack[] _tracks;
    private readonly PcmFrameReader[] _readers;
    private readonly float[] _scratch = new float[8192], _peaks;
    private readonly double[] _sum = new double[8192];
    private MixerSettings _settings;
    private float _masterPeak;
    private long _clipped;
    private readonly bool _deferOutputClip;
    public long Frames { get; }
    public int SampleRate { get; }
    public AlignedMixer(IEnumerable<MixerAudioTrack> tracks, MixerSettings settings) : this(tracks,settings,false) { }
    internal AlignedMixer(IEnumerable<MixerAudioTrack> tracks, MixerSettings settings,bool deferOutputClip)
    {
        _deferOutputClip=deferOutputClip;
        _tracks = tracks.ToArray();
        if (_tracks.Length is < 1 or > 17 || _tracks.Select(x => x.Id).Distinct().Count() != _tracks.Length || _tracks.Count(x => x.IsOriginal) > 1)
            throw new EngineException("MIX_TRACKS", "Mix 1–17 uniquely identified tracks, with at most one original reference.");
        Frames = _tracks.Max(x => x.Audio.Frames);SampleRate = _tracks[0].Audio.SampleRate;
        if (_tracks.Any(x => x.Audio.SampleRate != SampleRate || x.Audio.Frames <= 0 || Frames - x.Audio.Frames > 1))
            throw new EngineException("MIX_ALIGNMENT", "All tracks must have the same sample rate and aligned frame count (one terminal frame of zero padding is permitted).");
        _settings = Validate(settings);_peaks = new float[_tracks.Length];
        var opened = new List<PcmFrameReader>();
        try { foreach (var track in _tracks) opened.Add(new(track.Audio));_readers = opened.ToArray(); }
        catch { foreach (var reader in opened) reader.Dispose();throw; }
    }
    private MixerSettings Validate(MixerSettings settings)
    {
        if (settings.Policy != "mix-f64-hardclip-v1" || settings.Tracks.Length != _tracks.Length || !settings.Tracks.Select(x => x.Id).SequenceEqual(_tracks.Select(x => x.Id))
            || !double.IsFinite(settings.MasterGain) || settings.MasterGain is < 0 or > 4
            || settings.Tracks.Any(x => !double.IsFinite(x.Gain) || x.Gain is < 0 or > 4)
            || settings.SourceOnly && (_tracks.Length != 1 || !_tracks[0].IsOriginal)
            || settings.Audition != "mix" && !_tracks.Any(x => x.Id == settings.Audition))
            throw new EngineException("MIX_SETTINGS", "Use the declared track order, finite gains 0–4 and the supported DSP policy.");
        return settings with { Tracks = settings.Tracks.ToArray() };
    }
    public void Update(MixerSettings settings) => Volatile.Write(ref _settings, Validate(settings));
    public MixerSettings Settings { get { var settings = Volatile.Read(ref _settings);return settings with { Tracks = settings.Tracks.ToArray() }; } }
    public MixerMeters Meters() => new(_peaks.Select(x => x).ToArray(), Volatile.Read(ref _masterPeak), Interlocked.Read(ref _clipped));

    public int Read(long frame, Span<float> output)
    {
        if (frame < 0 || frame > Frames || output.Length % 2 != 0 || output.Length > _scratch.Length) throw new ArgumentOutOfRangeException(nameof(frame));
        var count = (int)Math.Min(output.Length, (Frames - frame) * 2);Array.Clear(_sum, 0, count);
        var settings = Volatile.Read(ref _settings);
        var sourceOnly = settings.SourceOnly;
        var anySolo = false;
        for (var t = 0; t < _tracks.Length; t++) if ((!_tracks[t].IsOriginal || sourceOnly) && settings.Tracks[t].Enabled && settings.Tracks[t].Solo) anySolo = true;
        for (var t = 0; t < _tracks.Length; t++)
        {
            var parameters = settings.Tracks[t];
            var audible = settings.Audition == "mix"
                ? (!_tracks[t].IsOriginal || sourceOnly) && parameters.Enabled && !parameters.Muted && (!anySolo || parameters.Solo)
                : _tracks[t].Id == settings.Audition;
            var gain = audible && !settings.MasterMuted ? (settings.Audition == "mix" ? parameters.Gain : 1d) : 0;
            float peak = 0;
            if (gain > 0 && frame < _tracks[t].Audio.Frames)
            {
                var read = _readers[t].Read(frame, _scratch.AsSpan(0, count));
                for (var i = 0; i < read; i++) { var value = _scratch[i] * gain;_sum[i] += value;peak = Math.Max(peak, (float)Math.Min(float.MaxValue, Math.Abs(value))); }
            }
            Volatile.Write(ref _peaks[t], peak);
        }
        float master = 0;long clipped = 0;
        for (var i = 0; i < count; i++)
        {
            var value = _sum[i] * settings.MasterGain;
            if (!double.IsFinite(value)) throw new EngineException("MIX_NONFINITE", "Mix produced a non-finite sample; output was refused.");
            master = Math.Max(master, (float)Math.Min(float.MaxValue, Math.Abs(value)));if (Math.Abs(value) > 1) clipped++;
            if(_deferOutputClip&&Math.Abs(value)>float.MaxValue)throw new EngineException("MIX_NONFINITE","Comparison bus cannot represent this extreme value as finite float PCM.");
            output[i] = _deferOutputClip?(float)value:(float)Math.Clamp(value, -1, 1);
        }
        Volatile.Write(ref _masterPeak, master);Interlocked.Add(ref _clipped, clipped);return count;
    }
    public void Dispose() { foreach (var reader in _readers) reader.Dispose(); }
}
