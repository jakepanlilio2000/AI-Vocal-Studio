using System.Collections.ObjectModel;
using System.Text.Json;
using AIVocalStudio.Core;
using AIVocalStudio.Infrastructure;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MixerViewModel
{
    private StudioAudioRouter? _router;
    private readonly List<PcmAudio> _comparisonLeases=[];
    private bool _activeRmsMatch;
    [ObservableProperty] private string comparisonBusA="original";
    [ObservableProperty] private string comparisonBusB="vocals";
    [ObservableProperty] private bool matchComparisonRms;
    [ObservableProperty] private string comparisonSummary="Prepare two real buses before switching. Full-program RMS attenuation is optional; perceptual loudness/quality is not inferred.";
    [ObservableProperty] private bool comparisonReady;
    [ObservableProperty] private string comparisonSide="Mixer";
    partial void OnComparisonSideChanged(string value)=>OnPropertyChanged(nameof(ClipLabel));
    [ObservableProperty] private string evaluationSummary="No-reference diagnostics require an available original and every declared stem. No separation-quality score is inferred.";
    public ObservableCollection<string> ComparisonMarkers {get;}=[];
    private bool CanCompare()=>CanOpen&&HasAudio&&ComparisonReady;
    private bool CanEvaluate()=>CanOpen&&Tracks.Any(t=>t.IsOriginal&&t.Available)&&Tracks.Any(t=>!t.IsOriginal)&&Tracks.All(t=>t.Available);
    [RelayCommand(CanExecute=nameof(CanEvaluate))] private Task EvaluateSessionAsync()=>WorkAsync(async token=>
    {
        var source=Tracks.Single(t=>t.IsOriginal).Audio!;var stems=Tracks.Where(t=>!t.IsOriginal).ToDictionary(t=>t.Id,t=>t.Audio!);
        var report=await StudioEvaluationService.EvaluateAsync(source,stems,token);
        EvaluationSummary=JsonSerializer.Serialize(new{model_id=_project!.ModelId,revision_id=_project.RevisionId,manifest_sha256=_project.ManifestSha256,result_id=_project.ResultId,diagnostics=report},new JsonSerializerOptions{WriteIndented=true});
        Activity="Signal diagnostics complete. Mixture residual is not vocal leakage or an SDR/quality claim.";
    });
    private void ClearComparison()
    {
        foreach(var audio in _comparisonLeases)audio.Dispose();_comparisonLeases.Clear();ComparisonReady=false;ComparisonSide="Mixer";ComparisonMarkers.Clear();_router=null;EvaluationSummary="No current session evaluation.";
    }
    public Task PrepareExternalComparisonAsync(MixerProject project)=>WorkAsync(token=>PrepareComparisonCoreAsync(project,token));
    [RelayCommand(CanExecute=nameof(CanOpen))] private Task PrepareComparisonAsync()=>WorkAsync(token=>PrepareComparisonCoreAsync(null,token));
    private async Task PrepareComparisonCoreAsync(MixerProject? external,CancellationToken token)
    {
        if(_project is null||_router is null||_renderer is null)throw new EngineException("COMPARISON_EMPTY","Open a source/result first.");
        var original=_project.Tracks.Single(t=>t.IsOriginal);
        if(external is not null)
        {
            var other=external.Tracks.Single(t=>t.IsOriginal);
            if(original.Sha256!=other.Sha256||original.StreamIndex!=other.StreamIndex||original.AllowMediaContainers!=other.AllowMediaContainers||original.DownmixMultichannel!=other.DownmixMultichannel||original.Frames!=other.Frames||original.SampleRate!=other.SampleRate)
                throw new EngineException("COMPARISON_SOURCE","Results must originate from the exact same source hash, stream/channel policy and normalized timeline. Matching lengths alone are insufficient.");
        }
        IAudioRenderSource? a=null,b=null;StudioComparisonSource? prepared=null;var leases=new List<PcmAudio>();
        var frozen=Parameters(true);var localTracks=Tracks.Where(t=>t.Available).Select(t=>new MixerAudioTrack(t.Id,t.IsOriginal,t.Audio!)).ToArray();var complete=Tracks.All(t=>t.IsOriginal||!t.Enabled||t.Available);
        try
        {
            IAudioRenderSource LocalBus(string id)
            {
                if(id=="mix"&&!complete)throw new EngineException("COMPARISON_MISSING","Restore all enabled mix tracks first.");
                if(id!="mix"&&!localTracks.Any(t=>t.Id==id))throw new EngineException("COMPARISON_MISSING","Selected comparison bus is unavailable.");
                return new StudioComparisonBus(localTracks,frozen with{Audition=id});
            }
            a=await Task.Run(()=>LocalBus(ComparisonBusA),token);
            if(external is null)b=await Task.Run(()=>LocalBus(ComparisonBusB),token);
            else
            {
                if(ComparisonBusB=="mix")throw new EngineException("COMPARISON_TARGET","Choose a declared stem/original for external result B; its mix faders were not retained in this selection.");
                var track=external.Tracks.SingleOrDefault(t=>t.Id==ComparisonBusB)??throw new EngineException("COMPARISON_TARGET","External result does not declare that stem. No counterpart was fabricated.");
                var pcm=await _media!.PrepareAsync(track.Path,_tools()!,new(track.StreamIndex,track.AllowMediaContainers,track.DownmixMultichannel),token,track.Sha256,track.Frames);leases.Add(pcm);
                b=new StudioComparisonBus([new(track.Id,track.IsOriginal,pcm)],new([new(track.Id)],Audition:track.Id,SourceOnly:track.IsOriginal));
            }
            var levels=await Task.Run(()=>AudioSignalAnalysis.Levels(a,b,token),token);token.ThrowIfCancellationRequested();
            prepared=new StudioComparisonSource(a,b,levels);a=null;b=null;
            var replacement=prepared;
            await ReconfigureAudioAsync(()=>{token.ThrowIfCancellationRequested();_router.Configure(replacement);},false);prepared=null;
            foreach(var old in _comparisonLeases)old.Dispose();_comparisonLeases.Clear();_comparisonLeases.AddRange(leases);leases.Clear();
            ComparisonReady=true;ComparisonSide="Mixer";SwitchComparisonACommand.NotifyCanExecuteChanged();SwitchComparisonBCommand.NotifyCanExecuteChanged();ReturnToMixerCommand.NotifyCanExecuteChanged();
            ComparisonSummary=$"Frozen pre-master A {ComparisonBusA}: RMS {levels.A.Rms:G5}, peak {levels.A.Peak:G5}; B {ComparisonBusB}: RMS {levels.B.Rms:G5}, peak {levels.B.Peak:G5}. Matched gains {levels.GainA:F4}/{levels.GainB:F4} (attenuation only; silence remains unmatched). Live common master/mute and final hard clip apply after matching. Policy {levels.RenderPolicy}.\n"+
                (external is null?"Current session buses; rebuild after changing faders.":$"B: {external.ModelId}/{external.RevisionId} · {external.Backend} · result {external.ResultId}. Verified receipt, same source/stream and exact timeline.");
            Activity="A/B prepared and paused at the current frame. Switching flushes queued audio on the same endpoint; Windows restart latency may cause a short gap. No quality ranking.";
        }
        finally{a?.Dispose();b?.Dispose();prepared?.Dispose();foreach(var audio in leases)audio.Dispose();}
    }
    private Task ReconfigureAudioAsync(Action update,bool resume) => _transport is IAudioReconfigurableTransport transport
        ?transport.ReconfigureAsync(update,resume):throw new EngineException("COMPARISON_TRANSPORT","The selected transport does not support atomic shared routing changes.");
    private Task SwitchComparisonAsync(bool enabled,bool b)=>WorkAsync(async _=>
    {
        if(!enabled&&!CanPlay)throw new EngineException("COMPARISON_MISSING","Restore or explicitly disable missing live-bus tracks before returning to playback.");
        var router=_router??throw new EngineException("COMPARISON_EMPTY","Prepare a real comparison first.");var match=MatchComparisonRms;
        await ReconfigureAudioAsync(()=>router.Select(enabled,b,match),true);
        _activeRmsMatch=match;ComparisonSide=enabled?(b?"B":"A"):"Mixer";
    },cancelable:false);
    [RelayCommand(CanExecute=nameof(CanCompare))] private Task SwitchComparisonAAsync()=>SwitchComparisonAsync(true,false);
    [RelayCommand(CanExecute=nameof(CanCompare))] private Task SwitchComparisonBAsync()=>SwitchComparisonAsync(true,true);
    [RelayCommand(CanExecute=nameof(CanCompare))] private Task ReturnToMixerAsync()=>SwitchComparisonAsync(false,false);
    [RelayCommand(CanExecute=nameof(CanCompare))] private void MarkComparison() { if(ComparisonMarkers.Count>=256)ComparisonMarkers.RemoveAt(0);ComparisonMarkers.Add($"{PositionSeconds:F3} sec · {ComparisonSide} · {(ComparisonSide=="Mixer"?"live mix":_activeRmsMatch?"RMS matched":"unity")}"); }
}
