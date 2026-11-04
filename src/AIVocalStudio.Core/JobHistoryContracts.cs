using System.Text.Json;

namespace AIVocalStudio.Core;

public sealed record HistoryEntry(string JobId, string DisplayName, string SourcePath, long SourceSize,
    string ModelId, string RevisionId, string RequestedBackend, string ExportFormat, string State,
    string CreatedUtc, string UpdatedUtc, string? AttemptId, string? ActualBackend, double? ElapsedSeconds,
    string? ErrorCode, string? ErrorMessage, string? OutputDirectory, int? StemCount,
    string? ValidationStatus, string? ValidationMessage, string? LastValidatedUtc, string? FallbackReason,
    string FileWarning = "", string? RuntimeProfileId = null, string Origin = "individual")
{
    public string Summary => $"{DisplayName} · {Origin} · {State} · {CreatedUtc}";
    public string IdentitySummary => $"{ModelId} / {RevisionId}";
    public string ProcessingSummary => $"{(ActualBackend is null ? "Backend not executed" : (State == "completed" ? "" : "Attempt backend: ") + ActualBackend.ToUpperInvariant())} · requested {RequestedBackend} · {ElapsedSeconds?.ToString("N1") ?? "—"} sec · {ExportFormat.ToUpperInvariant()} · {StemCount ?? 0} stems{(RuntimeProfileId is null ? "" : " · " + RuntimeProfileId)}";
    public string Warning => string.Join(" · ", new[] { FileWarning, ValidationStatus == "changed_or_missing" ? ValidationMessage : null, FallbackReason, ErrorMessage }.Where(x => !string.IsNullOrWhiteSpace(x)));
    public bool CanRetry => State is "pending" or "failed" or "canceled" or "interrupted";
    public bool CanForget => State is "completed" or "failed" or "canceled" or "interrupted";
    public bool HasResult => OutputDirectory is not null;
    public bool IsPending => State == "pending";
}
public sealed record HistoryPage(IReadOnlyList<HistoryEntry> Items, bool HasMore);
public interface IJobHistoryService
{
    Task<HistoryPage> QueryAsync(string search, string state, string backend, int offset);
    Task<JsonElement> OperateAsync(string python, string method, object parameters);
}
