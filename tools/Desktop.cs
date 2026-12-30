using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("新闻机器人")]
[assembly: System.Reflection.AssemblyProduct("新闻机器人")]

static class Desktop {
    const string Title = "新闻机器人";
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        if (args.Length > 1) return 2;
        if ((args.Length == 0 && Control.ModifierKeys == Keys.Shift) ||
            (args.Length == 1 && args[0] == "--menu")) return Choose();

        string page = args.Length == 0 ? "home" : args[0];
        if (page != "--stop" && Array.IndexOf(Pages.Ids, page) < 0) return 2;
        return Launch(page);
    }

    static int Choose() {
        using (var form = new Form { Text = Title, StartPosition = FormStartPosition.CenterScreen,
                ClientSize = new Size(340, 132), FormBorderStyle = FormBorderStyle.FixedDialog,
                MaximizeBox = false, Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath),
                Font = new Font("Microsoft YaHei UI", 10) }) {
            var pages = new ComboBox { Left = 18, Top = 18, Width = 304,
                DropDownStyle = ComboBoxStyle.DropDownList };
            pages.Items.AddRange(Pages.Labels);
            pages.SelectedIndex = 0;
            var open = new Button { Text = "打开页面", Left = 186, Top = 73, Width = 136,
                Height = 38, DialogResult = DialogResult.OK };
            var stop = new Button { Text = "停止工作台", Left = 18, Top = 73, Width = 136,
                Height = 38, DialogResult = DialogResult.No };
            form.Controls.AddRange(new Control[] {pages, open, stop});
            form.AcceptButton = open;
            var choice = form.ShowDialog();
            if (choice == DialogResult.OK) return Launch(Pages.Ids[pages.SelectedIndex]);
            if (choice == DialogResult.No && MessageBox.Show("请先保存编辑内容。停止工作台不会停止独立运行的自动化任务。继续吗？",
                    Title, MessageBoxButtons.OKCancel, MessageBoxIcon.Question) == DialogResult.OK)
                return Launch("--stop");
            return 0;
        }
    }

    static int Launch(string page) {
        var script = Path.Combine(Root, "workbench", "start.ps1");
        var shell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
        string action = page == "--stop" ? "-Action Stop" : "-Action Open -Page " + page + " -AppWindow";
        try {
            var info = new ProcessStartInfo(shell,
                "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + script + "\" " + action) {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Root
            };
            using (var process = Process.Start(info)) {
                process.WaitForExit();
                if (process.ExitCode == 0) return 0;
            }
        } catch (System.ComponentModel.Win32Exception) {
            MessageBox.Show("无法运行 Windows PowerShell，请检查本机环境。", Title);
            return 1;
        }
        MessageBox.Show(page == "--stop" ? "停止失败，请检查工作台运行记录。" :
            "工作台未能打开。请确认程序位于项目根目录，使用“启动工作台.cmd”查看错误详情。",
            Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
        return 1;
    }
}
