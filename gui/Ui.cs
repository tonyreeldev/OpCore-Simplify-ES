using System.Text.Json.Nodes;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Documents;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Media;

namespace OpCoreSimplify.Gui;

/// <summary>Small builders for the controls every page uses, and the modal dialogs.</summary>
static class Ui
{
    public static readonly FontFamily Mono = new("Cascadia Mono, Consolas, Courier New");

    public static T Res<T>(this T control, AvaloniaProperty property, string key) where T : Control
    {
        control.Bind(property, control.GetResourceObservable(key));
        return control;
    }

    public static TextBlock Text(string text, double size = 14, FontWeight weight = FontWeight.Normal, string? brush = null, bool mono = false)
    {
        var t = new TextBlock { Text = text, FontSize = size, FontWeight = weight, TextWrapping = TextWrapping.Wrap };
        if (mono) t.FontFamily = Mono;
        return brush is null ? t : t.Res(TextBlock.ForegroundProperty, brush);
    }

    /// <summary>Instruction text where [X] is drawn as a key cap: "Escribe [D] y pulsa [Enter]".</summary>
    public static TextBlock Instruction(string text)
    {
        var t = new TextBlock { TextWrapping = TextWrapping.Wrap, FontSize = 14 }; // no fixed LineHeight: it clipped the key caps
        var parts = System.Text.RegularExpressions.Regex.Split(text, @"\[(.+?)\]");
        for (var i = 0; i < parts.Length; i++)
        {
            if (i % 2 == 0) { t.Inlines!.Add(new Run(parts[i])); continue; }
            var key = new Border
            {
                Padding = new Thickness(5, 0), Margin = new Thickness(1, 2), CornerRadius = new CornerRadius(4), BorderThickness = new Thickness(1, 1, 1, 2),
                Child = new TextBlock { Text = parts[i], FontFamily = Mono, FontWeight = FontWeight.Bold, FontSize = 13 },
            }.Res(Border.BackgroundProperty, "SidebarBrush").Res(Border.BorderBrushProperty, "OutlineBrush");
            t.Inlines!.Add(new InlineUIContainer(key) { BaselineAlignment = BaselineAlignment.Center });
        }
        return t;
    }

    public static TextBlock Title(string text) => Text(text, 26, FontWeight.Bold);
    public static TextBlock Muted(string text) => Text(text, 14, brush: "MutedBrush");

    public static StackPanel Stack(double spacing, params Control[] children)
    {
        var s = new StackPanel { Spacing = spacing };
        s.Children.AddRange(children);
        return s;
    }

    public static StackPanel Row(params Control[] children)
    {
        var s = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        s.Children.AddRange(children);
        return s;
    }

    public static Border Card(params Control[] children) =>
        new Border { Padding = new Thickness(16), CornerRadius = new CornerRadius(8), BorderThickness = new Thickness(1), Child = Stack(8, children) }
            .Res(Border.BackgroundProperty, "CardBrush").Res(Border.BorderBrushProperty, "OutlineBrush");

    /// <summary>Colored box: kind is Success, Warning or Danger.</summary>
    public static Border Callout(string kind, params Control[] children) =>
        new Border { Padding = new Thickness(16), CornerRadius = new CornerRadius(8), BorderThickness = new Thickness(1), Child = Stack(6, children) }
            .Res(Border.BackgroundProperty, kind + "BackBrush").Res(Border.BorderBrushProperty, kind + "Brush");

    public static TextBlock Badge(string text, string kind) =>
        Text(text, 12, FontWeight.SemiBold, kind + "Brush");

    public static Button Button(string text, Action onClick, bool primary = false)
    {
        var b = new Button { Content = text, Padding = new Thickness(16, 8) };
        if (primary) b.Classes.Add("accent");
        b.Click += (_, _) => onClick();
        return b;
    }

    static Window Dialog(string title, double width, double height) => new()
    {
        Title = title,
        Width = width,
        Height = height,
        MinWidth = 420,
        MinHeight = 240,
        WindowStartupLocation = WindowStartupLocation.CenterOwner,
        ShowInTaskbar = false,
    };

    static DockPanel Layout(Control bottom, Control fill)
    {
        var d = new DockPanel { Margin = new Thickness(20) };
        DockPanel.SetDock(bottom, Dock.Bottom);
        d.Children.Add(bottom);
        d.Children.Add(fill);
        return d;
    }

    static StackPanel Buttons(params Button[] buttons)
    {
        var row = Row(buttons);
        row.HorizontalAlignment = HorizontalAlignment.Right;
        row.Margin = new Thickness(0, 16, 0, 0);
        return row;
    }

    /// <summary>A question the Python code asked on the console. Returns null when the user cancels.</summary>
    public static async Task<string?> Prompt(Window owner, JsonObject e)
    {
        var win = Dialog((string?)e["title"] ?? "OpCore Simplify", 780, 580);
        string? result = null;
        var input = new TextBox { Watermark = "Escribe la respuesta. Vacío = opción por defecto." };
        var ok = Button("Aceptar", () => { result = input.Text ?? ""; win.Close(); }, primary: true);
        var cancel = Button("Cancelar", win.Close);
        input.KeyDown += (_, k) => { if (k.Key == Key.Enter) { result = input.Text ?? ""; win.Close(); } };

        var screen = new SelectableTextBlock { Text = (string?)e["text"] ?? "", FontFamily = Mono, FontSize = 13, TextWrapping = TextWrapping.Wrap };
        var bottom = Stack(8, Text((string?)e["prompt"] ?? "", 14, FontWeight.SemiBold), input, Buttons(cancel, ok));
        bottom.Margin = new Thickness(0, 12, 0, 0);
        win.Content = Layout(bottom, new ScrollViewer { Content = screen });
        win.Opened += (_, _) => input.Focus();
        await win.ShowDialog(owner);
        return result;
    }

    public static async Task<bool> Confirm(Window owner, string title, string okText, string cancelText, params Control[] body)
    {
        var win = Dialog(title, 560, 360);
        var result = false;
        var ok = Button(okText, () => { result = true; win.Close(); }, primary: true);
        var cancel = Button(cancelText, win.Close);
        win.Content = Layout(Buttons(cancel, ok), new ScrollViewer { Content = Stack(10, [Text(title, 20, FontWeight.Bold), .. body]) });
        await win.ShowDialog(owner);
        return result;
    }

    public static async Task Error(Window owner, string message, string? detail)
    {
        var win = Dialog("Algo salió mal", 640, detail is null ? 260 : 460);
        var close = Button("Cerrar", win.Close, primary: true);
        var buttons = new List<Button>();
        var body = Stack(10, Text("Algo salió mal", 20, FontWeight.Bold), Text(message));
        if (detail is not null)
        {
            body.Children.Add(new Expander
            {
                Header = "Detalles técnicos",
                HorizontalAlignment = HorizontalAlignment.Stretch,
                Content = new SelectableTextBlock { Text = detail, FontFamily = Mono, FontSize = 12, TextWrapping = TextWrapping.Wrap },
            });
            buttons.Add(Button("Copiar detalles", async () =>
            {
                if (win.Clipboard is { } clip) await clip.SetTextAsync(message + "\n\n" + detail);
            }));
        }
        buttons.Add(close);
        win.Content = Layout(Buttons([.. buttons]), new ScrollViewer { Content = body });
        await win.ShowDialog(owner);
    }
}
