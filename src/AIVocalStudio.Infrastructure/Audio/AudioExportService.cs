using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

/// <summary>Frozen renderer + shared encoder policy, full decoded verification and no-replace directory publication.</summary>
public sealed class AudioExportService(IMediaProcessRunner? runner = null, Func<string,long>? availableStorage = null)
{
    private readonly IMediaProcessRunner _runner = runner ?? new MediaProcessRunner();
    public Task<AudioMixExport> ExportAsync(MixerAudioTrack[] tracks, MixerSettings settings,
        ValidatedMediaTools tools, string destination, string format, string selection,
        IProgress<AudioExportProgress>? progress, CancellationToken token, string? projectId = null, MixerProject? projectSnapshot = null) => Task.Run(async () =>
    {
        if (!tools.Codecs.Any(c => c.OutputFormat == format && c.EncoderTested) || format is not ("wav" or "flac" or "mp3"))
            throw new EngineException("ENCODER_UNAVAILABLE", "Select an encoder actually validated by the current media pair.");
        if (projectSnapshot is not null)
        {
            projectSnapshot = MixerProjectFormat.Read(JsonSerializer.Serialize(projectSnapshot, MixerProjectFormat.Json));
            if (projectSnapshot.ProjectId != projectId) throw new EngineException("PROJECT_IDENTITY", "Export project snapshot and UUID differ.");
        }
        var ids = selection == "all_stems" ? tracks.Where(t => !t.IsOriginal).Select(t => t.Id).ToArray() : new[] { selection };
        if (ids.Length == 0 || ids.Any(id => id != "mix" && !tracks.Any(t => t.Id == id)) || ids.Any(id => id.Any(c => !char.IsAsciiLetterOrDigit(c) && c != '_')))
            throw new EngineException("EXPORT_SELECTION", "Select an available declared stem or the custom mix.");
        destination = AudioCache.LocalPath(destination);Directory.CreateDirectory(destination);
        var frames = tracks.Max(t => t.Audio.Frames);var required = checked(frames * 8 * (ids.Length + 2) + 256L * 1024 * 1024);
        var free = availableStorage?.Invoke(destination) ?? new DriveInfo(Path.GetPathRoot(destination)!).AvailableFreeSpace;
        if (free < required) throw new EngineException("EXPORT_STORAGE", "Insufficient output space for render, encoded files, verification and the 256 MiB reserve.");
        await AudioMediaService.VerifyToolsAsync(tools, token).ConfigureAwait(false);
        var exportId = Guid.NewGuid().ToString("N");var stage = Path.Combine(destination, ".avs-mix-" + exportId + ".partial");var published = Path.Combine(destination, "mix-" + exportId);
        Directory.CreateDirectory(stage);var owned = new HashSet<string>();var guards = new List<FileStream>();var files = new List<AudioExportFile>();var renderSettings = new Dictionary<string,MixerSettings>();long clipped = 0;var watch = Stopwatch.StartNew();var moved = false;
        try
        {
            foreach (var audio in tracks.Select(t => t.Audio).DistinctBy(t => t.SourcePath))
            {
                var guard = new FileStream(AudioCache.LocalPath(audio.SourcePath), FileMode.Open, FileAccess.Read, FileShare.Read, 65536, true);guards.Add(guard);
                if (!Convert.ToHexString(await SHA256.HashDataAsync(guard, token).ConfigureAwait(false)).Equals(audio.SourceSha256, StringComparison.OrdinalIgnoreCase)) throw new EngineException("AUDIO_CHANGED", "Referenced source/stem changed; export was refused.");
            }
            foreach (var id in ids)
            {
                var current = id == "mix" ? settings with { Audition = "mix", Tracks = settings.Tracks.ToArray() }
                    : settings with { Audition = id, MasterGain = 1, MasterMuted = false, Tracks = settings.Tracks.ToArray() };
                renderSettings[id] = current;
                using var mixer = new AlignedMixer(tracks, current);var raw = Path.Combine(stage, id + ".pcm");owned.Add(raw);
                var samples = new float[8192];var bytes = new byte[8192 * 4];
                await using (var output = new FileStream(raw, FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536, true))
                {
                    long frame = 0;
                    while (frame < mixer.Frames)
                    {
                        token.ThrowIfCancellationRequested();var count = mixer.Read(frame, samples);MemoryMarshal.AsBytes(samples.AsSpan(0, count)).CopyTo(bytes);
                        await output.WriteAsync(bytes.AsMemory(0, count * 4), token).ConfigureAwait(false);frame += count / 2;
                        if (frame % (4096 * 16) == 0 || frame == mixer.Frames) progress?.Report(new("rendering_" + id, frame, mixer.Frames));
                    }
                    output.Flush(true);
                }
                clipped += mixer.Meters().ClippedSamples;
                var encoded = Path.Combine(stage, id + "." + format);owned.Add(encoded);
                var args = new List<string> { "-v", "error", "-nostdin", "-n", "-f", "f32le", "-ar", "44100", "-ac", "2", "-i", raw, "-map_metadata", "-1" };args.AddRange(AudioExportPolicy.Arguments(format));args.Add(encoded);
                progress?.Report(new("encoding_" + id, 0, mixer.Frames));await FfmpegProgressRunner.RunAsync(_runner,tools.Ffmpeg.Path,args,mixer.Frames,44100,progress,"encoding_"+id,token).ConfigureAwait(false);
                var verification = Path.Combine(stage, id + ".verify.pcm");owned.Add(verification);progress?.Report(new("verifying_" + id, 0, mixer.Frames));
                files.Add(await AudioMediaService.ValidateEncodedAsync(encoded, id, verification, tools, mixer.Frames, token, _runner).ConfigureAwait(false));File.Delete(raw);File.Delete(verification);
            }
            await AudioMediaService.VerifyToolsAsync(tools, token).ConfigureAwait(false);
            var manifest = Path.Combine(stage, ".avs-mix-export.json");owned.Add(manifest);
            await using (var file = new FileStream(manifest, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                await JsonSerializer.SerializeAsync(file, new { schema_version = 1, product = "AIVocalStudio.MixExport", export_id = exportId, project_id = projectId, created_utc = DateTimeOffset.UtcNow,
                    dsp_policy = "mix-f64-hardclip-v1", encoder_policy = "audio-export-v1", encoder_policy_sha256 = AudioExportPolicy.Sha256,
                    requested_settings = settings, render_settings = renderSettings, project_snapshot = projectSnapshot, selection, files,
                    source_references = tracks.Select(t => new { t.Id, t.Audio.SourcePath, t.Audio.SourceSha256, t.Audio.PcmSha256, t.Audio.Frames }), clipped_samples = clipped, media_tools = tools }, MixerProjectFormat.Json, token).ConfigureAwait(false);file.Flush(true);
            }
            token.ThrowIfCancellationRequested();Directory.Move(stage, published);moved = true;
            return new AudioMixExport(exportId, published, files.ToArray(), "mix-f64-hardclip-v1", clipped, watch.Elapsed.TotalSeconds);
        }
        finally
        {
            foreach (var guard in guards) guard.Dispose();
            if (!moved)
            {
                AudioCache.LocalPath(stage);
                foreach (var file in owned) { AudioCache.LocalPath(file);if (File.Exists(file)) File.Delete(file); }
                if (!Directory.EnumerateFileSystemEntries(stage).Any()) Directory.Delete(stage); // Unknown files are deliberately retained.
            }
        }
    }, token);
}
