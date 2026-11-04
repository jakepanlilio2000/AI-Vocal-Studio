using System.Text.Json;
using AIVocalStudio.Core;
using Serilog;

namespace AIVocalStudio.Infrastructure;

public sealed class StudioPresetStore(string database, Func<string> metadataPython, ILogger log, string? engineDirectory=null) : IStudioPresetStore
{
    public Task<StudioPreset[]> ListAsync() => Task.Run(() =>
    {
        using var c = new StudioDatabase(database).Open();using var q = c.CreateCommand();
        q.CommandText = "SELECT value FROM settings WHERE key LIKE 'studio.preset.%' ORDER BY json_extract(value,'$.name') LIMIT 200";
        using var rows=q.ExecuteReader();var result=new List<StudioPreset>();while(rows.Read())result.Add(StudioPresetFormat.Read(rows.GetString(0)));return result.ToArray();
    });
    private Task<JsonElement> Call(string method,object value) => new JobHistoryService(database,log,Path.Combine(engineDirectory??Path.Combine(AppContext.BaseDirectory,"engine"),"history_worker.py")).OperateAsync(metadataPython(),method,value);
    public async Task<StudioPreset> SaveAsync(StudioPreset preset) => StudioPresetFormat.Read((await Call("preset_save",new{preset})).GetProperty("preset").GetRawText());
    public async Task<StudioPreset> ResolveAsync(string presetId) => StudioPresetFormat.Read((await Call("preset_resolve",new{preset_id=presetId})).GetProperty("preset").GetRawText());
    public async Task DeleteAsync(string presetId,bool confirmed) => _=await Call("preset_delete",new{preset_id=presetId,confirmed});
}
