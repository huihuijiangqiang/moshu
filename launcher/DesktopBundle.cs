using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace Moshu.Launcher;

internal sealed record DesktopBundle(string Revision, string Commit, Dictionary<string, string> Images, string Sha256)
{
    internal static readonly string Root = AppContext.BaseDirectory;
    internal static readonly string Archive = Path.Combine(Root, "images.tar.gz");
    internal static readonly string Compose = Path.Combine(Root, "desktop.compose.yml");
    private static readonly string[] Services = ["server", "frontend", "postgres", "redis"];

    public static DesktopBundle Open()
    {
        var path = Path.Combine(Root, "manifest.json");
        if (!File.Exists(path) || !File.Exists(Compose) || !File.Exists(Archive))
            throw new InvalidOperationException("安装文件不完整。请重新安装墨枢，便携版需完整解压后再打开，不能单独复制 Moshu.exe。");

        var bundle = JsonSerializer.Deserialize<DesktopBundle>(File.ReadAllBytes(path));
        if (bundle is null || !Regex.IsMatch(bundle.Commit ?? "", "^[a-f0-9]{40}$")
            || bundle.Revision != bundle.Commit![..12]
            || !Regex.IsMatch(bundle.Sha256 ?? "", "^[A-Fa-f0-9]{64}$")
            || bundle.Images is null || bundle.Images.Count != Services.Length
            || Services.Any(name => !bundle.Images.TryGetValue(name, out var id)
                || !Regex.IsMatch(id ?? "", "^sha256:[a-f0-9]{64}$")))
            throw new InvalidOperationException("版本清单无效。请重新下载安装包。");
        return bundle;
    }

    public void VerifyArchive()
    {
        using var stream = File.OpenRead(Archive);
        if (!Sha256.Equals(Convert.ToHexString(SHA256.HashData(stream)), StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("服务镜像校验失败，已停止加载。请重新下载并核对安装包的 SHA-256。");
    }

    public async Task LoadImages(Docker docker, Action<string> progress)
    {
        async Task<bool> Match()
        {
            var names = Services.Select(name => $"moshu-desktop/{name}:{Revision}");
            var result = await docker.Run(["image", "inspect", "--format", "{{.Id}}", .. names]);
            return result.Success && result.Output.Split(['\n', '\r'], StringSplitOptions.RemoveEmptyEntries)
                .SequenceEqual(Services.Select(name => Images[name]));
        }

        if (await Match()) return;
        progress("正在校验离线服务包…");
        await Task.Run(VerifyArchive);
        progress("正在导入本地服务，首次启动可能需要几分钟…");
        var import = await docker.Run(["image", "load", "--input", Archive], timeout: TimeSpan.FromMinutes(15));
        if (!import.Success || !await Match())
            throw new InvalidOperationException("未能完整导入本地镜像。请检查 Docker Desktop 的 Linux 容器模式、磁盘可用空间及安装文件。");
    }
}
