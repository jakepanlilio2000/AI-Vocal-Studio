using AIVocalStudio.Core;
using Microsoft.Data.Sqlite;
using System.Text.Json;

namespace AIVocalStudio.Infrastructure;

public sealed class SettingsStore(string databasePath) : ISettingsStore, IModelSelectionStore, IMediaToolSettingsStore
{
    private static readonly JsonSerializerOptions MediaJson = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    public Task<ValidatedMediaTools?> LoadMediaToolsAsync() => Task.Run(() =>
    {
        using var connection = Open(); using var command = connection.CreateCommand();
        command.CommandText = "SELECT value FROM settings WHERE key = 'media-tools-v1'";
        return command.ExecuteScalar() is string json ? JsonSerializer.Deserialize<ValidatedMediaTools>(json, MediaJson) : null;
    });
    public Task SaveMediaToolsAsync(ValidatedMediaTools configuration) => Task.Run(() =>
    {
        if (configuration.SchemaVersion != 1) throw new ArgumentException("Unknown media tool configuration.");
        using var connection = Open(); using var command = connection.CreateCommand();
        command.CommandText = "INSERT INTO settings(key,value) VALUES ('media-tools-v1',$value) ON CONFLICT(key) DO UPDATE SET value=excluded.value";
        command.Parameters.AddWithValue("$value", JsonSerializer.Serialize(configuration, MediaJson)); command.ExecuteNonQuery();
    });
    private readonly string _databasePath = Path.GetFullPath(databasePath);
    public string DatabasePath => _databasePath;

    private SqliteConnection Open()
    {
        return new StudioDatabase(_databasePath).Open();
    }

    // Microsoft.Data.Sqlite async methods execute synchronously; keep disk I/O off the dispatcher.
    public Task<RuntimeSettings?> LoadAsync() => Task.Run(() =>
    {
        using var connection = Open();
        using var command = connection.CreateCommand();
        command.CommandText = "SELECT value FROM settings WHERE key = 'runtime'";
        return command.ExecuteScalar() is string json ? JsonSerializer.Deserialize<RuntimeSettings>(json) : null;
    });

    public Task SaveAsync(RuntimeSettings settings) => Task.Run(() =>
    {
        using var connection = Open();
        using var command = connection.CreateCommand();
        command.CommandText = "INSERT INTO settings(key, value) VALUES ('runtime', $value) ON CONFLICT(key) DO UPDATE SET value = excluded.value";
        command.Parameters.AddWithValue("$value", JsonSerializer.Serialize(settings));
        command.ExecuteNonQuery();
    });

    // Additive key in the existing v1 table: runtime settings and unknown keys are preserved.
    public Task<ModelSelection?> LoadModelSelectionAsync() => Task.Run(() =>
    {
        using var connection = Open();
        using var command = connection.CreateCommand();
        command.CommandText = "SELECT value FROM settings WHERE key = 'model-selection-v1'";
        return command.ExecuteScalar() is string json ? JsonSerializer.Deserialize<ModelSelection>(json) : null;
    });

    public Task SaveModelSelectionAsync(ModelSelection selection) => Task.Run(() =>
    {
        if (string.IsNullOrWhiteSpace(selection.ModelId) || string.IsNullOrWhiteSpace(selection.RevisionId))
            throw new ArgumentException("Model selection requires both stable ID and immutable revision.");
        using var connection = Open();
        using var command = connection.CreateCommand();
        command.CommandText = "INSERT INTO settings(key, value) VALUES ('model-selection-v1', $value) ON CONFLICT(key) DO UPDATE SET value = excluded.value";
        command.Parameters.AddWithValue("$value", JsonSerializer.Serialize(selection));
        command.ExecuteNonQuery();
    });
}
