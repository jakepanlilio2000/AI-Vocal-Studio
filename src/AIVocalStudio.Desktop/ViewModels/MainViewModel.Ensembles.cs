using System.Collections.ObjectModel;
using System.Text.Json;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public sealed record EnsembleProposalItem(string Id,string Summary);
public partial class MainViewModel
{
    private string? _comparisonAJob,_comparisonBJob,_comparisonTarget;
    public ObservableCollection<EnsembleProposalItem> EnsembleProposals {get;}=[];
    [ObservableProperty] private EnsembleProposalItem? selectedEnsembleProposal;
    [ObservableProperty] private string ensembleSummary="Processing unavailable: MDX residual vocals and UMX direct vocals need phase/gain/quality evaluation. Same length alone does not qualify a combination. No component is rerun automatically.";
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task RefreshEnsembleProposalsAsync()=>GuardAsync(RefreshEnsembleCoreAsync);
    private async Task RefreshEnsembleCoreAsync()
    {
        if(_history is null)return;
        var result=await _history.OperateAsync(HistoryPython,"ensemble_list",new{});EnsembleProposals.Clear();
        foreach(var p in result.GetProperty("plans").EnumerateArray())EnsembleProposals.Add(new(p.GetProperty("ensemble_id").GetString()!, $"{p.GetProperty("ensemble_id").GetString()} · {p.GetProperty("target").GetString()} · proposal only · {p.GetProperty("created_utc").GetString()}"));
    }
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task SaveEnsembleProposalAsync()=>GuardAsync(async()=>
    {
        if(!Mixer.ComparisonReady||Mixer.ResultJobId!=_comparisonAJob||_comparisonAJob is null||_comparisonBJob is null||_comparisonTarget!="vocals")
            throw new EngineException("ENSEMBLE_SELECTION","Open result A, set both A/B targets to vocals, then use a compatible different model's History result as B. Prepare and inspect the real comparison first.");
        var result=await _history!.OperateAsync(HistoryPython,"ensemble_save_draft",new{ensemble_id=Guid.NewGuid().ToString("N"),job_ids=new[]{_comparisonAJob,_comparisonBJob},target="vocals",weights=new[]{.5,.5}});
        EnsembleSummary=JsonSerializer.Serialize(result.GetProperty("plan"),new JsonSerializerOptions{WriteIndented=true});await RefreshEnsembleCoreAsync();InvalidateLifecycle();
        Status="Proposal saved with protected exact components; processing remains unavailable. No ensemble result, attempt or quality claim was created.";
    });
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task DeleteEnsembleProposalAsync()=>GuardAsync(async()=>
    {
        var selected=SelectedEnsembleProposal??throw new EngineException("ENSEMBLE_SELECTION","Select a retained proposal.");
        if(!_dialogs.Confirm("Delete ensemble proposal","Release this proposal's component model/result references? Component audio, job history and other references remain."))return;
        await _history!.OperateAsync(HistoryPython,"ensemble_delete_draft",new{ensemble_id=selected.Id,confirmed=true});await RefreshEnsembleCoreAsync();InvalidateLifecycle();Status="Proposal metadata removed; component files preserved.";
    });
    [RelayCommand(CanExecute=nameof(CanConnect))] private Task ViewEnsembleProposalAsync()=>GuardAsync(async()=>
    {
        var selected=SelectedEnsembleProposal??throw new EngineException("ENSEMBLE_SELECTION","Select a retained proposal.");
        var result=await _history!.OperateAsync(HistoryPython,"ensemble_read_draft",new{ensemble_id=selected.Id});
        EnsembleSummary=JsonSerializer.Serialize(result.GetProperty("plan"),new JsonSerializerOptions{WriteIndented=true});
    });
}
