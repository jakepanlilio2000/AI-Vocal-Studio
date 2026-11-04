using System.Globalization;
using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

/// <summary>FFmpeg-owned timestamp sidecar, read with a separate handle; ordinary process ownership/cancel stays authoritative.</summary>
public static class FfmpegProgressRunner
{
    public static async Task RunAsync(IMediaProcessRunner runner,string executable,IReadOnlyList<string> arguments,
        long frames,int rate,IProgress<AudioExportProgress>? progress,string stage,CancellationToken token)
    {
        var folder=Path.Combine(Path.GetTempPath(),"avs-media-progress-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(folder);var path=Path.Combine(folder,"progress.txt");
        using var stop=CancellationTokenSource.CreateLinkedTokenSource(token);Task<MediaProcessResult>? running=null;
        long offset=0,lastFrames=-1;long? timestamp=null;
        // FFmpeg can flush a record in separate writes. Retain only one bounded
        // incomplete line and publish timestamps at its complete progress marker.
        var pending=new System.Text.StringBuilder();var buffer=new char[4096];
        try
        {
            var args=new List<string>{"-progress",path,"-stats_period","1","-nostats"};args.AddRange(arguments);
            running=runner.RunAsync(executable,args,TimeSpan.FromHours(1),stop.Token);
            async Task Poll()
            {
                if(!File.Exists(path)||new FileInfo(path).Length>1048576)return;
                using var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite);
                stream.Position=offset;using var text=new StreamReader(stream,System.Text.Encoding.ASCII);
                int count;long? latest=null;
                while((count=await text.ReadAsync(buffer.AsMemory(),token).ConfigureAwait(false))>0)
                {
                    offset+=count; // FFmpeg's key/value progress protocol is ASCII.
                    for(var i=0;i<count;i++)
                    {
                        var ch=buffer[i];
                        if(ch!='\n'){if(pending.Length<4096)pending.Append(ch);else throw new EngineException("MEDIA_PROGRESS","FFmpeg progress line exceeded its bound.");continue;}
                        var line=pending.ToString().TrimEnd('\r');pending.Clear();
                        if(line.StartsWith("out_time_us=",StringComparison.Ordinal)&&long.TryParse(line.AsSpan(12),NumberStyles.Integer,CultureInfo.InvariantCulture,out var us)&&us>=0)timestamp=us;
                        if(line is "progress=continue" or "progress=end")
                        {
                            if(timestamp is not null)
                            {
                                var actual=(long)Math.Min(frames,timestamp.Value*(double)rate/1000000);
                                latest=actual;
                            }
                            timestamp=null;
                        }
                    }
                }
                if(latest is not null&&latest>lastFrames){lastFrames=latest.Value;progress?.Report(new(stage,latest.Value,frames));}
            }
            while(!running.IsCompleted){await Task.WhenAny(running,Task.Delay(250,token)).ConfigureAwait(false);token.ThrowIfCancellationRequested();await Poll().ConfigureAwait(false);}
            await running.ConfigureAwait(false);await Poll().ConfigureAwait(false);
        }
        finally
        {
            stop.Cancel();if(running is not null)try{await running.ConfigureAwait(false);}catch(Exception){}
            try{if(File.Exists(path))File.Delete(path);if(!Directory.EnumerateFileSystemEntries(folder).Any())Directory.Delete(folder);}catch(IOException){}
        }
    }
}
