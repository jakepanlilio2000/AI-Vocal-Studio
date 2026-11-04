namespace AIVocalStudio.Core;

public sealed record RuntimeCapabilityContract(int SchemaVersion, int PolicyVersion, int InspectionProtocol, bool ValidatedRuntime);
public sealed record EngineCapabilities(string EngineVersion, string PythonVersion,
    string[] Devices, bool InferenceAvailable, string[] Models, string[] Operations,
    RuntimeCapabilityContract? RuntimeContract = null);

public sealed record InspectionResult(string FileName, long SizeBytes, string Sha256,
    double? DurationSeconds, int? SampleRate, int? Channels, string? Codec, string? MetadataNote,
    AudioStreamInfo[]? AudioStreams = null);

public sealed record EngineProgress(string Stage, long CompletedBytes, long TotalBytes, double Fraction);

public sealed class EngineException(string code, string message) : Exception(message)
{
    public string Code { get; } = code;
}

public interface IEngineClient : IAsyncDisposable
{
    bool IsConnected { get; }
    Task<EngineCapabilities> ConnectAsync(CancellationToken cancellationToken = default);
    Task<EngineCapabilities> RestartAsync(CancellationToken cancellationToken = default);
    Task<InspectionResult> InspectAsync(string inputPath, string? ffprobePath,
        IProgress<EngineProgress>? progress, CancellationToken cancellationToken = default, bool allowMediaContainers = false);
    Task StopAsync();
}

public sealed record RuntimeSettings(string PythonPath, string? FfprobePath,
    string? ModelDirectory = null, string? OutputDirectory = null, string Device = "cpu", bool AllowCpuFallback = false,
    int ProcessingThreadCount = 4, string? LifecycleOperationId = null);

public interface ISettingsStore
{
    Task<RuntimeSettings?> LoadAsync();
    Task SaveAsync(RuntimeSettings settings);
}
