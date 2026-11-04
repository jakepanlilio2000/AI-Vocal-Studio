using System.Text.Json;

namespace AIVocalStudio.Core;

public sealed record ModelLifecycleInfo(int SchemaVersion, string ModelId, string RevisionId, bool Installed,
    long InstalledBytes, long? FreeStorageBytes, bool InUse, bool PendingTransfer, bool CanRemove,
    JsonElement[] ApprovedUpdates, string UpdateMessage, string Notice, string ReferenceProtection,
    long DurableReferenceCount = 0, JsonElement[]? DurableReferences = null, bool CorruptManagedSnapshot = false);
public sealed record ModelRemovalPlan(int SchemaVersion, string OperationId, string ConfirmationToken,
    string ModelId, string RevisionId, long Bytes, string ReferenceProtection, string Notice, bool CorruptManagedSnapshot = false);

public sealed record ModelStorageSummary(int SchemaVersion, string ModelDirectory, bool RootExists,
    int VerifiedRevisions, long VerifiedBytes, int CorruptRevisions, long CorruptBytes, int UnmeasuredRevisions,
    long? FreeStorageBytes, string Scope);

public interface IModelLifecycleService
{
    string? DiagnosticsDirectory => null;
    Task<ModelStorageSummary?> StorageSummaryAsync(string python, string directory) => Task.FromResult<ModelStorageSummary?>(null);
    Task<ModelLifecycleInfo> DescribeAsync(string python, string directory, ModelSelection identity);
    Task<ModelRemovalPlan> PlanRemovalAsync(string python, string directory, ModelSelection identity);
    Task<JsonElement> PrepareRelocationAsync(string python, string source, string destination);
    Task<JsonElement> RunAsync(string python, string kind, string? operationId, string? confirmation,
        IProgress<string>? progress, CancellationToken cancellationToken);
    Task<JsonElement> AcknowledgeRelocationAsync(string python, string operationId, string configuredRoot);
    Task<JsonElement> OperationDetailsAsync(string python, string operationId);
}
