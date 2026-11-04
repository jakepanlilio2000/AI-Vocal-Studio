using System.Text.Json;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

/// <summary>Versioned metadata in existing settings; model/result reference admission reuses the history worker's gates.</summary>
public sealed class MixerProjectStore(string database, Func<string> metadataPython, ILogger logger, string? engineDirectory = null) : IMixerProjectStore
{
    private const string Prefix = "mixer.project.";
    public Task<MixerProjectSummary[]> ListAsync() => Task.Run(() =>
    {
        using var connection = new StudioDatabase(database).Open();using var query = connection.CreateCommand();
        query.CommandText = "SELECT value FROM settings WHERE key LIKE 'mixer.project.%' ORDER BY json_extract(value,'$.updated_utc') DESC LIMIT 200";
        using var rows = query.ExecuteReader();var result = new List<MixerProjectSummary>();
        while (rows.Read())
        {
            var project = MixerProjectFormat.Read(rows.GetString(0));result.Add(new(project.ProjectId, project.Name, project.UpdatedUtc, project.ModelId));
        }
        return result.ToArray();
    });
    public Task<MixerProject> ReadAsync(string projectId) => Task.Run(() =>
    {
        using var connection = new StudioDatabase(database).Open();using var query = connection.CreateCommand();query.CommandText = "SELECT value FROM settings WHERE key=$key";query.Parameters.AddWithValue("$key", Prefix + projectId);
        return MixerProjectFormat.Read(query.ExecuteScalar() as string ?? throw new EngineException("PROJECT_MISSING", "Project metadata is unavailable; audio files were not removed."));
    });
    public async Task<MixerProject> SaveAsync(MixerProject project)
    {
        project = MixerProjectFormat.Read(JsonSerializer.Serialize(project, MixerProjectFormat.Json));
        var worker = new JobHistoryService(database, logger, Path.Combine(engineDirectory ?? Path.Combine(AppContext.BaseDirectory, "engine"), "history_worker.py"));
        var result = await worker.OperateAsync(metadataPython(), "mixer_save_project", new { project }).ConfigureAwait(false);
        return MixerProjectFormat.Read(result.GetProperty("project").GetRawText());
    }
    public async Task DeleteAsync(string projectId, bool confirmed)
    {
        var worker = new JobHistoryService(database, logger, Path.Combine(engineDirectory ?? Path.Combine(AppContext.BaseDirectory, "engine"), "history_worker.py"));
        await worker.OperateAsync(metadataPython(), "mixer_delete_project", new { project_id = projectId, confirmed }).ConfigureAwait(false);
    }
}
