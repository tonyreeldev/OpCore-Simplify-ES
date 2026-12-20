using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Documents;
using Avalonia.Input;
using Avalonia.Media;
using Avalonia.Threading;
using Microsoft.Win32.SafeHandles;

namespace OpCoreSimplify.Gui;

/// <summary>
/// Runs a console program inside the window through a Windows pseudo console (ConPTY), like Windows Terminal does.
/// USBToolBox reads keys with msvcrt.kbhit, which needs a real console: plain pipes would not work.
/// </summary>
public sealed class TerminalView : Border, IDisposable
{
    const int Cols = 120, Rows = 34;
    readonly VtScreen screen = new(Cols, Rows);
    readonly TextBlock text = new() { FontFamily = Ui.Mono, FontSize = 12, LineHeight = 16 };
    readonly DispatcherTimer timer;
    ConPty? pty;
    bool dirty = true;

    public TerminalView()
    {
        Focusable = true;
        Cursor = new Cursor(StandardCursorType.Ibeam);
        Background = new SolidColorBrush(Color.Parse("#0B0A12"));
        BorderBrush = new SolidColorBrush(Color.Parse("#3D3A54"));
        BorderThickness = new Thickness(1);
        CornerRadius = new CornerRadius(8);
        Padding = new Thickness(12, 10);
        Child = text;
        timer = new DispatcherTimer(TimeSpan.FromMilliseconds(60), DispatcherPriority.Background, (_, _) => Refresh());
        timer.Start();
        Refresh();
    }

    public bool Running => pty is not null;

    /// <summary>Starts the program and completes with its exit code when it closes.</summary>
    public async Task<int> RunAsync(string exe, string cwd)
    {
        pty = ConPty.Start($"\"{exe}\"", cwd, Cols, Rows);
        var reader = Task.Run(() =>
        {
            var decoder = Encoding.UTF8.GetDecoder();
            var bytes = new byte[8192];
            var chars = new char[8192];
            int n;
            while ((n = pty.Output.Read(bytes, 0, bytes.Length)) > 0)
            {
                var count = decoder.GetChars(bytes, 0, n, chars, 0);
                lock (screen) screen.Feed(chars.AsSpan(0, count));
                dirty = true;
            }
        });
        var code = await Task.Run(pty.WaitForExit);
        await Task.Run(pty.Close); // ends the output stream, so the reader finishes
        await reader;
        pty = null;
        Refresh();
        return code;
    }

    public void Send(string keys)
    {
        if (pty is null) return;
        var bytes = Encoding.UTF8.GetBytes(keys);
        pty.Input.Write(bytes, 0, bytes.Length);
        pty.Input.Flush();
    }

    protected override void OnPointerPressed(PointerPressedEventArgs e)
    {
        Focus();
        base.OnPointerPressed(e);
    }

    protected override void OnGotFocus(GotFocusEventArgs e) { dirty = true; BorderBrush = new SolidColorBrush(Color.Parse("#818CF8")); base.OnGotFocus(e); }
    protected override void OnLostFocus(Avalonia.Interactivity.RoutedEventArgs e) { dirty = true; BorderBrush = new SolidColorBrush(Color.Parse("#3D3A54")); base.OnLostFocus(e); }

    protected override void OnKeyDown(KeyEventArgs e)
    {
        var keys = e.Key switch
        {
            Key.Enter => "\r",
            Key.Back => "\x7f",
            Key.Escape => "\x1b",
            Key.Tab => "\t",
            Key.Up => "\x1b[A",
            Key.Down => "\x1b[B",
            Key.Right => "\x1b[C",
            Key.Left => "\x1b[D",
            _ => null,
        };
        if (keys is not null && pty is not null)
        {
            Send(keys);
            e.Handled = true;
        }
        base.OnKeyDown(e);
    }

    protected override void OnTextInput(TextInputEventArgs e)
    {
        if (!string.IsNullOrEmpty(e.Text) && e.Text.All(ch => ch >= ' ')) // Enter etc. are sent by OnKeyDown
        {
            Send(e.Text);
            e.Handled = true;
        }
        base.OnTextInput(e);
    }

