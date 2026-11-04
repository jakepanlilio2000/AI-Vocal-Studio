using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace AIVocalStudio.Core;

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed record StemDeclaration([property: JsonRequired] string Id, [property: JsonRequired] string DisplayName,
    [property: JsonRequired] int Channels, [property: JsonRequired] string ExportBasename);
[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed record StemAlignment([property: JsonRequired] string Reference, [property: JsonRequired] int StartFrame,
    [property: JsonRequired] int MaxFrameDelta);
[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed record StemOutputContract([property: JsonRequired] int SchemaVersion, [property: JsonRequired] int OutputCount,
    [property: JsonRequired] int SampleRate, [property: JsonRequired] StemAlignment Alignment,
    [property: JsonRequired] StemDeclaration[] Stems);
public sealed record NormalizedAudio(long Frames, int SampleRate);
public sealed record StudioInput(NormalizedAudio Normalized);

/// <summary>Validates a pinned declaration, independently of result-supplied metadata.</summary>
public static class StemContractValidation
{
    public const string LegacyModel = "uvr-mdx-net-inst-hq-3";
    public const string LegacyRevision = "uvr-hq3-20261031";
    private static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    public static StemOutputContract Legacy() => new(1, 2, 44100, new("normalized_input", 0, 1),
        [new("vocals", "Vocals", 2, "vocals"), new("instrumental", "Instrumental", 2, "instrumental")]);
    public static bool IsLegacy(string id, string? revision) => id == LegacyModel && (revision is null or LegacyRevision);
    public static bool IsHash(string? value) => value is not null && Regex.IsMatch(value, "\\A[0-9a-f]{64}\\z", RegexOptions.CultureInvariant);
    private static bool Identifier(string? value) => value is not null && Regex.IsMatch(value, "\\A[a-z][a-z0-9_]{0,31}\\z", RegexOptions.CultureInvariant);
    private static bool Basename(string? value) => Identifier(value) && !Regex.IsMatch(value!, "\\A(con|prn|aux|nul|com[1-9]|lpt[1-9])\\z", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    public static bool Valid(StemOutputContract? contract) => contract is
        { SchemaVersion: 1, OutputCount: >= 1 and <= 16, SampleRate: >= 8000 and <= 192000,
          Alignment: { Reference: "normalized_input", StartFrame: 0, MaxFrameDelta: >= 0 and <= 1 }, Stems: not null }
        && contract.Stems.Length == contract.OutputCount
        && contract.Stems.All(x => x is not null && Identifier(x.Id) && Basename(x.ExportBasename)
            && x.DisplayName is { Length: > 0 and <= 80 } && !string.IsNullOrWhiteSpace(x.DisplayName)
            && !x.DisplayName.Any(char.IsControl) && x.Channels is 1 or 2)
        && contract.Stems.Select(x => x.Id).Distinct(StringComparer.Ordinal).Count() == contract.OutputCount
        && contract.Stems.Select(x => x.ExportBasename).Distinct(StringComparer.OrdinalIgnoreCase).Count() == contract.OutputCount;

    public static bool Same(StemOutputContract? left, StemOutputContract? right) => Valid(left) && Valid(right)
        && JsonSerializer.Serialize(left, Json) == JsonSerializer.Serialize(right, Json);

    public static void ValidateResult(StemOutputContract expected, StudioResult result, bool legacyResultAllowed = false)
    {
        if (!Valid(expected) || result.Stems is null || result.Stems.Count != expected.OutputCount
            || !expected.Stems.Select(x => x.Id).ToHashSet(StringComparer.Ordinal).SetEquals(result.Stems.Keys)
            || result.OutputContract is not null && !Same(expected, result.OutputContract)
            || !legacyResultAllowed && (result.OutputContract is null || result.Input?.Normalized is null || !IsHash(result.ManifestSha256)))
            throw Invalid();
        var reference = result.Input?.Normalized;
        var frames = reference?.Frames ?? result.Stems.Values.FirstOrDefault()?.Frames ?? 0;
        if (frames <= 0 || reference is not null && reference.SampleRate != expected.SampleRate
            || string.IsNullOrWhiteSpace(result.OutputDirectory) || !Path.IsPathFullyQualified(result.OutputDirectory)) throw Invalid();
        var lengths = new List<long>();
        var paths = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var format = result.OutputFormat ?? (legacyResultAllowed ? (Path.GetExtension(result.Stems.Values.FirstOrDefault()?.Filename) ?? "").TrimStart('.') : "");
        foreach (var declaration in expected.Stems)
        {
            var stem = result.Stems[declaration.Id];
            if (stem is null) throw Invalid();
            if (format is not ("wav" or "flac" or "mp3") || stem.Filename != declaration.ExportBasename + "." + format
                || stem.Channels != declaration.Channels || stem.SampleRate != expected.SampleRate || stem.Frames <= 0
                || Math.Abs((decimal)stem.Frames - frames) > expected.Alignment.MaxFrameDelta
                || !double.IsFinite(stem.DurationSeconds) || Math.Abs(stem.DurationSeconds - (double)stem.Frames / stem.SampleRate) > 1e-9
                || !IsHash(stem.Sha256) || string.IsNullOrWhiteSpace(stem.Path) || !Path.IsPathFullyQualified(stem.Path)) throw Invalid();
            try
            {
                var path = Path.GetFullPath(stem.Path);
                if (!string.Equals(path, Path.GetFullPath(Path.Combine(result.OutputDirectory, stem.Filename)), StringComparison.OrdinalIgnoreCase)
                    || !paths.Add(path)) throw Invalid();
            }
            catch (Exception ex) when (ex is ArgumentException or NotSupportedException or PathTooLongException) { throw Invalid(); }
            lengths.Add(stem.Frames);
        }
        if (lengths.Max() - lengths.Min() > expected.Alignment.MaxFrameDelta) throw Invalid();
    }

    public static void RejectDuplicateKeys(JsonElement element)
    {
        if (element.ValueKind == JsonValueKind.Object)
        {
            var keys = new HashSet<string>(StringComparer.Ordinal);
            foreach (var property in element.EnumerateObject())
            {
                if (!keys.Add(property.Name)) throw Invalid();
                RejectDuplicateKeys(property.Value);
            }
        }
        else if (element.ValueKind == JsonValueKind.Array)
            foreach (var item in element.EnumerateArray()) RejectDuplicateKeys(item);
    }
    private static EngineException Invalid() => new("INVALID_RESULT", "The worker result does not match the pinned model output contract.");
}
