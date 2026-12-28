using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace Moshu.Launcher;

internal sealed record DesktopProfile(string Instance, string DatabasePassword, int Port, bool AdminReady)
{
    public static string DefaultDirectory => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Moshu", "Desktop");
    public static string SettingsFile(string directory) => Path.Combine(directory, "desktop.json");
    public static string ModelFile(string directory) => Path.Combine(directory, "server.env");
    public static string NewSecret() => Convert.ToHexString(RandomNumberGenerator.GetBytes(32));

    public static DesktopProfile Open(string directory)
    {
        var path = SettingsFile(directory);
        var env = ModelFile(directory);
        if (!File.Exists(path))
        {
            if (File.Exists(env) || new[] { "postgres", "redis", "assets" }
                .Any(name => Directory.Exists(Path.Combine(directory, name))
                    && Directory.EnumerateFileSystemEntries(Path.Combine(directory, name)).Any()))
                throw new InvalidOperationException("所选目录已有服务数据但缺少对应的 desktop.json。请使用原配置恢复，或选择新的空目录。旧版作品可通过备份导入。");

            var profile = new DesktopProfile(Guid.NewGuid().ToString("N")[..16], NewSecret(), 8080, false);
            profile.Save(directory);
            using var file = new FileStream(env, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            using var writer = new StreamWriter(file);
            writer.WriteLine($"JWT_SECRET_KEY={NewSecret()}");
            writer.WriteLine($"CREDENTIAL_ENCRYPTION_KEY={NewSecret()}");
            writer.WriteLine("# Keep the keys above. Configure a platform gateway only if you want hosted AI features.");
            writer.WriteLine("# Bare values only, without quotes. Relaunch Moshu after saving.");
            foreach (var tier in new[] { "MAIN", "CHEAP", "PREMIUM" })
            {
                writer.WriteLine($"MODEL_GATEWAY_{tier}_URL=");
                writer.WriteLine($"MODEL_GATEWAY_{tier}_KEY=");
            }
            writer.WriteLine("GENERATION_MODEL=");
            writer.WriteLine("CONSISTENCY_SUMMARY_MODEL=");
            writer.WriteLine("CONSISTENCY_EXTRACTION_MODEL=");
            writer.WriteLine("S3_ENDPOINT=http://127.0.0.1:9000");
            writer.WriteLine("S3_ACCESS_KEY=");
            writer.WriteLine("S3_SECRET_KEY=");
            return profile;
        }

        var existing = JsonSerializer.Deserialize<DesktopProfile>(File.ReadAllBytes(path));
        if (existing is null || !Regex.IsMatch(existing.Instance ?? "", "^[0-9a-f]{16}$")
            || !Regex.IsMatch(existing.DatabasePassword ?? "", "^[0-9A-F]{64}$")
            || existing.Port is < 1024 or > 65535)
            throw new InvalidOperationException("desktop.json 配置无效，未重置数据库凭据。请恢复原始文件。");
        return existing;
    }

    public static void ValidateFiles(string directory, bool adminReady)
    {
        var env = ModelFile(directory);
        if (!File.Exists(env))
            throw new InvalidOperationException("找不到 server.env，已停止启动以保护原有密钥。请从备份还原该文件。");
        var lines = File.ReadAllLines(env);
        string Secret(string key)
        {
            var matches = lines.Where(line => line.TrimStart().StartsWith(key + "=", StringComparison.OrdinalIgnoreCase)).ToList();
            if (matches.Count != 1 || matches[0].Split('=', 2)[1].Trim().Length < 32)
                throw new InvalidOperationException($"server.env 中的 {key} 缺失、重复或过短。请还原原始密钥。");
            return matches[0].Split('=', 2)[1].Trim();
        }
        if (Secret("JWT_SECRET_KEY") == Secret("CREDENTIAL_ENCRYPTION_KEY"))
            throw new InvalidOperationException("server.env 中的两份密钥必须各自独立。");
        if (adminReady && !File.Exists(Path.Combine(directory, "postgres", "PG_VERSION")))
            throw new InvalidOperationException("原数据库目录未就绪。请检查数据盘和 postgres 文件夹，未创建空数据库。");
    }

    public void Save(string directory)
    {
        var target = SettingsFile(directory);
        var temp = target + ".tmp";
        File.WriteAllBytes(temp, JsonSerializer.SerializeToUtf8Bytes(this, new JsonSerializerOptions { WriteIndented = true }));
        File.Move(temp, target, overwrite: true);
    }
}
