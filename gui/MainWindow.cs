using System.Diagnostics;
using System.Text;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Platform;
using Avalonia.Platform.Storage;
using static OpCoreSimplify.Gui.Ui;

namespace OpCoreSimplify.Gui;

/// <summary>The wizard from docs/gui-avalonia.md: 8 pages, "Siguiente" enabled only when the page is complete.</summary>
public sealed partial class MainWindow : Window
{
    static readonly string[] Steps =
        ["Bienvenida", "Reporte de hardware", "Versión de macOS", "Ajustes del hardware", "Generar EFI", "Mapa USB", "Crear USB", "Instalar macOS"];
    static readonly string?[] Missing =
        [null, "Elige o crea un reporte de hardware", "Elige una versión de macOS", null, "Genera la EFI primero",
         "Elige cómo mapear los puertos USB", "Crea el USB de instalación primero", null];
    const string ConfirmWord = "BORRAR"; // Scripts/usb_installer.py CONFIRM_WORD

    readonly Backend backend = new();
    readonly bool[] done = new bool[Steps.Length];
    int step;
    bool busy = true; // until the window opens and starts Python

    readonly StackPanel sidebar = new() { Spacing = 2 };
    readonly StackPanel page = new() { Spacing = 16, Margin = new Thickness(40, 32), MaxWidth = 860, HorizontalAlignment = HorizontalAlignment.Center };
    readonly ScrollViewer pageScroll = new();
    readonly Button back = new() { Content = "Atrás", Padding = new Thickness(16, 8) };
    readonly Button next = new() { Padding = new Thickness(20, 8) };
    readonly ToggleButton logToggle = new() { Content = "Ver registro", Padding = new Thickness(16, 8) };
    readonly SelectableTextBlock logText = new() { FontFamily = Mono, FontSize = 12, TextWrapping = TextWrapping.Wrap };
    readonly ScrollViewer logScroll = new();
    readonly Border logPanel = new() { Height = 220, IsVisible = false, BorderThickness = new Thickness(0, 1, 0, 0) };
    readonly StringBuilder log = new();
    readonly List<(Button button, Func<bool> enabled)> actions = [];

    // Wizard data, filled by the Python side.
    JsonObject? existingReport, report, summary, efi, usbMap;
    JsonArray? choices, disks, reportErrors;
    int? darwin, disk;
    string? usbChoice, usbTarget, usbMessage;
    bool offline;            // full installer on the USB instead of Apple's recovery
    JsonObject? offlineInfo; // its version and size, asked to Apple when the user picks that mode
    JsonObject? theme;       // boot picker theme of the EFI
    string? themeMessage;    // result of changing the theme of another EFI
    StackPanel? progressHost;
    readonly TextBox confirm = new() { Watermark = ConfirmWord, Width = 200, HorizontalAlignment = HorizontalAlignment.Left };

    public MainWindow()
    {
        Title = "OpCore Simplify";
        Width = 1100; Height = 720; MinWidth = 800; MinHeight = 560;
        WindowStartupLocation = WindowStartupLocation.CenterScreen;
        this.Res(BackgroundProperty, "BackgroundBrush");

        Icon = new WindowIcon(AssetLoader.Open(new Uri("avares://OpCoreSimplify/Assets/app.ico")));
        var logo = new Image { Source = new Bitmap(AssetLoader.Open(new Uri("avares://OpCoreSimplify/Assets/app.png"))), Width = 36, Height = 36 };
        var brand = Row(logo, Stack(2, Text("OpCore Simplify", 18, FontWeight.Bold), Muted("OpenCore y macOS paso a paso")));
        brand.Margin = new Thickness(20, 24, 20, 24);
        var side = new Border { Child = Stack(0, brand, sidebar), BorderThickness = new Thickness(0, 0, 1, 0) }
            .Res(Border.BackgroundProperty, "SidebarBrush").Res(Border.BorderBrushProperty, "OutlineBrush");

        pageScroll.Content = page;
        logScroll.Content = logText;
        logText.Margin = new Thickness(16, 8);
        var copyLog = Ui.Button("Copiar", async () => { if (Clipboard is { } c) await c.SetTextAsync(log.ToString()); });
        var logDock = new DockPanel();
        DockPanel.SetDock(copyLog, Dock.Right);
        copyLog.VerticalAlignment = VerticalAlignment.Top;
        copyLog.Margin = new Thickness(8);
        logDock.Children.Add(copyLog);
        logDock.Children.Add(logScroll);
        logPanel.Child = logDock;
        logPanel.Res(Border.BackgroundProperty, "SidebarBrush").Res(Border.BorderBrushProperty, "OutlineBrush");

        var footer = new Grid { ColumnDefinitions = new("Auto,*,Auto,Auto"), Margin = new Thickness(24, 12) };
        footer.Children.Add(back);
        Grid.SetColumn(logToggle, 2);
        logToggle.Margin = new Thickness(0, 0, 8, 0);
        footer.Children.Add(logToggle);
        Grid.SetColumn(next, 3);
        next.Classes.Add("accent");
        ToolTip.SetShowOnDisabled(next, true);
        footer.Children.Add(next);
        var footerBorder = new Border { Child = footer, BorderThickness = new Thickness(0, 1, 0, 0) }.Res(Border.BorderBrushProperty, "OutlineBrush");

        var grid = new Grid { ColumnDefinitions = new("290,*"), RowDefinitions = new("*,Auto,Auto") };
        Grid.SetRowSpan(side, 3);
        grid.Children.Add(side);
        foreach (var (control, row) in new (Control, int)[] { (pageScroll, 0), (logPanel, 1), (footerBorder, 2) })
        {
            Grid.SetColumn(control, 1);
            Grid.SetRow(control, row);
            grid.Children.Add(control);
        }
        Content = grid;

        back.Click += (_, _) => Navigate(step - 1);
        next.Click += (_, _) => { if (step == Steps.Length - 1) Close(); else Navigate(step + 1); };
        logToggle.IsCheckedChanged += (_, _) => { logPanel.IsVisible = logToggle.IsChecked == true; ShowLog(); };
        confirm.TextChanged += (_, _) => UpdateChrome();

        backend.Log = AppendLog;
        backend.Progress = ShowProgress;
        backend.Prompt = e => Ui.Prompt(this, e);
        Opened += async (_, _) => { FitToScreen(); busy = false; await Run(backend.StartAsync); };
        Closing += (_, _) => { terminal?.Dispose(); backend.Dispose(); };
        done[0] = true;
        Render();
    }

