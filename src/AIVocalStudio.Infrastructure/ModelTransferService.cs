using System.Diagnostics;
using System.Text.Json;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

/// <summary>Separate network process; never sends downloads to the inference controller.</summary>
public sealed class ModelTransferService(ILogger logger, string? workerPath = null) : IModelTransferService
{
    private string WorkerPath => workerPath ?? Path.Combine(AppContext.BaseDirectory, "engine", "transfer_worker.py");

    private static async Task<JsonElement> Call(WorkerSession session, string method, object parameters)
    {
        var request = await session.SendAsync(method, parameters).ConfigureAwait(false);
        try { return await request.Completion.Task.WaitAsync(TimeSpan.FromSeconds(10)).ConfigureAwait(false); }
        catch (TimeoutException)
        {
            session.Abort(new EngineException("TRANSFER_TIMEOUT", "Transfer worker stopped responding. Retry validates the owned partial."));
            throw;
        }
        finally { session.Forget(request.Id); }
    }

    private static object Parameters(string directory, ModelSelection identity) => new { model_directory = directory, model_id = identity.ModelId, revision_id = identity.RevisionId };

    public async Task<ModelTransferStatus?> ReadSavedAsync(string pythonPath, string modelDirectory, ModelSelection identity)
    {
        await using var session = new WorkerSession(pythonPath, WorkerPath, logger);
        var response = await Call(session, "inspect_transfer", Parameters(modelDirectory, identity)).ConfigureAwait(false);
        if (response.TryGetProperty("transfer", out var absent) && absent.ValueKind == JsonValueKind.Null)
        {
            await Call(session, "shutdown", new { }).ConfigureAwait(false);
            return null;
        }
        var status = response.Deserialize<ModelTransferStatus>(WorkerSession.JsonOptions)
            ?? throw new EngineException("TRANSFER_PROTOCOL", "Invalid stored transfer status.");
        status.Validate(identity);
        await Call(session, "shutdown", new { }).ConfigureAwait(false);
        return status;
    }

    public async Task<ModelTransferStatus> DownloadAsync(string pythonPath, string modelDirectory, ModelSelection identity,
        IProgress<ModelTransferStatus> progress, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        await using var session = new WorkerSession(pythonPath, WorkerPath, logger);
        var hello = await Call(session, "hello", new { }).ConfigureAwait(false);
        if (hello.GetProperty("event_schema_version").GetInt32() != 1)
            throw new EngineException("TRANSFER_PROTOCOL", "Unsupported transfer progress schema.");
        var receipt = await Call(session, "start_download", Parameters(modelDirectory, identity)).ConfigureAwait(false);
        var transferId = receipt.GetProperty("transfer_id").GetString();
        Stopwatch? cancelDeadline = null;
        var deadline = Stopwatch.StartNew();
        long previousSequence = -1;
        while (true)
        {
            if (cancellationToken.IsCancellationRequested && cancelDeadline is null)
            {
                await Call(session, "cancel_transfer", new { transfer_id = transferId }).ConfigureAwait(false);
                cancelDeadline = Stopwatch.StartNew();
            }
            if (cancelDeadline?.Elapsed > TimeSpan.FromSeconds(10) || deadline.Elapsed > TimeSpan.FromHours(2))
                throw new EngineException("TRANSFER_INTERRUPTED", "Transfer control deadline exceeded; worker stopped. Retry validates the partial before resuming.");
            var response = await Call(session, "get_transfer_status", new { transfer_id = transferId }).ConfigureAwait(false);
            var status = response.Deserialize<ModelTransferStatus>(WorkerSession.JsonOptions)
                ?? throw new EngineException("TRANSFER_PROTOCOL", "Missing transfer status.");
            status.Validate(identity);
            if (status.TransferId != transferId || status.Sequence < previousSequence)
                throw new EngineException("TRANSFER_PROTOCOL", "Stale or unrelated transfer status.");
            previousSequence = status.Sequence;
            progress.Report(status);
            // Retry/backoff uses interrupted as a meaningful nonterminal stage;
            // worker advertises running separately until its thread actually ends.
            var running = response.TryGetProperty("running", out var active) && active.GetBoolean();
            if (status.IsTerminal && !running)
            {
                await Call(session, "shutdown", new { }).ConfigureAwait(false);
                return status;
            }
            await Task.Delay(200).ConfigureAwait(false);
        }
    }
}
