using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace Moshu.Launcher;

internal sealed class Docker
{
    private readonly string binary;
    private readonly string? desktop;
    private readonly string[] project;
    private readonly Dictionary<string, string> environment;
    public readonly record struct Result(int Code, string Output)
    {
        public bool Success => Code == 0;
    }

    public Docker(string directory, DesktopProfile profile, DesktopBundle bundle)
    {
        string[] roots = [
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Docker", "Docker"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Docker")
        ];
        desktop = roots.Select(root => Path.Combine(root, "Docker Desktop.exe")).FirstOrDefault(File.Exists);
        binary = roots.Select(root => Path.Combine(root, "resources", "bin", "docker.exe"))
            .Concat((Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator)
                .Where(Path.IsPathFullyQualified).Select(path => Path.Combine(path, "docker.exe")))
            .FirstOrDefault(File.Exists) ?? throw new InvalidOperationException(
                "请先安装 Docker Desktop 并切换到 Linux 容器，然后重新启动墨枢。\nhttps://www.docker.com/products/docker-desktop/");
        project = ["compose", "-p", "moshu-desktop-" + profile.Instance, "-f", DesktopBundle.Compose];
        environment = new()
        {
            ["COMPOSE_DISABLE_ENV_FILE"] = "1",
            ["MOSHU_REVISION"] = bundle.Revision,
            ["MOSHU_INSTANCE"] = profile.Instance,
            ["MOSHU_DATA"] = directory.Replace('\\', '/'),
            ["MOSHU_PORT"] = profile.Port.ToString(),
            ["MOSHU_DB_PASS"] = profile.DatabasePassword,
            ["MOSHU_SETUP_TOKEN"] = ""
        };
    }

    public async Task<Result> Run(string[] arguments, string? input = null, TimeSpan? timeout = null)
    {
        var info = new ProcessStartInfo(binary)
        {
            WorkingDirectory = DesktopBundle.Root,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            RedirectStandardInput = input != null, StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        if (input != null) info.StandardInputEncoding = new UTF8Encoding(false);
        foreach (var argument in arguments) info.ArgumentList.Add(argument);
        foreach (var key in info.Environment.Keys.ToArray())
        {
            if (key.StartsWith("COMPOSE_", StringComparison.OrdinalIgnoreCase)
                || key.StartsWith("MOSHU_", StringComparison.OrdinalIgnoreCase)
                || key is "DOCKER_HOST" or "DOCKER_CONTEXT" or "DOCKER_TLS_VERIFY" or "DOCKER_CERT_PATH")
                info.Environment.Remove(key);
        }
        if (arguments[0] == "compose")
            foreach (var item in environment) info.Environment[item.Key] = item.Value;
        using var process = new Process { StartInfo = info };
        process.Start();
        var output = process.StandardOutput.ReadToEndAsync();
        var errors = process.StandardError.ReadToEndAsync();
        using var limit = new CancellationTokenSource(timeout ?? TimeSpan.FromSeconds(30));
        try
        {
            if (input != null)
            {
                await process.StandardInput.WriteLineAsync(input.AsMemory(), limit.Token);
                process.StandardInput.Close();
            }
            await process.WaitForExitAsync(limit.Token);
            // Raw Docker errors can include interpolated credentials and must
            // never be copied to a message box or persistent log.
            await errors;
            return new Result(process.ExitCode, (await output).Trim());
        }
        catch (OperationCanceledException)
        {
            // Disposing Process does not stop docker compose or its child CLI.
            // End only the process tree started for this command before recovery.
            try
            {
                if (!process.HasExited) process.Kill(entireProcessTree: true);
                await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(5));
            }
            catch (Exception error) when (error is InvalidOperationException or
                System.ComponentModel.Win32Exception or TimeoutException or AggregateException)
            {
                throw new TimeoutException("Docker 命令超时且未能确认进程已退出。请检查 Docker Desktop 中本实例的状态。");
            }
            throw new TimeoutException("等待 Docker 超时。请确认 Docker Desktop 正常运行，并允许访问数据目录。");
        }
    }

    public async Task EnsureEngine(bool allowStart, Action<string> progress)
    {
        var context = await Run(["context", "inspect", "--format", "{{.Endpoints.docker.Host}}"]);
        if (!context.Success || !context.Output.StartsWith("npipe:////./pipe/", StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("请切换到本机 Docker Desktop 的 Linux 容器环境。墨枢桌面版不会向远程 Docker 发送数据。");
        var version = await Run(["compose", "version", "--short"]);
        var number = Regex.Match(version.Output, @"\d+\.\d+(\.\d+)?").Value;
        if (!version.Success || !Version.TryParse(number, out var compose) || compose < new Version(2, 30))
            throw new InvalidOperationException("请更新 Docker Desktop。墨枢需要 Docker Compose 2.30 或更高版本。");
        var deadline = DateTime.UtcNow.AddMinutes(3);
        bool attempted = false;
        do
        {
            var result = await Run(["info", "--format", "{{.OSType}}"]);
            if (result.Success)
            {
                if (result.Output != "linux")
                    throw new InvalidOperationException("请在 Docker Desktop 中切换到 Linux 容器。");
                return;
            }
            if (!allowStart || desktop == null)
                throw new InvalidOperationException("无法连接本机 Docker，请先启动 Docker Desktop。");
            if (!attempted)
            {
                progress("正在等待 Docker Desktop 启动…");
                Process.Start(new ProcessStartInfo(desktop) { UseShellExecute = true, WindowStyle = ProcessWindowStyle.Hidden });
                attempted = true;
            }
            await Task.Delay(TimeSpan.FromSeconds(3));
        } while (DateTime.UtcNow < deadline);
        throw new TimeoutException("Docker Desktop 尚未就绪，请先检查 Docker 的运行状态。");
    }

    private static bool FreePort(int port)
    {
        var listener = new TcpListener(IPAddress.Loopback, port) { ExclusiveAddressUse = true };
        try { listener.Start(); return true; }
        catch (SocketException) { return false; }
        finally { listener.Stop(); }
    }

    public async Task<int> SelectPort(int? requested, int saved)
    {
        var port = requested ?? saved;
        if (!FreePort(port))
        {
            var current = await Run([.. project, "port", "frontend", "80"]);
            if (!current.Success || current.Output != $"127.0.0.1:{port}")
            {
                if (requested != null)
                    throw new InvalidOperationException($"端口 {port} 已被占用。请换一个 --port，或省略此参数自动选择。");
                port = Enumerable.Range(8080, 120).FirstOrDefault(FreePort);
                if (port == 0) throw new InvalidOperationException("未找到可用端口，请通过 --port 指定。");
            }
        }
        environment["MOSHU_PORT"] = port.ToString();
        return port;
    }

    public async Task Start(TimeSpan timeout, bool initialize)
    {
        environment["MOSHU_SETUP_TOKEN"] = initialize ? DesktopProfile.NewSecret() : "";
        var result = await Run([.. project, "up", "-d", "--no-build", "--pull", "never",
            "--wait", "--wait-timeout", ((int)timeout.TotalSeconds).ToString()], timeout: timeout.Add(TimeSpan.FromSeconds(45)));
        if (!result.Success)
        {
            var states = await Run([.. project, "ps", "-a", "--format", "{{.Service}} {{.State}} {{.Health}}"]);
            var summary = states.Output.Split('\n').Select(line => line.Trim())
                .Where(line => Regex.IsMatch(line, @"^(postgres|redis|migration|api|frontend|worker|dispatcher|beat) [a-z ]+$"));
            throw new InvalidOperationException("本机服务未能全部就绪。请检查 Docker 的可用内存、数据目录权限和 server.env。\n"
                + string.Join("\n", summary));
        }
    }

    public async Task<bool> HasBootstrapAdmin()
    {
        // Recovery only. A crash may leave the DB committed before desktop.json
        // was updated. Never guess credentials, create a new owner or return PII.
        const string sql = """
            BEGIN READ ONLY;
            SELECT CASE
                WHEN NOT EXISTS (SELECT 1 FROM users) THEN 'empty'
                WHEN EXISTS (SELECT 1 FROM users WHERE system_role = 'super_admin' AND is_active)
                 AND EXISTS (SELECT 1 FROM admin_audit_logs WHERE action = 'auth.bootstrap') THEN 'ready'
                ELSE 'unexpected'
            END;
            COMMIT;
            """;
        var state = await Run([.. project, "exec", "-T", "postgres", "psql", "-XqAt",
            "-v", "ON_ERROR_STOP=1", "-U", "moshu", "-d", "moshu", "-c", sql]);
        if (!state.Success || state.Output is not ("empty" or "ready"))
            throw new InvalidOperationException("无法确认原管理员状态，未修改账号或密码。请检查数据目录和原始配置。");
        return state.Output == "ready";
    }

    public async Task Bootstrap(AdminLogin login)
    {
        // Send user input through stdin; never put credentials in command arguments.
        const string code = """
            import json, os, sys, urllib.request, urllib.error
            data = json.load(sys.stdin)
            data["bootstrap_token"] = os.environ["BOOTSTRAP_TOKEN"]
            request = urllib.request.Request("http://127.0.0.1:8000/auth/bootstrap",
                data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    print(response.status)
            except urllib.error.HTTPError as exc:
                print(exc.code)
            """;
        var result = await Run([.. project, "exec", "-T", "api", "python", "-c", code],
            JsonSerializer.Serialize(login, new JsonSerializerOptions(JsonSerializerDefaults.Web)));
        if (!result.Success || result.Output is not ("201" or "409"))
            throw new InvalidOperationException("未完成管理员初始化。请核对邮箱、密码及 Docker 状态后重试。");
        if (result.Output == "409")
            throw new InvalidOperationException("该数据库已有账号，未重设密码。请还原原先的 desktop.json 后重新启动。");
    }

    public async Task Stop()
    {
        var result = await Run([.. project, "down", "--timeout", "30"], timeout: TimeSpan.FromMinutes(3));
        if (!result.Success) throw new InvalidOperationException("停止墨枢失败，请在 Docker Desktop 查看本实例的状态。");
    }
}
