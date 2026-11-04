using System.ComponentModel;
using System.Windows;
using AIVocalStudio.Desktop.ViewModels;
using Serilog;

namespace AIVocalStudio.Desktop;

public partial class MainWindow : Window
{
    private readonly MainViewModel _model;
    private bool _closing;

    public MainWindow(MainViewModel model)
    {
        InitializeComponent();
        _model = model;
        DataContext = model;
        _model.PropertyChanged += OnModelPropertyChanged;
    }

    private void OnModelPropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName == nameof(MainViewModel.SelectedDestination)) WorkspaceScroll.ScrollToTop();
        if(e.PropertyName==nameof(MainViewModel.BatchViewRevision))
        {
            BatchQueueGrid.SelectedItems.Clear();foreach(var row in _model.BatchSelection)BatchQueueGrid.SelectedItems.Add(row);
        }
        if (e.PropertyName == nameof(MainViewModel.HasResults) && _model.HasResults)
            _ = Dispatcher.BeginInvoke(() => { if (_model.IsVocalRemover && OutputResultsPanel.IsVisible) OutputResultsPanel.BringIntoView(); });
    }

    private void OnBatchSelectionChanged(object sender,System.Windows.Controls.SelectionChangedEventArgs e) => _model.SetBatchSelection(BatchQueueGrid.SelectedItems.Cast<AIVocalStudio.Core.BatchQueueEntry>().ToArray());

    private async void OnLoaded(object sender, RoutedEventArgs e) => await _model.InitializeAsync();

    private void OnDragOver(object sender, DragEventArgs e)
    {
        e.Effects = !_model.IsBusy && e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None;
        e.Handled = true;
    }

    private async void OnDrop(object sender, DragEventArgs e)
    {
        if (_model.IsBusy) return;
        if (e.Data.GetData(DataFormats.FileDrop) is string[] files)
        {
            if(_model.IsBatch)await _model.ImportBatchPathsAsync(files);else if(_model.IsMultiStem)await _model.ImportMixerPathsAsync(files);else await _model.ImportPathsAsync(files);
        }
        e.Handled = true;
    }

    private async void OnClosing(object? sender, CancelEventArgs e)
    {
        if (_closing) return;
        if (!_model.ConfirmMixerClose()) { e.Cancel = true;return; }
        e.Cancel = true;
        IsEnabled = false;
        _model.PropertyChanged -= OnModelPropertyChanged;
        try { await _model.DisposeAsync(); }
        catch (Exception ex) { Log.Error(ex, "Worker shutdown failed"); }
        finally
        {
            _closing = true;
            // Queue the second close even when disposal completes synchronously.
            _ = Dispatcher.BeginInvoke(Close);
        }
    }
}