    static readonly IBrush DefaultFg = new SolidColorBrush(Color.Parse("#D4D4E0"));
    static readonly Dictionary<int, IBrush> Brushes = [];

    static IBrush BrushFor(int color) =>
        Brushes.TryGetValue(color, out var b) ? b : Brushes[color] = new SolidColorBrush(VtScreen.ToColor(color));

    void Refresh()
    {
        if (!dirty) return;
        dirty = false;
        var inlines = new InlineCollection();
        lock (screen)
        {
            var showCursor = pty is not null && IsFocused && screen.CursorVisible;
            for (var r = 0; r < Rows; r++)
            {
                var sb = new StringBuilder();
                VtScreen.Cell style = default;
                bool styleCursor = false;
                void Flush()
                {
                    if (sb.Length == 0) return;
                    var (fg, bg) = styleCursor ? (style.Bg < 0 ? 0 : style.Bg, style.Fg < 0 ? 7 : style.Fg) : (style.Fg, style.Bg);
                    var run = new Run(sb.ToString()) { Foreground = fg < 0 ? DefaultFg : BrushFor(fg) };
                    if (style.Bold) run.FontWeight = FontWeight.Bold;
                    if (bg >= 0) run.Background = BrushFor(bg);
                    inlines.Add(run);
                    sb.Clear();
                }
                for (var c = 0; c < Cols; c++)
                {
                    var cell = screen.CellAt(r, c);
                    var isCursor = showCursor && r == screen.Row && c == screen.Col;
                    if (sb.Length > 0 && (cell.Fg != style.Fg || cell.Bg != style.Bg || cell.Bold != style.Bold || isCursor != styleCursor)) Flush();
                    if (sb.Length == 0) { style = cell; styleCursor = isCursor; }
                    sb.Append(cell.Ch == '\0' ? ' ' : cell.Ch);
                }
                Flush();
                if (r < Rows - 1) inlines.Add(new LineBreak());
            }
        }
        text.Inlines = inlines;
    }

    public void Dispose()
    {
        timer.Stop();
        pty?.Kill();
    }
}

/// <summary>A fixed-size screen fed with the VT sequences ConPTY emits: cursor moves, erase, insert/delete, colors.</summary>
public sealed class VtScreen(int cols, int rows)
{
    public record struct Cell(char Ch, int Fg, int Bg, bool Bold);

    readonly Cell[,] cells = Blank(rows, cols);
    int fg = -1, bg = -1, savedRow, savedCol, state; // state: 0 text, 1 ESC, 2 CSI, 3 OSC, 4 ESC in OSC, 5 skip one char
    bool bold;
    readonly StringBuilder csi = new();
    public int Row { get; private set; }
    public int Col { get; private set; }
    public bool CursorVisible { get; private set; } = true;

    static Cell[,] Blank(int rows, int cols)
    {
        var c = new Cell[rows, cols];
        for (var r = 0; r < rows; r++) for (var x = 0; x < cols; x++) c[r, x] = new Cell(' ', -1, -1, false);
        return c;
    }

    public Cell CellAt(int r, int c) => cells[r, c];
    public string RowText(int r) => new(Enumerable.Range(0, cols).Select(c => cells[r, c].Ch).ToArray());

    Cell BlankCell => new(' ', -1, bg, false);

    public void Feed(ReadOnlySpan<char> input)
    {
        foreach (var ch in input)
        {
            switch (state)
            {
                case 0: Text(ch); break;
                case 1: Escape(ch); break;
                case 2:
                    if (ch >= '@' && ch <= '~') { state = 0; Csi(ch, csi.ToString()); csi.Clear(); }
                    else csi.Append(ch);
                    break;
                case 3: if (ch == '\a') state = 0; else if (ch == '\x1b') state = 4; break;
                case 4: state = ch == '\\' ? 0 : 3; break;
                case 5: state = 0; break;
            }
        }
    }

