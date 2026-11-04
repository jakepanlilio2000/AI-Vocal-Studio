using System.Diagnostics;
using System.Text.Json;
using AIVocalStudio.Core;
using Microsoft.Data.Sqlite;
using Serilog;

namespace AIVocalStudio.Infrastructure;

/// <summary>One sequential dispatcher over existing durable jobs and inference services.</summary>
public sealed class BatchQueueService(string databasePath, Func<string> managementPython, ILogger logger,
    string? engineDirectory = null) : IBatchQueueService
{
    private readonly string _database = Path.GetFullPath(databasePath);
    private readonly string _engine = engineDirectory ?? Path.Combine(AppContext.BaseDirectory,"engine");
    private readonly SemaphoreSlim _lifecycle = new(1);
    private readonly object _activeGate = new();
    private Task? _runner;
    private CancellationTokenSource? _activeCancellation;
    private PythonWorkerClient? _activeEngine;
    private string? _activeJob;
    private bool _disposed;
    private static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower };
    public event EventHandler<BatchActivity>? Activity;
    public bool IsRunning => _runner is { IsCompleted:false };

    private async Task<JsonElement> CallAsync(string method, object parameters, BatchConfiguration? configuration=null, CancellationToken token=default)
    {
        await using var session = new WorkerSession(managementPython(),Path.Combine(_engine,"history_worker.py"),logger,
            new Dictionary<string,string> { ["AVS_DATABASE_PATH"]=_database,
                ["AVS_MEDIA_TOOLS_JSON"]=configuration is null?"{}":JsonSerializer.Serialize(configuration.MediaTools,Json) });
        async Task<JsonElement> Request(string name,object value)
        {
            var request=await session.SendAsync(name,value).ConfigureAwait(false);
            try { return await request.Completion.Task.WaitAsync(TimeSpan.FromMinutes(5),token).ConfigureAwait(false); }
            finally { session.Forget(request.Id); }
        }
        await Request("hello",new { }).ConfigureAwait(false);
        var result=await Request(method,parameters).ConfigureAwait(false);
        await Request("shutdown",new { }).ConfigureAwait(false);
        return result;
    }

    public Task<BatchQueuePage> QueryAsync(string search,string state,int offset) => Task.Run(()=>
    {
        if(search.Length>200 || offset is <0 or >1000000 || !new[]{"","pending","preparing","processing","completed","failed","canceled","interrupted","blocked"}.Contains(state))
            throw new EngineException("BATCH_QUERY","Invalid bounded queue filter/page.");
        using var connection=new StudioDatabase(_database).Open();using var query=connection.CreateCommand();
        query.CommandText="SELECT * FROM batch_queue_view WHERE ($search='' OR instr(lower(display_name||' '||model_id||' '||revision_id),lower($search))>0) AND ($state='' OR state=$state) ORDER BY position,job_id LIMIT 26 OFFSET $offset";
        query.Parameters.AddWithValue("$search",search);query.Parameters.AddWithValue("$state",state);query.Parameters.AddWithValue("$offset",offset);
        var items=new List<BatchQueueEntry>();
        using(var rows=query.ExecuteReader())while(rows.Read())
        {
            var values=new Dictionary<string,object?>();for(var i=0;i<rows.FieldCount;i++)values[rows.GetName(i)]=rows.IsDBNull(i)?null:rows.GetValue(i);
            items.Add(JsonSerializer.Deserialize<BatchQueueEntry>(JsonSerializer.Serialize(values),Json) ?? throw new EngineException("BATCH_QUERY","Queue row is invalid."));
        }
        query.Parameters.Clear();query.CommandText="SELECT state,count(*) FROM batch_queue_view GROUP BY state";var counts=new Dictionary<string,int>();
        using(var rows=query.ExecuteReader())while(rows.Read())counts[rows.GetString(0)]=rows.GetInt32(1);
        query.CommandText="SELECT intent,owner_json,updated_utc FROM batch_control WHERE singleton=1";
        using var control=query.ExecuteReader();if(!control.Read())throw new EngineException("BATCH_QUERY","Scheduler metadata is missing; preserve the database.");
        return new BatchQueuePage(1,items.Take(25).ToArray(),items.Count>25,offset,counts,counts.Values.Sum(),new(control.GetString(0),control.IsDBNull(1)?null:control.GetString(1),control.GetString(2)));
    });

    private static object Parameters(BatchImportSettings settings,string? path=null) => new {
        model_id=settings.ModelId,revision_id=settings.RevisionId,input_path=path,output_directory=settings.OutputDirectory,device=settings.Device,
        stream_index=settings.Options.StreamIndex,allow_media_containers=settings.Options.AllowMediaContainers,
        downmix_multichannel=settings.Options.DownmixMultichannel,ffprobe_path=settings.Options.FfprobePath,
        output_format=settings.Options.OutputFormat,allow_cpu_fallback=settings.Options.AllowCpuFallback,thread_count=settings.Options.ThreadCount };

    public async Task<BatchImportResult> ImportAsync(IEnumerable<string> paths,BatchImportSettings settings,BatchConfiguration configuration,CancellationToken token)
    {
        var suppliedInputs=paths.Take(501).ToArray();
        if(suppliedInputs.Length>500)throw new EngineException("IMPORT_LIMIT","Import at most 500 supplied files/folders per action; no jobs were admitted.");
        var issues=new List<BatchImportIssue>();var candidates=await Task.Run(()=>
        {
            var found=new List<string>();var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach(var supplied in suppliedInputs)
            {
                try
                {
                    if(!Path.IsPathFullyQualified(supplied)||supplied.StartsWith(@"\\",StringComparison.Ordinal)||supplied.Contains("://",StringComparison.Ordinal))throw new IOException("Choose absolute local files/folders.");
                    var path=Path.GetFullPath(supplied);
                    if((File.Exists(path)||Directory.Exists(path))&&File.GetAttributes(path).HasFlag(FileAttributes.ReparsePoint))throw new IOException("Reparse inputs require explicit manual review; no source was changed.");
                    var entries=Directory.Exists(path)?Directory.EnumerateFiles(path,"*",new EnumerationOptions { RecurseSubdirectories=false,IgnoreInaccessible=false,AttributesToSkip=0 }).Take(501):[path];
                    foreach(var entry in entries)
                    {
                        token.ThrowIfCancellationRequested();
                        if(File.Exists(entry)&&File.GetAttributes(entry).HasFlag(FileAttributes.ReparsePoint)){issues.Add(new(entry,"INVALID_INPUT","Reparse file requires explicit manual review; it was not admitted."));continue;}
                        if(seen.Add(entry))found.Add(entry);else issues.Add(new(entry,"DUPLICATE_IMPORT","This path was supplied more than once."));
                        if(found.Count>500)return found;
                    }
                }
                catch(Exception ex) when(ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
                { issues.Add(new(supplied,"INVALID_INPUT",ex.Message)); }
            }
            return found;
        },token).ConfigureAwait(false);
        if(candidates.Count>500)throw new EngineException("IMPORT_LIMIT","Import at most 500 files per action. This selection was not admitted; choose a smaller folder/selection.");
        int accepted=0;var batchId=Guid.NewGuid().ToString("N");
        foreach(var candidate in candidates)
        {
            token.ThrowIfCancellationRequested();Notify(null,"validating_import",null,$"Validating {Path.GetFileName(candidate)} ({accepted+issues.Count+1}/{candidates.Count})");
            try { await CallAsync("batch_enqueue",new { parameters=Parameters(settings,candidate),configuration,batch_id=batchId },configuration,token).ConfigureAwait(false);accepted++; }
            catch(OperationCanceledException){throw;}
            catch(Exception ex){issues.Add(new(candidate,ex is EngineException e?e.Code:"IMPORT_FAILED",ex.Message));}
        }
        Notify(null,"import_finished",null,$"{accepted} admitted; {issues.Count} rejected or duplicate. Every issue is available in import diagnostics.");
        return new(accepted,issues.Count(i=>i.Code=="DUPLICATE_IMPORT"),issues);
    }

    public async Task EditAsync(IEnumerable<string> jobIds,string action,string? direction=null) =>
        _=await CallAsync("batch_edit",new { job_ids=jobIds.ToArray(),action,direction }).ConfigureAwait(false);
    public async Task EditPendingAsync(string action) =>
        _=await CallAsync("batch_edit_pending",new { action }).ConfigureAwait(false);
    public async Task ApplyAsync(IEnumerable<string> jobIds,BatchImportSettings settings,BatchConfiguration configuration) =>
        _=await CallAsync("batch_apply",new { job_ids=jobIds.ToArray(),parameters=Parameters(settings),configuration },configuration).ConfigureAwait(false);
    public Task<JsonElement> DetailsAsync(string jobId) => CallAsync("job_details",new { job_id=jobId });
    public async Task RecoverAsync() => _=await CallAsync("batch_recover",new { }).ConfigureAwait(false);
    public async Task SetIntentAsync(string intent) => _=await CallAsync("batch_control",new { intent }).ConfigureAwait(false);

    public async Task StartAsync()
    {
        await _lifecycle.WaitAsync().ConfigureAwait(false);
        try
        {
            ObjectDisposedException.ThrowIf(_disposed,this);
            if(IsRunning)throw new EngineException("SCHEDULER_IN_USE","This instance is already scheduling; pause or wait before resuming.");
            FileStream lease;
            try { lease=await Task.Run(()=>new FileStream(_database+".scheduler.lock",FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None)).ConfigureAwait(false); }
            catch(IOException){throw new EngineException("SCHEDULER_IN_USE","Another instance owns this database's scheduler. Pause it or wait for its current job; no duplicate dispatcher was started.");}
            try
            {
                await RecoverAsync().ConfigureAwait(false);
                await EditPendingAsync("recheck").ConfigureAwait(false);
                await CallAsync("batch_control",new { intent="running",owner_pid=Environment.ProcessId }).ConfigureAwait(false);
                _runner=Task.Run(()=>RunAsync(lease));
            }
            catch { lease.Dispose();throw; }
        }
        finally { _lifecycle.Release(); }
    }

    private void Notify(string? job,string stage,double? elapsed,string message,ProcessingSnapshot? details=null,string? sourceName=null)
    {
        try { Activity?.Invoke(this,new(job,stage,elapsed,message,details,sourceName)); }
        catch(Exception ex){logger.Warning(ex,"Batch activity observer failed");}
    }

    private async Task RunAsync(FileStream lease)
    {
        try
        {
            while(!_disposed)
            {
                var claim=await CallAsync("batch_claim",new { owner_pid=Environment.ProcessId }).ConfigureAwait(false);
                if(claim.GetProperty("job_id").ValueKind==JsonValueKind.Null)
                {
                    if(claim.TryGetProperty("busy",out var busy)&&busy.GetBoolean()){Notify(null,"waiting_for_active_job",null,"Existing claimed/active work must complete or reconcile.");await Task.Delay(1000).ConfigureAwait(false);continue;}
                    Notify(null,"scheduling_stopped",null,claim.GetProperty("reason").GetString()!);break;
                }
                await ProcessAsync(claim).ConfigureAwait(false);
            }
        }
        catch(Exception ex){logger.Error(ex,"Batch scheduler stopped; claims/history retained for reconciliation");Notify(_activeJob,"scheduler_error",null,ex.Message);}
        finally
        {
            try { await CallAsync("batch_detach",new { owner_pid=Environment.ProcessId }).ConfigureAwait(false); }
            catch(Exception ex){logger.Warning(ex,"Scheduler intent requires reconciliation");}
            lease.Dispose();Notify(null,"scheduler_idle",null,"Scheduler is idle. Pending and terminal jobs remain persistent.");
        }
    }

    private async Task ProcessAsync(JsonElement claim)
    {
        var job=claim.GetProperty("job_id").GetString()!;var token=claim.GetProperty("claim_token").GetString()!;
        var configuration=claim.GetProperty("configuration").Deserialize<BatchConfiguration>(Json) ?? throw new EngineException("BATCH_CONFIGURATION","Missing frozen configuration.");
        var spec=claim.GetProperty("spec");var options=spec.GetProperty("options");string? code=null,message=null;
        using var cancel=new CancellationTokenSource();lock(_activeGate){_activeJob=job;_activeCancellation=cancel;}
        PythonWorkerClient? engine=null;
        try
        {
            Notify(job,"batch_preflight",null,"Verifying frozen source/model/runtime/media identities and conservative RAM/disk budgets.");
            await CallAsync("batch_preflight",new { job_id=job,claim_token=token },configuration,cancel.Token).ConfigureAwait(false);
            cancel.Token.ThrowIfCancellationRequested();
            var environment=new Dictionary<string,string> { ["AVS_DATABASE_PATH"]=_database };
            foreach(var backend in new[]{"directml","cuda"})environment["AVS_"+backend.ToUpperInvariant()+"_PYTHON_PATH"]=configuration.OptionalRuntimeProfiles?.GetValueOrDefault(backend)?.Interpreter ?? "";
            engine=new PythonWorkerClient(configuration.PythonPath,Path.Combine(_engine,"worker.py"),logger,environment);engine.ConfigureMediaTools(configuration.MediaTools);
            lock(_activeGate)_activeEngine=engine;
            var service=new StudioInferenceService(engine,engine.StopAsync,logger);
            var input=new AudioInputOptions(options.GetProperty("stream_index").ValueKind==JsonValueKind.Null?null:options.GetProperty("stream_index").GetInt32(),
                options.GetProperty("allow_media_containers").GetBoolean(),options.GetProperty("downmix_multichannel").GetBoolean(),
                configuration.MediaTools.Ffprobe.Path,options.GetProperty("output_format").GetString()!,options.GetProperty("allow_cpu_fallback").GetBoolean(),options.GetProperty("thread_count").GetInt32());
            var model=spec.GetProperty("model");
            var processing=service.SeparateClaimedAsync(model.GetProperty("model_id").GetString()!,configuration.ModelDirectory,
                spec.GetProperty("source").GetProperty("path").GetString()!,spec.GetProperty("output_root").GetString()!,spec.GetProperty("requested_backend").GetString()!,
                new InlineProgress(p=>Notify(job,p.Stage,p.ElapsedSeconds,p.Details?.UnitSummary??"Native work units unavailable",p.Details,Path.GetFileName(spec.GetProperty("source").GetProperty("path").GetString()))),cancel.Token,input,model.GetProperty("revision_id").GetString(),job,token);
            while(!processing.IsCompleted)
            {
                await Task.WhenAny(processing,Task.Delay(500)).ConfigureAwait(false);
                if(!processing.IsCompleted && await CancelRequestedAsync(job).ConfigureAwait(false))cancel.Cancel();
            }
            var result=await processing.ConfigureAwait(false);Notify(job,"completed",result.ElapsedSeconds,"Verified durable result: "+result.OutputDirectory);
        }
        catch(OperationCanceledException){code="CANCELLED";message="Batch cancellation requested; published successful data is retained.";}
        catch(Exception ex){code=ex is EngineException e?e.Code:"BATCH_PROCESSING";message=ex.Message;logger.Warning(ex,"Batch job {JobId} stopped",job);Notify(job,"blocked_or_failed",null,message);}
        finally
        {
            if(engine is not null)try { await engine.DisposeAsync().ConfigureAwait(false); }catch(Exception ex){logger.Error(ex,"Batch worker cleanup needs recovery");}
            try
            {
                await RecoverAsync().ConfigureAwait(false);
                await CallAsync("batch_release",new { job_id=job,claim_token=token,code,message }).ConfigureAwait(false);
            }
            catch(Exception ex){logger.Error(ex,"Batch claim retained; scheduler must not advance");throw new EngineException("BATCH_RECOVERY_REQUIRED","The attempt/claim could not safely reconcile. Scheduling stopped; use recovery before retry. "+ex.Message);}
            finally { lock(_activeGate){_activeEngine=null;_activeCancellation=null;_activeJob=null;} }
        }
    }

    private Task<bool> CancelRequestedAsync(string job) => Task.Run(()=>
    {
        using var c=new StudioDatabase(_database).Open();using var q=c.CreateCommand();q.CommandText="SELECT cancel_requested FROM batch_items WHERE job_id=$job";q.Parameters.AddWithValue("$job",job);return Convert.ToInt32(q.ExecuteScalar())==1;
    });
    public async Task CancelCurrentAsync()
    {
        string? job;lock(_activeGate){job=_activeJob;_activeCancellation?.Cancel();}
        if(job is null)job=await Task.Run(()=>
        {
            using var c=new StudioDatabase(_database).Open();using var q=c.CreateCommand();q.CommandText="SELECT job_id FROM batch_items WHERE claim_token IS NOT NULL LIMIT 1";return q.ExecuteScalar() as string;
        }).ConfigureAwait(false);
        if(job is not null)
        {
            try { await EditAsync([job],"cancel").ConfigureAwait(false); }
            catch(EngineException ex) when(ex.Code=="JOB_ACTIVE") { logger.Information("Cancellation raced a terminal job; successful files remain intact"); }
        }
    }
    public async ValueTask DisposeAsync()
    {
        _disposed=true;
        if(IsRunning)
        {
            await SetIntentAsync("paused").ConfigureAwait(false);await CancelCurrentAsync().ConfigureAwait(false);
            try { await _runner!.WaitAsync(TimeSpan.FromSeconds(25)).ConfigureAwait(false); }
            catch(TimeoutException)
            {
                PythonWorkerClient? engine;lock(_activeGate)engine=_activeEngine;
                if(engine is not null)await engine.StopAsync().ConfigureAwait(false);
                await _runner!.WaitAsync(TimeSpan.FromSeconds(20)).ConfigureAwait(false);
            }
        }
    }
    private sealed class InlineProgress(Action<StudioProgress> report):IProgress<StudioProgress>
    { public void Report(StudioProgress value)=>report(value); }
}
