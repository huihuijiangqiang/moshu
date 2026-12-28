using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace Moshu.Launcher;

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        var quiet = args.Contains("--quiet", StringComparer.OrdinalIgnoreCase);
        try
        {
            if (quiet)
            {
                // A GUI process has no console code page. Read and write the
                // redirected pipes directly without changing console settings.
                var utf8 = new UTF8Encoding(false);
                Console.SetOut(new StreamWriter(Console.OpenStandardOutput(), utf8) { AutoFlush = true });
                Console.SetError(new StreamWriter(Console.OpenStandardError(), utf8) { AutoFlush = true });
            }
            var options = LauncherOptions.Parse(args);
            if (options.Help)
            {
                if (quiet) Console.WriteLine(LauncherOptions.Usage);
                else MessageBox.Show(LauncherOptions.Usage, "墨枢", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return 0;
            }
            if (quiet)
            {
                Console.WriteLine(Run(options, Console.WriteLine, null).GetAwaiter().GetResult());
                return 0;
            }

            ApplicationConfiguration.Initialize();
            using var screen = new SetupWindow();
            var exit = 0;
            screen.Shown += async (_, _) =>
            {
                try
                {
                    var message = await Run(options, screen.Progress, screen.AskForAdmin);
                    if (options.OpenBrowser && !options.Stop && !options.Verify) screen.Close();
                    else screen.Finish(message);
                }
                catch (OperationCanceledException) { screen.Close(); exit = 2; }
                catch (Exception error)
                {
                    screen.Close();
                    MessageBox.Show(Describe(error), "墨枢启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    exit = 1;
                }
            };
            Application.Run(screen);
            return exit;
        }
        catch (Exception error)
        {
            if (quiet) Console.Error.WriteLine(Describe(error));
            else MessageBox.Show(Describe(error), "墨枢启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static string Describe(Exception error) => error switch
    {
        InvalidOperationException or TimeoutException or ArgumentException => error.Message,
        UnauthorizedAccessException => "没有权限读取安装文件或写入数据目录，请使用当前用户可读写的本机目录。",
        JsonException => "本地配置、安装清单或初始化信息格式无效，请核对文件或还原备份。",
        IOException => "无法打开本机文件。请确认没有重复启动，并检查目录和剩余空间。",
        _ => "未能启动墨枢。请检查安装文件、Docker Desktop 和本机数据目录。"
    };

    private static async Task<string> Run(LauncherOptions options, Action<string> progress, Func<AdminLogin?>? ask)
    {
        var bundle = DesktopBundle.Open();
        if (options.Verify)
        {
            progress("正在核验安装文件…");
            await Task.Run(bundle.VerifyArchive);
            return $"离线镜像校验通过，版本 {bundle.Revision}。";
        }

        var directory = options.Directory;
        if (options.Stop && !File.Exists(DesktopProfile.SettingsFile(directory)))
            return "当前数据目录尚未启动墨枢。";
        Directory.CreateDirectory(directory);
        using var startupLock = File.Open(Path.Combine(directory, "startup.lock"),
            FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        if (!options.Stop && options.Quiet && !options.AdminStdin && !File.Exists(DesktopProfile.SettingsFile(directory)))
            throw new InvalidOperationException("首次启动请双击应用创建管理员，或通过 --admin-stdin 提供初始化信息。");

        var profile = DesktopProfile.Open(directory);
        var docker = new Docker(directory, profile, bundle);
        progress("正在检查 Docker Desktop…");
        await docker.EnsureEngine(!options.Stop && !options.Quiet, progress);
        if (options.Stop)
        {
            progress("正在停止本机墨枢服务，保留全部数据…");
            await docker.Stop();
            return "墨枢已停止，数据保留在 " + directory;
        }
        DesktopProfile.ValidateFiles(directory, profile.AdminReady);
        var port = await docker.SelectPort(options.Port, profile.Port);
        profile = profile with { Port = port };
        AdminLogin AdminDetails()
        {
            if (options.AdminStdin) return AdminLogin.Read();
            if (ask == null) throw new InvalidOperationException("尚未初始化，请双击应用创建管理员。");
            return ask() ?? throw new OperationCanceledException();
        }
        if (profile.AdminReady && options.AdminStdin)
            throw new InvalidOperationException("此实例已初始化，不能重复创建管理员或覆盖密码。");

        var recovering = !profile.AdminReady && File.Exists(Path.Combine(directory, "postgres", "PG_VERSION"));
        var login = profile.AdminReady || recovering ? null : AdminDetails();
        await bundle.LoadImages(docker, progress);
        foreach (var folder in new[] { "postgres", "redis", "assets" })
            Directory.CreateDirectory(Path.Combine(directory, folder));

        progress($"正在启动本机服务并检查数据版本…\n工作台端口 {port}");
        if (!profile.AdminReady)
        {
            try
            {
                await docker.Start(options.Timeout, initialize: true);
                if (recovering) progress("正在检查上次初始化是否已完成…");
                if (recovering && await docker.HasBootstrapAdmin())
                {
                    progress("已找到原管理员，继续使用原有账号和密码。");
                }
                else
                {
                    login ??= AdminDetails();
                    progress("正在创建本机管理员…");
                    await docker.Bootstrap(login);
                }
                profile = profile with { AdminReady = true };
                profile.Save(directory);
                progress("正在关闭初始化入口并核对服务状态…");
                await docker.Start(options.Timeout, initialize: false);
            }
            catch
            {
                // This fresh instance must never be left with bootstrap enabled.
                await docker.Stop();
                throw;
            }
        }
        else await docker.Start(options.Timeout, initialize: false);
        var url = $"http://127.0.0.1:{port}/workspace";
        progress("正在检查写作台与接口…");
        await VerifyWorkspace(url, bundle.Revision + "-" + profile.Instance);
        profile.Save(directory);
        if (options.OpenBrowser)
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        return $"工作台已就绪\n{url}\n数据目录 {directory}";
    }

    private static async Task VerifyWorkspace(string url, string revision)
    {
        using var client = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false })
            { Timeout = TimeSpan.FromSeconds(5) };
        var ready = new Uri(new Uri(url), "/api/health/ready");
        for (var attempt = 0; attempt < 15; attempt++)
        {
            try
            {
                using var health = JsonDocument.Parse(await client.GetStringAsync(ready));
                var json = health.RootElement;
                if (json.TryGetProperty("status", out var state) && state.GetString() == "ready"
                    && json.TryGetProperty("revision", out var version) && version.GetString() == revision)
                {
                    var page = await client.GetStringAsync(url);
                    if (page.Contains("id=\"app\"") && page.Contains("type=\"module\"")) return;
                }
            }
            catch (Exception error) when (error is HttpRequestException or TaskCanceledException or JsonException) { }
            await Task.Delay(1000);
        }
        throw new InvalidOperationException("工作台与当前数据实例未能同时就绪。请检查端口占用和 Docker 容器状态。");
    }
}
