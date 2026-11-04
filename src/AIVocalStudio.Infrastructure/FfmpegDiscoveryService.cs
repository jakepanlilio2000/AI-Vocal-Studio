using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using AIVocalStudio.Core;
using Microsoft.Win32;
using Serilog;

namespace AIVocalStudio.Infrastructure;

/// <summary>Finite local discovery and operational validation; never downloads executable code.</summary>
public sealed class FfmpegDiscoveryService(string engineDirectory, string applicationDirectory, string managedRoot,
    ILogger logger, Func<IEnumerable<MediaToolCandidate>>? candidateOverride = null, IMediaProcessRunner? processRunner = null) : IMediaToolDiscoveryService
{
    private readonly SemaphoreSlim _gate=new(1);
    private readonly IMediaProcessRunner _runner=processRunner ?? new MediaProcessRunner();
    private static readonly JsonSerializerOptions Json=new() { PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower,WriteIndented=true };
    public string DiagnosticsPath=>Path.Combine(managedRoot,"diagnostics","media-discovery.json");
    public MediaToolDiscoveryResult? LastResult { get; private set; }
    private string Fixtures
    {
        get
        {
            var bundled=Path.Combine(applicationDirectory,"assets","media-validation");
            if(File.Exists(Path.Combine(bundled,"manifest.json"))) return bundled;
            var repo=RuntimeDiscoveryService.FindRepository(engineDirectory);
            return Path.Combine(repo ?? applicationDirectory,"assets","media-validation");
        }
    }

    private static IEnumerable<MediaToolCandidate> DirectoryCandidates(string directory,string origin,int priority,bool reviewed=false)
    {
        var ff=Path.Combine(directory,"ffmpeg.exe");var fp=Path.Combine(directory,"ffprobe.exe");
        if(File.Exists(ff) || File.Exists(fp)) yield return new(origin,priority,ff,fp,reviewed);
    }
    private static IEnumerable<string> ChildDirectories(string root,int maximum)
    {
        if(!Directory.Exists(root)) return [];
        try { return Directory.EnumerateDirectories(root).Take(maximum).ToArray(); }
        catch(Exception ex) when(ex is IOException or UnauthorizedAccessException) { return []; }
    }
    private IEnumerable<MediaToolCandidate> Candidates(string? ffmpeg,string? ffprobe,bool recommended)
    {
        if(!recommended && (!string.IsNullOrWhiteSpace(ffmpeg)||!string.IsNullOrWhiteSpace(ffprobe)))
        {
            var ff=string.IsNullOrWhiteSpace(ffmpeg)?Path.Combine(Path.GetDirectoryName(ffprobe!) ?? "","ffmpeg.exe"):ffmpeg;
            yield return new("Explicit/saved selection",0,ff!,ffprobe);
            if(!string.IsNullOrWhiteSpace(ffprobe)) yield return new("Configured FFmpeg with same-install FFprobe",1,ff!);
        }
        foreach(var directory in new[]{Path.Combine(applicationDirectory,"runtime","media","bin"),Path.Combine(applicationDirectory,"tools","ffmpeg","bin")})
            foreach(var c in DirectoryCandidates(directory,"Reviewed application bundle",10,true)) yield return c;
        foreach(var directory in new[]{Path.Combine(managedRoot,"ffmpeg","bin")}.Concat(ChildDirectories(Path.Combine(managedRoot,"ffmpeg"),8).Select(d=>Path.Combine(d,"bin"))))
            foreach(var c in DirectoryCandidates(directory,"Reviewed managed tools",20,true)) yield return c;
        if(RuntimeDiscoveryService.FindRepository(applicationDirectory) is { } repo)
            foreach(var c in DirectoryCandidates(Path.Combine(repo,".tools","ffmpeg-github","ffmpeg-9.0.2-essentials_build","bin"),"Reviewed development tools",20,true)) yield return c;
        foreach(var directory in (Environment.GetEnvironmentVariable("PATH")??"").Split(Path.PathSeparator).Take(128))
            if(Path.IsPathFullyQualified(directory) && !directory.Contains("WindowsApps",StringComparison.OrdinalIgnoreCase))
                foreach(var c in DirectoryCandidates(directory,"PATH installation",30)) yield return c;
        var local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var user=Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var program=Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        foreach(var directory in new[]{Path.Combine(Path.GetPathRoot(program)??"C:\\","ffmpeg","bin"),Path.Combine(program,"ffmpeg","bin"),
            Path.Combine(local,"Programs","ffmpeg","bin"),Path.Combine(user,"scoop","apps","ffmpeg","current","bin")})
            foreach(var c in DirectoryCandidates(directory,"Supported installation directory",40)) yield return c;
        var chocolatey=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),"chocolatey","lib","ffmpeg","tools");
        foreach(var directory in new[]{Path.Combine(chocolatey,"ffmpeg","bin")}.Concat(ChildDirectories(chocolatey,8).Select(d=>Path.Combine(d,"bin"))))
            foreach(var c in DirectoryCandidates(directory,"Chocolatey package location",50)) yield return c;
        var winget=Path.Combine(local,"Microsoft","WinGet","Packages");
        foreach(var package in ChildDirectories(winget,64).Where(p=>Path.GetFileName(p).StartsWith("Gyan.FFmpeg",StringComparison.OrdinalIgnoreCase)).Take(8))
            foreach(var directory in new[]{Path.Combine(package,"bin")}.Concat(ChildDirectories(package,4).Select(d=>Path.Combine(d,"bin"))))
                foreach(var c in DirectoryCandidates(directory,"WinGet package location",50)) yield return c;
        if(OperatingSystem.IsWindows())
            foreach(var hive in new[]{RegistryHive.CurrentUser,RegistryHive.LocalMachine})
            foreach(var view in new[]{RegistryView.Registry64,RegistryView.Registry32})
            {
                var locations=new List<string>();
                try
                {
                    using var key=RegistryKey.OpenBaseKey(hive,view);using var uninstall=key.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall");
                    foreach(var name in uninstall?.GetSubKeyNames().Take(512) ?? [])
                    {
                        using var entry=uninstall!.OpenSubKey(name);
                        if((entry?.GetValue("DisplayName") as string)?.Contains("FFmpeg",StringComparison.OrdinalIgnoreCase)==true && entry?.GetValue("InstallLocation") is string location && Path.IsPathFullyQualified(location)) locations.Add(location);
                    }
                }
                catch(Exception ex) when(ex is IOException or UnauthorizedAccessException or System.Security.SecurityException) { }
                foreach(var directory in locations.Take(8).SelectMany(d=>new[]{d,Path.Combine(d,"bin")}))
                    foreach(var c in DirectoryCandidates(directory,"Registered package installation",50)) yield return c;
            }
    }

    public Task<MediaToolDiscoveryResult> DetectAsync(string? preferredFfmpeg,string? preferredFfprobe,
        bool useRecommended=false,bool force=false,CancellationToken cancellationToken=default) =>
        Task.Run(()=>DetectCore(preferredFfmpeg,preferredFfprobe,useRecommended,cancellationToken),cancellationToken);

    private async Task<MediaToolDiscoveryResult> DetectCore(string? ffmpeg,string? ffprobe,bool recommended,CancellationToken token)
    {
        await _gate.WaitAsync(token).ConfigureAwait(false);
        try
        {
            using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(TimeSpan.FromSeconds(60));
            var candidates=new List<MediaToolCandidateResult>();var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);ValidatedMediaTools? selected=null;int priority=int.MaxValue;
            foreach(var candidate in (candidateOverride?.Invoke() ?? Candidates(ffmpeg,ffprobe,recommended)).OrderBy(c=>c.Priority).Take(64))
            {
                token.ThrowIfCancellationRequested();
                if(deadline.IsCancellationRequested || candidates.Count>=24 || candidate.Priority>priority) break;
                try
                {
                    var ff=Canonical(candidate.FfmpegPath);var fp=Canonical(candidate.FfprobePath ?? Path.Combine(Path.GetDirectoryName(ff)!,"ffprobe.exe"));
                    if(!seen.Add(ff+"|"+fp)) continue;
                    var configuration=await ValidatePair(ff,fp,candidate,deadline.Token).ConfigureAwait(false);
                    candidates.Add(new(candidate,true,"VALID","Architecture, executable identity, matching versions and actual media operations validated.",configuration.ConfigurationId));
                    int Score(ValidatedMediaTools v)=>v.Codecs.Count(c=>c.DecoderTested)+v.Codecs.Count(c=>c.EncoderTested);
                    if(selected is null || Score(configuration)>Score(selected)) { selected=configuration;priority=candidate.Priority; }
                }
                catch(OperationCanceledException) when(!token.IsCancellationRequested) { break; }
                catch(Exception ex) when(ex is EngineException or IOException or UnauthorizedAccessException or JsonException or System.ComponentModel.Win32Exception or ArgumentException or NotSupportedException)
                {
                    candidates.Add(new(candidate,false,(ex as EngineException)?.Code ?? "MEDIA_TOOL_INVALID",RuntimeDiscoveryService.Redact(ex.Message)));
                }
            }
            var summary=selected is null ? "No validated FFmpeg/FFprobe pair is available. Select existing trusted tools or follow the media repair instructions."
                : candidates.Any(c=>!c.Valid && c.Candidate.Priority<priority) ? "An invalid preferred candidate was rejected; another compatible media-tool pair was selected."
                : "A validated media-tool pair is selected; codec availability and actual tests are listed separately.";
            var result=new MediaToolDiscoveryResult(1,selected,candidates,summary,DiagnosticsPath);
            Directory.CreateDirectory(Path.GetDirectoryName(DiagnosticsPath)!);var temporary=DiagnosticsPath+"."+Guid.NewGuid().ToString("N")+".tmp";
            await File.WriteAllTextAsync(temporary,JsonSerializer.Serialize(result,Json),token).ConfigureAwait(false);File.Move(temporary,DiagnosticsPath,true);
            LastResult=result;logger.Information("Media discovery: selected={Selected}, candidates={Count}",selected is not null,candidates.Count);
            return result;
        }
        finally { _gate.Release(); }
    }

    public static string Canonical(string value)
    {
        if(string.IsNullOrWhiteSpace(value)||!Path.IsPathFullyQualified(value)||value.StartsWith(@"\\",StringComparison.Ordinal)||value.StartsWith("//",StringComparison.Ordinal)) throw new EngineException("MEDIA_TOOL_PATH","Select an absolute local executable path.");
        var path=Path.GetFullPath(value.Trim());
        for(var pass=0;pass<8;pass++)
        {
            var changed=false;
            for(FileSystemInfo? entry=new FileInfo(path);entry is not null;entry=entry is FileInfo f ? f.Directory : ((DirectoryInfo)entry).Parent)
            {
                if(!entry.Exists) continue;
                if(!entry.Attributes.HasFlag(FileAttributes.ReparsePoint)) continue;
                var target=entry.LinkTarget ?? throw new EngineException("MEDIA_TOOL_PATH","Executable reparse target could not be identified.");
                target=Path.GetFullPath(Path.IsPathFullyQualified(target)?target:Path.Combine(Path.GetDirectoryName(entry.FullName)!,target));
                if(target.StartsWith(@"\\",StringComparison.Ordinal)) throw new EngineException("MEDIA_TOOL_PATH","Network executable targets are not supported.");
                var suffix=Path.GetRelativePath(entry.FullName,path);path=suffix=="."?target:Path.Combine(target,suffix);changed=true;break;
            }
            if(!changed) return path;
        }
        throw new EngineException("MEDIA_TOOL_PATH","Executable link chain exceeds its bound.");
    }
    private static MediaExecutable Identify(string path,string role="ffmpeg")
    {
        if(!File.Exists(path)) throw new EngineException(role=="ffprobe"?"FFPROBE_MISSING":"FFMPEG_MISSING",$"{Path.GetFileName(path)} was not found at this candidate location.");
        using var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read);using var binary=new BinaryReader(stream,Encoding.UTF8,leaveOpen:true);
        if(stream.Length<256 || stream.Length>512L*1024*1024 || binary.ReadUInt16()!=0x5a4d) throw new EngineException("MEDIA_TOOL_EXECUTABLE","The selected file is not a valid Windows executable.");
        stream.Position=0x3c;var pe=binary.ReadInt32();if(pe<64 || pe>stream.Length-6) throw new EngineException("MEDIA_TOOL_EXECUTABLE","Executable PE header is invalid.");
        stream.Position=pe;if(binary.ReadUInt32()!=0x4550) throw new EngineException("MEDIA_TOOL_EXECUTABLE","Executable PE signature is invalid.");
        if(binary.ReadUInt16()!=0x8664) throw new EngineException("MEDIA_TOOL_ARCHITECTURE","This Windows x64 application requires x64 FFmpeg and FFprobe executables.");
        stream.Position=0;return new(path,Convert.ToHexString(SHA256.HashData(stream)).ToLowerInvariant(),"","x64",stream.Length);
    }
    private async Task<string> Text(string executable,string[] arguments,CancellationToken token) => Encoding.UTF8.GetString((await _runner.RunAsync(executable,arguments,TimeSpan.FromSeconds(5),token).ConfigureAwait(false)).Output);
    private static string Version(string output,string name)
    {
        var match=Regex.Match(output,@"^"+name+@" version (\S+)",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        return match.Success ? match.Groups[1].Value : throw new EngineException("MEDIA_TOOL_VERSION",$"{name} did not return an expected executable version response.");
    }
    private static string[] CodecNames(string value) => Regex.Matches(value,@"(?m)^\s*[A-Z\.]{6}\s+(\S+)\s+").Select(m=>m.Groups[1].Value).Where(n=>n!="=").Distinct(StringComparer.Ordinal).ToArray();

    private async Task<ValidatedMediaTools> ValidatePair(string ff,string fp,MediaToolCandidate candidate,CancellationToken token)
    {
        var first=Identify(ff);var second=Identify(fp,"ffprobe");
        using var policy=JsonDocument.Parse(await File.ReadAllTextAsync(Path.Combine(engineDirectory,"media-tools-policy.json"),token).ConfigureAwait(false));
        var reviewed=policy.RootElement.GetProperty("reviewed_payloads").EnumerateArray().Any(p=>p.GetProperty("executable_sha256").GetProperty("ffmpeg.exe").GetString()==first.Sha256 && p.GetProperty("executable_sha256").GetProperty("ffprobe.exe").GetString()==second.Sha256);
        if(candidate.RequiresReviewedPayload && !reviewed) throw new EngineException("MEDIA_TOOL_PROVENANCE","Bundled/managed executables do not match the reviewed payload hashes; they were not executed.");
        first=first with { Version=Version(await Text(ff,["-version"],token).ConfigureAwait(false),"ffmpeg") };
        second=second with { Version=Version(await Text(fp,["-version"],token).ConfigureAwait(false),"ffprobe") };
        if(first.Version!=second.Version) throw new EngineException("MEDIA_TOOL_PAIR","FFmpeg and FFprobe build versions differ. Select the matching pair from one installation.");
        var decoders=CodecNames(await Text(ff,["-hide_banner","-decoders"],token).ConfigureAwait(false));
        var encoders=CodecNames(await Text(ff,["-hide_banner","-encoders"],token).ConfigureAwait(false));
        using var manifest=JsonDocument.Parse(await File.ReadAllTextAsync(Path.Combine(Fixtures,"manifest.json"),token).ConfigureAwait(false));
        var results=new List<MediaCodecCapability>();var root=Path.Combine(managedRoot,"diagnostics","media-probes");Directory.CreateDirectory(root);
        var temporary=Path.Combine(root,Guid.NewGuid().ToString("N"));Directory.CreateDirectory(temporary);
        try
        {
            foreach(var fixture in manifest.RootElement.GetProperty("fixtures").EnumerateArray())
            {
                var id=fixture.GetProperty("id").GetString()!;var filename=fixture.GetProperty("filename").GetString()!;
                if(Path.GetFileName(filename)!=filename) throw new EngineException("MEDIA_FIXTURE","Fixture filename is invalid.");
                var file=Path.Combine(Fixtures,filename);using(var bytes=File.OpenRead(file))
                    if(Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant()!=fixture.GetProperty("sha256").GetString()) throw new EngineException("MEDIA_FIXTURE","Operational fixture integrity failed.");
                var names=fixture.GetProperty("decoders").EnumerateArray().Select(n=>n.GetString()!).ToArray();
                bool available=names.Any(decoders.Contains),tested=false;var diagnosis=available?"Decoder listed; operational test pending.":"Decoder unavailable in this build.";
                if(available)
                {
                    try { await Probe(fp,file,names,token).ConfigureAwait(false);await Decode(ff,file,token).ConfigureAwait(false);tested=true;diagnosis="Decoded and probed the original stereo fixture; finite PCM verified."; }
                    catch(EngineException ex) { diagnosis=ex.Code+": "+ex.Message; }
                }
                string? output=id is "wav" or "flac" or "mp3"?id:null;
                var encoder=fixture.TryGetProperty("encoder",out var knownEncoder)?knownEncoder.GetString():null;
                var encoderAvailable=encoder is not null && encoders.Contains(encoder);var encoderTested=false;
                if(encoderAvailable && output is not null)
                {
                    try
                    {
                        var target=Path.Combine(temporary,"export."+output);
                        var args=new List<string> { "-v","error","-nostdin","-n","-protocol_whitelist","file,pipe","-i",Path.Combine(Fixtures,"tone.wav"),"-map_metadata","-1","-c:a",encoder! };
                        if(output=="mp3") args.AddRange(["-b:a","320k"]);
                        if(output=="flac") args.AddRange(["-sample_fmt","s32","-bits_per_raw_sample","24"]);
                        args.Add(target);await _runner.RunAsync(ff,args,TimeSpan.FromSeconds(5),token).ConfigureAwait(false);
                        await Probe(fp,target,[output=="wav"?"pcm_f32le":output!],token).ConfigureAwait(false);await Decode(ff,target,token).ConfigureAwait(false);encoderTested=true;
                    }
                    catch(EngineException ex) { diagnosis+=" Export: "+ex.Code+": "+ex.Message; }
                }
                if(output is not null && !encoderAvailable) diagnosis+=" Required "+output.ToUpperInvariant()+" encoder is unavailable.";
                results.Add(new(id,fixture.GetProperty("label").GetString()!,fixture.GetProperty("extensions").EnumerateArray().Select(x=>x.GetString()!).ToArray(),available,tested,encoderAvailable,encoderTested,output,diagnosis));
            }
        }
        finally
        {
            if(Path.GetFullPath(temporary).StartsWith(Path.GetFullPath(root)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase) && Directory.Exists(temporary) && !File.GetAttributes(temporary).HasFlag(FileAttributes.ReparsePoint)) Directory.Delete(temporary,true);
        }
        if(!results.Any(r=>r.Id=="wav" && r.DecoderTested && r.EncoderTested)) throw new EngineException("MEDIA_TOOL_OPERATION","The pair failed required WAV/PCM decoding, encoding or FFprobe JSON/stream validation.");
        if(Identify(ff).Sha256!=first.Sha256 || Identify(fp,"ffprobe").Sha256!=second.Sha256) throw new EngineException("MEDIA_TOOL_CHANGED","Media executables changed during validation.");
        var identity=Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(ff.ToUpperInvariant()+"\n"+first.Sha256+"\n"+fp.ToUpperInvariant()+"\n"+second.Sha256+"\nmedia-tools-v1\n"+JsonSerializer.Serialize(results.Select(r=>new { r.Id,r.DecoderAvailable,r.DecoderTested,r.EncoderAvailable,r.EncoderTested }))))).ToLowerInvariant();
        return new(1,"media-tools-v1",identity,first,second,results.ToArray(),decoders,encoders,
            reviewed?"Reviewed payload hashes; existing development GPL build is not cleared for redistribution.":"User/system installation: architecture, identity and actual operations validated; publisher provenance is not independently certified.",DateTimeOffset.UtcNow.ToString("O"));
    }
    private async Task Probe(string executable,string file,string[] expected,CancellationToken token)
    {
        try
        {
        using var json=JsonDocument.Parse(await Text(executable,["-v","error","-protocol_whitelist","file,pipe","-show_streams","-show_format","-of","json",file],token).ConfigureAwait(false));
        var streams=json.RootElement.GetProperty("streams").EnumerateArray().Where(s=>s.GetProperty("codec_type").GetString()=="audio").ToArray();
        if(streams.Length!=1 || !expected.Contains(streams[0].GetProperty("codec_name").GetString()) || streams[0].GetProperty("channels").GetInt32()!=2
            || !int.TryParse(streams[0].GetProperty("sample_rate").GetString(),NumberStyles.Integer,CultureInfo.InvariantCulture,out var rate) || rate<8000 || rate>192000)
            throw new EngineException("FFPROBE_OPERATION","FFprobe did not return the expected stereo codec/stream metadata.");
        var stream=streams[0];
        var hasDuration=stream.TryGetProperty("duration",out var duration) || json.RootElement.GetProperty("format").TryGetProperty("duration",out duration);
        if(!stream.TryGetProperty("index",out var index) || index.GetInt32()<0 || !hasDuration
            || !double.TryParse(duration.GetString(),NumberStyles.Float,CultureInfo.InvariantCulture,out var seconds) || !double.IsFinite(seconds) || seconds<=0 || seconds>2)
            throw new EngineException("FFPROBE_OPERATION","FFprobe stream index/duration metadata is missing or invalid.");

        }
        catch(Exception ex) when(ex is JsonException or KeyNotFoundException or InvalidOperationException or FormatException)
        { throw new EngineException("FFPROBE_OPERATION","FFprobe returned malformed or incomplete JSON/stream metadata."); }
    }

    private async Task Decode(string executable,string file,CancellationToken token)
    {
        var pcm=(await _runner.RunAsync(executable,["-v","error","-nostdin","-protocol_whitelist","file,pipe","-i",file,"-map","0:a:0","-vn","-sn","-dn","-ac","2","-ar","44100","-t","1","-f","f32le","pipe:1"],TimeSpan.FromSeconds(5),token).ConfigureAwait(false)).Output;
        if(pcm.Length<8000 || pcm.Length%8!=0 || pcm.Length>44100*8) throw new EngineException("MEDIA_DECODE","Decoded fixture PCM length/alignment is invalid.");
        float peak=0;double difference=0;
        for(var i=0;i<pcm.Length;i+=8)
        {
            var left=BitConverter.ToSingle(pcm,i);var right=BitConverter.ToSingle(pcm,i+4);
            if(!float.IsFinite(left)||!float.IsFinite(right)) throw new EngineException("MEDIA_DECODE","Decoded fixture contains non-finite samples.");
            peak=Math.Max(peak,Math.Max(Math.Abs(left),Math.Abs(right)));difference+=Math.Abs(left-right);
        }
        if(peak<0.001 || peak>1.1 || difference<0.01) throw new EngineException("MEDIA_DECODE","Decoded stereo fixture signal is missing or invalid.");
    }
}
