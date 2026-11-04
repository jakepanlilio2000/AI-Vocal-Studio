using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

public sealed record StudioEvaluation(string Policy,string SourceSha256,long Frames,int SampleRate,
    Dictionary<string,SignalMeasurements> Signals,double MixtureResidualRms,double? MixtureRelativeError,
    string[] Limitations);

/// <summary>Local no-reference diagnostics. Residual is not vocal leakage or an SDR/quality score.</summary>
public static class StudioEvaluationService
{
    public static Task<StudioEvaluation> EvaluateAsync(PcmAudio source,IReadOnlyDictionary<string,PcmAudio> stems,CancellationToken token)=>Task.Run(()=>
    {
        if(stems.Count is <1 or >16||stems.Values.Any(s=>s.Frames!=source.Frames||s.SampleRate!=source.SampleRate))
            throw new EngineException("EVALUATION_ALIGNMENT","Evaluation requires exact source-relative frame/rate alignment; missing or drifting stems are refused.");
        var readers=new List<PcmFrameReader>();
        try
        {
            using var original=new PcmFrameReader(source);var signals=new Dictionary<string,SignalMeasurements>();
            foreach(var (id,audio) in stems){token.ThrowIfCancellationRequested();var reader=new PcmFrameReader(audio);readers.Add(reader);signals.Add(id,AudioSignalAnalysis.Measure(reader,token));}
            signals.Add("source",AudioSignalAnalysis.Measure(original,token));
            var input=new float[8192];var scratch=new float[8192];var sum=new double[8192];double residual=0,energy=0;long samples=0;
            for(long frame=0;frame<source.Frames;)
            {
                token.ThrowIfCancellationRequested();var n=original.Read(frame,input);if(n<=0)throw new EngineException("EVALUATION_TRUNCATED","Source ended before its declared frame count.");Array.Clear(sum,0,n);
                foreach(var reader in readers){if(reader.Read(frame,scratch)!=n)throw new EngineException("EVALUATION_TRUNCATED","Stem ended early.");for(int i=0;i<n;i++)sum[i]+=scratch[i];}
                for(int i=0;i<n;i++){var diff=input[i]-sum[i];residual+=diff*diff;energy+=(double)input[i]*input[i];}samples+=n;frame+=n/2;
            }
            return new StudioEvaluation("no-reference-signal-diagnostics-v1",source.SourceSha256,source.Frames,source.SampleRate,signals,Math.Sqrt(residual/samples),energy>0?Math.Sqrt(residual/energy):null,
                ["Mixture consistency is not proof of separation quality.","Vocal leakage / SDR / SI-SDR unavailable: no isolated authorized ground-truth stems supplied.","Equal declared frame-zero timing is checked; latent model phase/group-delay differences are not ruled out.","Numerical diagnostics are not human listening or perceptual loudness."]);
        }
        finally{foreach(var reader in readers)reader.Dispose();}
    },token);
}
