using System.Collections.ObjectModel;
using System.IO;
using System.Text.Json;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private IJobHistoryService? _history;
    private int _historyOffset;
    private bool _historyHasMore;
    public ObservableCollection<HistoryEntry> HistoryItems { get; } = [];
    public IReadOnlyList<string> HistoryStates { get; } = ["All states","pending","preparing","processing","completed","failed","canceled","interrupted"];
    public IReadOnlyList<string> HistoryBackends { get; } = ["All backends","cpu","directml","cuda"];
    [ObservableProperty] private string historySearch = "";
    [ObservableProperty] private string historyState = "All states";
    [ObservableProperty] private string historyBackend = "All backends";
    [ObservableProperty] private string historySummary = "Persistent history has not been loaded.";
    [ObservableProperty] private int terminalEventDays = 90;
    [ObservableProperty] private int ownedTempMinimumAgeHours;
    [ObservableProperty] private int ownedTempMaxRecords = 64;
    [ObservableProperty] private int ownedTempMaxMiB = 512;

    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task SaveRetentionAsync() => GuardAsync(async () =>
    {
        if (_history is null) return;
        if (TerminalEventDays is <1 or >3650 || OwnedTempMinimumAgeHours is <0 or >8760 || OwnedTempMaxRecords is <1 or >256 || OwnedTempMaxMiB is <1 or >2048)
            throw new EngineException("RETENTION_POLICY","Enter event days 1–3650, minimum age 0–8760 hours, records 1–256 and temporary MiB 1–2048.");
        await _history.OperateAsync(HistoryPython,"configure_retention",new { terminal_event_days=TerminalEventDays,
            owned_temporary=new { max_records=OwnedTempMaxRecords,max_bytes=(long)OwnedTempMaxMiB*1024*1024,minimum_age_hours=OwnedTempMinimumAgeHours } });
        Status="Retention saved. Owned cleanup retains all ownership and process checks; results and recordings are preserved.";
    });

    private string? AvailableHistoryPython => File.Exists(ActivePythonPath) ? ActivePythonPath
        : _runtimeDiscoveryResult?.Candidates.FirstOrDefault(x => x.Validation.InterpreterCompatible && File.Exists(x.Validation.BaseInterpreter))?.Validation.BaseInterpreter;

    private string HistoryPython => AvailableHistoryPython
          ?? throw new EngineException("HISTORY_RUNTIME", "History metadata is available offline. File verification/recovery needs an existing compatible Python base interpreter; Detect Again in Settings.");

    private async Task LoadRetentionAsync()
    {
        var value=await _history!.OperateAsync(HistoryPython,"retention_settings",new { });
        TerminalEventDays=value.GetProperty("terminal_event_days").GetInt32();var temp=value.GetProperty("owned_temporary");
        OwnedTempMinimumAgeHours=temp.GetProperty("minimum_age_hours").GetInt32();OwnedTempMaxRecords=temp.GetProperty("max_records").GetInt32();OwnedTempMaxMiB=(int)Math.Max(1,temp.GetProperty("max_bytes").GetInt64()/1048576);
    }
    private async Task RefreshHistoryCoreAsync()
    {
        if (_history is null) { HistorySummary = "No history database is configured."; return; }
        var page = await _history.QueryAsync(HistorySearch, HistoryState == "All states" ? "" : HistoryState,
            HistoryBackend == "All backends" ? "" : HistoryBackend, _historyOffset);
        HistoryItems.Clear();foreach (var item in page.Items) HistoryItems.Add(item);
        _historyHasMore = page.HasMore;
        HistorySummary = $"Page {_historyOffset / 25 + 1} · {page.Items.Count} records · hashes checked on request. Retained records protect their exact model revisions.";
    }
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task RefreshHistoryAsync() => GuardAsync(async () => { _historyOffset=0;await RefreshHistoryCoreAsync(); });
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task NextHistoryAsync() => GuardAsync(async () => { if (_historyHasMore) _historyOffset+=25;await RefreshHistoryCoreAsync(); });
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task PreviousHistoryAsync() => GuardAsync(async () => { _historyOffset=Math.Max(0,_historyOffset-25);await RefreshHistoryCoreAsync(); });
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task ReconcileHistoryAsync() => GuardAsync(async () =>
    {
        var result = await _history!.OperateAsync(HistoryPython,"reconcile",new { limit=50 });
        await RefreshHistoryCoreAsync();Status=$"Recovery examined {result.GetProperty("attempts_examined").GetInt32()} incomplete attempts. Uncertain files remain preserved.";
    });
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task ValidateHistoryAsync(HistoryEntry? entry) => GuardAsync(async () =>
    {
        if (entry?.HasResult!=true || _history is null) return;
        Status="Rehashing declared outputs and signed provenance…";
        var checkedResult=await _history.OperateAsync(HistoryPython,"validate_result",new { job_id=entry.JobId });
        await RefreshHistoryCoreAsync();
        if (!checkedResult.GetProperty("valid").GetBoolean()) throw new EngineException("RESULT_CHANGED",checkedResult.GetProperty("message").GetString()!);
        var result=checkedResult.GetProperty("result").Deserialize<StudioResult>(new JsonSerializerOptions { PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower })
            ?? throw new EngineException("HISTORY_RESULT","Result metadata is missing.");
        StemContractValidation.ValidateResult(result.OutputContract!,result,false);
        DisplayResult(result);SelectedDestination=Destinations[1];Status="Stored outputs verified · original publication identity preserved";
    });
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private void OpenHistory(HistoryEntry? entry)
    {
        try { if (entry?.OutputDirectory is { } directory) _dialogs.OpenDirectory(directory); }
        catch (Exception ex) { ErrorMessage=ex.Message; }
    }
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task ForgetHistoryAsync(HistoryEntry? entry) => GuardAsync(async () =>
    {
        if (entry?.CanForget!=true || _history is null) return;
        if (!_dialogs.Confirm("Forget processing history",$"Forget {entry.DisplayName} and release its model references? Source recordings and published outputs will remain on disk. Other retained records can still protect this revision.")) return;
        await _history.OperateAsync(HistoryPython,"forget_history",new { job_id=entry.JobId,confirmed=true });
        await RefreshHistoryCoreAsync();InvalidateLifecycle();Status="History forgotten and references released · files preserved";
    });
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task CancelPendingHistoryAsync(HistoryEntry? entry) => GuardAsync(async () =>
    {
        if (entry?.IsPending!=true || _history is null) return;
        await _history.OperateAsync(HistoryPython,"cancel_pending_job",new { job_id=entry.JobId });await RefreshHistoryCoreAsync();
    });
    [RelayCommand(CanExecute = nameof(CanConnect))]
    private Task RetryHistoryAsync(HistoryEntry? entry) => GuardAsync(async () =>
    {
        if (entry?.CanRetry!=true || _history is null) return;
        if(entry.Origin=="batch")
        {
            if(_batch is null)throw new EngineException("BATCH_UNAVAILABLE","Open Batch Processing after database recovery.");
            if(entry.State!="pending")await _batch.EditAsync([entry.JobId],"retry");
            SelectedDestination=Destinations[3];await RefreshBatchCoreAsync();await RefreshHistoryCoreAsync();
            Status="Batch retry is pending under the same job UUID. Start or Resume schedules a new attempt.";return;
        }
        if (_engine?.IsConnected!=true) await ConnectCoreAsync();
        var studio=_studio ?? throw new EngineException("ENGINE_UNAVAILABLE","Select a qualified runtime in Settings before retrying.");
        // Source fingerprint and immutable model/options are verified again by the worker.
        var prepared=await _history.OperateAsync(HistoryPython,"prepare_retry",new { job_id=entry.JobId });
        var spec=prepared.GetProperty("spec");var model=spec.GetProperty("model");var options=spec.GetProperty("options");
        var inputOptions=new AudioInputOptions(options.GetProperty("stream_index").ValueKind==JsonValueKind.Null?null:options.GetProperty("stream_index").GetInt32(),
            options.GetProperty("allow_media_containers").GetBoolean(),options.GetProperty("downmix_multichannel").GetBoolean(),
            options.GetProperty("ffprobe_path").GetString(),options.GetProperty("output_format").GetString()!,options.GetProperty("allow_cpu_fallback").GetBoolean(),options.GetProperty("thread_count").GetInt32());
        if (!_dialogs.Confirm("Retry retained job",$"Run a new attempt for {entry.DisplayName} with the original exact model, backend, settings and destination? Existing outputs are preserved.")) return;
        _separationCancellation=new CancellationTokenSource();IsSeparating=true;SeparationState="Preparing";
        try
        {
            var progress=CreateProcessingSink();
            var result=await studio.SeparateAsync(model.GetProperty("model_id").GetString()!,ModelDirectory,spec.GetProperty("source").GetProperty("path").GetString()!,
                spec.GetProperty("output_root").GetString()!,spec.GetProperty("requested_backend").GetString()!,progress,_separationCancellation.Token,
                inputOptions,model.GetProperty("revision_id").GetString(),entry.JobId);
            DisplayResult(result);SeparationState="Completed";Status="Retry completed · new attempt, original job identity";
        }
        catch (OperationCanceledException) { SeparationState="Cancellation requested";Status="Retry cancellation handled; check History for the authoritative outcome"; }
        finally { IsSeparating=false;_separationCancellation.Dispose();_separationCancellation=null;await RefreshHistoryCoreAsync(); }
    });
}
