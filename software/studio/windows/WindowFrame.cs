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
    bool temporary, placing;
    int placementVersion;
    // Preserve the user's last normal rectangle, not an already scaled or
    // work-area-clipped intermediate result. Each surface owns its own size.
    struct WindowAnchor {
        public Rectangle rect, work;
        public string display;
        public int dpi;
    }
    WindowAnchor mainAnchor, compactAnchor;
    [DllImport("user32.dll")]
    static extern uint GetDpiForWindow(IntPtr window);
    int WindowDpi() {
        try {
            uint dpi = GetDpiForWindow(Handle);
            if (dpi > 0) return (int)dpi;
        } catch (EntryPointNotFoundException) {}
        using (var g = CreateGraphics()) return (int)g.DpiX;
    }

    static Rectangle FitBounds(Rectangle rect, Rectangle from, Rectangle work, int oldDpi, int dpi, bool compact) {
        double scale = (double)dpi / oldDpi;
        var min = MinimumFor(work, dpi / 96.0, compact);
        int w = Math.Max(min.Width, Math.Min(work.Width, (int)Math.Round(rect.Width * scale)));
        int h = Math.Max(min.Height, Math.Min(work.Height, (int)Math.Round(rect.Height * scale)));
        int x = work.Left + (int)Math.Round((rect.Left - from.Left + rect.Width / 2.0) * work.Width / from.Width - w / 2.0);
        int y = work.Top + (int)Math.Round((rect.Top - from.Top + rect.Height / 2.0) * work.Height / from.Height - h / 2.0);
        return new Rectangle(Math.Max(work.Left, Math.Min(x, work.Right - w)),
            Math.Max(work.Top, Math.Min(y, work.Bottom - h)), w, h);
    }

    void RememberBounds(bool compact) {
        if (WindowState != FormWindowState.Normal || IsIconic(Handle) || IsZoomed(Handle)) return;
        var screen = Screen.FromHandle(Handle);
        var anchor = new WindowAnchor { rect = Bounds, work = screen.WorkingArea, display = screen.DeviceName, dpi = WindowDpi() };
        if (compact) compactAnchor = anchor;
        else mainAnchor = anchor;
    }

    void Refit(bool restoreFocus) {
        int version = ++placementVersion;
        BeginInvoke((Action)(() => {
            if (version != placementVersion || Disposing || IsDisposed || !IsHandleCreated) return;
            var screen = Screen.FromHandle(Handle);
            var work = screen.WorkingArea;
            int dpi = WindowDpi();
            bool compact = viewer || temporary;
            var anchor = compact ? compactAnchor : mainAnchor;
            MinimumSize = WindowMinimum(work, dpi / 96.0, compact);
            if (WindowState == FormWindowState.Normal && anchor.dpi > 0 && anchor.display == screen.DeviceName)
                Bounds = monitorOnly ? new Rectangle(work.Left + (work.Width - MinimumSize.Width) / 2,
                    work.Top + (work.Height - MinimumSize.Height) / 2, MinimumSize.Width, MinimumSize.Height) :
                    FitBounds(anchor.rect, anchor.work, work, anchor.dpi, dpi, compact);
            PerformLayout();
            if (restoreFocus && ContainsFocus && view.CanFocus) {
                view.Focus();
                view.CoreWebView2.PostWebMessageAsString("window:restored");
            }
        }));
    }

    static Rectangle DefaultBounds(Rectangle work, double scale, bool compact) {
        int width = Math.Min(work.Width, (int)Math.Round((compact ? 700 : 1140) * scale));
        int height = Math.Min(work.Height, (int)Math.Round((compact ? 540 : 790) * scale));
        return new Rectangle(work.Left + (work.Width - width) / 2, work.Top + (work.Height - height) / 2,
                             width, height);
    }

    static Size MinimumFor(Rectangle work, double scale, bool compact) {
        return new Size(Math.Min(work.Width, (int)((compact ? 640 : 750) * scale)),
                        Math.Min(work.Height, (int)((compact ? 480 : 540) * scale)));
    }

    Size WindowMinimum(Rectangle work, double scale, bool compact) {
        var size = MinimumFor(work, scale, compact);
        return monitorOnly && compact ? new Size(size.Width, size.Height / 3) : size;
    }

    void PlaceWindow(bool compact) {
        monitorOnly = false;
        placementVersion++;
        placing = true;
        try { CenterWindow(compact); }
        finally { placing = false; }
        RememberBounds(compact);
    }

    void CenterWindow(bool compact) {
        var work = Screen.FromPoint(Cursor.Position).WorkingArea;
        // Create the handle on the selected display so the first size uses its DPI.
        if (!IsHandleCreated) Location = new Point(work.Left, work.Top);
        WindowState = FormWindowState.Normal;
        MinimumSize = Size.Empty;
        for (int pass = 0; pass < 2; pass++) {
            double scale = WindowDpi() / 96.0;
            var target = DefaultBounds(work, scale, compact);
            bool moving = Screen.FromHandle(Handle).WorkingArea != work;
            Bounds = target;
            if (moving && pass == 0) continue;
            MinimumSize = MinimumFor(work, scale, compact);
            break;
        }
    }

    void ShowPresentation() {
        if (monitorOnly) {
            monitorOnly = false;
            PlaceWindow(true);
        }
        // Neither updates nor replacement views should move a window the user dragged.
        if (!viewer && !temporary) {
            previous.length = Marshal.SizeOf(typeof(Placement));
            if (GetWindowPlacement(Handle, ref previous)) {
                temporary = true;
                PlaceWindow(true);
            }
        }
        RaiseWindow();
    }

    bool monitorOnly;
    void ShowMonitor() {
        // No dashboard or device bridge in a cold-start viewer. Keep the
        // private Stop control reachable after the form or plot disappears.
        monitorOnly = true;
        placementVersion++;
        WindowState = FormWindowState.Normal;
        MinimumSize = Size.Empty;
        var work = Screen.FromHandle(Handle).WorkingArea;
        var size = MinimumFor(work, WindowDpi() / 96.0, true);
        Bounds = new Rectangle(work.Left + (work.Width - size.Width) / 2,
            work.Top + (work.Height - size.Height / 3) / 2, size.Width, size.Height / 3);
        MinimumSize = Size;
        RememberBounds(true);
        RaiseWindow();
        view.CoreWebView2.PostWebMessageAsString("window:restored");
    }

    void RestoreMain(bool reviewing = false) {
        if (!temporary) return;
        temporary = false;
        // A ticket accepted over a minimized window needs a reachable stop
        // button. A plain dismissal still restores the original window state.
        if (reviewing && previous.show == 2)
            previous.show = (previous.flags & 2) != 0 ? 3 : 1;
        MinimumSize = Size.Empty;
        placing = true;
        bool restored;
        try { restored = SetWindowPlacement(Handle, ref previous); }
        finally { placing = false; }
        if (!restored) PlaceWindow(false);
        if (reviewing && WindowState == FormWindowState.Minimized)
            WindowState = FormWindowState.Normal;
        Refit(reviewing);
    }

    protected override void OnFormClosing(FormClosingEventArgs e) {
        if ((temporary || (monitoring && !monitorOnly)) && framed && e.CloseReason == CloseReason.UserClosing) {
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
            resizeStrip = Math.Max(4, (int)Math.Round(5 * WindowDpi() / 96.0));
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
        bool restoring = framed && m.Msg == WM_SIZE && m.WParam.ToInt32() == 0 &&
                         lastMaximized == true && !placing;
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
        if (framed && m.Msg == WM_DPICHANGED) MinimumSize = Size.Empty;
        base.WndProc(ref m);
        if (framed && m.Msg == 0x232 && !placing) { // WM_EXITSIZEMOVE
            placementVersion++;
            RememberBounds(viewer || temporary);
            MinimumSize = WindowMinimum(Screen.FromHandle(Handle).WorkingArea, WindowDpi() / 96.0, viewer || temporary);
        }
        // Windows can finish repositioning child windows after WM_SIZE when
        // restoring across DPI boundaries. Re-dock on the next UI turn.
        if (framed && m.Msg == WM_SIZE && !Disposing && !IsDisposed) {
            bool wasMinimized = minimized;
            minimized = m.WParam.ToInt32() == SIZE_MINIMIZED;
            if (restoring) Refit(false);
            else if (wasMinimized && !minimized)
                BeginInvoke((Action)(() => { if (!IsDisposed && !Disposing) PerformLayout(); }));
        }
        if (framed && m.Msg == WM_DPICHANGED) {
            resizeStrip = Math.Max(4, (int)Math.Round(5 * (m.WParam.ToInt64() & 65535) / 96.0));
            UpdateWindowState();
            if (!placing && !Disposing && !IsDisposed) Refit(false);
        }
    }
}
