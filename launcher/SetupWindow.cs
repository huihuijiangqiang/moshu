using System.Net.Mail;
using System.Text.Json;

namespace Moshu.Launcher;

internal sealed record AdminLogin(string Name, string Email, string Password)
{
    public bool Valid() =>
        !string.IsNullOrWhiteSpace(Name) && Name.Length <= 100
        && !string.IsNullOrWhiteSpace(Email) && Email.Length <= 255
        && MailAddress.TryCreate(Email, out var email) && email.Address == Email
        && !string.IsNullOrWhiteSpace(Password) && Password.Length is >= 8 and <= 128;

    public static AdminLogin Read()
    {
        if (!Console.IsInputRedirected)
            throw new InvalidOperationException("初始化管理员必须使用重定向的标准输入。");
        using var reader = new StreamReader(Console.OpenStandardInput(), System.Text.Encoding.UTF8);
        var login = JsonSerializer.Deserialize<AdminLogin>(reader.ReadLine() ?? "",
            new JsonSerializerOptions(JsonSerializerDefaults.Web));
        if (login == null || !login.Valid()) throw new InvalidOperationException("管理员姓名、邮箱或密码无效。");
        return login;
    }

    public override string ToString() => "Administrator";
}

internal sealed class SetupWindow : Form
{
    private static readonly Color Ink = Color.FromArgb(22, 59, 58);
    private static readonly Color Paper = Color.FromArgb(250, 249, 245);
    private readonly Label status;
    private readonly ProgressBar progress;
    private readonly Button close;

    public SetupWindow()
    {
        AutoScaleMode = AutoScaleMode.Dpi;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        ControlBox = false;
        BackColor = Paper;
        ForeColor = Ink;
        Text = "墨枢 · 本机工作台";
        Font = new Font(SystemFonts.MessageBoxFont!.FontFamily, 10);
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        ClientSize = new Size(486, 226);
        Controls.Add(Heading("墨枢"));
        status = new Label { Location = new Point(28, 83), Size = new Size(430, 88), Text = "正在检查本机环境…" };
        progress = new ProgressBar { Location = new Point(28, 178), Size = new Size(430, 8), Style = ProgressBarStyle.Marquee };
        close = Primary("关闭", 165);
        close.Visible = false;
        close.Click += (_, _) => Close();
        Controls.AddRange([status, progress, close]);
    }

    private static Label Heading(string text) => new()
    {
        Text = text, Location = new Point(25, 22), Size = new Size(425, 53),
        Font = new Font(SystemFonts.MessageBoxFont!.FontFamily, 20, FontStyle.Bold), ForeColor = Ink
    };

    private static Button Primary(string text, int top) => new()
    {
        Text = text, Location = new Point(318, top), Size = new Size(138, 38),
        FlatStyle = FlatStyle.Flat, BackColor = Ink, ForeColor = Color.White,
    };

    public void Progress(string text) => status.Text = text;
    public void Finish(string text)
    {
        status.Text = text;
        progress.Visible = false;
        close.Visible = ControlBox = true;
        AcceptButton = close;
        close.Focus();
    }

    public AdminLogin? AskForAdmin()
    {
        using var dialog = new Form
        {
            Text = "墨枢 · 初次使用", Owner = this, Font = Font,
            ClientSize = new Size(486, 398), StartPosition = FormStartPosition.CenterParent,
            BackColor = Paper, ForeColor = Ink, AutoScaleMode = AutoScaleMode.Dpi,
            FormBorderStyle = FormBorderStyle.FixedDialog, MaximizeBox = false, MinimizeBox = false
        };
        dialog.Controls.Add(Heading("创建本机管理员"));
        dialog.Controls.Add(new Label
        {
            Text = "用这个邮箱和密码登录工作台。账号和作品保存在本机。",
            Location = new Point(28, 80), Size = new Size(432, 33)
        });
        TextBox Input(string label, int y, int max, bool secret = false)
        {
            var box = new TextBox { Location = new Point(132, y), Size = new Size(322, 32),
                UseSystemPasswordChar = secret, MaxLength = max, AccessibleName = label };
            dialog.Controls.Add(new Label { Text = label, Location = new Point(28, y + 3), Size = new Size(102, 28) });
            dialog.Controls.Add(box);
            return box;
        }
        var name = Input("显示名称", 122, 100);
        var email = Input("登录邮箱", 168, 255);
        var password = Input("登录密码", 214, 128, true);
        var confirm = Input("确认密码", 260, 128, true);
        var hint = new Label { Text = "密码长度为 8 至 128 个字符。", Location = new Point(28, 308), Size = new Size(424, 28) };
        var submit = Primary("创建并启动", 342);
        dialog.Controls.AddRange([hint, submit]);
        dialog.AcceptButton = submit;
        AdminLogin? login = null;
        submit.Click += (_, _) =>
        {
            var data = new AdminLogin(name.Text.Trim(), email.Text.Trim(), password.Text);
            if (!data.Valid()) hint.Text = "请填写姓名、有效邮箱和至少 8 个字符的密码。";
            else if (password.Text != confirm.Text) hint.Text = "两次输入的密码不同。";
            else
            {
                login = data;
                dialog.DialogResult = DialogResult.OK;
            }
        };
        return dialog.ShowDialog(this) == DialogResult.OK ? login : null;
    }
}
