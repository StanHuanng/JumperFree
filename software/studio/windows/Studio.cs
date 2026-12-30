using System;
using System.IO;
using System.Text;
using System.Diagnostics;
using System.Drawing;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

sealed partial class Studio : Form {
    const string Home = "https://studio.jumperfree.invalid/index.html";
    readonly string folder = AppDomain.CurrentDomain.BaseDirectory;
    readonly WebView2 view = new WebView2();
    readonly Process bridge = new Process();

    Studio(bool displayOnly) {
        viewer = displayOnly;
        Text = "JumperFree Studio";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.Manual;
        BackColor = Color.FromArgb(247,246,242);
        if (viewer) Opacity = 0; // Reveal the first data view, never an empty Studio shell.
        PlaceWindow(viewer);
        view.Dock = DockStyle.Fill;
        view.DefaultBackgroundColor = BackColor;
        Controls.Add(view);
        Shown += Start;
        FormClosed += (s,e) => {
            DropForm();
            try { bridge.StandardInput.Close(); } catch (InvalidOperationException) {}
            bridge.Dispose();
        };
    }
    async void Start(object sender, EventArgs e) {
        Listen();
        if (viewer) CloseUnusedViewer();
        try {
            var data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                    "JumperFree","Studio","WebView");
            var env = await CoreWebView2Environment.CreateAsync(null,data);
            if (IsDisposed) return;
            await view.EnsureCoreWebView2Async(env);
            var core = view.CoreWebView2;
            core.SetVirtualHostNameToFolderMapping("studio.jumperfree.invalid", Path.Combine(folder,"ui"),
                                                  CoreWebView2HostResourceAccessKind.Deny);
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.IsZoomControlEnabled = false;
            // Old WebView runtimes retain the native caption, including its drag area.
            try {
                core.Settings.IsNonClientRegionSupportEnabled = true;
                await core.AddScriptToExecuteOnDocumentCreatedAsync("window.studioFramed=true");
            } catch (NotImplementedException) {}
            core.NavigationStarting += (s,a) => {
                a.Cancel = a.Uri != Home;
                if (!a.Cancel) RefreshWindowFrame(false);
            };
            core.ProcessFailed += (s,a) => {
                if (!IsDisposed && a.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                    RefreshWindowFrame(false);
            };
            core.NewWindowRequested += (s,a) => { a.Handled = true; };
            if (viewer) await core.AddScriptToExecuteOnDocumentCreatedAsync("window.studioViewer=true");
            core.WebMessageReceived += (s,a) => {
                if (a.Source != Home) return;
                var line = a.TryGetWebMessageAsString();
                if (WindowMessage(line) || PresentationMessage(line) || viewer || bridge.HasExited) return;
                if (line.Length < 2000000 && line.IndexOfAny(new char[]{'\r','\n'}) < 0)
                    bridge.StandardInput.WriteLine(line);
            };
            if (!viewer) StartBridge();
            core.Navigate(Home);
        } catch (Exception) {
            loaded.TrySetException(new IOException("Studio unavailable"));
            if (!IsDisposed && !viewer) MessageBox.Show(this, "无法启动，请完整解压后重新打开 Studio。","JumperFree Studio");
            if (!IsDisposed) Close();
        }
    }
    async void StartBridge() {
        try {
            bridge.StartInfo = new ProcessStartInfo(Path.Combine(folder,"jumperfree-mcp.exe"),"--studio") {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = folder,
                RedirectStandardInput = true, RedirectStandardOutput = true, StandardOutputEncoding = Encoding.UTF8
            };
            bridge.Start();
            while (!IsDisposed) {
                var line = await bridge.StandardOutput.ReadLineAsync();
                if (IsDisposed) return;
                if (line == null) throw new IOException("Host exited");
                view.CoreWebView2.PostWebMessageAsJson(line);
            }
        } catch (Exception) {
            if (!IsDisposed) MessageBox.Show(this, "请重新打开 Studio。","JumperFree Studio");
        }
    }
}
