using System.Text.Json;

namespace AIVocalStudio.Core;

// Additive v1 transport surface for milestone 2.1. Typed UI commands belong to 2.2.
public enum InferenceOperation
{
    HealthCheck, ListModels, ListDevices, LoadModel, UnloadModel,
    PrepareJob, CancelPendingJob, StartSeparation, CancelJob, GetJobStatus, GetResult, GetHardwareCapabilities
}

public interface IInferenceProtocolClient
{
    Task<JsonElement> RequestInferenceAsync(InferenceOperation operation, object parameters,
        CancellationToken cancellationToken = default);
}
