using AIVocalStudio.Core;

namespace AIVocalStudio.Desktop.ViewModels;

public enum StudioSection { Dashboard, VocalRemover, MultiStemStudio, BatchProcessing, ModelManager, ProcessingHistory, Settings }

public sealed record StudioDestination(StudioSection Section, string Label, string Glyph, string Description);
public sealed record OutputItem(string Name, string Path, string Details, string Sha256);
public sealed record SessionResult(DateTimeOffset Created, string FileName, string InputPath, string ModelName, string OutputDirectory, StudioResult Result)
{
    public string Summary => $"{Created:HH:mm} · {FileName} · {ModelName} · {Result.EffectiveDevice.ToUpperInvariant()}";
}