    // ---- infrastructure ----

    /// <summary>Shrinks the window to 92% of the screen's work area if it does not fit, and centers it.</summary>
    void FitToScreen()
    {
        if (Screens.ScreenFromWindow(this) is not { } screen) return;
        var area = screen.WorkingArea;
        var scale = screen.Scaling;
        Width = Math.Max(MinWidth, Math.Min(Width, area.Width / scale * 0.92));
        Height = Math.Max(MinHeight, Math.Min(Height, area.Height / scale * 0.92));
        Position = new PixelPoint(area.X + (area.Width - (int)(Width * scale)) / 2, area.Y + (area.Height - (int)(Height * scale)) / 2);
    }

    [GeneratedRegex(@"\x1b\[[0-9;]*[A-Za-z]")]
    private static partial Regex Ansi();

    void AppendLog(string text)
    {
        log.Append(Ansi().Replace(text, ""));
        if (log.Length > 400_000) log.Remove(0, log.Length - 300_000);
        if (logPanel.IsVisible) ShowLog();
    }

    void ShowLog()
    {
        logText.Text = log.ToString();
        logScroll.ScrollToEnd();
    }

    /// <summary>Runs one backend action with every control locked; errors go to a dialog.</summary>
    async Task Run(Func<Task> action)
    {
        if (busy) return;
        busy = true;
        UpdateChrome();
        try { await action(); }
        catch (BackendException e) when (e.Cancelled) { }
        catch (BackendException e) { await Error(this, e.Message, e.Detail); }
        catch (Exception e) { await Error(this, e.Message, e.ToString()); }
        finally
        {
            busy = false;
            progressHost = null;
            Render();
        }
    }

    Task<JsonNode?> Call(string cmd, JsonObject? args = null) => backend.Call(cmd, args);

    void Invalidate(int from)
    {
        for (var i = from; i < done.Length; i++) done[i] = false;
        if (from <= 2) { darwin = null; summary = null; offline = false; offlineInfo = null; }
        if (from <= 4) efi = null;
        if (from <= 5) { usbChoice = null; usbMessage = null; }
        if (from <= 6) { usbTarget = null; confirm.Text = ""; }
    }

    int Reachable => Array.FindIndex(done, d => !d) is var i && i >= 0 ? i : done.Length - 1;

    void Navigate(int to)
    {
        step = Math.Clamp(to, 0, Steps.Length - 1);
        if (step == 3 && summary is not null) done[3] = true;
        if (step == 7) done[7] = true;
        Render();
        // Pages that show live data load it on entry.
        if (step == 1 && existingReport is null) _ = Run(async () => existingReport = (await Call("report_summary"))?.AsObject());
        if (step == 4 && theme is null) _ = Run(async () => theme = (await Call("current_theme"))?.AsObject());
        if (step == 5) _ = Run(async () => usbMap = (await Call("usb_map_status"))?.AsObject());
        if (step == 6 && !done[6]) _ = Run(async () => disks = (await Call("list_disks"))?.AsArray());
    }

    void Render()
    {
        actions.Clear();
        (confirm.Parent as Panel)?.Children.Remove(confirm); // reused across renders
        if (terminal?.Parent is Panel holder) holder.Children.Remove(terminal);
        page.Children.Clear();
        page.Children.Add(Muted(step == 0 ? "Bienvenida" : $"Paso {step} de {Steps.Length - 1}"));
        page.Children.Add(Title(Steps[step]));
        page.Children.AddRange(step switch
        {
            0 => WelcomePage(),
            1 => ReportPage(),
            2 => MacosPage(),
            3 => SettingsPage(),
            4 => EfiPage(),
            5 => UsbMapPage(),
            6 => UsbPage(),
            _ => GuidePage(),
        });
        RenderSidebar();
        UpdateChrome();
    }

    void RenderSidebar()
    {
        sidebar.Children.Clear();
        for (var i = 1; i < Steps.Length; i++)
        {
            var index = i;
            var state = i == step ? "●" : done[i] ? "✓" : "○";
            var item = new Button
            {
                Content = $"{state}   {i}. {Steps[i]}",
                HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Left,
                Padding = new Thickness(20, 10),
                Background = Brushes.Transparent,
                BorderThickness = new Thickness(0),
                FontWeight = i == step ? FontWeight.SemiBold : FontWeight.Normal,
            };
            item.Classes.Add("nav");
            if (i == step) item.Res(ForegroundProperty, "AccentBrush");
            else if (done[i]) item.Res(ForegroundProperty, "SuccessBrush");
            item.Click += (_, _) => Navigate(index);
            actions.Add((item, () => index <= Reachable));
            sidebar.Children.Add(item);
        }
    }

    void UpdateChrome()
    {
        back.IsVisible = step > 0;
        back.IsEnabled = !busy;
        next.Content = step switch { 0 => "Empezar", 6 => "Siguiente: instalar macOS", 7 => "Cerrar", _ => "Siguiente →" };
        next.IsEnabled = !busy && done[step];
        ToolTip.SetTip(next, busy ? "Espera a que termine la tarea en curso" : done[step] ? null : Missing[step]);
        foreach (var (button, enabled) in actions) button.IsEnabled = !busy && enabled();
    }

