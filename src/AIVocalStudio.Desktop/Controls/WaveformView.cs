using System.Windows;
using System.Windows.Input;
using System.Windows.Media;
using AIVocalStudio.Core;

namespace AIVocalStudio.Desktop.Controls;

/// <summary>Retained drawing of reduced real samples; no sample I/O, per-sample elements or audio clock.</summary>
public sealed class WaveformView : FrameworkElement
{
    private static readonly Brush Wave = Frozen("#62D7C1"), Muted = Frozen("#71869C"), Playhead = Frozen("#F5C77E");
    private static Brush Frozen(string color) { var brush = (SolidColorBrush)new BrushConverter().ConvertFromString(color)!;brush.Freeze();return brush; }
    public static readonly DependencyProperty DataProperty = DependencyProperty.Register(nameof(Data), typeof(WaveformData), typeof(WaveformView), new FrameworkPropertyMetadata(null, FrameworkPropertyMetadataOptions.AffectsRender));
    public static readonly DependencyProperty PositionSecondsProperty = DependencyProperty.Register(nameof(PositionSeconds), typeof(double), typeof(WaveformView), new FrameworkPropertyMetadata(0d, FrameworkPropertyMetadataOptions.AffectsRender));
    public static readonly DependencyProperty SeekSecondsProperty = DependencyProperty.Register(nameof(SeekSeconds), typeof(double), typeof(WaveformView), new FrameworkPropertyMetadata(0d, FrameworkPropertyMetadataOptions.BindsTwoWayByDefault));
    public static readonly DependencyProperty ZoomProperty = DependencyProperty.Register(nameof(Zoom), typeof(double), typeof(WaveformView), new FrameworkPropertyMetadata(1d, FrameworkPropertyMetadataOptions.AffectsRender | FrameworkPropertyMetadataOptions.BindsTwoWayByDefault));
    public static readonly DependencyProperty StartSecondsProperty = DependencyProperty.Register(nameof(StartSeconds), typeof(double), typeof(WaveformView), new FrameworkPropertyMetadata(0d, FrameworkPropertyMetadataOptions.AffectsRender | FrameworkPropertyMetadataOptions.BindsTwoWayByDefault));
    public static readonly DependencyProperty TimelineDurationProperty = DependencyProperty.Register(nameof(TimelineDuration), typeof(double), typeof(WaveformView), new FrameworkPropertyMetadata(0d, FrameworkPropertyMetadataOptions.AffectsRender));
    public WaveformData? Data { get => (WaveformData?)GetValue(DataProperty);set => SetValue(DataProperty, value); }
    public double PositionSeconds { get => (double)GetValue(PositionSecondsProperty);set => SetValue(PositionSecondsProperty, value); }
    public double SeekSeconds { get => (double)GetValue(SeekSecondsProperty);set => SetValue(SeekSecondsProperty, value); }
    public double Zoom { get => (double)GetValue(ZoomProperty);set => SetValue(ZoomProperty, value); }
    public double StartSeconds { get => (double)GetValue(StartSecondsProperty);set => SetValue(StartSecondsProperty, value); }
    public double TimelineDuration { get => (double)GetValue(TimelineDurationProperty);set => SetValue(TimelineDurationProperty, value); }
    public WaveformView() { MinHeight = 100;Focusable = true;System.Windows.Automation.AutomationProperties.SetName(this, "Real stereo waveform: click or arrows to seek; mouse wheel to zoom, Shift wheel to pan"); }
    protected override void OnRender(DrawingContext drawing)
    {
        base.OnRender(drawing);drawing.DrawRectangle(FrozenBackground, null, new Rect(RenderSize));
        var data = Data;if (data is null || ActualWidth < 2 || ActualHeight < 2) return;
        var viewport = WaveformViewport.Window(TimelineDuration > 0 ? TimelineDuration : data.DurationSeconds, Zoom, StartSeconds);var duration = viewport.Span;var start = viewport.Start;
        var framesPerPixel = duration * data.SampleRate / ActualWidth;var level = data.Levels.LastOrDefault(x => x.FramesPerBucket <= framesPerPixel) ?? data.Levels[0];
        var points = level.MinMax.Span;var first = (int)(start * data.SampleRate / level.FramesPerBucket);var last = Math.Min(level.Buckets, (int)Math.Ceiling((start + duration) * data.SampleRate / level.FramesPerBucket));
        var pen = new Pen(Wave, 1);var amplitude = Math.Max(1, (ActualHeight - 25) / 4);
        for (var i = first; i < last; i++)
        {
            var x = (i * (double)level.FramesPerBucket / data.SampleRate - start) / duration * ActualWidth;
            for (var channel = 0; channel < 2; channel++)
            {
                var center = 23 + amplitude * (1 + channel * 2);var offset = i * 4 + channel * 2;
                drawing.DrawLine(pen, new Point(x, center - Math.Clamp(points[offset + 1], -1, 1) * amplitude), new Point(x, center - Math.Clamp(points[offset], -1, 1) * amplitude));
            }
        }
        var tick = Math.Pow(10, Math.Floor(Math.Log10(Math.Max(.01, duration / 6))));if (duration / tick > 12) tick *= 2;
        for (var time = Math.Ceiling(start / tick) * tick; time <= start + duration; time += tick)
        {
            var x = (time - start) / duration * ActualWidth;
            var text = new FormattedText(TimeSpan.FromSeconds(time).ToString(duration < 10 ? @"m\:ss\.ff" : @"m\:ss"), System.Globalization.CultureInfo.CurrentCulture, FlowDirection.LeftToRight, new Typeface("Segoe UI"), 10, Muted, VisualTreeHelper.GetDpi(this).PixelsPerDip);
            drawing.DrawText(text, new Point(Math.Clamp(x + 2, 0, Math.Max(0, ActualWidth - 42)), 2));
        }
        var position = (PositionSeconds - start) / duration * ActualWidth;if (position >= 0 && position <= ActualWidth) drawing.DrawLine(new Pen(Playhead, 1.5), new Point(position, 20), new Point(position, ActualHeight));
    }
    private static readonly Brush FrozenBackground = Frozen("#0C1420");
    protected override void OnMouseLeftButtonDown(MouseButtonEventArgs e)
    {
        base.OnMouseLeftButtonDown(e);Focus();if (Data is not { } data) return;
        SetCurrentValue(SeekSecondsProperty, WaveformViewport.TimeAt(TimelineDuration > 0 ? TimelineDuration : data.DurationSeconds, Zoom, StartSeconds, e.GetPosition(this).X / Math.Max(1, ActualWidth)));e.Handled = true;
    }
    protected override void OnMouseWheel(MouseWheelEventArgs e)
    {
        if (Data is not { } data) return;
        if (Keyboard.Modifiers.HasFlag(ModifierKeys.Shift)) SetCurrentValue(StartSecondsProperty, Math.Clamp(StartSeconds - Math.Sign(e.Delta) * data.DurationSeconds / Math.Clamp(Zoom, 1, 128) / 4, 0, data.DurationSeconds));
        else SetCurrentValue(ZoomProperty, Math.Clamp(Zoom * (e.Delta > 0 ? 1.5 : 1 / 1.5), 1, 128));e.Handled = true;
    }
    protected override void OnKeyDown(KeyEventArgs e)
    {
        if (Data is not { } data) return;
        if (e.Key is Key.Left or Key.Right or Key.Home or Key.End)
        { SetCurrentValue(SeekSecondsProperty, e.Key == Key.Home ? 0d : e.Key == Key.End ? data.DurationSeconds : Math.Clamp(PositionSeconds + (e.Key == Key.Left ? -1 : 1), 0, data.DurationSeconds));e.Handled = true; }
        base.OnKeyDown(e);
    }
}
