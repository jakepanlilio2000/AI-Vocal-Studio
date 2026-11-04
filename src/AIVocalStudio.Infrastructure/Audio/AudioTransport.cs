using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using AIVocalStudio.Core;
using NAudio.CoreAudioApi;
using NAudio.Wave;

namespace AIVocalStudio.Infrastructure;

/// <summary>One WASAPI clock/device. Disk reads/rendering run on a separate bounded producer.</summary>
[SupportedOSPlatform("windows")]
public sealed class AudioTransport : IAudioReconfigurableTransport
{
    private readonly SemaphoreSlim _control = new(1);
    private IAudioRenderSource? _source;
    private WasapiOut? _output;
    private MMDevice? _device;
    private FloatRing? _ring;
    private CancellationTokenSource? _producerCancellation;
    private Task? _producer;
    private long _epoch, _position, _seekVersion, _underruns;
    private string _state = "empty", _diagnosis = "", _deviceId = "";
    private bool _disposed;

    public Task<IReadOnlyList<AudioDeviceChoice>> DevicesAsync() => Task.Run<IReadOnlyList<AudioDeviceChoice>>(() =>
    {
        using var enumerator = new MMDeviceEnumerator();var devices = new List<AudioDeviceChoice>();
        foreach (var device in enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active))
            using (device) devices.Add(new(device.ID, device.FriendlyName));
        return devices;
    });

    public TransportSnapshot Snapshot()
    {
        var position = Interlocked.Read(ref _position);var output = _output;var source = _source;
        if (_state == "playing" && output is not null && source is not null)
        {
            try
            {
                // WasapiOut reports the actual output-format clock, including its shared-mode resampler.
                var seconds = output.GetPosition() / (double)output.OutputWaveFormat.AverageBytesPerSecond;
                position = Math.Clamp(_epoch + (long)(seconds * source.SampleRate), _epoch, Math.Min(source.Frames, _epoch + (_ring?.ConsumedSamples ?? 0) / 2));
            }
            catch (Exception ex) when (ex is COMException or ObjectDisposedException or InvalidOperationException) { }
        }
        return new(_state, position, source?.Frames ?? 0, source?.SampleRate ?? 44100, _deviceId, _diagnosis, Interlocked.Read(ref _underruns));
    }

    private async Task ControlAsync(Func<Task> action)
    {
        await _control.WaitAsync().ConfigureAwait(false);
        try { ObjectDisposedException.ThrowIf(_disposed, this);await action().ConfigureAwait(false); }
        finally { _control.Release(); }
    }
    public Task LoadAsync(IAudioRenderSource source) => ControlAsync(async () =>
    {
        if (source.SampleRate is not (44100 or 48000) || source.Frames <= 0) { source.Dispose();throw new EngineException("PLAYBACK_FORMAT", "Load positive aligned 44.1/48 kHz stereo PCM."); }
        await CloseOutputAsync().ConfigureAwait(false);_source?.Dispose();_source = source;_position = 0;_state = "stopped";_diagnosis = "";
    });
    public Task UnloadAsync() => ControlAsync(async () =>
    { await CloseOutputAsync().ConfigureAwait(false);_source?.Dispose();_source = null;_position = 0;_state = "empty"; });
    public Task PlayAsync(string? deviceId = null) => ControlAsync(async () =>
    {
        if (_source is null) throw new EngineException("PLAYBACK_EMPTY", "Open audio first.");
        if (_state == "playing" && (deviceId is null || deviceId == _deviceId)) return;
        if (_position >= _source.Frames) _position = 0;
        await StartOutputAsync(deviceId ?? (_deviceId.Length == 0 ? null : _deviceId)).ConfigureAwait(false);
    });
    public Task PauseAsync() => ControlAsync(async () =>
    {
        _position = Snapshot().PositionFrames;await CloseOutputAsync().ConfigureAwait(false);_state = _source is null ? "empty" : "paused";
    });
    public Task ReconfigureAsync(Action update, bool resume) => ControlAsync(async () =>
    {
        if(_source is null)throw new EngineException("PLAYBACK_EMPTY","Open audio before changing its routing.");
        var playing=_state=="playing";_position=Snapshot().PositionFrames;
        await CloseOutputAsync().ConfigureAwait(false);_state="paused";
        update();
        if(resume&&playing&&_position<_source.Frames)await StartOutputAsync(_deviceId.Length==0?null:_deviceId).ConfigureAwait(false);
    });
    public Task StopAsync() => ControlAsync(async () =>
    {
        await CloseOutputAsync().ConfigureAwait(false);_position = 0;_state = _source is null ? "empty" : "stopped";
    });
    public Task SeekAsync(long frame)
    {
        var version = Interlocked.Increment(ref _seekVersion);
        return ControlAsync(async () =>
        {
            if (version != Interlocked.Read(ref _seekVersion) || _source is null) return;
            var resume = _state == "playing";await CloseOutputAsync().ConfigureAwait(false);_position = Math.Clamp(frame, 0, _source.Frames);
            _state = "paused";
            if (resume && _position < _source.Frames) await StartOutputAsync(_deviceId.Length == 0 ? null : _deviceId).ConfigureAwait(false);
        });
    }
    public Task SelectDeviceAsync(string? deviceId) => ControlAsync(async () =>
    {
        var resume = _state == "playing";_position = Snapshot().PositionFrames;await CloseOutputAsync().ConfigureAwait(false);_deviceId = deviceId ?? "";_state = _source is null ? "empty" : "paused";
        if (resume) await StartOutputAsync(deviceId).ConfigureAwait(false);
    });

    private async Task StartOutputAsync(string? deviceId)
    {
        await CloseOutputAsync().ConfigureAwait(false);
        var source = _source!;_epoch = _position;_diagnosis = "";
        var ring = new FloatRing(source.SampleRate, 32768);_ring = ring;
        var cancellation = new CancellationTokenSource();_producerCancellation = cancellation;
        var primed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        _producer = Task.Run(() =>
        {
            var buffer = new float[4096];var frame = _epoch;
            try
            {
                while (!cancellation.IsCancellationRequested && frame < source.Frames)
                {
                    if (ring.FreeSamples < buffer.Length) { cancellation.Token.WaitHandle.WaitOne(2);continue; }
                    var count = source.Read(frame, buffer);
                    if (count <= 0 || count % 2 != 0) throw new EngineException("PLAYBACK_TRUNCATED", "A track ended before the common timeline.");
                    ring.Write(buffer.AsSpan(0, count));frame += count / 2;
                    if (ring.AvailableSamples >= 8192) primed.TrySetResult();
                }
                ring.Ended = true;primed.TrySetResult();
            }
            catch (Exception ex) { ring.Error = ex.Message;ring.Ended = true;primed.TrySetException(ex); }
        });
        try
        {
            await primed.Task.WaitAsync(TimeSpan.FromSeconds(10)).ConfigureAwait(false);
            await Task.Run(() =>
            {
                using var enumerator = new MMDeviceEnumerator();
                _device = deviceId is null ? enumerator.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia) : enumerator.GetDevice(deviceId);
                if (_device.State != DeviceState.Active) throw new EngineException("AUDIO_DEVICE", "Output device is unavailable. Select an active device and Play again.");
                _deviceId = _device.ID;
                var output = new WasapiOut(_device, AudioClientShareMode.Shared, true, 80);_output = output;
                output.Init(ring);
                output.PlaybackStopped += (_, args) =>
                {
                    if (!ReferenceEquals(_output, output)) return;
                    if (ring.Underrun) Interlocked.Increment(ref _underruns);
                    if (args.Exception is not null || ring.Error is not null || ring.Underrun)
                    { _diagnosis = args.Exception?.Message ?? ring.Error ?? "Read-ahead underrun. Playback stopped; retry or select another output device.";_position = Math.Min(source.Frames, _epoch + ring.ConsumedSamples / 2);_state = "faulted"; }
                    else { _position = source.Frames;_state = "ended"; }
                };
                _state = "playing";output.Play();
            }).ConfigureAwait(false);
        }
        catch (Exception ex)
        {
            await CloseOutputAsync().ConfigureAwait(false);_state = "faulted";_diagnosis = "Audio output could not start: " + ex.Message;
            throw new EngineException("AUDIO_DEVICE", _diagnosis);
        }
    }
    private async Task CloseOutputAsync()
    {
        var output = _output;_output = null;
        if (output is not null) await Task.Run(() => { try { output.Stop(); } finally { output.Dispose(); } }).ConfigureAwait(false);
        _producerCancellation?.Cancel();
        if (_producer is not null) await _producer.ConfigureAwait(false);
        _producer = null;_producerCancellation?.Dispose();_producerCancellation = null;_ring = null;
        _device?.Dispose();_device = null;
    }
    public async ValueTask DisposeAsync()
    {
        await _control.WaitAsync().ConfigureAwait(false);
        try { if (_disposed) return;_disposed = true;await CloseOutputAsync().ConfigureAwait(false);_source?.Dispose();_source = null;_state = "empty"; }
        finally { _control.Release(); }
    }

    /// <summary>SPSC bounded ring: callback only copies existing samples, without locks, allocation or I/O.</summary>
    private sealed class FloatRing(int sampleRate, int capacity) : IWaveProvider
    {
        private readonly float[] _samples = new float[capacity];
        private long _written, _read;
        public volatile bool Ended;
        public volatile bool Underrun;
        public string? Error;
        public WaveFormat WaveFormat { get; } = WaveFormat.CreateIeeeFloatWaveFormat(sampleRate, 2);
        public long ConsumedSamples => Interlocked.Read(ref _read);
        public int AvailableSamples => (int)(Interlocked.Read(ref _written) - Interlocked.Read(ref _read));
        public int FreeSamples => capacity - AvailableSamples;
        public void Write(ReadOnlySpan<float> samples)
        {
            var position = Interlocked.Read(ref _written);var index = (int)(position % capacity);var first = Math.Min(samples.Length, capacity - index);
            samples[..first].CopyTo(_samples.AsSpan(index));samples[first..].CopyTo(_samples);Interlocked.Add(ref _written, samples.Length);
        }
        public int Read(byte[] buffer, int offset, int count)
        {
            var destination = MemoryMarshal.Cast<byte, float>(buffer.AsSpan(offset, count - count % 8));var available = Math.Min(destination.Length, AvailableSamples);
            if (available == 0) { if (!Ended) Underrun = true;return 0; }
            var position = Interlocked.Read(ref _read);var index = (int)(position % capacity);var first = Math.Min(available, capacity - index);
            _samples.AsSpan(index, first).CopyTo(destination);_samples.AsSpan(0, available - first).CopyTo(destination[first..]);Interlocked.Add(ref _read, available);return available * 4;
        }
    }
}
