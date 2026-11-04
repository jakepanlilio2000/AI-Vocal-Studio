using System.Text.Json;

namespace AIVocalStudio.Core;

public sealed record StudioPreset(int SchemaVersion, string PresetId, string Name, string Category, string ModelId,
    string RevisionId, string ManifestSha256, string CheckpointSha256, string AdapterId, string AdapterVersion,
    string Backend, int ThreadCount, JsonElement ModelSettings, string OutputFormat, string ExportPolicySha256, bool AllowCpuFallback,
    string QualityStatus, string[] Evidence, string CreatedUtc, string UpdatedUtc)
{
    [System.Text.Json.Serialization.JsonIgnore]
    public string Summary => $"{Name} · {Category} ({QualityStatus}) · {ModelId}/{RevisionId} · {Backend}";
}
public interface IStudioPresetStore
{
    Task<StudioPreset[]> ListAsync();
    Task<StudioPreset> SaveAsync(StudioPreset preset);
    Task<StudioPreset> ResolveAsync(string presetId);
    Task DeleteAsync(string presetId, bool confirmed);
}
public static class StudioPresetFormat
{
    public static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, UnmappedMemberHandling = System.Text.Json.Serialization.JsonUnmappedMemberHandling.Disallow };
    public static StudioPreset Read(string text)
    {
        if (System.Text.Encoding.UTF8.GetByteCount(text) > 16384) throw new EngineException("PRESET_FORMAT", "Preset metadata exceeds its limit.");
        var p = JsonSerializer.Deserialize<StudioPreset>(text, Json) ?? throw new EngineException("PRESET_FORMAT", "Preset is empty.");
        if (p.SchemaVersion != 1 || !Guid.TryParseExact(p.PresetId,"N",out _) || string.IsNullOrWhiteSpace(p.Name) || p.Name.Length>120)
            throw new EngineException("PRESET_FORMAT", "Unknown preset schema or invalid name/identity; metadata retained.");
        return p;
    }
    public static StudioPreset[] Defaults()
    {
        using var stream = typeof(StudioPresetFormat).Assembly.GetManifestResourceStream("studio-preset-defaults.json")!;
        return JsonSerializer.Deserialize<StudioPreset[]>(stream, Json)!;
    }
}
