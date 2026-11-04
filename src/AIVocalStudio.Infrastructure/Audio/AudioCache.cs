using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

/// <summary>Only the named, marked cache is managed. Unknown files and reparse points are retained/refused.</summary>
public sealed class AudioCache
{
    public string Root { get; }
    public long BudgetBytes { get; }
    public AudioCache(string root, long budgetBytes)
    {
        Root = LocalPath(root); BudgetBytes = budgetBytes;
        Directory.CreateDirectory(Root);
        var marker = Path.Combine(Root, ".avs-audio-cache.json");
        LocalPath(marker);
        if (!File.Exists(marker))
        {
            if (Directory.EnumerateFileSystemEntries(Root).Any()) throw new EngineException("CACHE_OWNERSHIP", "Choose an empty audio cache folder; unknown contents were retained.");
            using var file = new FileStream(marker, FileMode.CreateNew, FileAccess.Write, FileShare.Read);
            JsonSerializer.Serialize(file, new { product = "AIVocalStudio.AudioCache", schema = 1 });file.Flush(true);
        }
        if (new FileInfo(marker).Length > 1024) throw new EngineException("CACHE_OWNERSHIP", "Audio cache marker exceeds its bound; contents were retained.");
        using var document = JsonDocument.Parse(File.ReadAllText(marker));
        if (document.RootElement.GetProperty("product").GetString() != "AIVocalStudio.AudioCache" || document.RootElement.GetProperty("schema").GetInt32() != 1)
            throw new EngineException("CACHE_OWNERSHIP", "Audio cache ownership is unknown; nothing was removed.");
    }
    public static string LocalPath(string path)
    {
        if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\", StringComparison.Ordinal) || path.Contains("://", StringComparison.Ordinal))
            throw new EngineException("AUDIO_PATH", "Choose an absolute local audio path.");
        path = Path.GetFullPath(path);
        if ((File.Exists(path) || Directory.Exists(path)) && File.GetAttributes(path).HasFlag(FileAttributes.ReparsePoint))
            throw new EngineException("AUDIO_PATH", "Audio/cache paths cannot be reparse points.");
        for (var entry = new FileInfo(path) as FileSystemInfo; entry is not null; entry = entry is DirectoryInfo directory ? directory.Parent : ((FileInfo)entry).Directory)
            if (entry.Exists && entry.Attributes.HasFlag(FileAttributes.ReparsePoint)) throw new EngineException("AUDIO_PATH", "Audio/cache paths cannot traverse reparse points.");
        return path;
    }
    public static string Key(string value) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(value))).ToLowerInvariant();
    public async Task<FileStream> LockAsync(CancellationToken token)
    {
        var end = DateTime.UtcNow.AddSeconds(30);
        while (true)
        {
            token.ThrowIfCancellationRequested();
            try { return new FileStream(Path.Combine(Root, ".cache.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
            catch (IOException) when (DateTime.UtcNow < end) { await Task.Delay(25, token).ConfigureAwait(false); }
        }
    }
    public Task ClearAsync(CancellationToken token) => Task.Run(async () =>
    {
        using var gate = await LockAsync(token).ConfigureAwait(false);
        foreach (var group in ManagedFiles().GroupBy(f => f.Name[..64]))
        {
            token.ThrowIfCancellationRequested();Evict(group.ToArray());
        }
    }, token);
    private FileInfo[] ManagedFiles() => Directory.EnumerateFiles(Root).Select(p => new FileInfo(p)).Where(f =>
        f.Name.Length > 64 && f.Name[..64].All(char.IsAsciiHexDigit) && f.Extension is ".pcm" or ".json" or ".wave").ToArray();
    private static long Evict(FileInfo[] files)
    {
        var probes = new List<FileStream>();
        try
        {
            // Keep the PCM and its integrity record together while any process holds a read lease.
            foreach (var file in files) probes.Add(new FileStream(LocalPath(file.FullName), FileMode.Open, FileAccess.ReadWrite, FileShare.None));
        }
        catch (IOException) { return 0; }
        catch (UnauthorizedAccessException) { return 0; }
        finally { foreach (var probe in probes) probe.Dispose(); }
        long removed = 0;
        foreach (var file in files.OrderBy(f => f.Extension == ".pcm" ? 0 : 1))
        {
            try { var size = file.Length;File.Delete(LocalPath(file.FullName));removed += size; }
            catch (IOException) { break; } catch (UnauthorizedAccessException) { break; }
        }
        return removed;
    }
    public void Reserve(long additional, string? keep = null)
    {
        var files = ManagedFiles();
        long used = Directory.EnumerateFiles(Root).Sum(p => new FileInfo(p).Length);
        foreach (var group in files.GroupBy(f => f.Name[..64]).OrderBy(g => g.Min(f => f.LastWriteTimeUtc)))
        {
            if (used + additional <= BudgetBytes) break;
            if (group.Any(f => f.FullName == keep)) continue;
            used -= Evict(group.ToArray());
        }
        if (used + additional > BudgetBytes || new DriveInfo(Path.GetPathRoot(Root)!).AvailableFreeSpace < additional + 256L * 1024 * 1024)
            throw new EngineException("AUDIO_STORAGE", "Audio cache/export budget or disk reserve exceeded. Close other audio or free space; sources were retained.");
    }
}