    Button Action(string text, Func<Task> work, bool primary = false, Func<bool>? enabled = null)
    {
        var b = Ui.Button(text, () => _ = Run(work), primary);
        actions.Add((b, enabled ?? (() => true)));
        return b;
    }

    Border Progress(string title, IEnumerable<string> steps)
    {
        progressHost = Stack(6);
        foreach (var s in steps) progressHost.Children.Add(Muted("○  " + s));
        return Card(Text(title, 15, FontWeight.SemiBold), progressHost);
    }

    // build_opencore_efi reports its steps in English.
    static readonly Dictionary<string, string> EfiSteps = new()
    {
        ["Copying EFI base to results folder"] = "Copiar la base de la EFI",
        ["Applying ACPI patches"] = "Aplicar los parches ACPI",
        ["Copying kexts and snapshotting to config.plist"] = "Copiar los kexts",
        ["Generating config.plist"] = "Crear el config.plist",
        ["Cleaning up unused drivers, resources, and tools"] = "Limpiar archivos sin usar",
    };

    void ShowProgress(JsonObject e)
    {
        if (progressHost is null) return;
        progressHost.Children.Clear();
        var current = (int?)e["current"] ?? 0;
        var steps = e["steps"]?.AsArray().Select(s => EfiSteps.GetValueOrDefault((string?)s ?? "", (string?)s ?? "")).ToList() ?? [];
        for (var i = 0; i < steps.Count; i++)
            progressHost.Children.Add(i < current ? Text("✓  " + steps[i], brush: "SuccessBrush")
                : i == current ? Text("▶  " + steps[i] + "…", weight: FontWeight.SemiBold, brush: "AccentBrush")
                : Muted("○  " + steps[i]));
    }

    /// <summary>Reading the hardware and mapping its ports only work on the PC itself, with Windows.</summary>
    static readonly bool Windows = OperatingSystem.IsWindows();

    static void OpenFolder(string path) => Process.Start(Windows
        ? new ProcessStartInfo("explorer.exe", $"\"{path}\"") { UseShellExecute = true }
        : new ProcessStartInfo("open", [path]));

    static Control Field(string label, string value, bool mono = false) =>
        Stack(2, Text(label, 12, FontWeight.SemiBold, "MutedBrush"), Text(value, mono: mono));

    // ---- pages ----

    IEnumerable<Control> WelcomePage() =>
    [
        Text(!Windows ? "Prepara en este Mac todo lo necesario para instalar macOS en un PC: usa el reporte de hardware del PC, te deja elegir la versión de macOS, genera la carpeta EFI de OpenCore, añade el mapa USB y crea un pendrive de instalación."
            : "Prepara en Windows todo lo necesario para instalar macOS en tu PC: lee el hardware, te deja elegir la versión de macOS, genera la carpeta EFI de OpenCore, mapea los puertos USB y crea un pendrive de instalación."),
        Card(Text("Necesitas", 15, FontWeight.SemiBold),
             Text(Windows ? "•  Windows 10 u 11" : "•  El reporte de hardware del PC (se crea en ese PC, con Windows)"),
             Text("•  Conexión a internet"), Text("•  Un pendrive de 16 GB o más")),
        Callout("Warning", Text("Antes de empezar", 15, FontWeight.SemiBold, "WarningBrush"),
             Text("Crear el USB borra todo el pendrive. Instalar macOS puede borrar un disco del " + (Windows ? "equipo." : "PC."))),
        Card(Text("¿Ya tienes una EFI?", 15, FontWeight.SemiBold),
             Muted("Cambia solo el tema del menú de arranque de una EFI o un USB de OpenCore. No borra ni regenera nada más."),
             Action("Cambiar el tema de una EFI…", ChangeOtherTheme)),
        .. themeMessage is null ? Array.Empty<Control>() : [Callout("Success", Text(themeMessage, brush: "SuccessBrush"))],
    ];

