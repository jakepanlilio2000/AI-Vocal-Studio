using System.Text.Json;

namespace AIVocalStudio.Core;

public sealed record PythonCandidate(string Path, string Origin);
public sealed record RuntimeValidation(int SchemaVersion, string? ProfileId, string? Backend, bool RuntimeReady,
    string? PythonVersion, int ArchitectureBits, string? EnvironmentType, string? Interpreter,
    string? BaseInterpreter, Dictionary<string, string?>? Packages, string[]? Issues, string[]? Providers,
    bool NativeImportsChecked, bool ModelExecutionVerified, bool InterpreterCompatible = false);
public sealed record RuntimeCandidateResult(PythonCandidate Candidate, RuntimeValidation Validation);
public sealed record RuntimeDiscoveryResult(int SchemaVersion, RuntimeCandidateResult? Selected,
    IReadOnlyList<RuntimeCandidateResult> Candidates, string? FfmpegPath, string? FfprobePath, string MediaStatus);

public interface IRuntimeDiscoveryService
{
    Task<RuntimeDiscoveryResult> DetectAsync(string? preferred, CancellationToken cancellationToken = default);
    string DiagnosticsPath { get; }
}
