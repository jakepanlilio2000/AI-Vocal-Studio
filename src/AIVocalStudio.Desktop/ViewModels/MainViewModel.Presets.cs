using System.Collections.ObjectModel;
using System.Text.Json;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private IStudioPresetStore? _presets;
    private void UpdateAdvancedCommands()
    {
        RefreshPresetsCommand.NotifyCanExecuteChanged();CreatePresetCommand.NotifyCanExecuteChanged();SavePresetCommand.NotifyCanExecuteChanged();DuplicatePresetCommand.NotifyCanExecuteChanged();RestoreDefaultPresetCommand.NotifyCanExecuteChanged();DeletePresetCommand.NotifyCanExecuteChanged();ApplyPresetCommand.NotifyCanExecuteChanged();
        CompareHistoryCommand.NotifyCanExecuteChanged();HistoryDetailsCommand.NotifyCanExecuteChanged();OpenSavedMixerProjectsCommand.NotifyCanExecuteChanged();RefreshEnsembleProposalsCommand.NotifyCanExecuteChanged();SaveEnsembleProposalCommand.NotifyCanExecuteChanged();DeleteEnsembleProposalCommand.NotifyCanExecuteChanged();ViewEnsembleProposalCommand.NotifyCanExecuteChanged();
    }

    public ObservableCollection<StudioPreset> Presets { get; } = [];
    public IReadOnlyList<string> PresetCategories { get; } = ["Fast", "Balanced", "Custom"];
    public IReadOnlyList<string> PresetBackends { get; } = ["cpu", "directml"];
    public IReadOnlyList<int> PresetThreads { get; } = [1,2,4];
    public IReadOnlyList<string> PresetFormats { get; } = ["wav","flac","mp3"];
    [ObservableProperty] private StudioPreset? selectedPreset;
    [ObservableProperty] private string presetName = "My preset";
    [ObservableProperty] private string presetCategory = "Custom";
    [ObservableProperty] private string presetBackend = "cpu";
    [ObservableProperty] private int presetThreadCount = 4;
    [ObservableProperty] private string presetOutputFormat = "wav";
    [ObservableProperty] private bool presetAllowFallback;
    [ObservableProperty] private string presetSummary = "Exact model/adapter settings only. Fast and Balanced are provisional workflow names. High Quality and Max Vocal Removal are unavailable pending quality evidence.";
    partial void OnSelectedPresetChanged(StudioPreset? value)
    {
        ApplyPresetToBatchCommand.NotifyCanExecuteChanged();
        if(value is null)return;
        PresetName=value.Name;PresetCategory=value.Category;PresetBackend=value.Backend;PresetThreadCount=value.ThreadCount;PresetOutputFormat=value.OutputFormat;PresetAllowFallback=value.AllowCpuFallback;
        PresetSummary=$"{value.Summary}\nAdapter {value.AdapterId} v{value.AdapterVersion} · manifest {value.ManifestSha256}\nFixed settings: {value.ModelSettings.GetRawText()} · threads {value.ThreadCount} · export {value.OutputFormat}\n"+
            (Models.Any(m=>m.ModelId==value.ModelId&&m.RevisionId==value.RevisionId&&m.IsVerified)?"Checkpoint present; backend compute admission still applies.":"Referenced revision is not currently verified in the inventory. Detect/refresh Model Manager; no substitution or automatic download.");
    }
    private async Task RefreshPresetsCoreAsync()
    {
        if(_presets is null)return;var selected=SelectedPreset?.PresetId;
        var values=await _presets.ListAsync();Presets.Clear();foreach(var value in values)Presets.Add(value);
        SelectedPreset=Presets.FirstOrDefault(p=>p.PresetId==selected)??Presets.FirstOrDefault();
    }
    private StudioPreset FactoryPreset()
    {
        var model=SelectedModel??throw new EngineException("PRESET_MODEL","Select an approved exact model first.");
        return StudioPresetFormat.Defaults().SingleOrDefault(p=>p.ModelId==model.ModelId&&p.RevisionId==model.RevisionId&&p.ManifestSha256==model.ManifestSha256)
            ??throw new EngineException("PRESET_MODEL","No reviewed factory configuration exists for this exact revision.");
    }
    private StudioPreset EditPreset(StudioPreset value) => value with{Name=PresetName.Trim(),Category=PresetCategory,Backend=PresetBackend,ThreadCount=PresetThreadCount,OutputFormat=PresetOutputFormat,AllowCpuFallback=PresetAllowFallback};
    private async Task SavePresetCoreAsync(StudioPreset value)
    {
        var store=_presets??throw new EngineException("PRESET_STORAGE","Persistent application settings are required.");
        var saved=await store.SaveAsync(value);await RefreshPresetsCoreAsync();SelectedPreset=Presets.Single(p=>p.PresetId==saved.PresetId);InvalidateLifecycle();
        Status="Preset saved with an exact model reference; quality status remains provisional.";
    }
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task RefreshPresetsAsync()=>GuardAsync(RefreshPresetsCoreAsync);
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task CreatePresetAsync()=>GuardAsync(()=>SavePresetCoreAsync(EditPreset(FactoryPreset()) with{PresetId=Guid.NewGuid().ToString("N"),CreatedUtc="",UpdatedUtc=""}));
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task SavePresetAsync()=>GuardAsync(()=>SavePresetCoreAsync(EditPreset(SelectedPreset??throw new EngineException("PRESET_SELECTION","Select a preset to edit or create a new one.")))) ;
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task DuplicatePresetAsync()=>GuardAsync(()=>SavePresetCoreAsync(EditPreset(SelectedPreset??FactoryPreset()) with{PresetId=Guid.NewGuid().ToString("N"),CreatedUtc="",UpdatedUtc="",Category="Custom"}));
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task RestoreDefaultPresetAsync()=>GuardAsync(()=>SavePresetCoreAsync(FactoryPreset() with{PresetId=Guid.NewGuid().ToString("N"),CreatedUtc="",UpdatedUtc=""}));
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task DeletePresetAsync()=>GuardAsync(async()=>
    {
        var p=SelectedPreset??throw new EngineException("PRESET_SELECTION","Select a saved preset.");
        if(!_dialogs.Confirm("Delete preset",$"Delete {p.Name} and release its preset model reference? Pending/running job snapshots, projects and audio remain."))return;
        await _presets!.DeleteAsync(p.PresetId,true);SelectedPreset=null;await RefreshPresetsCoreAsync();InvalidateLifecycle();Status="Preset deleted; audio and job configurations preserved.";
    });
    private async Task ApplyPresetCoreAsync()
    {
        var selected=SelectedPreset??throw new EngineException("PRESET_SELECTION","Select a saved preset.");
        var p=await _presets!.ResolveAsync(selected.PresetId);
        if(p.ExportPolicySha256!=AudioExportPolicy.Sha256)throw new EngineException("PRESET_EXPORT_POLICY","Preset encoder policy differs from the compiled renderer; no configuration was applied.");
        var model=Models.SingleOrDefault(m=>m.ModelId==p.ModelId&&m.RevisionId==p.RevisionId&&m.ManifestSha256==p.ManifestSha256&&m.Sha256==p.CheckpointSha256)
            ??throw new EngineException("PRESET_MODEL","Exact preset dependency unavailable; refresh Model Manager. No other revision was selected.");
        var device=_runtimeDevices.FirstOrDefault(d=>d.Id==p.Backend&&d.Available&&model.SupportedDevices.Contains(d.Id))??throw new EngineException("PRESET_BACKEND","Preset backend is unavailable on this runtime/device; edit an explicit CPU preset instead.");
        if(!OutputFormats.Contains(p.OutputFormat))throw new EngineException("PRESET_EXPORT","Selected verified encoder does not support the preset format.");
        SelectedModel=model;SelectedDevice=device;ProcessingThreadCount=p.ThreadCount;SelectedOutputFormat=p.OutputFormat;AllowCpuFallback=p.AllowCpuFallback;
        Status=$"Applied {p.Name} to the next job setup; started jobs and reconstruction settings remain frozen.";
    }
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task ApplyPresetAsync()=>GuardAsync(ApplyPresetCoreAsync);
    private bool CanApplyPresetToPendingBatch()=>CanBatchSelect()&&SelectedPreset is not null&&RuntimeReady&&MediaReady&&BatchSelection.All(x=>x.CanConfigure);
    [RelayCommand(CanExecute=nameof(CanApplyPresetToPendingBatch))] private Task ApplyPresetToBatchAsync()=>GuardAsync(async()=>
    {
        if(BatchSelection.Count==0||BatchSelection.Any(x=>!x.CanConfigure))throw new EngineException("PRESET_BATCH","Select only pending, unclaimed jobs with no previous attempt.");
        await ApplyPresetCoreAsync();await _batch!.ApplyAsync(BatchSelection.Select(x=>x.JobId).ToArray(),CaptureBatchSettings(),CaptureBatchConfiguration());await RefreshBatchCoreAsync();
        BatchActivity="Preset settings frozen into selected pending job versions; prior versions retained. Preset edits never mutate these snapshots.";
    });
}
