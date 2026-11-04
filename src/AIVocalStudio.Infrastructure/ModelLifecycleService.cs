using System.Diagnostics;
using System.Text.Json;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

public sealed class ModelLifecycleService(ILogger logger, string? workerPath = null, string? stateRoot = null, string? databasePath = null) : IModelLifecycleService
{
    public string? DiagnosticsDirectory => stateRoot ?? Environment.GetEnvironmentVariable("AVS_STATE_DIRECTORY")
        ?? (databasePath is null ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"AIVocalStudio","Recovery") : Path.Combine(Path.GetDirectoryName(Path.GetFullPath(databasePath))!,"Recovery"));
    private string Worker => workerPath ?? Path.Combine(AppContext.BaseDirectory, "engine", "lifecycle_worker.py");
    private WorkerSession Open(string python) => new(python, Worker, logger,
        stateRoot is null && databasePath is null ? null : new Dictionary<string, string>
        {
            ["AVS_STATE_DIRECTORY"] = stateRoot ?? Environment.GetEnvironmentVariable("AVS_STATE_DIRECTORY") ?? Path.Combine(Path.GetDirectoryName(Path.GetFullPath(databasePath!))!,"Recovery"),
            ["AVS_DATABASE_PATH"] = databasePath ?? Path.Combine(stateRoot!, "studio.db")
        });
    private static async Task<JsonElement> Call(WorkerSession session, string method, object parameters)
    {
        var pending = await session.SendAsync(method, parameters);
        try { return await pending.Completion.Task.WaitAsync(TimeSpan.FromSeconds(60)); }
        finally { session.Forget(pending.Id); }
    }
    private async Task<JsonElement> Single(string python, string method, object parameters)
    {
        await using var session = Open(python);
        var hello = await Call(session, "hello", new { });
        if (hello.GetProperty("lifecycle_schema_version").GetInt32() != 1) throw new EngineException("LIFECYCLE_PROTOCOL", "Unsupported lifecycle schema.");
        var result = await Call(session, method, parameters);
        await Call(session, "shutdown", new { });
        return result;
    }
    public async Task<ModelLifecycleInfo> DescribeAsync(string python, string directory, ModelSelection identity) =>
        (await Single(python, "describe", new { model_directory = directory, model_id = identity.ModelId, revision_id = identity.RevisionId })).Deserialize<ModelLifecycleInfo>(WorkerSession.JsonOptions)
        ?? throw new EngineException("LIFECYCLE_PROTOCOL", "Missing lifecycle inventory.");
    public async Task<ModelStorageSummary?> StorageSummaryAsync(string python, string directory) =>
        (await Single(python,"storage_summary",new { model_directory=directory })).Deserialize<ModelStorageSummary>(WorkerSession.JsonOptions)
        ?? throw new EngineException("LIFECYCLE_PROTOCOL","Missing managed storage measurement.");
    public async Task<ModelRemovalPlan> PlanRemovalAsync(string python, string directory, ModelSelection identity) =>
        (await Single(python, "plan_removal", new { model_directory = directory, model_id = identity.ModelId, revision_id = identity.RevisionId })).Deserialize<ModelRemovalPlan>(WorkerSession.JsonOptions)
        ?? throw new EngineException("LIFECYCLE_PROTOCOL", "Missing removal plan.");
    public Task<JsonElement> PrepareRelocationAsync(string python, string source, string destination) => Single(python, "prepare_relocation", new { source_root = source, destination_root = destination });
    public Task<JsonElement> AcknowledgeRelocationAsync(string python, string operationId, string configuredRoot) => Single(python, "acknowledge_relocation", new { operation_id = operationId, configured_root = configuredRoot });
    public Task<JsonElement> OperationDetailsAsync(string python, string operationId) => Single(python, "operation_details", new { operation_id = operationId });

    public async Task<JsonElement> RunAsync(string python, string kind, string? operationId, string? confirmation,
        IProgress<string>? progress, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        await using var session = Open(python);
        await Call(session, "hello", new { });
        var job = await Call(session, "start_operation", new { kind, operation_id = operationId, confirmation_token = confirmation, confirmed = kind == "remove" });
        var id = job.GetProperty("job_id").GetString();
        var timer = Stopwatch.StartNew();bool cancelSent = false;
        while (timer.Elapsed < TimeSpan.FromHours(2))
        {
            if (cancellationToken.IsCancellationRequested && !cancelSent)
            {
                var cancel = await Call(session, "cancel_operation", new { job_id = id });
                cancelSent = true;
                if (!cancel.GetProperty("accepted").GetBoolean()) progress?.Report("Finishing the already-confirmed removal commit…");
            }
            var status = await Call(session, "get_status", new { job_id = id });
            var state = status.GetProperty("state").GetString();
            var step = status.GetProperty("progress");
            progress?.Report($"{step.GetProperty("stage").GetString()} · {step.GetProperty("bytes").GetInt64():N0} / {step.GetProperty("total_bytes").GetInt64():N0} bytes");
            if (state == "completed") { await Call(session, "shutdown", new { }); return status.GetProperty("result").Clone(); }
            if (state == "cancelled") throw new OperationCanceledException("Owned operation paused; source and prior runtime are preserved.", cancellationToken);
            if (state == "failed")
            {
                var error = status.GetProperty("error");
                throw new EngineException(error.GetProperty("code").GetString() ?? "LIFECYCLE_FAILED", error.GetProperty("message").GetString() ?? "Lifecycle operation failed.");
            }
            await Task.Delay(150, CancellationToken.None);
        }
        throw new EngineException("LIFECYCLE_TIMEOUT", "Operation control deadline exceeded. Its signed journal remains available for deliberate retry.");
    }
}
