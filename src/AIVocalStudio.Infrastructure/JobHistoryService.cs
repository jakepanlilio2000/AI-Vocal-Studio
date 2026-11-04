using System.Text.Json;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

/// <summary>Metadata paging does not require Python or hash audio on the dispatcher.</summary>
public sealed class JobHistoryService(string databasePath, ILogger logger, string? workerPath = null) : IJobHistoryService
{
    public Task<HistoryPage> QueryAsync(string search, string state, string backend, int offset) => Task.Run(() =>
    {
        if (search.Length > 200 || offset < 0 || offset > 1000000
            || !new[] { "", "pending", "preparing", "processing", "completed", "failed", "canceled", "interrupted" }.Contains(state)
            || !new[] { "", "cpu", "directml", "cuda" }.Contains(backend))
            throw new EngineException("HISTORY_QUERY", "Invalid history filter.");
        using var connection = new StudioDatabase(databasePath).Open();
        using var query = connection.CreateCommand();
        query.CommandText = """
            SELECT j.job_id,j.display_name,j.source_path,j.source_size,j.model_id,j.revision_id,j.requested_backend,j.export_format,j.state,j.created_utc,j.updated_utc,
              a.attempt_id,a.actual_backend,a.elapsed_seconds,a.error_code,a.error_message,r.output_directory,r.stem_count,r.validation_status,r.validation_message,r.last_validated_utc,
              json_extract(r.result_json,'$.fallback_reason') AS fallback_reason,r.result_json,coalesce(json_extract(a.runtime_identity_json,'$.current.runtime_profile.profile_id'),json_extract(r.result_json,'$.runtime_profile.profile_id')) AS runtime_profile_id,CASE WHEN EXISTS(SELECT 1 FROM batch_items b WHERE b.job_id=j.job_id) THEN 'batch' ELSE 'individual' END AS origin
            FROM jobs j LEFT JOIN job_attempts a ON a.attempt_id=j.current_attempt LEFT JOIN results r ON r.job_id=j.job_id
            WHERE j.retired_utc IS NULL AND ($search='' OR instr(lower(j.display_name||' '||j.model_id||' '||j.revision_id),lower($search))>0)
              AND ($state='' OR j.state=$state) AND ($backend='' OR coalesce(r.actual_backend,a.actual_backend)=$backend)
            ORDER BY j.created_utc DESC,j.job_id DESC LIMIT 26 OFFSET $offset
            """;
        query.Parameters.AddWithValue("$search", search.Trim());query.Parameters.AddWithValue("$state", state);
        query.Parameters.AddWithValue("$backend", backend);query.Parameters.AddWithValue("$offset", offset);
        using var rows = query.ExecuteReader();var result = new List<HistoryEntry>();
        while (rows.Read())
        {
            string? Text(int i) => rows.IsDBNull(i) ? null : rows.GetString(i);
            var warning = !File.Exists(rows.GetString(2)) ? "Source missing" : "";
            try { if (warning.Length == 0 && new FileInfo(rows.GetString(2)).Length != rows.GetInt64(3)) warning = "Source size changed"; }
            catch (IOException) { warning = "Source unavailable"; }
            if (Text(16) is { } output && !Directory.Exists(output)) warning += " · Output folder missing";
            if (Text(22) is { } resultJson)
            {
                using var metadata=JsonDocument.Parse(resultJson);
                if (metadata.RootElement.GetProperty("stems").EnumerateObject().Any(stem => !File.Exists(stem.Value.GetProperty("path").GetString()))) warning += " · Declared result file missing";
            }
            result.Add(new HistoryEntry(rows.GetString(0),rows.GetString(1),rows.GetString(2),rows.GetInt64(3),rows.GetString(4),rows.GetString(5),rows.GetString(6),rows.GetString(7),rows.GetString(8),rows.GetString(9),rows.GetString(10),
                Text(11),Text(12),rows.IsDBNull(13)?null:rows.GetDouble(13),Text(14),Text(15),Text(16),rows.IsDBNull(17)?null:rows.GetInt32(17),Text(18),Text(19),Text(20),Text(21),warning,Text(23),Text(24) ?? "individual"));
        }
        return new HistoryPage(result.Take(25).ToArray(),result.Count>25);
    });

    public async Task<JsonElement> OperateAsync(string python, string method, object parameters)
    {
        await using var session = new WorkerSession(python, workerPath ?? Path.Combine(AppContext.BaseDirectory,"engine","history_worker.py"),logger,
            new Dictionary<string,string> { ["AVS_DATABASE_PATH"] = Path.GetFullPath(databasePath) });
        async Task<JsonElement> Call(string name, object value)
        {
            var pending = await session.SendAsync(name,value).ConfigureAwait(false);
            try { return await pending.Completion.Task.WaitAsync(TimeSpan.FromMinutes(5)).ConfigureAwait(false); }
            finally { session.Forget(pending.Id); }
        }
        var hello = await Call("hello",new { }).ConfigureAwait(false);
        if (hello.GetProperty("history_schema_version").GetInt32()!=1) throw new EngineException("HISTORY_PROTOCOL","Unsupported history worker.");
        var result = await Call(method,parameters).ConfigureAwait(false);
        await Call("shutdown",new { }).ConfigureAwait(false);
        return result;
    }
}
