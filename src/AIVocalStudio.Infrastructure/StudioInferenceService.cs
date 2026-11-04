using System.Diagnostics;
using System.Text.Json;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

/// <summary>Typed orchestration over protocol v2; no AI algorithm in the UI.</summary>
public sealed class StudioInferenceService(IInferenceProtocolClient protocol, Func<Task> abortWorker, ILogger logger) : IStudioInferenceService
{
    private static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    public async Task<string> GetHardwareCapabilitiesAsync()
    {
        var result = await protocol.RequestInferenceAsync(InferenceOperation.GetHardwareCapabilities, new { }).ConfigureAwait(false);
        var lines = new List<string> { $"CPU: {result.GetProperty("cpu_name").GetString()} · {result.GetProperty("logical_processors").GetInt32()} logical processors",
            $"System: {result.GetProperty("os_version").GetString()}" };
        if (result.GetProperty("ram_bytes").ValueKind == JsonValueKind.Number && result.GetProperty("ram_bytes").TryGetUInt64(out var ram)) lines.Add($"RAM: {ram / 1073741824.0:N1} GiB");
        foreach (var gpu in result.GetProperty("gpu_devices").EnumerateArray())
            lines.Add($"Graphics: {gpu.GetProperty("manufacturer").GetString()} · {gpu.GetProperty("name").GetString()} · driver {gpu.GetProperty("driver_version").GetString()} (dedicated memory not reliably reported)");
        foreach (var adapter in result.GetProperty("dxgi_adapters").EnumerateArray().Where(x => !x.GetProperty("software").GetBoolean()))
            lines.Add($"DXGI adapter {adapter.GetProperty("adapter_index").GetInt32()}: {adapter.GetProperty("name").GetString()} · dedicated {adapter.GetProperty("dedicated_video_memory_bytes").GetUInt64() / 1048576.0:N0} MiB · shared {adapter.GetProperty("shared_system_memory_bytes").GetUInt64() / 1073741824.0:N1} GiB (capacity, not free memory)");
        foreach (var row in result.GetProperty("compatibility").EnumerateArray())
            lines.Add($"{row.GetProperty("model_id").GetString()} / {row.GetProperty("device").GetString()}: {row.GetProperty("status").GetString()?.Replace('_', ' ')} · {row.GetProperty("tested_status").GetString()}");
        foreach (var issue in result.GetProperty("issues").EnumerateArray()) lines.Add(issue.GetString() ?? "");
        return string.Join(Environment.NewLine, lines);
    }

    private async Task<T> Call<T>(InferenceOperation method, object parameters)
    {
        var payload = await protocol.RequestInferenceAsync(method, parameters).ConfigureAwait(false);
        StemContractValidation.RejectDuplicateKeys(payload);
        try { return payload.Deserialize<T>(Json) ?? throw new EngineException("INVALID_RESULT", "The worker returned an empty result."); }
        catch (JsonException) { throw new EngineException("INVALID_RESULT", "The worker returned malformed result metadata."); }
    }

