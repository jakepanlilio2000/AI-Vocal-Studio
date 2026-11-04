using System.Windows;
using System.Windows.Controls;

namespace AIVocalStudio.Desktop.Controls;

public partial class AudioPreviewPanel : UserControl
{
    public static readonly DependencyProperty TitleProperty = DependencyProperty.Register(nameof(Title), typeof(string), typeof(AudioPreviewPanel), new PropertyMetadata("Audio preview"));
    public static readonly DependencyProperty FileLabelProperty = DependencyProperty.Register(nameof(FileLabel), typeof(string), typeof(AudioPreviewPanel), new PropertyMetadata("No audio selected"));
    public string Title { get => (string)GetValue(TitleProperty); set => SetValue(TitleProperty, value); }
    public string FileLabel { get => (string)GetValue(FileLabelProperty); set => SetValue(FileLabelProperty, value); }
    public AudioPreviewPanel() => InitializeComponent();
}
