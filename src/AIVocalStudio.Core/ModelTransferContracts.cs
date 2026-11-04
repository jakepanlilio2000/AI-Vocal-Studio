namespace AIVocalStudio.Core;

public sealed record TransferError(string Code, string Message);

public sealed record ModelTransferStatus(int EventSchemaVersion, string TransferId, string ModelId, string RevisionId,
    long Sequence, string Stage, long BytesTransferred, long TotalBytes, double ElapsedSeconds,
    double? BytesPerSecond, double? EtaSeconds, string? LastProgressUtc, TransferError? Error = null,
    string? InstalledPath = null, TransferError? Warning = null, long HashedBytes=0, bool ChecksumVerified=false, string? WorkerHeartbeatUtc=null, string? WorkerSessionId=null, long ResumeOffset=0, string? Activity=null)
{
    public bool IsTerminal => Stage is "installed" or "failed" or "canceled" or "interrupted";
    public double Percent => TotalBytes > 0 ? 100.0 * BytesTransferred / TotalBytes : 0;
    public string Summary => $"{Stage.Replace('_', ' ')} · {ModelId} / {RevisionId}";
    public string Metrics => $"{BytesTransferred:N0} / {TotalBytes:N0} bytes · {Percent:N1}% transferred · {ElapsedSeconds:N1} s elapsed"
        + (BytesPerSecond is > 0 ? $" · {BytesPerSecond:N0} bytes/s" : "")
        + (HashedBytes>0?$" · {HashedBytes:N0} bytes hashed · checksum {(ChecksumVerified?"verified":"pending")}":"")
        + (ResumeOffset>0?$" · resumed at {ResumeOffset:N0} bytes":"")
        + (WorkerHeartbeatUtc is not null?$" · transfer controller replied {WorkerHeartbeatUtc}":"")
        + (EtaSeconds is >= 0 ? $" · ETA {EtaSeconds:N0} s" : "");
    public void Validate(ModelSelection expected)
    {
        if (EventSchemaVersion != 1 || ModelId != expected.ModelId || RevisionId != expected.RevisionId
            || string.IsNullOrWhiteSpace(TransferId) || TransferId.Length > 128 || Sequence < 0
            || Stage is not ("preparing" or "connecting" or "downloading" or "verifying" or "installing" or "installed" or "failed" or "canceled" or "interrupted")
            ||HashedBytes<0||HashedBytes>TotalBytes||ResumeOffset<0||ResumeOffset>TotalBytes||Activity?.Length>300
            || BytesTransferred < 0 || TotalBytes <= 0 || BytesTransferred > TotalBytes
            || !double.IsFinite(ElapsedSeconds) || ElapsedSeconds < 0
            || BytesPerSecond is double rate && (!double.IsFinite(rate) || rate < 0)
            || EtaSeconds is double eta && (!double.IsFinite(eta) || eta < 0))
            throw new EngineException("TRANSFER_PROTOCOL", "Transfer status has invalid identity, units or event schema.");
    }
}

public interface IModelTransferService
{
    Task<ModelTransferStatus> DownloadAsync(string pythonPath, string modelDirectory, ModelSelection identity,
        IProgress<ModelTransferStatus> progress, CancellationToken cancellationToken);
    Task<ModelTransferStatus?> ReadSavedAsync(string pythonPath, string modelDirectory, ModelSelection identity);
}
