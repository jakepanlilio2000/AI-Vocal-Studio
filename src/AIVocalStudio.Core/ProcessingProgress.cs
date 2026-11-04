using System.Text.Json;
using System.Text.Json.Serialization;
using System.Globalization;

namespace AIVocalStudio.Core;

public sealed record ProcessingEvent(long Sequence,string TimestampUtc,string Stage,string Activity,
    double? CompletedUnits,double? TotalUnits,string? Unit,string? MetricId,string? ActualBackend);
public sealed record ProcessingSnapshot(int EventSchemaVersion,string OperationId,string JobId,string? AttemptId,
    string WorkerSessionId,long Sequence,string TimestampUtc,string Stage,string StageStatus,string Activity,
    string? ModelId,string? RevisionId,string? RequestedBackend,string? ActualBackend,string? MetricId,
    double? CompletedUnits,double? TotalUnits,string? Unit,double? StagePercent,double? OverallPercent,
    double ElapsedStageSeconds,double ElapsedSeconds,string? StageEnteredUtc,string? LastMeaningfulProgressUtc,
    double SecondsSinceMeaningfulProgress,string? ControllerHeartbeatUtc,string? LastControlUtc,
    string HealthState,JsonElement Health,double? EtaSeconds,string EtaStatus,string? EtaScope,
    string[]? WarningCodes,string? TerminalIdentity,string? ErrorCode,ProcessingEvent[]? Events,long OldestSequence,int RetentionLimit, ProcessingEvent[]? MetricSummaries = null, string? OperationKind=null,string? OperationStartedUtc=null,string? LastMeasurableWorkUtc=null,bool DetailsTruncated=false)
{
    [JsonIgnore] public bool IsMeasured=>CompletedUnits is >=0 && TotalUnits is >0 && CompletedUnits<=TotalUnits;
    [JsonIgnore] public string UnitSummary=>CompletedUnits is not null?$"{CompletedUnits:N0} / {(TotalUnits is null?"unknown":TotalUnits.Value.ToString("N0"))} {Unit}":"Work units unavailable";
    [JsonIgnore] public string EtaSummary=>EtaSeconds is >=0?$"Stage ETA ≈ {EtaSeconds:N0} seconds (estimate)":$"Stage ETA: {EtaStatus}";
    [JsonIgnore] public string BackendSummary=>$"Requested {RequestedBackend??"unknown"} · runtime backend {ActualBackend??"not established"}; GPU work is verified separately";
    public void Validate(string operation)
    {
        if(EventSchemaVersion!=1||OperationId!=operation||!Guid.TryParseExact(OperationId,"N",out _)||!Guid.TryParseExact(JobId,"N",out _)
            ||!Guid.TryParseExact(WorkerSessionId,"N",out _)||AttemptId is not null&&!Guid.TryParseExact(AttemptId,"N",out _)
            ||Sequence<0||Stage is null||Activity is null||Stage.Length>160||Activity.Length>480||Events?.Length>16||MetricSummaries?.Length>16||RetentionLimit!=16
            ||new[]{CompletedUnits,TotalUnits,StagePercent,OverallPercent,EtaSeconds}.Any(n=>n is double d&&(!double.IsFinite(d)||d<0))
            ||StagePercent is not null&&!IsMeasured||StagePercent is >100||OverallPercent is not null||ElapsedStageSeconds<0||!double.IsFinite(ElapsedStageSeconds)
            ||IsMeasured&&(StagePercent is null||Math.Abs(StagePercent.Value-100*CompletedUnits!.Value/TotalUnits!.Value)>1e-6)
            ||!ValidDuration(ElapsedSeconds)||!ValidDuration(SecondsSinceMeaningfulProgress)
            ||StageStatus is not ("running" or "completed" or "failed" or "cancelled" or "canceled")
            ||!ValidCounters(CompletedUnits,TotalUnits)||OldestSequence<0||OldestSequence>Sequence
            ||!ValidUtc(TimestampUtc)||!ValidOptionalUtc(StageEnteredUtc)||!ValidOptionalUtc(LastMeaningfulProgressUtc)
            ||!ValidOptionalUtc(ControllerHeartbeatUtc)||!ValidOptionalUtc(LastControlUtc)
            ||!ValidOptionalUtc(OperationStartedUtc)||!ValidOptionalUtc(LastMeasurableWorkUtc)
            ||!Bounded(MetricId,192)||!Bounded(Unit,64)||!Bounded(HealthState,160)||HealthState is null
            ||!Bounded(ModelId,160)||!Bounded(RevisionId,160)||!Bounded(ErrorCode,80)
            ||!ValidBackend(RequestedBackend)||!ValidBackend(ActualBackend)||ActualBackend=="auto"
            ||Health.ValueKind!=JsonValueKind.Object||Health.GetRawText().Length>8192
            ||WarningCodes?.Length>32||WarningCodes?.Any(code=>code is null||code.Length>80)==true
            ||Events?.Any(e=>!ValidEvent(e))==true||MetricSummaries?.Any(e=>!ValidEvent(e))==true)
            throw new EngineException("PROGRESS_PROTOCOL","Invalid measured progress/identity; legacy data was not reinterpreted as measured.");
    }
    private static bool Bounded(string? value,int maximum)=>value is null||value.Length<=maximum;
    private static bool ValidDuration(double value)=>double.IsFinite(value)&&value>=0&&value<TimeSpan.MaxValue.TotalSeconds;
    private static bool ValidBackend(string? backend)=>backend is null or "cpu" or "directml" or "cuda" or "auto";
    private static bool ValidUtc(string? value)=>value is {Length: >0 and <=64}&&DateTimeOffset.TryParse(value,CultureInfo.InvariantCulture,DateTimeStyles.None,out _);
    private static bool ValidOptionalUtc(string? value)=>value is null||ValidUtc(value);
    private static bool ValidCounters(double? completed,double? total)=>
        (completed is null||double.IsFinite(completed.Value)&&completed is >=0 and <=9007199254740992d)
        &&(total is null||double.IsFinite(total.Value)&&total is >0 and <=9007199254740992d)
        &&(completed is null||total is null||completed<=total);
    private static bool ValidEvent(ProcessingEvent? value)=>value is not null&&value.Sequence>=0
        &&ValidUtc(value.TimestampUtc)&&value.Stage is {Length: <=160}&&value.Activity is {Length: <=480}
        &&Bounded(value.Unit,64)&&Bounded(value.MetricId,192)&&ValidBackend(value.ActualBackend)&&value.ActualBackend!="auto"
        &&ValidCounters(value.CompletedUnits,value.TotalUnits);
}
public sealed class ProcessingProgressCursor
{
    public bool ReplayGapDetected {get;private set;}
    private string? _operation,_session;private long _sequence=-1;private bool _terminal;
    public bool Accept(ProcessingSnapshot value,string expectedOperation)
    {
        value.Validate(expectedOperation);
        if(_operation!=value.OperationId){_operation=value.OperationId;_session=value.WorkerSessionId;_sequence=-1;_terminal=false;}
        if(_session!=value.WorkerSessionId||value.Sequence<_sequence||_terminal&&value.StageStatus is not ("completed" or "failed" or "cancelled" or "canceled"))return false;
        ReplayGapDetected=value.OldestSequence>Math.Max(1,_sequence+1)||value.DetailsTruncated;
        _sequence=value.Sequence;_terminal|=value.StageStatus is "completed" or "failed" or "cancelled" or "canceled";return true;
    }
}
public static class ProgressDiagnostics
{
    // Whitelist excludes filenames, paths, exception text, runtime environments, ownership data and keys.
    public static string Summary(IEnumerable<ProcessingSnapshot> values)=>JsonSerializer.Serialize(values.TakeLast(64).Select(v=>new{
        v.EventSchemaVersion,v.JobId,v.AttemptId,v.OperationId,v.WorkerSessionId,v.Sequence,v.TimestampUtc,v.Stage,
        v.StageStatus,v.OperationKind,v.OperationStartedUtc,v.ModelId,v.RevisionId,v.RequestedBackend,v.ActualBackend,v.CompletedUnits,v.TotalUnits,v.Unit,
        v.HealthState,v.ControllerHeartbeatUtc,NativeHeartbeatUtc=v.Health.TryGetProperty("native_heartbeat_utc",out var beat)?beat.GetString():null,v.LastMeaningfulProgressUtc,v.LastMeasurableWorkUtc,v.WarningCodes,v.ErrorCode,
        Severity=v.ErrorCode is not null?"error":v.WarningCodes?.Length>0?"warning":"information"}),new JsonSerializerOptions{WriteIndented=true});
}