    public Task<StudioHealth> GetHealthAsync() => Call<StudioHealth>(InferenceOperation.HealthCheck, new { });
    public async Task<IReadOnlyList<StudioModel>> GetModelsAsync(string modelDirectory, bool forceVerify = false)
    {
        var models = new List<StudioModel>();
        int? cursor = 0;
        int? catalogVersion = null;
        while (cursor is not null)
        {
            var page = await Call<ModelList>(InferenceOperation.ListModels, new { model_directory = modelDirectory, cursor = cursor.Value, force_verify = forceVerify }).ConfigureAwait(false);
            if (page.SchemaVersion != 2 || page.CatalogVersion <= 0 || page.Models.Any(x => string.IsNullOrWhiteSpace(x.ModelId) || string.IsNullOrWhiteSpace(x.RevisionId)))
                throw new EngineException("CATALOG_INVALID", "The worker did not provide a supported catalog and exact revision identities.");
            for (var index = 0; index < page.Models.Length; index++)
                if (page.Models[index].OutputContract is null && StemContractValidation.IsLegacy(page.Models[index].ModelId, page.Models[index].RevisionId))
                    page.Models[index] = page.Models[index] with { OutputContract = StemContractValidation.Legacy() };
            if (page.Models.Any(x => !StemContractValidation.Valid(x.OutputContract) || x.OutputStems is null
                || !x.OutputStems.SequenceEqual(x.OutputContract!.Stems.Select(s => s.Id), StringComparer.Ordinal)))
                throw new EngineException("CATALOG_INVALID", "Catalog outputs do not match their versioned declarations.");
            if (catalogVersion is not null && catalogVersion != page.CatalogVersion)
                throw new EngineException("CATALOG_CHANGED", "Catalog changed while reading pages. Refresh again; selection was preserved.");
            catalogVersion = page.CatalogVersion;
            models.AddRange(page.Models);
            if (page.Models.Length > 5 || models.Count > 500 || page.NextCursor is not null &&
                (page.Models.Length == 0 || page.NextCursor != cursor + page.Models.Length))
                throw new EngineException("CATALOG_INVALID", "Invalid catalog pagination.");
            cursor = page.NextCursor;
        }
        if (models.Select(x => x.Identity).Distinct().Count() != models.Count)
            throw new EngineException("CATALOG_INVALID", "Duplicate model/revision identities.");
        return models;
    }
    public async Task<IReadOnlyList<StudioDevice>> GetDevicesAsync() =>
        (await Call<DeviceList>(InferenceOperation.ListDevices, new { }).ConfigureAwait(false)).Devices;

    public Task<StudioResult> SeparateAsync(string modelId, string modelDirectory, string inputPath,
        string outputDirectory, string device, IProgress<StudioProgress> progress, CancellationToken cancellationToken,
        AudioInputOptions? inputOptions = null, string? revisionId = null, string? durableJobId = null)
        => SeparateCoreAsync(modelId, modelDirectory, inputPath, outputDirectory, device, progress, cancellationToken, inputOptions, revisionId, durableJobId, null);

    public Task<StudioResult> SeparateClaimedAsync(string modelId, string modelDirectory, string inputPath,
        string outputDirectory, string device, IProgress<StudioProgress> progress, CancellationToken cancellationToken,
        AudioInputOptions? inputOptions = null, string? revisionId = null, string? durableJobId = null, string? batchClaimToken = null)
        => SeparateCoreAsync(modelId, modelDirectory, inputPath, outputDirectory, device, progress, cancellationToken, inputOptions, revisionId, durableJobId, batchClaimToken);

