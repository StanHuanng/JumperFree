using System;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

// One display per interactive logon. The MCP process never hands its device to the viewer.
sealed partial class Studio {
    const int Unavailable = 2, Stale = 3, Failed = 4, Busy = 5, Limit = 196608;
    static readonly SecurityIdentifier account = WindowsIdentity.GetCurrent().User;
    static readonly string endpoint = "JumperFree.Studio." + account.Value + "." + Process.GetCurrentProcess().SessionId;
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
    readonly TaskCompletionSource<bool> loaded = new TaskCompletionSource<bool>();
    TaskCompletionSource<int> pendingDisplay;
    int ticket;
    bool viewer, monitoring;

    static PipeSecurity Access() {
        var acl = new PipeSecurity();
        acl.SetAccessRuleProtection(true, false);
        acl.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null),
                                             PipeAccessRights.FullControl, AccessControlType.Deny));
        var user = account;
        foreach (SecurityIdentifier id in WindowsIdentity.GetCurrent().Groups)
            if (id.Value.StartsWith("S-1-5-5-", StringComparison.Ordinal)) { user = id; break; }
        acl.AddAccessRule(new PipeAccessRule(user, PipeAccessRights.ReadWrite, AccessControlType.Allow));
        return acl;
    }

    // --send is a short-lived client of the same executable. No JSON on the command line.
    static int Deliver(byte[] data, int timeout) {
        if (data.Length == 0 || data.Length > Limit) return Failed;
        using (var pipe = new NamedPipeClientStream(".", endpoint, PipeDirection.InOut,
                   PipeOptions.None, TokenImpersonationLevel.Identification)) {
            try { pipe.Connect(timeout); }
            catch (TimeoutException) { return Unavailable; }
            pipe.Write(BitConverter.GetBytes(data.Length),0,4);
            pipe.Write(data,0,data.Length);
            var answer = pipe.ReadByte();
            return answer == 0 || answer == Stale || answer == Busy ? answer : Failed;
        }
    }

    static async Task<byte[]> ReadBytes(Stream input, int length) {
        if (length < 1 || length > Limit) throw new InvalidDataException();
        byte[] bytes = new byte[length];
        for (int i=0;i<length;) {
            int n = await input.ReadAsync(bytes,i,length-i);
            if (n == 0) throw new EndOfStreamException();
            i+=n;
        }
        return bytes;
    }

    async Task<int> Present(Stream input) {
        byte[] length = await ReadBytes(input,4);
        string data = Utf8.GetString(await ReadBytes(input,BitConverter.ToInt32(length,0)));
        await loaded.Task;
        if (data == "activate") {
            if (formPipe != null && acceptedReview == null) { RaiseWindow(); return 0; }
            if (viewer || temporary) {
                if (viewer) {
                    viewer = false;
                    monitoring = false;
                    PlaceWindow(false);
                    StartBridge();
                } else RestoreMain();
                view.CoreWebView2.PostWebMessageAsString("main");
            }
            RaiseWindow();
            return 0;
        }
        var answer = pendingDisplay = new TaskCompletionSource<int>();
        var id = ++ticket;
        view.CoreWebView2.PostWebMessageAsString("display:" + id + ":" + data);
        return await answer.Task;
    }

    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool FlashWindow(IntPtr window, bool invert);

    async void CloseUnusedViewer() {
        // No invisible process is left behind if the requester exits during startup.
        await Task.Delay(15000);
        if (!IsDisposed && viewer && Opacity == 0) Close();
    }

    void RaiseWindow() {
        if (Opacity == 0) { Opacity = 1; AllowTransparency = false; }
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Show();
        Activate();
        if (!ContainsFocus && ActiveForm != this) FlashWindow(Handle, true);
    }

    // Serialize requests on the UI context. No access to the bridge command stream.
    async void Listen() {
        while (!IsDisposed) {
            bool retry = false;
            try {
                using (var server = new NamedPipeServerStream(endpoint, PipeDirection.InOut, 1,
                       PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 8192, 1024, Access())) {
                    await server.WaitForConnectionAsync();
                    var work = Present(server);
                    var done = await Task.WhenAny(work,Task.Delay(13000));
                    if (done != work) { pendingDisplay = null; continue; }
                    var answer = await work;
                    bool quit = viewer && !monitoring && answer == 10;
                    server.WriteByte((byte)(answer == 10 ? 0 : answer));
                    server.Flush();
                    if (quit) { BeginInvoke((Action)Close); return; }
                }
            } catch (Exception ex) {
                Debug.WriteLine(ex.Message);
                retry = true;
            } finally { pendingDisplay = null; }
            if (retry && !IsDisposed) await Task.Delay(125);
        }
    }

    // A display ACK cannot carry a decision. Each form owns a fresh, logon-only
    // channel to the requesting Host. A matching acceptance retains only stop.
    NamedPipeServerStream formPipe;
    string formKey, formType, acceptedReview;

    void DropForm() {
        var old = formPipe;
        formKey = null;
        acceptedReview = null;
        formPipe = null;
        if (old != null) old.Dispose();
    }

    void FormStatus(string key, string line) {
        if (!IsDisposed && key == formKey) {
            if (line == "ACCEPTED" && formType == "review") acceptedReview = key;
            view.CoreWebView2.PostWebMessageAsString(formType + ":" + key + ":" + line);
            if (line == "CLOSED" && viewer && !Visible && acceptedReview == key)
                BeginInvoke((Action)Close);
        }
    }

    async void AwaitForm(string key, string kind) {
        DropForm();
        if (kind == "review") reviewNumber++;
        formKey = key;
        formType = kind;
        try {
            var stream = formPipe = new NamedPipeServerStream(
                (kind == "parts" ? "JumperFree.Parts." : "JumperFree.Review.") + key,
                PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 4096, 32768, Access());
            var connect = stream.WaitForConnectionAsync();
            if (await Task.WhenAny(connect, Task.Delay(12000)) != connect) return;
            await connect;
            using (var input = new StreamReader(stream, Utf8, false, 1024, true)) {
                while (stream == formPipe && !IsDisposed) {
                    string line = await input.ReadLineAsync();
                    if (line == null || line.Length > 2048) break;
                    FormStatus(key, line);
                }
            }
        } catch (Exception ex) { Debug.WriteLine(ex.Message); }
        finally {
            if (key == formKey) {
                FormStatus(key,"CLOSED");
                DropForm();
            }
        }
    }

    async void SendForm(string key, string text) {
        var stream = formPipe;
        try {
            if (stream == null || key != formKey || !stream.IsConnected) return;
            byte[] data = Utf8.GetBytes(text+"\n");
            if (data.Length > (formType == "parts" ? Limit : 32768) || text.IndexOfAny(new char[]{'\r','\n'}) >= 0) return;
            await stream.WriteAsync(data,0,data.Length);
        } catch (Exception ex) { Debug.WriteLine(ex.Message); }
    }

    async void FinishMonitor(int lastTicket) {
        await Task.Delay(1700);
        if (!IsDisposed && viewer && monitorOnly && !monitoring && ticket == lastTicket) Close();
    }

    bool PresentationMessage(string message) {
        if (message == "@finished") {
            if (viewer && monitorOnly && !monitoring) FinishMonitor(ticket);
            return true;
        }
        if (message.StartsWith("@accepted:",StringComparison.Ordinal)) {
            // Hide only the matching receipt. Retain the private stop pipe until release.
            if (acceptedReview != null && formKey == acceptedReview && message.Substring(10) == formKey) {
                if (viewer) {
                    monitoring = true;
                    ShowMonitor();
                }
                else RestoreMain(true);
            }
            return true;
        }
        if (message == "@leave" || message == "@leaveParts") {
            if (message == "@leave") monitoring = false;
            if ((message == "@leaveParts") == (formType == "parts")) DropForm();
            return true;
        }
        if (message.StartsWith("@parts:", StringComparison.Ordinal)) {
            var key = message.Substring(7);
            if (pendingDisplay != null && System.Text.RegularExpressions.Regex.IsMatch(key,"^[0-9a-f]{32}$"))
                AwaitForm(key, "parts");
            return true;
        }
        if (message.StartsWith("@answer:", StringComparison.Ordinal)) {
            if (formType == "parts" && message.Length > 41 && message[40]==':')
                SendForm(message.Substring(8,32),message.Substring(41));
            return true;
        }
        if (message.StartsWith("@review:",StringComparison.Ordinal)) {
            var key = message.Substring(8);
            if (pendingDisplay != null && System.Text.RegularExpressions.Regex.IsMatch(key,"^[0-9a-f]{32}$"))
                AwaitForm(key,"review");
            return true;
        }
        if (message.StartsWith("@decision:",StringComparison.Ordinal)) {
            if (formType == "review" && message.Length > 43 && message[42]==':')
                SendForm(message.Substring(10,32),message.Substring(43));
            return true;
        }
        if (message == "@ready") { loaded.TrySetResult(true); return true; }
        if (message == "@dismiss") {
            if (monitoring) ShowMonitor();
            else if (viewer) BeginInvoke((Action)Close);
            else RestoreMain();
            return true;
        }
        if (!message.StartsWith("@display:",StringComparison.Ordinal)) return false;
        var fields = message.Split(':');
        if (fields.Length == 3 && fields[1] == ticket.ToString() && pendingDisplay != null) {
            var result = fields[2];
            if (result == "show") ShowPresentation();
            if (result == "closed") {
                if (monitoring) ShowMonitor();
                else RestoreMain();
            }
            pendingDisplay.TrySetResult(result == "busy" ? Busy : result == "stale" ? Stale : result == "closed" ? 10 :
                result == "show" || result == "updated" ? 0 : Failed);
        }
        return true;
    }

    [STAThread] static int Main(string[] args) {
        try {
            string mode = args.Length == 0 ? "" : args[0];
            if (mode == "--send" || mode == "--wait") {
                using (var input = Console.OpenStandardInput()) {
                    var data = new byte[Limit+1];
                    int count = 0, n;
                    while (count < data.Length && (n = input.Read(data,count,data.Length-count)) > 0) count += n;
                    Array.Resize(ref data,count);
                    return Deliver(data,mode == "--wait" ? 9500 : 350);
                }
            }
            bool first;
            using (var mutex = new Mutex(true,@"Local\"+endpoint,out first)) {
                if (!first) return mode == "--viewer" ? 0 : Deliver(Utf8.GetBytes("activate"),8000);
                Application.EnableVisualStyles();
                Application.Run(new Studio(mode == "--viewer"));
                GC.KeepAlive(mutex);
                return 0;
            }
        } catch (Exception ex) { Debug.WriteLine(ex.Message); return Failed; }
    }
}
