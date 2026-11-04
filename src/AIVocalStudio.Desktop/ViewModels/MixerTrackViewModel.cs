using AIVocalStudio.Core;
using CommunityToolkit.Mvvm.ComponentModel;

namespace AIVocalStudio.Desktop.ViewModels;

public partial class MixerTrackViewModel(MixerProjectTrack reference, TrackMix mix, Action changed) : ObservableObject
{
    public MixerProjectTrack Reference { get; set; } = reference;
    public PcmAudio? Audio { get; set; }
    public string Id => Reference.Id;
    public string Name => Reference.Name;
    public bool IsOriginal => Reference.IsOriginal;
    public bool EditableInMix { get; set; } = !reference.IsOriginal;
    [ObservableProperty] private WaveformData? waveform;
    [ObservableProperty] private string diagnosis = "Loading verified audio…";
    [ObservableProperty] private double gain = mix.Gain;
    [ObservableProperty] private bool muted = mix.Muted;
    [ObservableProperty] private bool solo = mix.Solo;
    [ObservableProperty] private bool enabled = mix.Enabled;
    [ObservableProperty] private double peak;
    public bool Available => Audio is not null;
    public string GainLabel => Gain == 0 ? "−∞ dB" : $"{20 * Math.Log10(Gain):+0.0;-0.0;0.0} dB";
    public TrackMix Parameters => new(Id, Gain, Muted, Solo, Enabled);
    partial void OnGainChanged(double value) { OnPropertyChanged(nameof(GainLabel));changed(); }
    partial void OnMutedChanged(bool value) => changed();
    partial void OnSoloChanged(bool value) => changed();
    partial void OnEnabledChanged(bool value) => changed();
    public void RefreshAvailability() => OnPropertyChanged(nameof(Available));
}
