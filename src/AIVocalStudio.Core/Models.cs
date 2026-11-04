namespace AIVocalStudio.Core;

public enum ModelFamily { BsRoFormer, MelBandRoFormer, MdxNet, Demucs, Vr, Ensemble }
public enum ProcessingDevice { Cpu, DirectMl, Cuda }
public enum CompatibilityStatus { Unverified, Validated, Unsupported, AvailableButUntested, Experimental, Unavailable }

public sealed record ModelAsset(string RelativePath, Uri Source, string Sha256, long SizeBytes, string Format);
public sealed record DeviceCompatibility(ProcessingDevice Device, CompatibilityStatus Status,
    string EnvironmentFingerprint, string ReportPath);
public sealed record ModelManifest(string Id, ModelFamily Family, string AdapterId, string AdapterVersion,
    IReadOnlyList<ModelAsset> Assets, IReadOnlyList<string> RuntimeRequirements,
    IReadOnlyList<string> OutputStems, int SampleRate, int? EstimatedRamMb, int? EstimatedVramMb,
    Uri LicenseUrl, string LicenseReviewId, bool RedistributionApproved,
    IReadOnlyList<DeviceCompatibility> Devices);

public sealed record DeviceDecision(string ModelId, ProcessingDevice Requested,
    ProcessingDevice Effective, bool Allowed, string? Reason);

public static class DevicePolicy
{
    public static DeviceDecision Resolve(ModelManifest model, ProcessingDevice requested,
        string environmentFingerprint, bool allowCpuFallback)
    {
        bool Validated(ProcessingDevice device) => model.Devices.Any(x => x.Device == device
            && x.Status == CompatibilityStatus.Validated && x.EnvironmentFingerprint == environmentFingerprint
            && !string.IsNullOrWhiteSpace(x.ReportPath));

        if (Validated(requested))
            return new(model.Id, requested, requested, true, null);

        const string reason = "This checkpoint/device combination has no validation evidence for this environment.";
        if (requested != ProcessingDevice.Cpu && allowCpuFallback && Validated(ProcessingDevice.Cpu))
            return new(model.Id, requested, ProcessingDevice.Cpu, true, reason + " The same model will use CPU.");

        return new(model.Id, requested, requested, false, reason);
    }
}
