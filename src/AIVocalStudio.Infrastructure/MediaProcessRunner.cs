using System.Diagnostics;
using System.Text;
using AIVocalStudio.Core;

namespace AIVocalStudio.Infrastructure;

public sealed record MediaProcessResult(byte[] Output, string Error);
public interface IMediaProcessRunner
{
    Task<MediaProcessResult> RunAsync(string executable, IReadOnlyList<string> arguments,
        TimeSpan timeout, CancellationToken token, int maximumOutput = 1048576);
}

/// <summary>Independent native probes, with bounded pipes, deadline and owned process-tree cleanup.</summary>
public sealed class MediaProcessRunner : IMediaProcessRunner
{
    private readonly SemaphoreSlim _gate = new(1);
    public async Task<MediaProcessResult> RunAsync(string executable, IReadOnlyList<string> arguments,
        TimeSpan timeout, CancellationToken token, int maximumOutput = 1048576)
    {
        await _gate.WaitAsync(token).ConfigureAwait(false);
        try
        {
            // Measured Windows 10 CreateProcess limitation: fail with recovery advice,
            // rather than silently advertising tools that this host cannot launch.
            if(OperatingSystem.IsWindows() && executable.Length>=260)
                throw new EngineException("MEDIA_TOOL_PATH_LIMIT","Select a matching FFmpeg/FFprobe installation with executable paths shorter than 260 characters, then Validate Environment.");
            var start=new ProcessStartInfo(executable) { UseShellExecute=false,CreateNoWindow=true,
                RedirectStandardOutput=true,RedirectStandardError=true,RedirectStandardInput=true };
            foreach(var argument in arguments) start.ArgumentList.Add(argument);
            start.Environment.Remove("FFREPORT");start.Environment["AV_LOG_FORCE_NOCOLOR"]="1";
            using var process=new Process { StartInfo=start };
            if(!process.Start()) throw new EngineException("MEDIA_TOOL_START","Media executable could not start.");
            process.StandardInput.Close();
            using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(timeout);
            async Task<byte[]> Read(Stream stream,int bound)
            {
                using var result=new MemoryStream();var buffer=new byte[8192];int count;
                while((count=await stream.ReadAsync(buffer,deadline.Token).ConfigureAwait(false))!=0)
                {
                    if(result.Length+count>bound) throw new EngineException("MEDIA_TOOL_OUTPUT","Media probe exceeded its output bound.");
                    await result.WriteAsync(buffer.AsMemory(0,count),deadline.Token).ConfigureAwait(false);
                }
                return result.ToArray();
            }
            var stdout=Read(process.StandardOutput.BaseStream,maximumOutput);var stderr=Read(process.StandardError.BaseStream,65536);
            try
            {
                var all=Task.WhenAll(process.WaitForExitAsync(deadline.Token),stdout,stderr);
                var first=await Task.WhenAny(all,stdout,stderr).WaitAsync(deadline.Token).ConfigureAwait(false);
                if(first.IsFaulted) await first.ConfigureAwait(false);
                await all.WaitAsync(deadline.Token).ConfigureAwait(false);
                var error=Encoding.UTF8.GetString(await stderr.ConfigureAwait(false));
                if(process.ExitCode!=0) throw new EngineException("MEDIA_TOOL_EXIT",$"Media probe exited {process.ExitCode}: {error[..Math.Min(error.Length,400)]}");
                return new(await stdout.ConfigureAwait(false),error);
            }
            catch(OperationCanceledException) when(!token.IsCancellationRequested)
            { throw new EngineException("MEDIA_TOOL_TIMEOUT","Media probe exceeded its startup/operation deadline; candidate rejected."); }
            finally
            {
                deadline.Cancel();
                if(!process.HasExited) process.Kill(entireProcessTree:true);
                try { await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(3)).ConfigureAwait(false); }
                catch(TimeoutException) { }
                try { await Task.WhenAll(stdout,stderr).WaitAsync(TimeSpan.FromSeconds(3)).ConfigureAwait(false); }
                catch(Exception ex) when(ex is OperationCanceledException or IOException or EngineException or TimeoutException) { }
            }
        }
        finally { _gate.Release(); }
    }
}
