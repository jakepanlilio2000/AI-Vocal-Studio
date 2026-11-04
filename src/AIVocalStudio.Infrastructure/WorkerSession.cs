using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Numerics;
using System.Globalization;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

internal sealed class WorkerSession : IAsyncDisposable
{
    internal static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = false
    };

    internal sealed record Pending(string Id, TaskCompletionSource<JsonElement> Completion,
        IProgress<EngineProgress>? Progress);

    private readonly Process _process;
    private readonly ILogger _log;
    private readonly SemaphoreSlim _writeGate = new(1);
    private readonly ConcurrentDictionary<string, Pending> _pending = new();
    private readonly Task _stdoutTask;
    private readonly Task _stderrTask;
    private int _failed;
    private int _disposed;
    private BigInteger _requestSequence;

    public bool IsAlive => Volatile.Read(ref _failed) == 0 && !_process.HasExited;
    public int ProcessId => _process.Id;

    public WorkerSession(string pythonPath, string workerPath, ILogger log, IReadOnlyDictionary<string, string>? environment = null)
    {
        _log = log;
        if (!Path.IsPathFullyQualified(pythonPath) || !File.Exists(pythonPath))
            throw new EngineException("PYTHON_NOT_FOUND", "Detect or select an existing compatible Python executable, then connect.");
        if (!Path.IsPathFullyQualified(workerPath) || !File.Exists(workerPath))
            throw new EngineException("WORKER_NOT_FOUND", "The bundled Python worker is missing. Rebuild or repair the application.");
        var start = new ProcessStartInfo(pythonPath)
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false),
            StandardOutputEncoding = new UTF8Encoding(false, true),
            StandardErrorEncoding = new UTF8Encoding(false, true),
            WorkingDirectory = Path.GetDirectoryName(workerPath)!
        };
        start.ArgumentList.Add("-I");
        start.ArgumentList.Add("-u");
        start.ArgumentList.Add(workerPath);
        if (environment is not null)
            foreach (var entry in environment) start.Environment[entry.Key] = entry.Value;
        _process = new Process { StartInfo = start };
        try
        {
            if (!_process.Start()) throw new EngineException("START_FAILED", "Python could not be started.");
        }
        catch { _process.Dispose(); throw; }
        _log.Information("Worker started with PID {ProcessId}", _process.Id);
        _stdoutTask = ReadOutputAsync();
        _stderrTask = ReadErrorsAsync();
    }

    public async Task<Pending> SendAsync(string method, object parameters, IProgress<EngineProgress>? progress = null)
    {
        if (!IsAlive) throw new EngineException("ENGINE_EXITED", "The worker stopped. Connect or restart to recover.");
        await _writeGate.WaitAsync().ConfigureAwait(false);
        Pending? pending = null;
        try
        {
            // Assign under the same gate as the write: concurrent callers cannot
            // reorder IDs. BigInteger avoids a finite counter-overflow quota.
            var id = (++_requestSequence).ToString(CultureInfo.InvariantCulture);
            var line = JsonSerializer.Serialize(new { protocol_version = 2, id, method, @params = parameters }, JsonOptions);
            if (Encoding.UTF8.GetByteCount(line) + 1 > 65536)
                throw new EngineException("REQUEST_TOO_LARGE", "The request exceeds the protocol size limit.");
            pending = new Pending(id, new(TaskCreationOptions.RunContinuationsAsynchronously), progress);
            _pending[id] = pending;
            // A short pipe write must not stall the UI or hold the gate indefinitely.
            await _process.StandardInput.WriteLineAsync(line).WaitAsync(TimeSpan.FromSeconds(3)).ConfigureAwait(false);
            await _process.StandardInput.FlushAsync().WaitAsync(TimeSpan.FromSeconds(3)).ConfigureAwait(false);
        }
        catch (Exception ex) when (pending is not null)
        {
            Abort(new EngineException("WRITE_FAILED", $"Cannot communicate with Python: {ex.Message}"));
        }
        finally { _writeGate.Release(); }
        return pending ?? throw new EngineException("WRITE_FAILED", "The request could not be sent.");
    }

    public void Forget(string id) => _pending.TryRemove(id, out _);

    private async Task ReadOutputAsync()
    {
        var line = new StringBuilder();
        var buffer = new char[4096];
        try
        {
            while (true)
            {
                var count = await _process.StandardOutput.ReadAsync(buffer.AsMemory()).ConfigureAwait(false);
                if (count == 0) break;
                for (var i = 0; i < count; i++)
                {
                    if (buffer[i] == '\n')
                    {
                        if (Encoding.UTF8.GetByteCount(line.ToString()) + 1 > 65536)
                            throw new InvalidDataException("Worker response exceeds byte limit.");
                        Dispatch(line.ToString());
                        line.Clear();
                    }
                    else
                    {
                        line.Append(buffer[i]);
                        if (line.Length >= 65536) throw new InvalidDataException("Worker response exceeds line limit.");
                    }
                }
            }
            if (line.Length != 0) throw new InvalidDataException("Worker exited with an incomplete response.");
            Abort(new EngineException("ENGINE_EXITED", "Python stopped. Run Detect Again in Settings to select a verified runtime, then reconnect. See runtime diagnostics."));
        }
        catch (Exception ex)
        {
            Abort(ex is EngineException ? ex : new EngineException("PROTOCOL_ERROR", $"Worker communication failed: {ex.Message}"));
        }
    }

    private void Dispatch(string line)
    {
        using var doc = JsonDocument.Parse(line);
        var root = doc.RootElement;
        if (root.GetProperty("protocol_version").GetInt32() != 2)
            throw new InvalidDataException("Protocol version mismatch.");
        var id = root.GetProperty("id").GetString() ?? throw new InvalidDataException("Missing response ID.");
        var type = root.GetProperty("type").GetString();
        var payload = root.GetProperty("payload");
        if (payload.ValueKind != JsonValueKind.Object) throw new InvalidDataException("Payload must be an object.");
        if (!_pending.TryGetValue(id, out var pending)) throw new InvalidDataException("Unknown response ID.");
        switch (type)
        {
            case "progress":
                var value = payload.Deserialize<EngineProgress>(JsonOptions) ?? throw new InvalidDataException("Invalid progress.");
                if (!double.IsFinite(value.Fraction) || value.Fraction is < 0 or > 1 || value.CompletedBytes < 0 || value.TotalBytes < 0)
                    throw new InvalidDataException("Invalid progress values.");
                pending.Progress?.Report(value);
                break;
            case "result":
                _pending.TryRemove(id, out _);
                pending.Completion.TrySetResult(payload.Clone());
                break;
            case "error":
                _pending.TryRemove(id, out _);
                pending.Completion.TrySetException(new EngineException(payload.GetProperty("code").GetString()!,
                    payload.GetProperty("message").GetString()!));
                break;
            case "cancelled":
                _pending.TryRemove(id, out _);
                pending.Completion.TrySetCanceled();
                break;
            default: throw new InvalidDataException("Unknown response type.");
        }
    }

    private async Task ReadErrorsAsync()
    {
        try
        {
            // Bounded chunks prevent accidental dependency output from allocating unbounded lines.
            var buffer = new char[4096];
            int count;
            while ((count = await _process.StandardError.ReadAsync(buffer.AsMemory()).ConfigureAwait(false)) > 0)
                _log.Information("Python diagnostic: {Diagnostic}", new string(buffer, 0, count));
        }
        catch (Exception ex) { _log.Debug("Python stderr closed: {Message}", ex.Message); }
    }

    public void Abort(Exception reason)
    {
        if (Interlocked.Exchange(ref _failed, 1) != 0) return;
        foreach (var entry in _pending)
            if (_pending.TryRemove(entry.Key, out var pending)) pending.Completion.TrySetException(reason);
        try { if (!_process.HasExited) _process.Kill(entireProcessTree: true); }
        catch (InvalidOperationException) { }
        catch (System.ComponentModel.Win32Exception ex) { _log.Warning("Worker termination failed: {Message}", ex.Message); }
        _log.Information("Worker session ended: {Message}", reason.Message);
    }

    public async ValueTask DisposeAsync()
    {
        if (Interlocked.Exchange(ref _disposed, 1) != 0) return;
        Abort(new EngineException("ENGINE_STOPPED", "The worker session was stopped."));
        try
        {
            await Task.WhenAll(_stdoutTask, _stderrTask, _process.WaitForExitAsync())
                .WaitAsync(TimeSpan.FromSeconds(5)).ConfigureAwait(false);
        }
        catch (TimeoutException) { _log.Warning("Worker shutdown exceeded five seconds."); }
        _process.Dispose();
    }
}
