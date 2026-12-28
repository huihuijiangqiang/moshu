namespace Moshu.Launcher;

internal sealed class LauncherOptions
{
    public bool Quiet { get; private set; }
    public bool OpenBrowser { get; private set; } = true;
    public bool Stop { get; private set; }
    public bool Verify { get; private set; }
    public bool Help { get; private set; }
    public bool AdminStdin { get; private set; }
    public string Directory { get; private set; } = DesktopProfile.DefaultDirectory;
    public int? Port { get; private set; }
    public TimeSpan Timeout { get; private set; } = TimeSpan.FromMinutes(5);

    public const string Usage = """
        墨枢 · Windows 个人工作台

        双击启动服务并打开工作台。首次使用时创建本机管理员。
        --stop                 停止此数据目录对应的服务，保留数据
        --data-dir <目录>       使用独立的数据与配置目录
        --port <端口>           指定本机端口（1024–65535）
        --timeout <秒>          启动超时（30–1800）
        --no-browser           启动后不自动打开浏览器
        --verify-bundle        仅校验安装文件
        --quiet                不显示对话框，通过退出码报告结果
        --admin-stdin          首次启动从标准输入读取管理员 JSON
        """;

    public static LauncherOptions Parse(string[] args)
    {
        var options = new LauncherOptions();
        for (var i = 0; i < args.Length; i++)
        {
            string Value()
            {
                if (++i >= args.Length || string.IsNullOrWhiteSpace(args[i]) || args[i].StartsWith("--"))
                    throw new ArgumentException("参数缺少有效值。");
                return args[i];
            }
            switch (args[i].ToLowerInvariant())
            {
                case "--stop": options.Stop = true; break;
                case "--quiet": options.Quiet = true; options.OpenBrowser = false; break;
                case "--verify-bundle": options.Verify = true; break;
                case "--no-browser": options.OpenBrowser = false; break;
                case "--admin-stdin": options.AdminStdin = true; break;
                case "--data-dir":
                    options.Directory = Path.TrimEndingDirectorySeparator(Path.GetFullPath(Value()));
                    if (options.Directory.StartsWith(@"\\") ||
                        string.Equals(options.Directory, Path.GetPathRoot(options.Directory), StringComparison.OrdinalIgnoreCase))
                        throw new ArgumentException("请选择本机磁盘上的独立数据文件夹。");
                    break;
                case "--port":
                    if (!int.TryParse(Value(), out var port) || port is < 1024 or > 65535)
                        throw new ArgumentException("请指定 1024 到 65535 之间的端口。");
                    options.Port = port;
                    break;
                case "--timeout":
                    if (!int.TryParse(Value(), out var seconds) || seconds is < 30 or > 1800)
                        throw new ArgumentException("请指定 30 到 1800 秒的启动超时。");
                    options.Timeout = TimeSpan.FromSeconds(seconds);
                    break;
                case "--help": case "-h": case "/?": options.Help = true; break;
                default: throw new ArgumentException("启动参数无效。请使用 --help 查看说明。");
            }
        }
        if (options.Stop && options.Verify || options.AdminStdin && (options.Stop || options.Verify))
            throw new ArgumentException("停止、校验和管理员初始化请分开执行。");
        return options;
    }
}
