using System.IO;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private Guid _progressGeneration;
    private readonly Queue<ProcessingSnapshot> _progressDiagnostics=[];
    private readonly Dictionary<string,ProcessingSnapshot> _batchProgress=[];
    private readonly Dictionary<string,long> _visibleSequences=[];
    private readonly HashSet<string> _visibleTerminals=[];
    [ObservableProperty] private bool hasProcessingProgress;
    [ObservableProperty] private bool processingRunning;
    [ObservableProperty] private bool stageProgressIndeterminate=true;
    [ObservableProperty] private double stageProgressPercent;
    [ObservableProperty] private string processingOperation="No operation";
    [ObservableProperty] private string processingIdentity="";
    [ObservableProperty] private string processingUnits="Work units unavailable";
    [ObservableProperty] private string processingEta="Unknown";
    [ObservableProperty] private string processingHealth="Not connected to an active operation";
    [ObservableProperty] private string processingActivity="";
    [ObservableProperty] private string processingBackend="Backend not established";
    [ObservableProperty] private string processingDiagnostics="No retained progress diagnostics";
    private IProgress<StudioProgress> CreateProcessingSink()
    {
        var generation=_progressGeneration=Guid.NewGuid();HasProcessingProgress=true;ProcessingRunning=true;ProcessingOperation="Validating input / admitting job";
        StageProgressIndeterminate=true;ProcessingUnits="Admission has no defensible fraction";ProcessingEta="Unknown";ProcessingHealth="Waiting for controller";
        return new Progress<StudioProgress>(p=>{if(IsSeparating&&generation==_progressGeneration)PresentProcessingProgress(p);});
    }
    private void PresentProcessingProgress(StudioProgress progress,string? sourceName=null)
    {
        var p=progress.Details;HasProcessingProgress=true;
        if(p is null){ProcessingOperation=progress.Stage.Replace('_',' ');StageProgressIndeterminate=true;ProcessingUnits="Legacy progress: measured units unavailable";ProcessingEta="Unknown";if(progress.Stage=="worker_disconnected"){ProcessingRunning=false;ProcessingHealth="Worker disconnected · terminal state requires durable recovery";}return;}
        var key=p.WorkerSessionId+":"+p.OperationId;
        if(_visibleSequences.TryGetValue(key,out var sequence)&&p.Sequence<sequence)return;
        if(_visibleTerminals.Contains(key)&&p.StageStatus=="running")return;
        if(!_visibleSequences.ContainsKey(key)&&_visibleSequences.Count>=64){var expired=_visibleSequences.Keys.First();_visibleSequences.Remove(expired);_visibleTerminals.Remove(expired);}
        if(p.StageStatus is "completed" or "failed" or "canceled" or "cancelled")_visibleTerminals.Add(key);
        ProcessingRunning=p.StageStatus=="running"||p.OperationKind=="load_model"&&p.StageStatus=="completed";
        if(!_visibleSequences.TryGetValue(key,out sequence)||p.Sequence>sequence)
        {
            if(_progressDiagnostics.Count>=64)_progressDiagnostics.Dequeue();_progressDiagnostics.Enqueue(p);
            ProcessingDiagnostics=ProgressDiagnostics.Summary(_progressDiagnostics);
        }
        _visibleSequences[key]=p.Sequence;ProcessingOperation=p.Stage.Replace('_',' ');SeparationState=ProcessingOperation;
        ElapsedSummary=TimeSpan.FromSeconds(progress.ElapsedSeconds).ToString(@"hh\:mm\:ss");ProcessingIdentity=$"{sourceName??FileName} · {p.ModelId}/{p.RevisionId}\nJob {p.JobId} · attempt {p.AttemptId??"not admitted"}";
        StageProgressIndeterminate=!p.IsMeasured;StageProgressPercent=p.IsMeasured?p.StagePercent!.Value:0;ProcessingUnits=p.UnitSummary;
        ProcessingEta=p.EtaSummary;ProcessingBackend=p.BackendSummary;
        ProcessingHealth=$"{p.HealthState} · controller replied {p.ControllerHeartbeatUtc}\nNative heartbeat { (p.Health.TryGetProperty("native_heartbeat_utc",out var heartbeat)?heartbeat.ToString():"unknown") }; process alive { (p.Health.TryGetProperty("process_alive",out var alive)?alive.ToString():"unknown") }. Liveness is not GPU/work advancement.";
        ProcessingActivity=$"{p.Activity} · stage elapsed {p.ElapsedStageSeconds:N1}s · last meaningful {p.LastMeaningfulProgressUtc} · warnings {string.Join(", ",p.WarningCodes??[])}";
    }
    [RelayCommand] private void CopyProgressDiagnostics()
    {
        try{System.Windows.Clipboard.SetText(ProgressDiagnostics.Summary(_progressDiagnostics));Status="Copied bounded diagnostics: no source paths, raw audio, checkpoint bytes or ownership keys.";}
        catch(Exception ex){ErrorMessage=ex.Message;}
    }
    [RelayCommand] private async Task ExportProgressDiagnosticsAsync()
    {
        try
        {
            var directory=_dialogs.ChooseDirectory("Export redacted processing diagnostics");if(directory is null)return;
            var path=Path.Combine(Path.GetFullPath(directory),"avs-progress-"+Guid.NewGuid().ToString("N")+".json");
            await using var file=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None,4096,true);
            await using var writer=new StreamWriter(file);await writer.WriteAsync(ProgressDiagnostics.Summary(_progressDiagnostics));Status="Saved bounded redacted progress summary.";
        }
        catch(Exception ex){ErrorMessage=ex.Message;}
    }
}