    void Text(char ch)
    {
        switch (ch)
        {
            case '\x1b': state = 1; return;
            case '\r': Col = 0; return;
            case '\n': LineFeed(); return;
            case '\b': Col = Math.Max(0, Col - 1); return;
            case '\t': Col = Math.Min(cols - 1, (Col / 8 + 1) * 8); return;
        }
        if (ch < ' ') return;
        if (Col >= cols) { Col = 0; LineFeed(); } // shortcut: wraps at once instead of VT's deferred wrap; ConPTY repositions anyway
        cells[Row, Col++] = new Cell(ch, fg, bg, bold);
    }

    void Escape(char ch)
    {
        state = 0;
        switch (ch)
        {
            case '[': state = 2; break;
            case ']': state = 3; break;
            case '(' or ')' or '#': state = 5; break;
            case '7': savedRow = Row; savedCol = Col; break;
            case '8': Row = savedRow; Col = savedCol; break;
            case 'M': if (Row == 0) ScrollDown(1); else Row--; break;
            case 'c': Erase(0, 0, rows - 1, cols - 1); Row = Col = 0; fg = bg = -1; bold = false; break;
        }
    }

    void LineFeed()
    {
        if (Row == rows - 1) ScrollUp(1);
        else Row++;
    }

    void ScrollUp(int n)
    {
        for (var r = 0; r < rows; r++)
            for (var c = 0; c < cols; c++)
                cells[r, c] = r + n < rows ? cells[r + n, c] : BlankCell;
    }

    void ScrollDown(int n)
    {
        for (var r = rows - 1; r >= 0; r--)
            for (var c = 0; c < cols; c++)
                cells[r, c] = r - n >= 0 ? cells[r - n, c] : BlankCell;
    }

    void Erase(int r0, int c0, int r1, int c1)
    {
        for (var r = r0; r <= r1; r++)
            for (var c = r == r0 ? c0 : 0; c <= (r == r1 ? c1 : cols - 1); c++)
                cells[r, c] = BlankCell;
    }

    void Csi(char final, string raw)
    {
        var priv = raw.StartsWith('?');
        var ps = raw.TrimStart('?', '>', '=').Split(';').Select(p => int.TryParse(p, out var v) ? v : 0).ToArray();
        int P(int i, int def = 1) => i < ps.Length && ps[i] > 0 ? ps[i] : def;
        if (priv)
        {
            if (ps.Contains(25) && final is 'h' or 'l') CursorVisible = final == 'h';
            return;
        }
        switch (final)
        {
            case 'H' or 'f': Row = P(0) - 1; Col = P(1) - 1; break;
            case 'A': Row -= P(0); break;
            case 'B': Row += P(0); break;
            case 'C': Col += P(0); break;
            case 'D': Col -= P(0); break;
            case 'E': Row += P(0); Col = 0; break;
            case 'F': Row -= P(0); Col = 0; break;
            case 'G' or '`': Col = P(0) - 1; break;
            case 'd': Row = P(0) - 1; break;
            case 'J':
                switch (P(0, 0))
                {
                    case 0: Erase(Row, Math.Min(Col, cols - 1), rows - 1, cols - 1); break;
                    case 1: Erase(0, 0, Row, Math.Min(Col, cols - 1)); break;
                    default: Erase(0, 0, rows - 1, cols - 1); break;
                }
                break;
            case 'K':
                switch (P(0, 0))
                {
                    case 0: Erase(Row, Math.Min(Col, cols - 1), Row, cols - 1); break;
                    case 1: Erase(Row, 0, Row, Math.Min(Col, cols - 1)); break;
                    default: Erase(Row, 0, Row, cols - 1); break;
                }
                break;
            case 'X': Erase(Row, Math.Min(Col, cols - 1), Row, Math.Min(cols - 1, Col + P(0) - 1)); break;
            case 'P':
                for (var c = Math.Min(Col, cols - 1); c < cols; c++) cells[Row, c] = c + P(0) < cols ? cells[Row, c + P(0)] : BlankCell;
                break;
            case '@':
                for (var c = cols - 1; c >= Math.Min(Col, cols - 1); c--) cells[Row, c] = c - P(0) >= Col ? cells[Row, c - P(0)] : BlankCell;
                break;
            case 'L' or 'M':
                for (var i = 0; i < P(0); i++)
                {
                    if (final == 'L')
                        for (var r = rows - 1; r > Row; r--) for (var c = 0; c < cols; c++) cells[r, c] = cells[r - 1, c];
                    else
                        for (var r = Row; r < rows - 1; r++) for (var c = 0; c < cols; c++) cells[r, c] = cells[r + 1, c];
                    Erase(final == 'L' ? Row : rows - 1, 0, final == 'L' ? Row : rows - 1, cols - 1);
                }
                break;
            case 'S': ScrollUp(P(0)); break;
            case 'T': ScrollDown(P(0)); break;
            case 's': savedRow = Row; savedCol = Col; break;
            case 'u': Row = savedRow; Col = savedCol; break;
            case 'm': Sgr(ps); break;
        }
        Row = Math.Clamp(Row, 0, rows - 1);
        Col = Math.Clamp(Col, 0, cols); // == cols means "wrap before the next character"
    }

