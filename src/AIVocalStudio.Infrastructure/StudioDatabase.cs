using System.Security.Cryptography;
using System.Text.Json;
using AIVocalStudio.Core;
using Microsoft.Data.Sqlite;

namespace AIVocalStudio.Infrastructure;

/// <summary>Shared versioned schema with Python; migrations never replace an existing database.</summary>
public sealed class StudioDatabase(string path)
{
    public const int Version = 4;
    public string PathName { get; } = Path.GetFullPath(path);
    private static SqliteConnection Connection(string path, SqliteOpenMode mode)
    {
        var connection = new SqliteConnection(new SqliteConnectionStringBuilder { DataSource = path, Mode = mode, Pooling = false, DefaultTimeout = 5 }.ToString());
        try { connection.Open(); Execute(connection, "PRAGMA foreign_keys=ON; PRAGMA trusted_schema=OFF; PRAGMA busy_timeout=5000;");return connection; }
        catch { connection.Dispose();throw; }
    }
    private static void Execute(SqliteConnection connection, string sql, SqliteTransaction? transaction = null)
    { using var command = connection.CreateCommand();command.Transaction = transaction;command.CommandText = sql;command.ExecuteNonQuery(); }
    private static int SchemaVersion(SqliteConnection connection, SqliteTransaction? transaction = null)
    { using var command = connection.CreateCommand();command.Transaction = transaction;command.CommandText = "PRAGMA user_version";return Convert.ToInt32(command.ExecuteScalar()); }
    public static void Validate(SqliteConnection connection, SqliteTransaction? transaction = null)
    {
        using var check = connection.CreateCommand();check.Transaction = transaction;check.CommandText = "PRAGMA quick_check";
        if (!string.Equals(check.ExecuteScalar() as string, "ok", StringComparison.Ordinal)) throw new EngineException("DATABASE_CORRUPT", "Database integrity failed. Preserve the original; recover a verified backup into a new location.");
        check.CommandText = "PRAGMA foreign_key_check";
        using var rows = check.ExecuteReader();if (rows.Read()) throw new EngineException("DATABASE_CORRUPT", "Database references failed integrity validation; original retained.");
    }
    private static string Schema(string filename = "persistence-schema.sql")
    {
        var bundled = Path.Combine(AppContext.BaseDirectory, "engine", filename);
        if (File.Exists(bundled)) return File.ReadAllText(bundled);
        var repo = RuntimeDiscoveryService.FindRepository(AppContext.BaseDirectory);
        return File.ReadAllText(Path.Combine(repo ?? throw new EngineException("DATABASE_SCHEMA", "The bundled migration schema is missing."), "engine", filename));
    }
    private FileStream MigrationLease()
    {
        var deadline = DateTime.UtcNow.AddSeconds(10);
        while (true)
        {
            try { return new FileStream(PathName + ".migration.lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
            catch (IOException) when (DateTime.UtcNow < deadline) { Thread.Sleep(25); }
        }
    }
    public SqliteConnection Open()
    {
        if (PathName.StartsWith(@"\\", StringComparison.Ordinal)) throw new EngineException("DATABASE_PATH", "Choose a local database path.");
        for (var parent = new FileInfo(PathName).Directory; parent is not null; parent = parent.Parent)
            if (parent.Exists && parent.Attributes.HasFlag(FileAttributes.ReparsePoint)) throw new EngineException("DATABASE_PATH", "Database paths cannot traverse reparse points.");
        if (File.Exists(PathName) && File.GetAttributes(PathName).HasFlag(FileAttributes.ReparsePoint)) throw new EngineException("DATABASE_PATH", "Database path is a reparse point.");
        Directory.CreateDirectory(Path.GetDirectoryName(PathName)!);
        using var lease = MigrationLease();
        var existed = File.Exists(PathName);
        if (existed && new FileInfo(PathName).Length < 100) throw new EngineException("DATABASE_CORRUPT", "Existing database is empty/truncated. It was retained. Recover a backup to a new location explicitly.");
        var connection = Connection(PathName, SqliteOpenMode.ReadWriteCreate);
        try
        {
            var version = SchemaVersion(connection);
            if (version > Version) throw new EngineException("DATABASE_NEWER", "Database belongs to a newer application. Downgrade is refused; no data was replaced.");
            if (version < Version)
            {
                var schema = version < 2 ? Schema() : "";
                var runtimeSchema = version < 3 ? Schema("persistence-migration-3.sql") : "";
                var queueSchema = version < 4 ? Schema("persistence-migration-4.sql") : "";Validate(connection);
                if (!existed)
                {
                    using var anchor = connection.BeginTransaction();
                    Execute(connection, "CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL); PRAGMA user_version=1;", anchor);anchor.Commit();version = 1;
                }
                using var transaction = connection.BeginTransaction();
                if (existed)
                {
                    var folder = PathName + ".backups";Directory.CreateDirectory(folder);
                    if (File.GetAttributes(folder).HasFlag(FileAttributes.ReparsePoint)) throw new EngineException("DATABASE_PATH","Backup directory cannot be a reparse point.");
                    if (new DriveInfo(Path.GetPathRoot(folder)!).AvailableFreeSpace < new FileInfo(PathName).Length * 2 + 16 * 1024 * 1024)
                        throw new EngineException("DATABASE_STORAGE", "Insufficient storage for a verified migration backup. Original retained.");
                    var target = Path.Combine(folder, $"pre-v{version}-{Guid.NewGuid():N}.sqlite");
                    using (var source = Connection(PathName, SqliteOpenMode.ReadOnly))
                    using (var destination = Connection(target, SqliteOpenMode.ReadWriteCreate))
                    { source.BackupDatabase(destination);Validate(destination); }
                    string digest;
                    using (var bytes = new FileStream(target, FileMode.Open, FileAccess.ReadWrite, FileShare.Read))
                    { bytes.Flush(true);digest = Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant(); }
                    using (var manifest = new FileStream(Path.ChangeExtension(target,".json"),FileMode.CreateNew,FileAccess.Write,FileShare.None))
                    {
                        using var writer = new StreamWriter(manifest,new System.Text.UTF8Encoding(false),leaveOpen:true);
                        writer.Write(JsonSerializer.Serialize(new { schema_version = 1, product = "AIVocalStudio.DatabaseBackup", source = PathName, version, sha256 = digest, created_utc = DateTimeOffset.UtcNow.ToString("O") }));
                        writer.Flush();manifest.Flush(true);
                    }
                }
                if (schema.Length>0) Execute(connection, schema, transaction);
                if (runtimeSchema.Length>0) Execute(connection,runtimeSchema,transaction);
                if (queueSchema.Length>0) Execute(connection,queueSchema,transaction);
                Execute(connection, $"PRAGMA user_version={Version}", transaction);Validate(connection, transaction);transaction.Commit();
            }
            Execute(connection, "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;");
            return connection;
        }
        catch { connection.Dispose();throw; }
    }
}
