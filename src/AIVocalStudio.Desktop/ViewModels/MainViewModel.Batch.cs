using System.Collections.ObjectModel;
using System.IO;
using System.Text.Json;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private IBatchQueueService? _batch;
    private readonly SemaphoreSlim _batchRead = new(1);
    private readonly CancellationTokenSource _batchPolling = new();
    private Task? _batchPollTask;
    private CancellationTokenSource? _batchImportCancellation;
    private int _batchOffset, _batchPendingCount;
    private bool _batchHasMore, _updatingBatchView;
    public ObservableCollection<BatchQueueEntry> BatchItems { get; } = [];
    public ObservableCollection<BatchQueueEntry> BatchSelection { get; } = [];
    public ObservableCollection<BatchImportIssue> BatchImportIssues { get; } = [];
    public IReadOnlyList<string> BatchStates { get; } = ["All states","pending","preparing","processing","completed","failed","canceled","interrupted","blocked"];
    public IReadOnlyList<string> BatchNamingPolicies { get; } = ["source-model-job","job"];
    [ObservableProperty] private BatchQueueEntry? selectedBatchItem;
    [ObservableProperty] private int? batchStreamIndex;
    [ObservableProperty] private string batchNamingPolicy = "source-model-job";
    [ObservableProperty] private string batchSearch = "";
    [ObservableProperty] private string batchState = "All states";
    [ObservableProperty] private string batchSummary = "Load the persistent queue to inspect retained jobs.";
    [ObservableProperty] private string batchActivity = "Scheduler is idle. Start or Resume is explicit after restart.";
    [ObservableProperty] private string batchDetails = "Select a job and View Details for its immutable source/model/runtime/media configuration and attempts.";
    [ObservableProperty] private bool batchRunning;
    [ObservableProperty] private bool batchNativeActive;
    [ObservableProperty] private bool batchImporting;
    [ObservableProperty] private int batchViewRevision;
    partial void OnSelectedBatchItemChanged(BatchQueueEntry? value) => UpdateBatchCommands();
    partial void OnBatchRunningChanged(bool value) { UpdateBatchCommands();UpdateSeparationAvailability(); }
    partial void OnBatchNativeActiveChanged(bool value) => UpdateSeparationAvailability();
    partial void OnBatchImportingChanged(bool value) => CancelBatchImportCommand.NotifyCanExecuteChanged();

    public void SetBatchSelection(IEnumerable<BatchQueueEntry> items)
    {
        if(_updatingBatchView)return;
        BatchSelection.Clear();foreach(var row in items)BatchSelection.Add(row);UpdateBatchCommands();
    }
    private bool CanBatchRead() => !IsBusy && _batch is not null;
    private bool CanBatchOperate() => !IsBusy && _batch is not null && AvailableHistoryPython is not null;
    private bool CanBatchImport() => CanBatchOperate() && RuntimeReady && MediaReady && SelectedModel?.InstallationApproved==true
        && SelectedModel.OutputContract is not null && SelectedDevice?.Available==true && OutputFormats.Contains(SelectedOutputFormat)
        && !string.IsNullOrWhiteSpace(OutputDirectory);
    private bool CanBatchStart() => CanBatchOperate() && !BatchRunning && _batchPendingCount>0;
    private bool CanBatchNext() => CanBatchRead() && _batchHasMore;
    private bool CanBatchPrevious() => CanBatchRead() && _batchOffset>0;
    private bool CanBatchPause() => _batch is not null && !_disposed && AvailableHistoryPython is not null && (BatchRunning||BatchNativeActive);
    private bool CanBatchSelect() => CanBatchOperate() && BatchSelection.Count>0;
    private bool CanBatchRemove() => CanBatchSelect() && BatchSelection.All(x=>x.CanRemove);
    private bool CanBatchApply() => CanBatchImport() && BatchSelection.Count>0 && BatchSelection.All(x=>x.CanConfigure);
    private bool CanBatchMove() => CanBatchRemove() && BatchSelection.Count==1;
    private bool CanBatchRetry() => CanBatchSelect() && BatchSelection.Any(x=>x.CanRetry);
    private bool CanBatchOpen() => SelectedBatchItem?.HasOutput==true;
    private bool CanBatchDetails() => CanBatchOperate() && SelectedBatchItem is not null;
    private bool CanCancelBatchImport() => BatchImporting;

    private void UpdateBatchCommands()
    {
        ApplyPresetToBatchCommand.NotifyCanExecuteChanged();RefreshBatchCommand.NotifyCanExecuteChanged();NextBatchCommand.NotifyCanExecuteChanged();PreviousBatchCommand.NotifyCanExecuteChanged();
        AddBatchFilesCommand.NotifyCanExecuteChanged();AddBatchFolderCommand.NotifyCanExecuteChanged();ApplyBatchSettingsCommand.NotifyCanExecuteChanged();
        RemoveBatchSelectedCommand.NotifyCanExecuteChanged();ClearBatchPendingCommand.NotifyCanExecuteChanged();StartBatchCommand.NotifyCanExecuteChanged();ResumeBatchCommand.NotifyCanExecuteChanged();
        PauseBatchCommand.NotifyCanExecuteChanged();StopBatchCommand.NotifyCanExecuteChanged();CancelBatchSelectedCommand.NotifyCanExecuteChanged();CancelBatchCurrentCommand.NotifyCanExecuteChanged();CancelBatchRemainingCommand.NotifyCanExecuteChanged();
        RetryBatchCommand.NotifyCanExecuteChanged();OpenBatchOutputCommand.NotifyCanExecuteChanged();ViewBatchDetailsCommand.NotifyCanExecuteChanged();MoveBatchUpCommand.NotifyCanExecuteChanged();MoveBatchDownCommand.NotifyCanExecuteChanged();RecheckBatchCommand.NotifyCanExecuteChanged();RecoverBatchCommand.NotifyCanExecuteChanged();
    }

    private BatchConfiguration CaptureBatchConfiguration()
    {
        var runtime=_runtimeDiscoveryResult?.Selected?.Validation ?? throw new EngineException("RUNTIME_PROFILE","Detect a complete validated CPU runtime first.");
        var media=_mediaTools ?? throw new EngineException("MEDIA_CONFIGURATION","Validate FFmpeg and FFprobe first.");
        var optional=(_runtimeDiscoveryResult?.Candidates ?? []).Where(c=>c.Validation.Backend is "directml" or "cuda" && c.Validation.RuntimeReady)
            .GroupBy(c=>c.Validation.Backend!).ToDictionary(g=>g.Key,g=>g.First().Validation);
        return new(1,ActivePythonPath,runtime,ModelDirectory,media,BatchNamingPolicy,optional);
    }
    private BatchImportSettings CaptureBatchSettings() => new(SelectedModel?.ModelId ?? throw new EngineException("MODEL_REQUIRED","Select an exact model revision."),
        SelectedModel.RevisionId,OutputDirectory,SelectedDevice?.Id ?? "cpu",new(BatchStreamIndex,AllowMediaContainers,DownmixMultichannel,AppliedFfprobePath,SelectedOutputFormat,AllowCpuFallback,ProcessingThreadCount));

    private async Task InitializeBatchAsync()
    {
        if(_batch is null)return;
        try { if(AvailableHistoryPython is not null)await _batch.RecoverAsync(); }
        catch(Exception ex){BatchActivity="Recovery needs review: "+ex.Message;}
        await RefreshBatchCoreAsync();
        _batchPollTask=PollBatchAsync();
    }
    private async Task PollBatchAsync()
    {
        try
        {
            while(!_disposed)
            {
                await Task.Delay(1000,_batchPolling.Token);
                if(IsBatch || _batch?.IsRunning==true)await RefreshBatchCoreAsync();
            }
        }
        catch(OperationCanceledException) when(_batchPolling.IsCancellationRequested) { }
        catch(Exception ex){_log.Warning(ex,"Batch view polling stopped; manual refresh remains available");BatchActivity="Refresh queue after reviewing diagnostics: "+ex.Message;}
    }
    private void OnBatchActivity(object? sender,BatchActivity activity)
    {
        _=System.Windows.Application.Current.Dispatcher.InvokeAsync(async()=>
        {
            if(_disposed)return;
            BatchActivity=(activity.JobId is null?"":"Job "+activity.JobId+" · ")+activity.Stage+
                (activity.ElapsedSeconds is null?"":$" · {activity.ElapsedSeconds:N1} sec")+"\n"+activity.Message;
            if(activity.Progress is { } progress&&activity.JobId==progress.JobId)
            { if(!_batchProgress.ContainsKey(progress.JobId)&&_batchProgress.Count>=64)_batchProgress.Remove(_batchProgress.Keys.First());_batchProgress[progress.JobId]=progress;if(!IsSeparating)PresentProcessingProgress(new(progress.Stage,progress.ElapsedSeconds,progress),activity.SourceName??BatchItems.FirstOrDefault(r=>r.JobId==activity.JobId)?.DisplayName??"Batch source: view job details"); }
            BatchRunning=_batch?.IsRunning==true;UpdateBatchCommands();
            if(activity.Stage is "completed" or "scheduler_idle")
                try { await RefreshHistoryCoreAsync(); }catch(Exception ex){_log.Warning(ex,"Batch history view refresh needs retry");}
        });
    }
    private async Task RefreshBatchCoreAsync()
    {
        if(_batch is null||_disposed)return;
        await _batchRead.WaitAsync();
        try
        {
            var search=BatchSearch;var state=BatchState;var offset=_batchOffset;
            var page=await _batch.QueryAsync(search,state=="All states"?"":state,offset);
            if(_disposed||search!=BatchSearch||state!=BatchState||offset!=_batchOffset)return;
            var selected=BatchSelection.Select(x=>x.JobId).ToHashSet(StringComparer.Ordinal);
            _updatingBatchView=true;
            try
            {
                BatchItems.Clear();foreach(var row in page.Items){if(_batchProgress.TryGetValue(row.JobId,out var live)&&live.AttemptId==row.CurrentAttempt&&row.State is "preparing" or "processing")row.LiveProgress=live;BatchItems.Add(row);}
                BatchSelection.Clear();foreach(var row in BatchItems.Where(x=>selected.Contains(x.JobId)))BatchSelection.Add(row);
                _batchHasMore=page.HasMore;_batchPendingCount=page.Counts.GetValueOrDefault("pending")+page.Counts.GetValueOrDefault("blocked");BatchRunning=_batch.IsRunning;
                BatchNativeActive=page.Counts.GetValueOrDefault("preparing")+page.Counts.GetValueOrDefault("processing")>0;
                BatchSummary=$"Scheduler task {(_batch.IsRunning?"running":"idle")} · metadata replied {DateTimeOffset.UtcNow:O}\n"+(page.Control.Intent=="paused"&&BatchNativeActive?"Paused after current job\n":"")+$"Queue {page.Control.Intent} · total {page.Total:N0} · page {offset/25+1}\n"+
                    string.Join(" · ",new[]{"pending","preparing","processing","completed","failed","canceled","interrupted","blocked"}.Select(s=>s+" "+page.Counts.GetValueOrDefault(s)));
                BatchViewRevision++;
            }
            finally { _updatingBatchView=false; }
            UpdateBatchCommands();
        }
        finally { _batchRead.Release(); }
    }

    public Task ImportBatchPathsAsync(IEnumerable<string> paths) => GuardAsync(async()=>
    {
        if(_batch is null)throw new EngineException("BATCH_UNAVAILABLE","The shared persistent database is unavailable.");
        var configuration=CaptureBatchConfiguration();var settings=CaptureBatchSettings();
        await _settings.SaveAsync(CurrentSettings());
        _batchImportCancellation=new CancellationTokenSource();BatchImporting=true;BatchImportIssues.Clear();
        try
        {
            var result=await _batch.ImportAsync(paths,settings,configuration,_batchImportCancellation.Token);
            foreach(var issue in result.Issues)BatchImportIssues.Add(issue);
            BatchActivity=$"Import: {result.Accepted} admitted · {result.Duplicates} duplicates · {result.Issues.Count} total issues. Open import diagnostics for every rejected path.";
        }
        finally { BatchImporting=false;_batchImportCancellation.Dispose();_batchImportCancellation=null;await RefreshBatchCoreAsync(); }
    });
    [RelayCommand(CanExecute=nameof(CanBatchImport))]
    private Task AddBatchFilesAsync() => ImportBatchPathsAsync(_dialogs.ChooseAudio(_mediaTools?.Codecs.Where(c=>c.DecoderTested).SelectMany(c=>c.Extensions).Distinct().ToArray() ?? [],AllowMediaContainers));
    [RelayCommand(CanExecute=nameof(CanBatchImport))]
    private Task AddBatchFolderAsync() => _dialogs.ChooseDirectory("Add audio from one folder (no subfolders; at most 500 files)") is string path?ImportBatchPathsAsync([path]):Task.CompletedTask;
    [RelayCommand(CanExecute=nameof(CanCancelBatchImport))] private void CancelBatchImport() => _batchImportCancellation?.Cancel();
    [RelayCommand(CanExecute=nameof(CanBatchRead))] private Task RefreshBatchAsync() => GuardAsync(async()=>{_batchOffset=0;await RefreshBatchCoreAsync();});
    [RelayCommand(CanExecute=nameof(CanBatchNext))] private Task NextBatchAsync() => GuardAsync(async()=>{if(_batchHasMore)_batchOffset+=25;await RefreshBatchCoreAsync();});
    [RelayCommand(CanExecute=nameof(CanBatchPrevious))] private Task PreviousBatchAsync() => GuardAsync(async()=>{_batchOffset=Math.Max(0,_batchOffset-25);await RefreshBatchCoreAsync();});
    [RelayCommand(CanExecute=nameof(CanBatchRemove))] private Task RemoveBatchSelectedAsync() => BatchEditSelectedAsync("remove");
    [RelayCommand(CanExecute=nameof(CanBatchSelect))] private Task CancelBatchSelectedAsync() => BatchEditSelectedAsync("cancel");
    [RelayCommand(CanExecute=nameof(CanBatchRetry))] private Task RetryBatchAsync() => BatchEditSelectedAsync("retry",retryOnly:true);
    [RelayCommand(CanExecute=nameof(CanBatchMove))] private Task MoveBatchUpAsync() => BatchEditSelectedAsync("move","up");
    [RelayCommand(CanExecute=nameof(CanBatchMove))] private Task MoveBatchDownAsync() => BatchEditSelectedAsync("move","down");
    private Task BatchEditSelectedAsync(string action,string? direction=null,bool retryOnly=false) => GuardAsync(async()=>
    {
        var ids=BatchSelection.Where(x=>!retryOnly||x.CanRetry).Select(x=>x.JobId).ToArray();
        await _batch!.EditAsync(ids,action,direction);await RefreshBatchCoreAsync();await RefreshHistoryCoreAsync();
    });
    [RelayCommand(CanExecute=nameof(CanBatchOperate))] private Task ClearBatchPendingAsync() => GuardAsync(async()=>{await _batch!.EditPendingAsync("remove");await RefreshBatchCoreAsync();});
    [RelayCommand(CanExecute=nameof(CanBatchOperate))] private Task CancelBatchRemainingAsync() => GuardAsync(async()=>{await _batch!.EditPendingAsync("cancel");await RefreshBatchCoreAsync();});
    [RelayCommand(CanExecute=nameof(CanBatchOperate))] private Task RecheckBatchAsync() => GuardAsync(async()=>{await _batch!.EditPendingAsync("recheck");await RefreshBatchCoreAsync();});
    [RelayCommand(CanExecute=nameof(CanBatchApply))] private Task ApplyBatchSettingsAsync() => GuardAsync(async()=>
    {
        await _batch!.ApplyAsync(BatchSelection.Select(x=>x.JobId).ToArray(),CaptureBatchSettings(),CaptureBatchConfiguration());await RefreshBatchCoreAsync();
        BatchActivity="Explicit settings version applied to selected unstarted jobs. Previous specifications are retained; started attempts remain frozen.";
    });
    [RelayCommand(CanExecute=nameof(CanBatchStart))] private Task StartBatchAsync() => GuardAsync(async()=>{await _batch!.StartAsync();BatchRunning=true;await RefreshBatchCoreAsync();});
    [RelayCommand(CanExecute=nameof(CanBatchStart))] private Task ResumeBatchAsync() => StartBatchAsync();
    [RelayCommand(CanExecute=nameof(CanBatchPause))] private Task PauseBatchAsync() => SetBatchIntentAsync("paused");
    [RelayCommand(CanExecute=nameof(CanBatchPause))] private Task StopBatchAsync() => SetBatchIntentAsync("stopped");
    private async Task SetBatchIntentAsync(string intent)
    {
        try { await _batch!.SetIntentAsync(intent);BatchActivity=$"Scheduling {intent}. The current attempt may finish; Cancel Current is a separate action.";await RefreshBatchCoreAsync(); }
        catch(Exception ex){ErrorMessage=ex.Message;}
    }
    [RelayCommand(CanExecute=nameof(CanBatchPause))] private async Task CancelBatchCurrentAsync()
    {
        try { await _batch!.CancelCurrentAsync();BatchActivity="Cancel requested for the active claim/attempt. Completed publications are preserved."; }
        catch(Exception ex){ErrorMessage=ex.Message;}
    }
    [RelayCommand(CanExecute=nameof(CanBatchOperate))] private Task RecoverBatchAsync() => GuardAsync(async()=>{await _batch!.RecoverAsync();await RefreshBatchCoreAsync();await RefreshHistoryCoreAsync();});
    [RelayCommand(CanExecute=nameof(CanBatchDetails))] private Task ViewBatchDetailsAsync() => GuardAsync(async()=>
    {
        var details=await _batch!.DetailsAsync(SelectedBatchItem!.JobId);BatchDetails=JsonSerializer.Serialize(details,new JsonSerializerOptions{WriteIndented=true});
    });
    [RelayCommand(CanExecute=nameof(CanBatchOpen))] private void OpenBatchOutput()
    {
        try { _dialogs.OpenDirectory(SelectedBatchItem!.OutputDirectory!); }catch(Exception ex){ErrorMessage=ex.Message;}
    }
}
