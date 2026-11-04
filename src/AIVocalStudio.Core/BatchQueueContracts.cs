using System.Text.Json;

namespace AIVocalStudio.Core;

public sealed record BatchConfiguration(int SchemaVersion, string PythonPath, RuntimeValidation RuntimeProfile,
    string ModelDirectory, ValidatedMediaTools MediaTools, string NamingPolicy,
    Dictionary<string,RuntimeValidation>? OptionalRuntimeProfiles = null);
public sealed record BatchImportSettings(string ModelId, string RevisionId, string OutputDirectory,
    string Device, AudioInputOptions Options);
public sealed record BatchImportIssue(string Path, string Code, string Message);
public sealed record BatchImportResult(int Accepted, int Duplicates, IReadOnlyList<BatchImportIssue> Issues);
public sealed record BatchQueueEntry(string JobId, string BatchId, long Position, string DisplayName,
    string SourcePath, string ModelId, string RevisionId, string RequestedBackend, string ExportFormat,
    string State, string? BlockedCode, string? BlockedMessage, string? AttemptId, string? ActualBackend,
    string? Stage, double? ElapsedSeconds, string? LastMeaningfulUtc, string? ErrorCode, string? ErrorMessage,
    string? OutputDirectory, string? ClaimedUtc, string? CurrentAttempt, double? MeasuredUnits,
    double? TotalUnits, string? UnitName, string CreatedUtc, string Diagnosis)
{
    [System.Text.Json.Serialization.JsonIgnore] public ProcessingSnapshot? LiveProgress {get;set;}
    public string DetailedProgress => LiveProgress is { } p?$"{p.Stage} · {p.UnitSummary} · {p.EtaSummary} · {p.HealthState} · attempt {p.AttemptId}":ActivitySummary;
    public string ModelSummary => ModelId + " / " + RevisionId;
    public string BackendSummary => ActualBackend is null ? "Requested " + RequestedBackend : ActualBackend + (State=="completed" ? "" : " (attempt)");
    public string ActivitySummary => MeasuredUnits is >=0 && TotalUnits is >0
        ? $"{Stage} · {MeasuredUnits:N0}/{TotalUnits:N0} {UnitName}"
        : (Stage ?? State) + (ElapsedSeconds is null ? "" : $" · {ElapsedSeconds:N1} sec");
    public bool CanConfigure => State is "pending" or "blocked" && CurrentAttempt is null && ClaimedUtc is null;
    public bool CanRetry => State is "failed" or "canceled" or "interrupted";
    public bool CanRemove => State is "pending" or "blocked" && ClaimedUtc is null;
    public bool HasOutput => OutputDirectory is not null;
}
public sealed record BatchControl(string Intent, string? OwnerJson, string UpdatedUtc);
public sealed record BatchQueuePage(int SchemaVersion, BatchQueueEntry[] Items, bool HasMore, int Offset,
    Dictionary<string,int> Counts, int Total, BatchControl Control);
public sealed record BatchActivity(string? JobId, string Stage, double? ElapsedSeconds, string Message, ProcessingSnapshot? Progress = null, string? SourceName=null);

public interface IBatchQueueService : IAsyncDisposable
{
    event EventHandler<BatchActivity>? Activity;
    bool IsRunning { get; }
    Task<BatchQueuePage> QueryAsync(string search, string state, int offset);
    Task<BatchImportResult> ImportAsync(IEnumerable<string> paths, BatchImportSettings settings,
        BatchConfiguration configuration, CancellationToken token);
    Task EditAsync(IEnumerable<string> jobIds, string action, string? direction = null);
    Task EditPendingAsync(string action);
    Task ApplyAsync(IEnumerable<string> jobIds, BatchImportSettings settings, BatchConfiguration configuration);
    Task<JsonElement> DetailsAsync(string jobId);
    Task RecoverAsync();
    Task StartAsync();
    Task SetIntentAsync(string intent);
    Task CancelCurrentAsync();
}
