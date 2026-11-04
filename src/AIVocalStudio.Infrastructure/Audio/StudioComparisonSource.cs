using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

public sealed record SignalMeasurements(long Frames, int SampleRate, double Rms, double Peak, long ClippedSamples);
public sealed record ComparisonLevels(SignalMeasurements A, SignalMeasurements B, double GainA, double GainB,
    string Policy = "full-program-rms-attenuate-v1", string RenderPolicy = "comparison-f32-rms-master-hardclip-v1");

/// <summary>Frozen track routing, before the shared live master and final clipping. Used only for A/B, never mix export.</summary>
public sealed class StudioComparisonBus : IAudioRenderSource
{
    private readonly AlignedMixer _mixer;
    public StudioComparisonBus(IEnumerable<MixerAudioTrack> tracks,MixerSettings settings)=>_mixer=new(tracks,settings with{MasterGain=1,MasterMuted=false},true);
    public long Frames=>_mixer.Frames;
    public int SampleRate=>_mixer.SampleRate;
    public int Read(long frame,Span<float> output)=>_mixer.Read(frame,output);
    public void Dispose()=>_mixer.Dispose();
}

/// <summary>Measurements over rendered samples, never an inference-quality score or perceptual loudness claim.</summary>
public static class AudioSignalAnalysis
{
    public static SignalMeasurements Measure(IAudioRenderSource source, CancellationToken token)
    {
        if(source.Frames is <1 or >79380000 || source.SampleRate!=44100)throw new EngineException("COMPARISON_ALIGNMENT","Use a bounded, normalized 44.1 kHz stereo timeline.");
        var buffer=new float[8192];double sum=0,peak=0;long samples=0,clipped=0;
        for(long frame=0;frame<source.Frames;)
        {
            token.ThrowIfCancellationRequested();var n=source.Read(frame,buffer);
            if(n<=0||n%2!=0)throw new EngineException("COMPARISON_TRUNCATED","Analysis refused incomplete stereo audio.");
            for(var i=0;i<n;i++){var v=(double)buffer[i];if(!double.IsFinite(v))throw new EngineException("COMPARISON_NONFINITE","Finite samples are required.");sum+=v*v;peak=Math.Max(peak,Math.Abs(v));if(Math.Abs(v)>=1)clipped++;}
            samples+=n;frame+=n/2;
        }
        return new(source.Frames,source.SampleRate,Math.Sqrt(sum/samples),peak,clipped);
    }
    public static ComparisonLevels Levels(IAudioRenderSource a,IAudioRenderSource b,CancellationToken token)
    {
        if(a.SampleRate!=b.SampleRate||a.Frames!=b.Frames)throw new EngineException("COMPARISON_ALIGNMENT","Comparison requires identical normalized rates and frame counts; drift is refused.");
        var ma=Measure(a,token);var mb=Measure(b,token);var target=Math.Min(ma.Rms,mb.Rms);
        // Silence has no defined gain match. Never amplify a quiet/silent signal.
        var ga=ma.Rms>1e-9&&mb.Rms>1e-9?target/ma.Rms:1;var gb=ma.Rms>1e-9&&mb.Rms>1e-9?target/mb.Rms:1;
        return new(ma,mb,ga,gb);
    }
}

/// <summary>Frozen A/B buses. The producer reads one bus at the same frame index; no independent clocks.</summary>
public sealed class StudioComparisonSource : IAudioRenderSource
{
    private readonly IAudioRenderSource _a,_b;
    private sealed record Route(bool B,bool Match);
    private Route _route=new(false,false);
    public long Frames=>_a.Frames;
    public int SampleRate=>_a.SampleRate;
    public ComparisonLevels Levels {get;}
    public StudioComparisonSource(IAudioRenderSource a,IAudioRenderSource b,ComparisonLevels levels)
    {
        if(a.Frames!=b.Frames||a.SampleRate!=b.SampleRate||a.Frames!=levels.A.Frames||b.Frames!=levels.B.Frames||a.SampleRate!=levels.A.SampleRate||b.SampleRate!=levels.B.SampleRate
            ||!double.IsFinite(levels.GainA)||!double.IsFinite(levels.GainB)||levels.GainA is <0 or >1||levels.GainB is <0 or >1)
            throw new EngineException("COMPARISON_ALIGNMENT","Comparison measurements and actual buses must share the exact normalized timeline and finite attenuation gains.");
        _a=a;_b=b;Levels=levels;
    }
    public void Select(bool b,bool match)=>Volatile.Write(ref _route,new(b,match));
    public int Read(long frame,Span<float> output)
    {
        var route=Volatile.Read(ref _route);var n=(route.B?_b:_a).Read(frame,output);var gain=route.Match?(route.B?Levels.GainB:Levels.GainA):1;
        for(var i=0;i<n;i++)output[i]=(float)(output[i]*gain);return n;
    }
    public void Dispose(){_a.Dispose();_b.Dispose();}
}

/// <summary>Owned by the existing transport. Configuration/disposal happens only after its producer is stopped.</summary>
public sealed class StudioAudioRouter(IAudioRenderSource mixer) : IAudioRenderSource
{
    private StudioComparisonSource? _comparison;
    private bool _compare;
    private float _comparisonPeak;
    private sealed record Master(double Gain,bool Muted);
    private Master _master=new(1,false);
    private long _comparisonClipped;
    public float ComparisonPeak=>Volatile.Read(ref _comparisonPeak);
    public long ComparisonClippedSamples=>Interlocked.Read(ref _comparisonClipped);
    public void UpdateComparisonMaster(double gain,bool muted)
    {
        if(!double.IsFinite(gain)||gain is <0 or >4)throw new EngineException("COMPARISON_GAIN","Finite master gain 0–4 is required.");
        Volatile.Write(ref _master,new(gain,muted));
    }
    public long Frames=>mixer.Frames;
    public int SampleRate=>mixer.SampleRate;
    public void Configure(StudioComparisonSource? comparison)
    {
        if(comparison is not null&&(comparison.Frames!=Frames||comparison.SampleRate!=SampleRate))throw new EngineException("COMPARISON_ALIGNMENT","A/B timeline differs from the shared transport.");
        _compare=false;_comparison?.Dispose();_comparison=comparison;
    }
    public void Select(bool enabled,bool b,bool match)
    {
        if(enabled&&_comparison is null)throw new EngineException("COMPARISON_EMPTY","Prepare real A/B audio first.");
        _comparison?.Select(b,match);_compare=enabled;
    }
    public int Read(long frame,Span<float> output)
    {
        if(!_compare)return mixer.Read(frame,output);
        var n=_comparison!.Read(frame,output);float peak=0;long clipped=0;var master=Volatile.Read(ref _master);
        for(int i=0;i<n;i++)
        {
            var value=master.Muted?0:(double)output[i]*master.Gain;
            peak=Math.Max(peak,(float)Math.Min(float.MaxValue,Math.Abs(value)));if(Math.Abs(value)>1)clipped++;
            output[i]=(float)Math.Clamp(value,-1,1);
        }
        Volatile.Write(ref _comparisonPeak,peak);Interlocked.Add(ref _comparisonClipped,clipped);return n;
    }
    public void Dispose(){_comparison?.Dispose();mixer.Dispose();}
}