    void Sgr(int[] ps)
    {
        if (ps.Length == 0) ps = [0];
        for (var i = 0; i < ps.Length; i++)
        {
            var p = ps[i];
            switch (p)
            {
                case 0: fg = bg = -1; bold = false; break;
                case 1: bold = true; break;
                case 22: bold = false; break;
                case >= 30 and <= 37: fg = p - 30; break;
                case >= 90 and <= 97: fg = p - 90 + 8; break;
                case 39: fg = -1; break;
                case >= 40 and <= 47: bg = p - 40; break;
                case >= 100 and <= 107: bg = p - 100 + 8; break;
                case 49: bg = -1; break;
                case 38 or 48:
                    int color;
                    if (i + 2 < ps.Length && ps[i + 1] == 5) { color = ps[i + 2]; i += 2; }
                    else if (i + 4 < ps.Length && ps[i + 1] == 2) { color = 0x1000000 | (ps[i + 2] << 16) | (ps[i + 3] << 8) | ps[i + 4]; i += 4; }
                    else break;
                    if (p == 38) fg = color; else bg = color;
                    break;
            }
        }
    }

    // Colors tuned for the dark terminal background.
    static readonly string[] Palette =
        ["#1D1B2B", "#F87171", "#4ADE80", "#FBBF24", "#818CF8", "#E879F9", "#22D3EE", "#D4D4E0",
         "#8C89A3", "#FCA5A5", "#86EFAC", "#FDE68A", "#A5B4FC", "#F0ABFC", "#67E8F9", "#FFFFFF"];

    public static Color ToColor(int color)
    {
        if (color >= 0x1000000) return Color.FromRgb((byte)(color >> 16), (byte)(color >> 8), (byte)color);
        if (color < 16) return Color.Parse(Palette[color]);
        if (color < 232) // 6x6x6 cube
        {
            var c = color - 16;
            byte Level(int v) => (byte)(v == 0 ? 0 : 55 + v * 40);
            return Color.FromRgb(Level(c / 36), Level(c / 6 % 6), Level(c % 6));
        }
        var g = (byte)(8 + (color - 232) * 10);
        return Color.FromRgb(g, g, g);
    }
}

/// <summary>Minimal ConPTY wrapper: CreatePseudoConsole + CreateProcess with the pseudo console attribute.</summary>
sealed class ConPty
{
    public FileStream Input { get; }
    public FileStream Output { get; }
    readonly IntPtr console;
    readonly SafeWaitHandle process;
    bool closed;

    ConPty(IntPtr console, FileStream input, FileStream output, SafeWaitHandle process)
    {
        this.console = console;
        Input = input;
        Output = output;
        this.process = process;
    }