    private async Task<StudioResult> SeparateCoreAsync(string modelId, string modelDirectory, string inputPath,
        string outputDirectory, string device, IProgress<StudioProgress> progress, CancellationToken cancellationToken,
        AudioInputOptions? inputOptions = null, string? revisionId = null, string? durableJobId = null, string? batchClaimToken = null)
    {
        if (device is not ("cpu" or "auto" or "cuda" or "directml"))
            throw new EngineException("DEVICE_UNSUPPORTED", "Unknown device preference.");
        string? activeJob = null;
        var stableId = durableJobId ?? Guid.NewGuid().ToString("N");
        var options = inputOptions ?? new AudioInputOptions();
        var watch = Stopwatch.StartNew();
        Exception? processingFailure = null;
        try
        {
            cancellationToken.ThrowIfCancellationRequested();
            var prepared = await protocol.RequestInferenceAsync(InferenceOperation.PrepareJob,
                durableJobId is not null ? new { retry_job_id = stableId } : (object)new {
                    job_id = stableId, model_id = modelId, revision_id = revisionId, model_directory = modelDirectory,
                    input_path = inputPath, output_directory = outputDirectory, device,
                    stream_index = options.StreamIndex, allow_media_containers = options.AllowMediaContainers,
                    downmix_multichannel = options.DownmixMultichannel, ffprobe_path = options.FfprobePath,
                    output_format = options.OutputFormat, allow_cpu_fallback = options.AllowCpuFallback, thread_count = options.ThreadCount
                }, cancellationToken).ConfigureAwait(false);
            if (prepared.GetProperty("job_id").GetString() != stableId) throw new EngineException("JOB_IDENTITY", "Admission returned a different job identity.");
            cancellationToken.ThrowIfCancellationRequested();
            var load = await Call<JobReceipt>(InferenceOperation.LoadModel,
                new { batch_claim_token = batchClaimToken, durable_job_id = stableId, model_id = modelId, revision_id = revisionId, model_directory = modelDirectory, device, allow_cpu_fallback = options.AllowCpuFallback,
                    processing_settings = new { thread_count = options.ThreadCount } }).ConfigureAwait(false);
            activeJob = load.JobId;
            await WaitAsync(activeJob, watch, progress, cancellationToken).ConfigureAwait(false);
            cancellationToken.ThrowIfCancellationRequested();
            var legacy = load.OutputContract is null && StemContractValidation.IsLegacy(modelId, revisionId);
            var outputContract = legacy ? StemContractValidation.Legacy() : load.OutputContract;
            if (!StemContractValidation.Valid(outputContract)
                || legacy && (load.ModelId is not null && load.ModelId != modelId
                    || load.RevisionId is not null && load.RevisionId != StemContractValidation.LegacyRevision)
                || !legacy &&
                (load.ModelId != modelId || string.IsNullOrEmpty(load.RevisionId)
                 || revisionId is not null && load.RevisionId != revisionId || !StemContractValidation.IsHash(load.ManifestSha256)))
                throw new EngineException("INVALID_RESULT", "The load receipt did not declare the selected revision's outputs.");
            var job = await Call<JobReceipt>(InferenceOperation.StartSeparation,
                new { durable_job_id = stableId, durable_attempt_id = load.DurableAttemptId, model_id = modelId, revision_id = revisionId, input_path = inputPath, output_directory = outputDirectory,
                    stream_index = options.StreamIndex, allow_media_containers = options.AllowMediaContainers,
                    downmix_multichannel = options.DownmixMultichannel, ffprobe_path = options.FfprobePath,
                    output_format = options.OutputFormat }).ConfigureAwait(false);
            activeJob = job.JobId;
            await WaitAsync(activeJob, watch, progress, cancellationToken).ConfigureAwait(false);
            // get_result also rechecks published hashes. Completion is never inferred from file names.
            var result = await Call<StudioResult>(InferenceOperation.GetResult, new { job_id = activeJob }).ConfigureAwait(false);
            var cpuProvider = modelId == "open-unmix-umxhq" && load.RevisionId == "zenodo-3370489-v1" ? "PyTorchCPU" : "CPUExecutionProvider";
            var expectedProvider = result.EffectiveDevice switch { "cpu" => cpuProvider, "cuda" => "CUDAExecutionProvider", "directml" => "DmlExecutionProvider", _ => "" };
            if (result.ModelId != modelId || revisionId is not null && result.RevisionId != revisionId || string.IsNullOrEmpty(expectedProvider)
                || result.Providers?.Contains(expectedProvider) != true
                || (result.EffectiveDevice != "cpu" && !result.AccelerationVerified)
                || (result.EffectiveDevice == "cpu" && (result.Providers.Length != 1 || result.Providers[0] != cpuProvider))
                || (device == "cpu" && result.EffectiveDevice != "cpu")
                || (device is "cuda" or "directml" && result.EffectiveDevice != device && result.EffectiveDevice != "cpu")
                || (device is "cuda" or "directml" && result.EffectiveDevice == "cpu" && (!options.AllowCpuFallback || string.IsNullOrEmpty(result.FallbackReason)))
                || result.DurableJobId != stableId || result.DurableAttemptId != load.DurableAttemptId
                || result.JobId != activeJob
                || legacy && !StemContractValidation.IsLegacy(result.ModelId, result.RevisionId)
                || !legacy && result.OutputFormat != options.OutputFormat
                || !legacy && (result.RevisionId != load.RevisionId || result.ManifestSha256 != load.ManifestSha256))
                throw new EngineException("INVALID_RESULT", "The worker returned an unexpected model, device or stem collection.");
            StemContractValidation.ValidateResult(outputContract!, result, legacy);
            return result;
        }
        catch (OperationCanceledException cancelled) when (cancellationToken.IsCancellationRequested)
        {
            processingFailure = cancelled;
            if (activeJob is not null)
            {
                try
                {
                    await protocol.RequestInferenceAsync(InferenceOperation.CancelJob, new { job_id = activeJob }).ConfigureAwait(false);
                    var stopping = Stopwatch.StartNew();
                    while (true)
                    {
                        var status = await Call<JobStatus>(InferenceOperation.GetJobStatus, new { job_id = activeJob }).ConfigureAwait(false);
                        progress.Report(new(status.Stage,watch.Elapsed.TotalSeconds,status.Progress));
                        if (status.State is "completed" or "failed" or "cancelled") break;
                        if (stopping.Elapsed > TimeSpan.FromSeconds(10)) throw new TimeoutException("Cancellation deadline exceeded.");
                        await Task.Delay(100).ConfigureAwait(false);
                    }
                }
                catch (Exception ex)
                {
                    progress.Report(new("worker_disconnected",watch.Elapsed.TotalSeconds));
                    logger.Warning(ex, "Cancellation required stopping the worker");
                    try { await abortWorker().ConfigureAwait(false); }
                    catch (Exception abortError) { logger.Error(abortError, "Worker abort failed during cancellation; original cancellation retained"); }
                }
            }
            if (activeJob is null)
            {
                try { await protocol.RequestInferenceAsync(InferenceOperation.CancelPendingJob, new { job_id = stableId }).ConfigureAwait(false); }
                catch (Exception ex) { logger.Warning(ex, "Pending admission cancellation needs History reconciliation"); }
            }
            throw;
        }
        catch (Exception ex)
        {
            processingFailure = ex;
            throw;
        }
        finally
        {
            // This UI runs one job at a time and releases the native model between jobs.
            try { await protocol.RequestInferenceAsync(InferenceOperation.UnloadModel, new { }).ConfigureAwait(false); }
            catch (Exception ex)
            {
                logger.Warning(ex, "Model unload failed; stopping the worker");
                try { await abortWorker().ConfigureAwait(false); }
                catch (Exception abortError)
                {
                    logger.Error(abortError, "Worker abort also failed");
                    if (processingFailure is null)
                        throw new EngineException("CLEANUP_FAILED", "Processing finished, but the native worker could not be stopped. Reconnect before retrying; see local diagnostics.");
                }
            }
        }
    }

