// Windows, per-user. No administrative rights, driver changes or automatic registration.
using System;
using System.IO;
using System.IO.Compression;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Diagnostics;
using System.Reflection;
using System.Windows.Forms;
using System.Threading.Tasks;

sealed class Setup : Form {
    const string Product = "JumperFree Studio";
    const string Exe = Product + ".exe";
    static readonly string Programs = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs");
    static readonly string Folder = Path.Combine(Programs, Product);
    readonly Button install = new Button();
    readonly Label status = new Label();
    readonly Color paper = Color.FromArgb(247,246,242);
    readonly Color ink = Color.FromArgb(53,54,48);
    bool working;

    Setup(){
        Text = Product;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        BackColor = paper;
        ForeColor = ink;
        Font = new Font("Microsoft YaHei UI",10f);
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96,96);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        ClientSize = new Size(464,332);
        var logo = new Panel { Bounds = new Rectangle(200,48,64,64), BackColor = paper };
        logo.Paint += (sender,paint) => {
            var g = paint.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.ScaleTransform(logo.Width/100f,logo.Height/100f);
            using (var pen = new Pen(ink,16f)){
                pen.StartCap=pen.EndCap=LineCap.Round;
                g.DrawLine(pen,16,13,16,45);
                g.DrawLine(pen,46,13,46,45);
                g.DrawBezier(pen,17,67,30,108,82,90,82,58);
                g.DrawLine(pen,82,58,82,44);
            }
            using (var dot = new SolidBrush(Color.FromArgb(240,96,41))) {
                g.FillEllipse(dot,70,2,24,24);
            }
        };
        var heading = new Label { Text = Product, Font = new Font("Segoe UI",20,FontStyle.Bold),
            Bounds = new Rectangle(4,128,456,48), TextAlign = ContentAlignment.MiddleCenter };
        status.SetBounds(12,272,440,44);
        status.TextAlign = ContentAlignment.MiddleCenter;
        status.ForeColor = Color.FromArgb(107,108,101);
        install.SetBounds(140,208,184,48);
        install.Text = File.Exists(Path.Combine(Folder, Exe)) ? "打开 Studio" : "安装并打开";
        install.BackColor = ink;
        install.ForeColor = paper;
        install.UseVisualStyleBackColor = false;
        install.FlatStyle = FlatStyle.Flat;
        install.FlatAppearance.BorderSize = 0;
        install.Cursor = Cursors.Hand;
        install.Click += Start;
        install.Resize += (s,e) => Round();
        Controls.AddRange(new Control[] {logo, heading, install, status});
        Round();
        FormClosing += (s,e) => e.Cancel = working;
    }
    void Round(){
        int w=install.Width,h=install.Height,d=h*2/3;
        using(var path = new GraphicsPath()){
            path.AddArc(0,0,d,d,180,90);
            path.AddArc(w-d,0,d,d,270,90);
            path.AddArc(w-d,h-d,d,d,0,90);
            path.AddArc(0,h-d,d,d,90,90);
            path.CloseFigure();
            install.Region = new Region(path);
        }
    }

    // Stage the exact embedded portable build, then publish the directory atomically.
    static string Extract(string parent){
        var dest = Path.Combine(parent, Product);
        var app = Path.Combine(dest, Exe);
        var source = Assembly.GetExecutingAssembly();
        if (Directory.Exists(dest)){
            // Only reopen our matching build. Never overwrite a previous installation.
            if ((File.GetAttributes(dest) & FileAttributes.ReparsePoint) != 0 ||
                !File.Exists(app) || !File.Exists(Path.Combine(dest,".studio-install")) ||
                File.ReadAllText(Path.Combine(dest,".studio-install")) != source.ManifestModule.ModuleVersionId.ToString())
                throw new IOException();
            return app;
        }
        Directory.CreateDirectory(parent);
        var tmp = Path.Combine(parent, ".jf-" + Guid.NewGuid().ToString("N"));
        using(var payload = source.GetManifestResourceStream("Studio.zip"))
        using(var archive = new ZipArchive(payload, ZipArchiveMode.Read)){
            archive.ExtractToDirectory(tmp);
        }
        foreach (var name in new[]{Exe, "jumperfree-mcp.exe", @"ui\index.html", @"ui\board.js"}){
            if (!File.Exists(Path.Combine(tmp,name))) throw new InvalidDataException();
        }
        File.WriteAllText(Path.Combine(tmp,".studio-install"),source.ManifestModule.ModuleVersionId.ToString());
        Directory.Move(tmp,dest);
        return app;
    }
    static void Shortcut(string exe){
        var menu = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        if(String.IsNullOrEmpty(menu))return;
        string path = Path.Combine(menu,Product+".lnk");
        if(File.Exists(path))return;
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(path);
        link.TargetPath = exe;
        link.WorkingDirectory = Folder;
        link.Save();
    }
    async void Start(object sender, EventArgs e){
        working = true;
        install.Enabled = false;
        install.Text = "正在准备…";
        try{
            string exe = await Task.Run(() => Extract(Programs));
            try { Shortcut(exe); } catch (Exception) { /* The app still runs without a shortcut. */ }
            Process.Start(new ProcessStartInfo(exe) {UseShellExecute=false,WorkingDirectory=Folder});
            working = false;
            Close();
        }catch(Exception){
            working = false;
            install.Text = "重试";
            install.Enabled = true;
            status.Text = Directory.Exists(Folder) ? "已有其他安装，请从原位置打开 Studio" : "安装未完成，请检查可用空间和文件权限";
        }
    }
    [STAThread] static void Main(){
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Setup());
    }
}