    async Task ChangeOtherTheme()
    {
        themeMessage = null;
        var folders = await StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions { Title = "Elige la carpeta EFI o la unidad que la contiene" });
        if (folders.Count == 0 || folders[0].TryGetLocalPath() is not { } folder) return;
        await Call("check_efi", new JsonObject { ["folder"] = folder });
        if (await PickTheme(null) is not { } chosen) return;
        var result = await Call("change_theme", new JsonObject { ["theme"] = chosen, ["folder"] = folder });
        themeMessage = $"Tema {(string?)chosen["name"]} aplicado en {(string?)result?["oc_dir"]}.";
    }

    async Task<JsonObject?> PickTheme(string? current)
    {
        var gallery = (await Call("theme_gallery"))!.AsObject();
        return await new ThemeGallery(gallery["themes"]!.AsArray(), (string)gallery["cache"]!, current).ShowDialog<JsonObject?>(this);
    }

    Control ThemeCard()
    {
        var name = (string?)theme?["name"] ?? "";
        var preview = new Image { Height = 150, HorizontalAlignment = HorizontalAlignment.Left };
        if (theme is not null) _ = ThemeGallery.LoadPreview(preview, (string)theme["image"]!, (string)theme["cache"]!, 480);
        return Card(Text("Tema del menú de arranque", 15, FontWeight.SemiBold), preview, Muted(name),
            Action("Elegir otro tema…", async () =>
            {
                if (await PickTheme(name) is not { } chosen) return;
                theme = (await Call("set_theme", new JsonObject { ["theme"] = chosen }))?.AsObject();
                if (efi is not null) efi["theme_applied"] = true;
                Invalidate(6); // a USB made before has the previous theme
            }));
    }

    IEnumerable<Control> ReportPage()
    {
        yield return Muted("El reporte describe tu hardware (procesador, gráfica, red, tablas ACPI). Todo lo demás se decide a partir de él.");
        if (existingReport?["exists"]?.GetValue<bool>() == true)
        {
            var gpus = string.Join(", ", existingReport["gpus"]?.AsArray().Select(g => (string?)g) ?? []);
            yield return Card(
                Text((string?)existingReport["name"] ?? "", 18, FontWeight.Bold),
                Field("Procesador", (string?)existingReport["cpu"] ?? ""),
                Field("Gráfica", gpus),
                Muted($"Reporte del {(string?)existingReport["date"]}"),
                Action("Usar este reporte", () => LoadReport(new JsonObject { ["path"] = (string?)existingReport["path"] }), primary: true));
        }
        else if (existingReport is not null)
            yield return Card(Text("Todavía no hay ningún reporte."), Muted(Windows ? "Crea uno nuevo: tarda uno o dos minutos." : "Elige el que creaste en el PC."));

        if (Windows)
            yield return Row(
                Action("Crear un reporte nuevo", async () => HandleReport(await Call("export_report"))),
                Action("Elegir otro archivo…", PickReport));
        else
        {
            yield return Card(Text("Cómo traer el reporte del PC", 15, FontWeight.SemiBold),
                Instruction("En el PC donde vas a instalar macOS, abre OpCore Simplify para Windows y crea el reporte en el paso 1."),
                Instruction(@"Copia a este Mac la carpeta SysReport completa. Está en %LOCALAPPDATA%\OpCoreSimplify."),
                Instruction("Elige aquí el archivo Report.json. La carpeta ACPI tiene que estar a su lado."));
            yield return Action("Elegir Report.json…", PickReport, primary: existingReport?["exists"]?.GetValue<bool>() != true);
        }

        if (reportErrors is not null)
            yield return Callout("Danger", [Text("El reporte no es válido", 15, FontWeight.SemiBold, "DangerBrush"),
                .. reportErrors.Select(e => Text("•  " + e)), Text(Windows ? "Crea un reporte nuevo." : "Crea un reporte nuevo en el PC.")]);
        if (done[1] && report is not null)
            yield return Callout("Success", Text($"Reporte cargado: {(string?)report["name"]}. Hay {choices?.Count ?? 0} versiones de macOS compatibles.", brush: "SuccessBrush"));
        if (done[1] && (bool?)report?["has_acpi"] == false)
            yield return Callout("Warning", Text("Falta la carpeta ACPI junto al reporte. Cópiala también desde el PC y vuelve a elegir el reporte: sin ella no se puede preparar la EFI.", brush: "WarningBrush"));
    }

    async Task PickReport()
    {
        var files = await StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = "Elegir un reporte de hardware",
            FileTypeFilter = [new FilePickerFileType("Reporte de hardware (JSON)") { Patterns = ["*.json"], AppleUniformTypeIdentifiers = ["public.json"] }],
        });
        if (files.Count > 0 && files[0].TryGetLocalPath() is { } path)
            await LoadReport(new JsonObject { ["path"] = path });
    }

    async Task LoadReport(JsonObject args) => HandleReport(await Call("load_report", args));

    void HandleReport(JsonNode? result)
    {
        Invalidate(1);
        if (result?["valid"]?.GetValue<bool>() == true)
        {
            report = result["summary"]?.AsObject();
            existingReport = report;
            choices = result["choices"]?.AsArray();
            reportErrors = null;
            done[1] = true;
        }
        else
            reportErrors = result?["errors"]?.DeepClone().AsArray() ?? [];
    }

    IEnumerable<Control> MacosPage()
    {
        if (choices is null || choices.Count == 0)
        {
            yield return Card(Text("Tu hardware no es compatible con ninguna versión de macOS."));
            yield break;
        }
        yield return Muted("Versiones compatibles con tu hardware. La recomendada está marcada, pero eliges tú.");
        foreach (var c in choices.Reverse().OfType<JsonObject>())
        {
            var number = (int?)c["darwin"] ?? 0;
            var badges = Row(Text((string?)c["name"] ?? "", 16, FontWeight.SemiBold));
            if ((bool?)c["recommended"] == true) badges.Children.Add(Badge("Recomendada", "Success"));
            if ((bool?)c["oclp"] == true) badges.Children.Add(Badge("Requiere OCLP", "Warning"));
            if ((bool?)c["recovery"] == false) badges.Children.Add(Badge("Sin descarga automática para el USB", "Muted"));
            badges.Children.Add(Muted($"Darwin {number}"));
            var item = Action("", () => SelectMacos(c));
            item.Content = badges;
            item.HorizontalAlignment = HorizontalAlignment.Stretch;
            item.HorizontalContentAlignment = HorizontalAlignment.Left;
            item.Padding = new Thickness(16, 12);
            if (darwin == number)
            {
                item.BorderThickness = new Thickness(2);
                item.Res(BorderBrushProperty, "AccentBrush");
            }
            yield return item;
        }
        if (summary is not null)
            yield return Callout("Success", Text($"Elegida: {(string?)summary["macos"]}{((bool?)summary["needs_oclp"] == true ? " (con OCLP)" : "")}. Modelo de Mac: {(string?)summary["smbios"]}.", brush: "SuccessBrush"));
    }

    Task<bool> AskOclp(string name) => Confirm(this, "Esta versión necesita OpenCore Legacy Patcher", "Continuar con OCLP", "Elegir otra versión",
        Text($"{name} necesita OpenCore Legacy Patcher (OCLP) en tu equipo."),
        Text("Riesgos", 15, FontWeight.SemiBold, "WarningBrush"),
        Text("•  Desactiva protecciones de macOS (SIP y AMFI)."),
        Text("•  Hay que volver a aplicar OCLP después de cada actualización de macOS."),
        Text("•  OCLP no da soporte oficial a Hackintosh; puede haber inestabilidad."));

    async Task SelectMacos(JsonObject c)
    {
        var name = (string?)c["name"] ?? "";
        var oclpAccepted = (bool?)c["oclp"] == true;
        if (oclpAccepted && !await AskOclp(name)) return;
        Invalidate(2);
        var chosen = (int?)c["darwin"];
        summary = (await Call("select_macos", new JsonObject { ["darwin"] = chosen }))?.AsObject();
        darwin = chosen;
        // A kext can also require OCLP (the console wizard asks at the same point).
        if ((bool?)summary?["needs_oclp"] == true && !oclpAccepted && !await AskOclp(name))
        {
            Invalidate(2);
            return;
        }
        done[2] = true;
    }

    IEnumerable<Control> SettingsPage()
    {
        if (summary is null) yield break;
        yield return Muted("Estos son los valores propuestos para tu equipo. Puedes seguir sin cambiar nada.");
        yield return Card(Field("Equipo", (string?)summary["name"] ?? ""),
            Field("macOS", $"{(string?)summary["macos"]}{((bool?)summary["needs_oclp"] == true ? " (con OCLP)" : "")}"));
        yield return Card(Field("Modelo de Mac (SMBIOS)", (string?)summary["smbios"] ?? "", mono: true),
            Action("Cambiar modelo", () => Customize("smbios")));
        yield return Card(Field("Kexts", string.Join(", ", summary["kexts"]?.AsArray().Select(k => (string?)k) ?? []), mono: true),
            Action("Personalizar kexts", () => Customize("kexts")));
        yield return Card(Field("Parches ACPI", string.Join(", ", summary["acpi"]?.AsArray().Select(k => (string?)k) ?? []), mono: true),
            Action("Personalizar parches ACPI", () => Customize("acpi")));
        var disabled = summary["disabled"]?.AsArray().Select(d => (string?)d ?? "").ToList() ?? [];
        if (disabled.Count > 0)
            yield return Card([Text("Sin soporte en macOS (se desactivan)", 15, FontWeight.SemiBold), .. disabled.Select(d => Muted("○  " + d))]);
        yield return Muted("El layout-id del audio se elige al generar la EFI. Si no hay sonido después de instalar, prueba otro.");
    }

    async Task Customize(string what)
    {
        summary = (await Call("customize", new JsonObject { ["what"] = what }))?.AsObject();
        Invalidate(4);
    }

    IEnumerable<Control> EfiPage()
    {
        if (summary is null) yield break;
        var disabled = summary["disabled"]?.AsArray().Select(d => (string?)d ?? "").ToList() ?? [];
        yield return Card(
            Field("Equipo", (string?)summary["name"] ?? ""),
            Field("macOS", $"{(string?)summary["macos"]}{((bool?)summary["needs_oclp"] == true ? " (con OCLP)" : "")}"),
            Field("Modelo de Mac", (string?)summary["smbios"] ?? "", mono: true),
            Field("Sin soporte", disabled.Count > 0 ? string.Join("; ", disabled) : "ninguno"));
        yield return ThemeCard();
        yield return Action(efi is null ? "Generar EFI" : "Volver a generar", BuildEfi, primary: efi is null);
        if (busy && efi is null)
            yield return Progress("Descargando OpenCore y los kexts y generando la EFI", EfiSteps.Values);
        if (efi is not null)
        {
            var path = (string?)efi["efi_dir"] ?? "";
            yield return Callout("Success", Text("EFI creada", 15, FontWeight.SemiBold, "SuccessBrush"), Text(path, mono: true),
                Ui.Button("Abrir carpeta", () => OpenFolder(path)));
            if ((bool?)efi["theme_applied"] == false)
                yield return Callout("Warning", Text("No se pudo descargar el tema. La EFI usa el tema normal de OpenCore; puedes elegir otro arriba.", brush: "WarningBrush"));
            var bios = efi["bios"]?.AsArray().Select(b => (string?)b ?? "").ToList() ?? [];
            if (bios.Count > 0)
                yield return Callout("Warning", [Text("Ajustes necesarios en la BIOS", 15, FontWeight.SemiBold, "WarningBrush"),
                    .. bios.Select(b => new CheckBox { Content = b })]);
        }
    }

    async Task BuildEfi()
    {
        Invalidate(4);
        Render(); // shows the progress card while busy
        efi = (await Call("build_efi"))?.AsObject();
        done[4] = true;
    }

    // USB map guide: USBToolBox runs in the terminal below the guide; the guide walks the user through it key by key.
    // [X] marks a key (drawn as a key cap). Keys are the menus of USBToolBox 0.2 (base.py).
    sealed record GuideStep(string Title, string[] Lines, string[] Checks, (string Label, string Keys)[] Send);

    static readonly GuideStep[] Guide =
    [
        new("Prepara lo que necesitas",
            ["Ten a mano un pendrive USB 2.0 y otro USB 3.0. El USB 3.0 suele tener el plástico de dentro de color azul.",
             "Si tu equipo tiene puertos USB-C, ten también algo USB-C (un pendrive, un adaptador o un cable de teléfono con datos).",
             "Conecta todo directamente al equipo, sin hubs ni bases de conexión.",
             "Si solo tienes un pendrive, sirve igual, pero algún puerto puede quedar a medias."],
            ["Tengo el pendrive USB 2.0", "Tengo el pendrive USB 3.0"], []),
        new("Abre USBToolBox",
            ["USBToolBox se abrirá aquí mismo, en la consola de abajo. Esta guía te dice qué hacer en ella paso a paso.",
             "Puedes hacer clic en la consola y escribir, o usar los botones de la guía, que escriben las teclas por ti.",
             "Mientras USBToolBox esté abierto, el resto de la aplicación espera."],
            [], []),
        new("Entra en la búsqueda de puertos",
            ["Escribe [D] y pulsa [Enter] (Discover Ports), o usa el botón.",
             "Verás una lista de puertos agrupados por controlador, por ejemplo XHC0 y XHC1. Algunos ya muestran lo que tienen conectado por dentro, como la cámara o el Bluetooth.",
             "La lista se actualiza sola cada 5 segundos (\"Waiting 5 seconds\")."],
            [], [("D + Enter (buscar puertos)", "D\r")]),
        new("Prueba cada puerto con el pendrive USB 2.0",
            ["Conecta el pendrive USB 2.0 en un puerto.",
             "Espera unos 5 segundos, hasta que su nombre aparezca en la consola junto a un puerto.",
             "Quítalo y pásalo al siguiente puerto. Repite hasta probar todos los puertos USB del equipo."],
            ["Puertos del lado izquierdo", "Puertos del lado derecho", "Otros puertos (delante o detrás)"], []),
        new("Repite con el pendrive USB 3.0",
            ["Haz lo mismo con el pendrive USB 3.0: cada puerto, 5 segundos, quitar y siguiente.",
             "Un mismo puerto aparece dos veces en la lista (una como USB 2.0 y otra como USB 3.0). Por eso hay que probar los dos pendrives."],
            ["Puertos del lado izquierdo", "Puertos del lado derecho", "Otros puertos (delante o detrás)"], []),
        new("Puertos USB-C: las dos caras",
            ["Conecta el dispositivo USB-C, espera 5 segundos y quítalo.",
             "Gíralo y conéctalo otra vez en el mismo puerto: cada cara cuenta como un puerto distinto.",
             "Si tu equipo no tiene USB-C o no tienes nada USB-C, sáltate este paso."],
            ["Cada puerto USB-C por una cara", "Cada puerto USB-C por la otra cara"], []),
        new("Elige los puertos",
            ["Escribe [B] y pulsa [Enter] para salir de la búsqueda. Después [S] y [Enter] (Select Ports and Build Kext).",
             "Los puertos que usaste ya aparecen marcados con [#] y en verde. Junto a cada controlador verás cuántos hay activados, por ejemplo 6/12.",
             "Si un controlador pasa de 15, desactiva los que no usaste: escribe su número y pulsa [Enter]. Varios a la vez: [3,4,7].",
             "La cámara y el Bluetooth van por dentro del equipo. Si su puerto no aparece como interno, escribe [T:número:255] y pulsa [Enter]. Por ejemplo: [T:5:255].",
             "No entres en los ajustes (Change Settings) ni actives \"Use Native Classes\"."],
            ["Ningún controlador pasa de 15 puertos", "La cámara y el Bluetooth son tipo 255"],
            [("B + Enter (salir de la búsqueda)", "B\r"), ("S + Enter (elegir puertos)", "S\r")]),
        new("Guarda el mapa y cierra USBToolBox",
            ["Escribe [K] y pulsa [Enter] para crear el mapa (UTBMap.kext).",
             "Si dice \"Port N is missing a connector type\", indica el tipo de ese puerto y vuelve a pulsar [K]: [T:N:3] para USB-A 3.0, [T:N:0] para USB-A 2.0, [T:N:9] para USB-C y [T:N:255] para internos.",
             "Si pregunta qué hacer con controladores sin puertos (Ignore / Disable), escribe [I] y pulsa [Enter].",
             "Cuando termine, escribe [Q] y pulsa [Enter] (puede que dos veces) hasta que la consola se cierre. Al cerrarse, esta pantalla comprueba el mapa y lo añade a la EFI sola."],
            [], [("K + Enter (crear el mapa)", "K\r"), ("I + Enter (ignorar)", "I\r"), ("Q + Enter (salir)", "Q\r")]),
    ];

    int guide;                                   // current guide step; -1 = collapsed
    TerminalView? terminal;                      // USBToolBox while it runs
    readonly HashSet<string> guideChecks = [];

    Control GuideCard()
    {
        var hasMap = usbMap?["has_map"]?.GetValue<bool>() == true;
        if (guide < 0)
            return Card(Text("Mapear con USBToolBox", 15, FontWeight.SemiBold),
                Muted("Una guía te acompaña tecla a tecla. Tarda unos 10 minutos."),
                Action(hasMap ? "Volver a mapear (guiado)" : "Empezar la guía", async () => { guide = 0; await Task.CompletedTask; }, primary: true));

        var g = Guide[guide];
        var body = Stack(10,
            Muted($"Guía de mapeo · paso {guide + 1} de {Guide.Length}"),
            new ProgressBar { Minimum = 0, Maximum = Guide.Length, Value = guide + 1, Height = 4 },
            Text(g.Title, 18, FontWeight.Bold));
        body.Children.AddRange(g.Lines.Select(Instruction));
        foreach (var check in g.Checks)
        {
            var key = $"{guide}:{check}";
            var box = new CheckBox { Content = check, IsChecked = guideChecks.Contains(key) };
            box.IsCheckedChanged += (_, _) => { if (box.IsChecked == true) guideChecks.Add(key); else guideChecks.Remove(key); };
            body.Children.Add(box);
        }
        if (terminal?.Running == true && g.Send.Length > 0)
        {
            var keys = Row([.. g.Send.Select(k => Ui.Button(k.Label, () => { terminal.Send(k.Keys); terminal.Focus(); }))]);
            body.Children.Add(Stack(6, Muted("Escribir en la consola:"), keys));
        }

        // Guide navigation stays usable while USBToolBox is open (it is not an Action, so busy does not lock it).
        var nav = Row();
        nav.Margin = new Thickness(0, 6, 0, 0);
        if (guide > 0 && !(busy && guide == 2))
            nav.Children.Add(Ui.Button("Anterior", () => { guide--; Render(); }));
        if (guide == 1)
            nav.Children.Add(Action("Abrir USBToolBox", MapNow, primary: true));
        else if (guide < Guide.Length - 1)
            nav.Children.Add(Ui.Button("Siguiente paso", () => { guide++; Render(); }, primary: true));
        body.Children.Add(nav);

        return new Border { Padding = new Thickness(20), CornerRadius = new CornerRadius(8), BorderThickness = new Thickness(2), Child = body }
            .Res(Border.BackgroundProperty, "CardBrush").Res(Border.BorderBrushProperty, "AccentBrush");
    }

    IEnumerable<Control> UsbMapPage()
    {
        var max = (int?)usbMap?["max_ports"] ?? 15;
        yield return Muted($"El mapa USB le dice a macOS qué puertos tiene tu equipo. Sin él, algunos puertos pueden no funcionar, y macOS admite como máximo {max} por controlador.");
        if (usbMessage is { } m)
            yield return Callout("Danger", Text(m, brush: "DangerBrush"));
        yield return Windows ? GuideCard() : ImportMapCard();
        if (terminal?.Running == true)
            yield return Stack(6, Text("USBToolBox (haz clic aquí para escribir)", 13, FontWeight.SemiBold, "MutedBrush"), terminal);
        if (usbMap?["has_map"]?.GetValue<bool>() == true && !(busy && guide >= 2))
        {
            var bars = Stack(8, Text($"Mapa guardado (creado el {(string?)usbMap["built"]})", 15, FontWeight.SemiBold));
            foreach (var (name, count) in usbMap["counts"]!.AsObject().Select(kv => (kv.Key, (int?)kv.Value ?? 0)))
            {
                var over = count > max;
                var bar = new ProgressBar { Minimum = 0, Maximum = max, Value = Math.Min(count, max), Width = 260, Height = 8 };
                if (over) bar.Res(ProgressBar.ForegroundProperty, "DangerBrush");
                bars.Children.Add(Row(Text(name, mono: true), bar, Text($"{count} puertos" + (over ? $" · supera el límite de {max}" : ""), brush: over ? "DangerBrush" : null)));
            }
            bars.Children.Add(Action("Usar este mapa", ApplyMap, enabled: () => usbChoice != "map"));
            yield return Card(bars);
        }
        yield return Action("Omitir y usar el mapa genérico", async () => { usbChoice = "skip"; usbMessage = null; done[5] = true; await Task.CompletedTask; });
        if (usbChoice == "map")
            yield return Callout("Success", Text("Mapa listo: UTBMap.kext añadido a la EFI (UTBDefault.kext eliminado). Pulsa Siguiente.", brush: "SuccessBrush"));
        if (usbChoice == "skip")
            yield return Callout("Warning", Text("Se usará el mapa genérico (UTBDefault.kext). Algunos puertos pueden no funcionar en macOS.", brush: "WarningBrush"));
    }

    Control ImportMapCard() => Card(Text("Traer el mapa del PC", 15, FontWeight.SemiBold),
        Instruction("Los puertos se mapean en el PC donde vas a instalar macOS: el paso 5 de OpCore Simplify para Windows te guía."),
        Instruction(@"Copia a este Mac la carpeta USBMap. Está en %LOCALAPPDATA%\OpCoreSimplify."),
        Instruction("Elige aquí esa carpeta o cualquier otra que contenga UTBMap.kext."),
        Action("Elegir carpeta…", ImportMap, primary: usbMap?["has_map"]?.GetValue<bool>() != true));

    async Task ImportMap()
    {
        var folders = await StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions { Title = "Elige la carpeta que contiene UTBMap.kext" });
        if (folders.Count == 0 || folders[0].TryGetLocalPath() is not { } folder) return;
        Invalidate(5);
        try { usbMap = (await Call("import_usb_map", new JsonObject { ["folder"] = folder }))?.AsObject(); }
        catch (BackendException e) when (!e.Cancelled)
        {
            usbMessage = e.Message;
            return;
        }
        await ApplyMap();
    }

    async Task MapNow()
    {
        Invalidate(5);
        var tool = (await Call("prepare_usbtoolbox"))!.AsObject();
        terminal = new TerminalView();
        guide = 2;
        var run = terminal.RunAsync((string)tool["path"]!, (string)tool["cwd"]!);
        Render(); // guide + terminal stay usable while USBToolBox runs
        try { await run; }
        finally { terminal.Dispose(); terminal = null; }
        usbMap = (await Call("finish_usbtoolbox"))?.AsObject();
        if ((bool?)usbMap?["created"] != true)
        {
            guide = 1;
            usbMessage = "USBToolBox se cerró sin crear un mapa nuevo. Ábrelo otra vez y, al final, escribe K y pulsa Enter antes de salir.";
            return;
        }
        await ApplyMap();
        if (done[5]) guide = -1;
        else guide = 1; // e.g. a controller over the limit: map again
    }

    async Task ApplyMap()
    {
        Invalidate(5);
        try
        {
            usbMap = (await Call("apply_usb_map"))?.AsObject();
            usbChoice = "map";
            done[5] = true;
        }
        catch (BackendException e) when (!e.Cancelled)
        {
            usbMessage = e.Message;
        }
    }

    IEnumerable<Control> UsbPage()
    {
        if (done[6])
        {
            yield return Callout("Success", Text($"USB de instalación listo en {usbTarget}", 16, FontWeight.SemiBold, "SuccessBrush"),
                Text("Sigue con el paso 7 para arrancar desde él e instalar macOS."));
            yield break;
        }
        yield return Text("Tipo de instalador", 15, FontWeight.SemiBold);
        yield return Choice("En línea", "Descarga 1 GB ahora y el resto de macOS durante la instalación. El equipo necesita internet al instalar. USB de 4 GB o más.",
            !offline, async () => { offline = false; await Task.CompletedTask; });
        if (darwin is >= 20 and <= 25)
            yield return Choice("Sin conexión", "Copia macOS completo al USB. No necesita internet al instalar. USB de 32 GB o más.",
                offline, async () =>
                {
                    offlineInfo ??= (await Call("offline_info"))?.AsObject();
                    offline = offlineInfo is not null;
                    confirm.Text = "";
                });
        if (offline && offlineInfo is not null)
            yield return Muted((bool?)offlineInfo["downloaded"] == true
                ? $"macOS {(string?)offlineInfo["version"]} ya está descargado en este equipo."
                : $"Se descargará macOS {(string?)offlineInfo["version"]} ({(double?)offlineInfo["size_gb"]:0.0} GB). Si se corta, sigue donde quedó.");
        yield return Text("Pendrive", 15, FontWeight.SemiBold);
        yield return Muted("Solo aparecen discos USB de 4 GB o más que no son el disco del sistema.");
        if (disks is { Count: 0 })
            yield return Card(Text("No se encontró ningún USB. Conecta el pendrive en un puerto del equipo (no en un hub) y busca de nuevo."));
        foreach (var d in disks?.OfType<JsonObject>() ?? [])
        {
            var number = (int?)d["number"] ?? -1;
            var item = Action($"Disco {number} · {(string?)d["name"]} ({(double?)d["size_gb"]:0.0} GB)", async () => { disk = number; confirm.Text = ""; await Task.CompletedTask; });
            item.HorizontalAlignment = HorizontalAlignment.Stretch;
            item.HorizontalContentAlignment = HorizontalAlignment.Left;
            item.Padding = new Thickness(16, 12);
            if (disk == number) { item.BorderThickness = new Thickness(2); item.Res(BorderBrushProperty, "AccentBrush"); }
            yield return item;
        }
        yield return Action("Buscar de nuevo", async () => { disk = null; disks = (await Call("list_disks"))?.AsArray(); });

        var selected = disks?.OfType<JsonObject>().FirstOrDefault(d => (int?)d["number"] == disk);
        if (selected is null) yield break;
        if (offline && (double?)selected["size_gb"] < (double?)offlineInfo?["usb_gb"])
        {
            yield return Callout("Warning", Text($"Este USB es pequeño: el modo sin conexión necesita unos {(double?)offlineInfo?["usb_gb"]:0} GB. Usa uno de 32 GB o más.", brush: "WarningBrush"));
            yield break;
        }
        var create = Action("Crear USB", CreateUsb, primary: true, enabled: () => confirm.Text?.Trim() == ConfirmWord);
        yield return Callout("Danger",
            Text("Confirmar", 16, FontWeight.Bold, "DangerBrush"),
            Text(offline ? $"Se usará el instalador completo oficial de Apple de macOS {(string?)offlineInfo?["version"]}."
                : $"Se descargará la recuperación oficial de Apple de {(string?)summary?["macos"]}."),
            Text("Se copiará la EFI generada en el paso 4."),
            Text($"Se borrará TODO el contenido de: Disco {disk} · {(string?)selected["name"]} ({(double?)selected["size_gb"]:0.0} GB)", weight: FontWeight.SemiBold, brush: "DangerBrush"),
            Muted(Windows ? "Windows pedirá permiso de administrador para formatear."
                : "macOS puede pedir tu contraseña de administrador para escribir el USB."),
            Text($"Escribe {ConfirmWord} para continuar:"),
            confirm,
            create);
        if (busy)
            yield return offline
                ? Progress("Preparando el USB de instalación sin conexión", ["Descargar el instalador completo de Apple", "Preparar el USB", "Copiar el instalador de macOS", "Comprobar lo copiado", "Copiar la EFI"])
                : Progress("Preparando el USB de instalación", ["Descargar la recuperación de Apple", "Formatear el USB en FAT32", "Copiar la recuperación", "Copiar la EFI"]);
    }

    /// <summary>A selectable row with a title and an explanation.</summary>
    Button Choice(string title, string detail, bool selected, Func<Task> pick)
    {
        var item = Action("", pick);
        item.Content = Stack(4, Text(title, 15, FontWeight.SemiBold), Muted(detail));
        item.HorizontalAlignment = HorizontalAlignment.Stretch;
        item.HorizontalContentAlignment = HorizontalAlignment.Left;
        item.Padding = new Thickness(16, 12);
        if (selected) { item.BorderThickness = new Thickness(2); item.Res(BorderBrushProperty, "AccentBrush"); }
        return item;
    }

    async Task CreateUsb()
    {
        Render(); // progress card
        var result = await Call("create_usb", new JsonObject { ["number"] = disk, ["confirm"] = confirm.Text?.Trim(), ["offline"] = offline });
        usbTarget = (string?)result?["target"];
        done[6] = true;
    }

    IEnumerable<Control> GuidePage()
    {
        yield return Muted((Windows ? "Estos pasos pasan fuera de Windows." : "Estos pasos se hacen en el PC.") + " Márcalos a medida que avances.");
        string[] items =
        [
            "Revisa los ajustes de la BIOS del paso 4.",
            "Reinicia y abre el menú de arranque (en equipos HP, F9). Elige el USB.",
            offline
                ? "En el menú de OpenCore elige \"Install macOS…\". Se abre directamente el instalador, sin usar la Terminal. Si no aparece, pulsa la barra espaciadora."
                : "En el menú de OpenCore elige la entrada del instalador. Si no aparece, pulsa la barra espaciadora.",
            "En la Utilidad de Discos, pulsa \"Mostrar todos los dispositivos\" y borra el disco de destino como APFS con esquema GUID.",
            "Instala macOS. En cada reinicio elige en OpenCore la entrada del instalador o del disco.",
            offline
                ? "No hace falta internet para instalar. Si el asistente final pide una red, elige configurarla más tarde."
                : "Si el instalador no tiene WiFi, usa un adaptador USB-Ethernet.",
            "Si la versión necesita OCLP, aplica los root patches cuando termines de instalar.",
        ];
        yield return Card([.. items.Select((t, i) => new CheckBox { Content = new TextBlock { Text = $"{i + 1}.  {t}", TextWrapping = TextWrapping.Wrap } })]);
        yield return Callout("Danger", Text("Borrar el disco en la Utilidad de Discos elimina todo lo que tiene, Windows incluido.", brush: "DangerBrush"));
        if (efi?["efi_dir"] is { } dir)
            yield return Ui.Button("Abrir carpeta de la EFI", () => OpenFolder((string?)dir ?? ""));
    }
}
