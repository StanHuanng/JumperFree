using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Keep the system sizing frame, taskbar identity, system menu and normal window
// placement. Only reclaim the caption when our local page has its controls ready.
sealed partial class Studio {
    const int WM_NCCALCSIZE = 0x83, WM_NCHITTEST = 0x84, WM_DPICHANGED = 0x02E0;
    const int WM_SIZE = 5, SIZE_MINIMIZED = 1;
    const int HTTOP = 12, HTTOPLEFT = 13, HTTOPRIGHT = 14;
    const int SWP_NOSIZE = 1, SWP_NOMOVE = 2, SWP_NOZORDER = 4, SWP_NOACTIVATE = 16, SWP_FRAMECHANGED = 32;
    const int DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2;
    bool framed, minimized;
    bool? lastMaximized;
    int resizeStrip;

    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int w, int h, int flags);
    [DllImport("user32.dll")]
    static extern bool IsZoomed(IntPtr window);
    [DllImport("user32.dll")]
    static extern bool IsIconic(IntPtr window);
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

    // Save native placement intact. Its coordinates can differ from screen
    // coordinates when the taskbar is docked on the left or top.
    [StructLayout(LayoutKind.Sequential)]
    struct Placement {
        public int length, flags, show;
        public Point minimized, maximized;
        public int left, top, right, bottom;
    }
    [DllImport("user32.dll")]
    static extern bool GetWindowPlacement(IntPtr window, ref Placement value);
    [DllImport("user32.dll")]
    static extern bool SetWindowPlacement(IntPtr window, ref Placement value);
    Placement previous;
    Size previousMinimum;
    bool temporary;

    static Rectangle DefaultBounds(Rectangle work, double scale, bool compact) {
        int width = Math.Min(work.Width, (int)Math.Round((compact ? 700 : 1140) * scale));
        int height = Math.Min(work.Height, (int)Math.Round((compact ? 540 : 790) * scale));
        return new Rectangle(work.Left + (work.Width - width) / 2, work.Top + (work.Height - height) / 2,
                             width, height);
    }

    void PlaceWindow(bool compact) {
        var work = Screen.FromPoint(Cursor.Position).WorkingArea;
        // Create the handle on the selected display so the first size uses its DPI.
        if (!IsHandleCreated) Location = new Point(work.Left, work.Top);
        WindowState = FormWindowState.Normal;
        MinimumSize = Size.Empty;
        for (int pass = 0; pass < 2; pass++) {
            double scale;
            using (var g = CreateGraphics()) scale = g.DpiX / 96.0;
            var target = DefaultBounds(work, scale, compact);
            bool moving = Screen.FromHandle(Handle).WorkingArea != work;
            Bounds = target;
            if (moving && pass == 0) continue;
            MinimumSize = new Size(Math.Min(target.Width, (int)((compact ? 640 : 750) * scale)),
                                   Math.Min(target.Height, (int)((compact ? 480 : 540) * scale)));
            break;
        }
    }

    void ShowPresentation() {
        // Neither updates nor replacement views should move a window the user dragged.
        if (!viewer && !temporary) {
            previous.length = Marshal.SizeOf(typeof(Placement));
            if (GetWindowPlacement(Handle, ref previous)) {
                previousMinimum = MinimumSize;
                temporary = true;
                PlaceWindow(true);
            }
        }
        RaiseWindow();
    }

    void RestoreMain() {
        if (!temporary) return;
        temporary = false;
        MinimumSize = previousMinimum;
        SetWindowPlacement(Handle, ref previous);
    }

    protected override void OnFormClosing(FormClosingEventArgs e) {
        if (temporary && framed && e.CloseReason == CloseReason.UserClosing) {
            // Alt+F4 uses the same cancellation path as the compact close button.
            e.Cancel = true;
            view.CoreWebView2.PostWebMessageAsString("window:dismiss");
        }
        base.OnFormClosing(e);
    }

    const int WM_WINDOWPOSCHANGED = 0x47;
    bool applyingPlacement;

    protected override void SetBoundsCore(int x, int y, int width, int height, BoundsSpecified specified) {
        // WinForms restores from the client size and adds the system caption
        // again. Ignore only this adjustment, never a user resize or DPI change.
        if (applyingPlacement && specified == BoundsSpecified.All && x == Left && y == Top &&
            width == Width && height > Height && height == base.SizeFromClientSize(ClientSize).Height)
            height = Height;
        base.SetBoundsCore(x, y, width, height, specified);
    }

    void RefreshWindowFrame(bool enabled) {
        if (framed == enabled) return;
        framed = enabled;
        lastMaximized = null;
        if (enabled) {
            int round = DWMWCP_ROUND;
            // Windows versions without this attribute keep their own frame shape.
            DwmSetWindowAttribute(Handle, DWMWA_WINDOW_CORNER_PREFERENCE, ref round, sizeof(int));
            using (var g = CreateGraphics()) resizeStrip = Math.Max(4, (int)Math.Round(5 * g.DpiX / 96.0));
        }
        SetWindowPos(Handle, IntPtr.Zero, 0, 0, 0, 0,
                     SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);
        UpdateWindowState();
    }

    void UpdateWindowState() {
        if (IsDisposed || Disposing || !IsHandleCreated || WindowState == FormWindowState.Minimized) return;
        bool maximized = IsZoomed(Handle);
        int strip = framed && !maximized ? resizeStrip : 0;
        if (Padding.Top != strip) Padding = new Padding(0, strip, 0, 0);
        if (!framed || lastMaximized == maximized || view.CoreWebView2 == null) return;
        lastMaximized = maximized;
        view.CoreWebView2.PostWebMessageAsString(maximized ? "window:maximized" : "window:normal");
    }

    bool WindowMessage(string line) {
        if (!line.StartsWith("@window:", StringComparison.Ordinal)) return false;
        if (line == "@window:ready") {
            RefreshWindowFrame(true);
        } else if (framed) {
            switch (line) {
                case "@window:minimize": WindowState = FormWindowState.Minimized; break;
                case "@window:maximize": WindowState = FormWindowState.Maximized; break;
                case "@window:restore": WindowState = FormWindowState.Normal; break;
                case "@window:close": BeginInvoke((Action)Close); break;
            }
        }
        return true;
    }

    protected override void OnResize(EventArgs e) {
        base.OnResize(e);
        if (framed) UpdateWindowState();
    }

    protected override void WndProc(ref Message m) {
        if (framed && m.Msg == WM_WINDOWPOSCHANGED && !applyingPlacement) {
            applyingPlacement = true;
            try { base.WndProc(ref m); }
            finally { applyingPlacement = false; }
            return;
        }
        if (framed && m.Msg == WM_NCCALCSIZE && m.LParam != IntPtr.Zero && !IsIconic(m.HWnd)) {
            // RECT is also the first field of NCCALCSIZE_PARAMS. Let Windows
            // calculate the sides and bottom, including maximized monitor insets.
            int left = Marshal.ReadInt32(m.LParam, 0);
            int top = Marshal.ReadInt32(m.LParam, 4);
            base.WndProc(ref m);
            int inset = IsZoomed(m.HWnd) ? Math.Max(0, Marshal.ReadInt32(m.LParam, 0) - left) : 0;
            Marshal.WriteInt32(m.LParam, 4, top + inset);
            m.Result = IntPtr.Zero;
            return;
        }
        if (framed && m.Msg == WM_NCHITTEST && !IsZoomed(m.HWnd)) {
            int xy = unchecked((int)m.LParam.ToInt64());
            Point p = PointToClient(new Point((short)xy, (short)(xy >> 16)));
            if (p.Y >= 0 && p.Y < resizeStrip) {
                m.Result = (IntPtr)(p.X < resizeStrip * 2 ? HTTOPLEFT :
                    (p.X >= ClientSize.Width - resizeStrip * 2 ? HTTOPRIGHT : HTTOP));
                return;
            }
        }
        base.WndProc(ref m);
        // Windows can finish repositioning child windows after WM_SIZE when
        // restoring across DPI boundaries. Re-dock on the next UI turn.
        if (framed && m.Msg == WM_SIZE && !Disposing && !IsDisposed) {
            bool wasMinimized = minimized;
            minimized = m.WParam.ToInt32() == SIZE_MINIMIZED;
            if (wasMinimized && !minimized)
                BeginInvoke((Action)(() => { if (!IsDisposed && !Disposing) PerformLayout(); }));
        }
        if (framed && m.Msg == WM_DPICHANGED) {
            resizeStrip = Math.Max(4, (int)Math.Round(5 * (m.WParam.ToInt64() & 65535) / 96.0));
            UpdateWindowState();
        }
    }
}
