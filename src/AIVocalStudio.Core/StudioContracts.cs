using System.Text.Json;

namespace AIVocalStudio.Core;

public sealed record StudioModel(string ModelId, string DisplayName, string Family, string LocalPath,
    string Availability, string Verification, string[] OutputStems, string[] SupportedDevices,
    string License, bool RedistributionApproved, string RevisionId = "", string InventoryState = "",
    string AvailabilityMessage = "", string Description = "", string SourceUrl = "", string LicenseUrl = "",
    string SourceAttribution = "", string CompatibilitySummary = "", string MemorySummary = "", string SettingsSummary = "",
    string RequiredAdapter = "", string LicenseSummary = "", bool IsDefault = false, bool InstallationApproved = false,
    string Filename = "", string Sha256 = "", long? SizeBytes = null, int[]? SampleRates = null,
    StemOutputContract? OutputContract = null, StudioModelAsset[]? Assets = null, string ManifestSha256 = "")
{
    public string DigestLabel => Assets is { Length: > 0 } ? "Complete-bundle SHA256" : "Checkpoint SHA256";
    public bool IsVerified => Availability == "installed" && (Verification is "sha256-verified" or "cached-sha256-verified")
        && (InventoryState.Length == 0 || InventoryState == "installed_verified");
    public string AvailabilitySummary => InventoryState.Length > 0 ? InventoryState.Replace('_', ' ') + " · " + AvailabilityMessage
        : IsVerified ? "Installed · SHA256 verified" : "Checkpoint missing or invalid — refresh and review its exact revision.";
    public ModelSelection Identity => new(ModelId, RevisionId);
    public string RevisionSummary => $"{ModelId} / {RevisionId}";
    public string StemSummary => OutputContract is null ? string.Join(" + ", OutputStems)
        : $"{OutputContract.OutputCount} stems · " + string.Join(" + ", OutputContract.Stems.Select(x => x.DisplayName));
    public string InventoryLabel => InventoryState.Replace('_', ' ');
    public string SampleRateSummary => SampleRates is { Length: > 0 } ? string.Join(", ", SampleRates.Select(x => $"{x:N0} Hz")) : "Unknown";
    public string AssetSummary => $"{(Family == "open_unmix" ? "4 reviewed checkpoints" : Filename)} · {(SizeBytes is null ? "size unknown" : $"{SizeBytes:N0} bytes")}";
}

public sealed record StudioModelAsset(string Stem, string Filename, string Sha256, long SizeBytes, string SourceUrl);

public sealed record ModelSelection(string ModelId, string RevisionId);

public interface IModelSelectionStore
{
    Task<ModelSelection?> LoadModelSelectionAsync();
    Task SaveModelSelectionAsync(ModelSelection selection);
}

public static class ModelCatalogPolicy
{
    public static StudioModel? Resolve(IEnumerable<StudioModel> models, ModelSelection? selected)
    {
        var snapshot = models.ToArray();
        if (selected is null) return snapshot.SingleOrDefault(x => x.IsDefault);
        return snapshot.SingleOrDefault(x => x.Identity == selected) ?? new StudioModel(selected.ModelId,
            "Selected revision unavailable", "unknown", "", "missing", "not-verified", [], [], "Unknown", false,
            selected.RevisionId, "missing", "The selected immutable revision is absent. Choose another revision explicitly; none was substituted.");
    }

    public static bool Matches(StudioModel model, string search, string architecture, string state)
    {
        var text = $"{model.DisplayName} {model.ModelId} {model.RevisionId} {model.Description} {model.SourceAttribution}";
        return (string.IsNullOrWhiteSpace(search) || text.Contains(search.Trim(), StringComparison.OrdinalIgnoreCase))
            && (architecture == "All architectures" || model.Family == architecture)
            && (state == "All states" || state == "Installed" && model.InventoryState is "installed_verified" or "installed_incompatible"
                || state == "Available" && model.InventoryState == "available_for_download"
                || state == "Unavailable" && model.InventoryState is "missing" or "corrupt" or "unsupported" or "unreviewed");
    }
}

public sealed record StudioDevice(string Id, bool Available, string? Reason)
{
    public string DisplayName => Id switch { "auto" => "Auto", "cpu" => "CPU", "cuda" => "NVIDIA CUDA · experimental",
        "directml" => "DirectML · experimental", _ => Id };
}

public sealed record StudioHealth(bool RuntimeReady, string[] Issues);
public sealed record StudioProgress(string Stage, double ElapsedSeconds, ProcessingSnapshot? Details = null);
public sealed record StudioStem(string Filename, string Path, string Sha256, long Frames, int Channels, int SampleRate, double DurationSeconds);
public sealed record StudioResult(string JobId, string ModelId, string EffectiveDevice, double ElapsedSeconds,
    string OutputDirectory, Dictionary<string, StudioStem> Stems, string[]? Providers = null,
    bool AccelerationVerified = false, string? FallbackReason = null, string? RevisionId = null,
    StemOutputContract? OutputContract = null, string? ManifestSha256 = null, StudioInput? Input = null, string? OutputFormat = null, string? DurableJobId = null, string? DurableAttemptId = null, JsonElement? RuntimeProfile = null, JsonElement? ExecutionIdentity = null,
    JsonElement? ProcessingSettings = null, int? IdentityMetadataVersion = null);

public interface IStudioInferenceService
{
    Task<string> GetHardwareCapabilitiesAsync();
    Task<StudioHealth> GetHealthAsync();
    Task<IReadOnlyList<StudioModel>> GetModelsAsync(string modelDirectory, bool forceVerify = false);
    Task<IReadOnlyList<StudioDevice>> GetDevicesAsync();
    Task<StudioResult> SeparateAsync(string modelId, string modelDirectory, string inputPath,
        string outputDirectory, string device, IProgress<StudioProgress> progress, CancellationToken cancellationToken,
        AudioInputOptions? inputOptions = null, string? revisionId = null, string? durableJobId = null);
}
