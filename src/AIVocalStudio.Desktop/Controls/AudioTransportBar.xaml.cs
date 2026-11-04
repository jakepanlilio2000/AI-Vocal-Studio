using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using AIVocalStudio.Desktop.ViewModels;
namespace AIVocalStudio.Desktop.Controls;

public partial class AudioTransportBar : UserControl
{
    private BindingBase? _positionBinding;
    public AudioTransportBar() => InitializeComponent();
    private void BeginSeek()
    {
        if (_positionBinding is not null) return;
        _positionBinding = BindingOperations.GetBindingBase(SeekSlider, Slider.ValueProperty);
        var value = SeekSlider.Value;BindingOperations.ClearBinding(SeekSlider, Slider.ValueProperty);SeekSlider.Value = value;
    }
    private void EndSeek()
    {
        if (_positionBinding is null) return;
        var value = SeekSlider.Value;var binding = _positionBinding;_positionBinding = null;BindingOperations.SetBinding(SeekSlider, Slider.ValueProperty, binding);
        if (DataContext is MixerViewModel mixer) mixer.SeekToCommand.Execute(value);
    }
    private void OnSeekBegin(object sender, MouseButtonEventArgs e) => BeginSeek();
    private void OnSeekEnd(object sender, MouseButtonEventArgs e) => EndSeek();
    private void OnSeekCaptureLost(object sender, MouseEventArgs e) => EndSeek();
    private void OnSeekKeyBegin(object sender, KeyEventArgs e) { if (e.Key is Key.Left or Key.Right or Key.Home or Key.End or Key.PageDown or Key.PageUp) BeginSeek(); }
    private void OnSeekKeyEnd(object sender, KeyEventArgs e) => EndSeek();
}