    private async Task WaitAsync(string jobId, Stopwatch watch, IProgress<StudioProgress> progress, CancellationToken token)
    {
        var cursor=new ProcessingProgressCursor();
        while (true)
        {
            token.ThrowIfCancellationRequested();
            JobStatus status;
            try{status=await Call<JobStatus>(InferenceOperation.GetJobStatus,new{job_id=jobId}).ConfigureAwait(false);}
            catch(EngineException){progress.Report(new("worker_disconnected",watch.Elapsed.TotalSeconds));throw;}
            if(status.Progress is null||cursor.Accept(status.Progress,jobId)){var detail=status.Progress;if(detail is not null&&cursor.ReplayGapDetected)detail=detail with{WarningCodes=(detail.WarningCodes??[]).Append("PROGRESS_REPLAY_GAP").Distinct().Take(8).ToArray()};progress.Report(new StudioProgress(status.Stage,watch.Elapsed.TotalSeconds,detail));}
            if (status.State == "completed") return;
            if (status.State == "cancelled") throw new OperationCanceledException("The worker cancelled processing.", token);
            if (status.State == "failed")
                throw new EngineException(status.Error?.Code ?? "INFERENCE_FAILED", status.Error?.Message ?? "Inference failed. Review local logs.");
            if (watch.Elapsed > TimeSpan.FromMinutes(126))
            {
                await abortWorker().ConfigureAwait(false);
                throw new EngineException("ENGINE_TIMEOUT", "Processing exceeded its time limit. Reconnect and retry.");
            }
            await Task.Delay(200, token).ConfigureAwait(false);
        }
    }

    private sealed record ModelList(StudioModel[] Models, int? NextCursor = null, int CatalogVersion = 0, int SchemaVersion = 0);
    private sealed record DeviceList(StudioDevice[] Devices);
    private sealed record JobReceipt(string JobId, string? ModelId = null, string? RevisionId = null,
        StemOutputContract? OutputContract = null, string? ManifestSha256 = null, string? DurableJobId = null, string? DurableAttemptId = null);
    private sealed record JobError(string Code, string Message);
    private sealed record JobStatus(string State, string Stage, JobError? Error, ProcessingSnapshot? Progress = null);
}