    public static ConPty Start(string commandLine, string cwd, int cols, int rows)
    {
        if (!CreatePipe(out var ptyIn, out var inputWrite, IntPtr.Zero, 0) || !CreatePipe(out var outputRead, out var ptyOut, IntPtr.Zero, 0))
            throw new Win32Exception();
        var hr = CreatePseudoConsole(new Coord { X = (short)cols, Y = (short)rows }, ptyIn, ptyOut, 0, out var console);
        if (hr != 0) throw new Win32Exception(hr);
        ptyIn.Dispose(); // the pseudo console keeps its own copies
        ptyOut.Dispose();

        var size = IntPtr.Zero;
        InitializeProcThreadAttributeList(IntPtr.Zero, 1, 0, ref size);
        var attributes = Marshal.AllocHGlobal(size);
        try
        {
            if (!InitializeProcThreadAttributeList(attributes, 1, 0, ref size)) throw new Win32Exception();
            if (!UpdateProcThreadAttribute(attributes, 0, (IntPtr)PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE, console, (IntPtr)IntPtr.Size, IntPtr.Zero, IntPtr.Zero))
                throw new Win32Exception();
            var si = new StartupInfoEx { lpAttributeList = attributes };
            si.StartupInfo.cb = Marshal.SizeOf<StartupInfoEx>();
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES; // null std handles: the child must use the pseudo console
            if (!CreateProcessW(null, new StringBuilder(commandLine), IntPtr.Zero, IntPtr.Zero, false,
                    EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT, IntPtr.Zero, cwd, ref si, out var pi))
            {
                var error = new Win32Exception();
                ClosePseudoConsole(console);
                throw error;
            }
            CloseHandle(pi.hThread);
            return new ConPty(console, new FileStream(inputWrite, FileAccess.Write), new FileStream(outputRead, FileAccess.Read),
                new SafeWaitHandle(pi.hProcess, ownsHandle: true));
        }
        finally
        {
            DeleteProcThreadAttributeList(attributes);
            Marshal.FreeHGlobal(attributes);
        }
    }

    public int WaitForExit()
    {
        using var wait = new ManualResetEvent(false) { SafeWaitHandle = new SafeWaitHandle(process.DangerousGetHandle(), ownsHandle: false) };
        wait.WaitOne();
        return GetExitCodeProcess(process, out var code) ? (int)code : -1;
    }

    public void Kill()
    {
        if (!process.IsClosed) TerminateProcess(process, 1);
    }

    public void Close()
    {
        if (closed) return;
        closed = true;
        ClosePseudoConsole(console);
        Input.Dispose();
        process.Dispose();
    }

    const int PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016;
    const uint EXTENDED_STARTUPINFO_PRESENT = 0x00080000, CREATE_UNICODE_ENVIRONMENT = 0x00000400;
    const int STARTF_USESTDHANDLES = 0x00000100;

    [StructLayout(LayoutKind.Sequential)] struct Coord { public short X, Y; }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct StartupInfo
    {
        public int cb;
        public IntPtr lpReserved, lpDesktop, lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public short wShowWindow, cbReserved2;
        public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }

    [StructLayout(LayoutKind.Sequential)] struct StartupInfoEx { public StartupInfo StartupInfo; public IntPtr lpAttributeList; }
    [StructLayout(LayoutKind.Sequential)] struct ProcessInformation { public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId; }

    [DllImport("kernel32.dll", SetLastError = true)] static extern bool CreatePipe(out SafeFileHandle read, out SafeFileHandle write, IntPtr attributes, int size);
    [DllImport("kernel32.dll")] static extern int CreatePseudoConsole(Coord size, SafeFileHandle input, SafeFileHandle output, uint flags, out IntPtr console);
    [DllImport("kernel32.dll")] static extern void ClosePseudoConsole(IntPtr console);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool UpdateProcThreadAttribute(IntPtr list, uint flags, IntPtr attribute, IntPtr value, IntPtr size, IntPtr previous, IntPtr returnSize);
    [DllImport("kernel32.dll")] static extern void DeleteProcThreadAttributeList(IntPtr list);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool CreateProcessW(string? application, StringBuilder commandLine, IntPtr processAttributes, IntPtr threadAttributes, bool inherit,
        uint flags, IntPtr environment, string? cwd, ref StartupInfoEx startupInfo, out ProcessInformation info);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(SafeWaitHandle process, out uint code);
    [DllImport("kernel32.dll")] static extern bool TerminateProcess(SafeWaitHandle process, uint code);
}
