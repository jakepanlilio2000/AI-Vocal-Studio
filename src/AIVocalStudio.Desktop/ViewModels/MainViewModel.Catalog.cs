using System.ComponentModel;
using System.Windows.Data;
using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MainViewModel
{
    private ModelSelection? _modelSelection;
    private bool _applyingInventory;
    private Task _selectionSave = Task.CompletedTask;
    public ICollectionView CatalogModels { get; }
    public IReadOnlyList<string> CatalogArchitectures { get; } = ["All architectures", "mdx_net", "open_unmix", "bs_roformer", "melband_roformer", "vr", "demucs"];
    public IReadOnlyList<string> CatalogStates { get; } = ["All states", "Installed", "Available", "Unavailable"];
    [ObservableProperty] private string catalogSearch = "";
    [ObservableProperty] private string catalogArchitecture = "All architectures";
    [ObservableProperty] private string catalogState = "All states";
    [ObservableProperty] private StudioModel? catalogPreview;
    public string SelectedRevisionSummary => SelectedModel?.RevisionSummary ?? (_modelSelection is null ? "No revision selected" : $"{_modelSelection.ModelId} / {_modelSelection.RevisionId} · unavailable; refresh required");
    public string CatalogCountSummary => $"{CatalogModels.Cast<StudioModel>().Count()} matching revisions. Reviewed MDX and UMX-HQ revisions are operational when installed. No matching item means no reviewed checkpoint in that filter.";

    private void RefreshCatalogFilter()
    {
        CatalogModels.Refresh();
        OnPropertyChanged(nameof(CatalogCountSummary));
    }
    partial void OnCatalogSearchChanged(string value) => RefreshCatalogFilter();
    partial void OnCatalogArchitectureChanged(string value) => RefreshCatalogFilter();
    partial void OnCatalogStateChanged(string value) => RefreshCatalogFilter();
    partial void OnCatalogPreviewChanged(StudioModel? value)
    {
        UseCatalogRevisionCommand.NotifyCanExecuteChanged();
        DownloadModelCommand.NotifyCanExecuteChanged();
        RetryDownloadCommand.NotifyCanExecuteChanged();
        InvalidateLifecycle();
        if (!_applyingInventory) _transferRestoreTask = RestoreTransferAsync();
    }
    private bool CanUseCatalogRevision() => !IsBusy && CatalogPreview is not null;

    [RelayCommand(CanExecute = nameof(CanUseCatalogRevision))]
    private Task UseCatalogRevisionAsync() => GuardAsync(async () =>
    {
        SelectedModel = CatalogPreview;
        await _selectionSave;
        await RestoreTransferAsync();
        Status = SelectedModel?.IsVerified == true ? "Exact model revision selected" : "Selected revision is unavailable for processing; review its details";
    });

    private async Task SaveSelectionAsync(ModelSelection selected, Task previous)
    {
        await previous;
        if (_settings is not IModelSelectionStore store) return;
        try { await store.SaveModelSelectionAsync(selected); }
        catch (Exception ex)
        {
            ErrorMessage = "Could not save model selection: " + ex.Message;
            _log.Error(ex, "Saving exact model revision failed");
        }
    }

    private async Task ApplyInventoryAsync(IReadOnlyList<StudioModel> models)
    {
        var preview = CatalogPreview?.Identity;
        var resolved = ModelCatalogPolicy.Resolve(models, _modelSelection);
        _applyingInventory = true;
        try
        {
            Models.Clear();
            foreach (var model in models) Models.Add(model);
            InstalledModels.Clear();
            foreach (var model in models.Where(m => m.IsVerified)) InstalledModels.Add(model);
            if (resolved is not null && !Models.Contains(resolved)) Models.Add(resolved);
            SelectedModel = resolved;
            CatalogPreview = models.FirstOrDefault(m => m.Identity == preview) ?? resolved;
            // Adopt only the manifest's explicit default for legacy settings, once.
            if (_modelSelection is null && resolved is not null)
            {
                _modelSelection = resolved.Identity;
                _selectionSave = SaveSelectionAsync(_modelSelection, _selectionSave);
            }
        }
        finally { _applyingInventory = false; }
        RefreshCatalogFilter();
        OnPropertyChanged(nameof(SelectedRevisionSummary));
        await _selectionSave;
        await RestoreTransferAsync();
        UpdateLifecycleCommands();
    }
}
