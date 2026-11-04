using System.Text.Json;
using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

public sealed class RuntimeRepairService(string engineDirectory)
{
    public async Task<string> RepairAsync(string baseInterpreter, string managedRoot, string? wheelhouse, CancellationToken token)
    {
        var probe = await RuntimeDiscoveryService.RunBoundedAsync(baseInterpreter,
            ["-I", "-B", Path.Combine(engineDirectory, "runtime_probe.py"), "cpu"], TimeSpan.FromSeconds(30), token);
        using (var check = JsonDocument.Parse(probe))
            if (!check.RootElement.TryGetProperty("interpreter_compatible", out var valid) || !valid.GetBoolean())
                throw new EngineException("REPAIR_BASE_UNSUPPORTED", "Choose an approved base interpreter. Global Python will not be modified.");
        var arguments = new List<string> { "-I", "-B", Path.Combine(engineDirectory, "repair_runtime.py"), "--root", Path.GetFullPath(managedRoot), "--confirmed" };
        if (!string.IsNullOrWhiteSpace(wheelhouse)) { arguments.Add("--wheelhouse"); arguments.Add(Path.GetFullPath(wheelhouse)); }
        var value = await RuntimeDiscoveryService.RunBoundedAsync(baseInterpreter, arguments, TimeSpan.FromMinutes(40), token);
        using var result = JsonDocument.Parse(value);
        if (result.RootElement.GetProperty("state").GetString() != "verified")
            throw new EngineException("REPAIR_FAILED", "Replacement runtime did not validate. The previous runtime remains selected.");
        return result.RootElement.GetProperty("interpreter").GetString() ?? throw new EngineException("REPAIR_FAILED", "Replacement interpreter missing from receipt.");
    }
}
