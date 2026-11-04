using System.Text.Json;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

public sealed class PythonWorkerClient(string pythonPath, string workerPath, ILogger logger, IReadOnlyDictionary<string,string>? environment = null) : IEngineClient, IInferenceProtocolClient, IMediaConfiguredEngineClient
{
    private ValidatedMediaTools? _mediaTools;
    private bool _mediaConfigured;
    public void ConfigureMediaTools(ValidatedMediaTools? configuration)
    {
        if (_session is not null) throw new InvalidOperationException("Configure media tools before connecting the worker.");
        _mediaTools = configuration; _mediaConfigured = true;
    }
    private readonly SemaphoreSlim _lifecycle = new(1);
    private WorkerSession? _session;
    private EngineCapabilities? _capabilities;
    private bool _disposed;

    public bool IsConnected => _session?.IsAlive == true;
    public int? WorkerProcessId => IsConnected ? _session?.ProcessId : null;

    public async Task<JsonElement> RequestInferenceAsync(InferenceOperation operation, object parameters,
        CancellationToken cancellationToken = default)
    {
        if (!Enum.IsDefined(operation)) throw new ArgumentOutOfRangeException(nameof(operation));
        ArgumentNullException.ThrowIfNull(parameters);
        await ConnectAsync(cancellationToken).ConfigureAwait(false);
        var session = _session ?? throw new EngineException("ENGINE_STOPPED", "The worker was stopped.");
        // Job operations acknowledge immediately; callers poll status and cancel by job ID.
        return await InvokeAsync(session, JsonNamingPolicy.SnakeCaseLower.ConvertName(operation.ToString()),
            parameters, TimeSpan.FromSeconds(operation == InferenceOperation.PrepareJob ? 120 : operation == InferenceOperation.GetHardwareCapabilities ? 45 : 15), cancellationToken).ConfigureAwait(false);
    }

    public Task<EngineCapabilities> ConnectAsync(CancellationToken cancellationToken = default)
        => ConnectCoreAsync(false, cancellationToken);

    public Task<EngineCapabilities> RestartAsync(CancellationToken cancellationToken = default)
        => ConnectCoreAsync(true, cancellationToken);

    private async Task<EngineCapabilities> ConnectCoreAsync(bool restart, CancellationToken token)
    {
        await _lifecycle.WaitAsync(token).ConfigureAwait(false);
        try
        {
            ObjectDisposedException.ThrowIf(_disposed, this);
            if (!restart && IsConnected && _capabilities is not null) return _capabilities;
            await StopCoreAsync().ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
            var workerEnvironment = environment is null ? new Dictionary<string,string>() : new Dictionary<string,string>(environment);
            if (_mediaConfigured) workerEnvironment["AVS_MEDIA_TOOLS_JSON"] = _mediaTools is null ? "{}" : JsonSerializer.Serialize(_mediaTools, WorkerSession.JsonOptions);
            var session = new WorkerSession(pythonPath, workerPath, logger, workerEnvironment);
            _session = session;
            try
            {
                var payload = await InvokeAsync(session, "hello", new { }, TimeSpan.FromSeconds(10), token).ConfigureAwait(false);
                _capabilities = payload.Deserialize<EngineCapabilities>(WorkerSession.JsonOptions)
                    ?? throw new EngineException("INVALID_HELLO", "Python returned no capabilities.");
                if (_capabilities.RuntimeContract is not { SchemaVersion: 1, InspectionProtocol: 2 }
                    || !_capabilities.Devices.Contains("cpu") || !_capabilities.Operations.Contains("inspect_audio"))
                    throw new EngineException("INVALID_HELLO", "A recognized runtime capability contract and CPU inspection capability are required.");
                return _capabilities;
            }
            catch { await StopCoreAsync().ConfigureAwait(false); throw; }
        }
        finally { _lifecycle.Release(); }
    }

    private static async Task<JsonElement> InvokeAsync(WorkerSession session, string method, object parameters,
        TimeSpan timeout, CancellationToken token = default)
    {
        var request = await session.SendAsync(method, parameters).ConfigureAwait(false);
        try { return await request.Completion.Task.WaitAsync(timeout, token).ConfigureAwait(false); }
        catch (Exception ex) when (ex is TimeoutException or OperationCanceledException)
        {
            session.Abort(new EngineException("ENGINE_TIMEOUT", "The worker did not respond within its time limit."));
            throw;
        }
        finally { session.Forget(request.Id); }
    }

    public async Task<InspectionResult> InspectAsync(string inputPath, string? ffprobePath,
        IProgress<EngineProgress>? progress, CancellationToken cancellationToken = default, bool allowMediaContainers = false)
    {
        await ConnectAsync(cancellationToken).ConfigureAwait(false);
        var session = _session ?? throw new EngineException("ENGINE_STOPPED", "The worker was stopped.");
        var request = await session.SendAsync("inspect_audio", new { input_path = inputPath, ffprobe_path = ffprobePath,
            allow_media_containers = allowMediaContainers }, progress).ConfigureAwait(false);
        try
        {
            var result = await request.Completion.Task.WaitAsync(TimeSpan.FromMinutes(10), cancellationToken).ConfigureAwait(false);
            return result.Deserialize<InspectionResult>(WorkerSession.JsonOptions)
                ?? throw new EngineException("INVALID_RESULT", "Python returned an invalid inspection result.");
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            try
            {
                await InvokeAsync(session, "cancel", new { job_id = request.Id }, TimeSpan.FromSeconds(2)).ConfigureAwait(false);
                try { await request.Completion.Task.WaitAsync(TimeSpan.FromSeconds(5)).ConfigureAwait(false); }
                catch (OperationCanceledException) { }
            }
            catch (Exception ex)
            {
                logger.Warning("Cancellation required worker termination: {Message}", ex.Message);
                session.Abort(new EngineException("CANCEL_TIMEOUT", "The cancelled worker was terminated. Reconnect to continue."));
            }
            throw new OperationCanceledException(cancellationToken);
        }
        catch (TimeoutException)
        {
            session.Abort(new EngineException("ENGINE_TIMEOUT", "Inspection exceeded ten minutes; the worker was stopped."));
            throw new EngineException("ENGINE_TIMEOUT", "Inspection exceeded ten minutes. Reconnect to retry.");
        }
        finally { session.Forget(request.Id); }
    }

    private async Task StopCoreAsync()
    {
        var session = _session;
        _session = null;
        _capabilities = null;
        if (session is null) return;
        try
        {
            if (session.IsAlive)
                await InvokeAsync(session, "shutdown", new { }, TimeSpan.FromSeconds(2)).ConfigureAwait(false);
        }
        catch (Exception ex) { logger.Debug("Graceful worker stop: {Message}", ex.Message); }
        await session.DisposeAsync().ConfigureAwait(false);
    }

    public async Task StopAsync()
    {
        await _lifecycle.WaitAsync().ConfigureAwait(false);
        try { await StopCoreAsync().ConfigureAwait(false); }
        finally { _lifecycle.Release(); }
    }

    public async ValueTask DisposeAsync()
    {
        await _lifecycle.WaitAsync().ConfigureAwait(false);
        try
        {
            if (_disposed) return;
            _disposed = true;
            await StopCoreAsync().ConfigureAwait(false);
        }
        finally { _lifecycle.Release(); }
    }
}
