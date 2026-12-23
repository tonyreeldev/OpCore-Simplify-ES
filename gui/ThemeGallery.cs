using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using static OpCoreSimplify.Gui.Ui;

namespace OpCoreSimplify.Gui;

/// <summary>Previews of the boot picker themes. Closes with the chosen one ({name, file, image}) or null.</summary>
public sealed class ThemeGallery : Window
{
    const int PageSize = 12; // previews weigh up to 2 MB each, so only the visible page is downloaded
    static readonly HttpClient Http = new() { Timeout = TimeSpan.FromSeconds(40) };
    static readonly SemaphoreSlim Slots = new(4);

    readonly List<JsonObject> themes;
    readonly string cache;
    readonly WrapPanel grid = new() { HorizontalAlignment = HorizontalAlignment.Center };
    readonly ScrollViewer scroll = new();
    readonly TextBox search = new() { Watermark = "Buscar un tema por nombre", Width = 300 };
    readonly TextBlock count = Muted("");
    readonly Button previous, following, use;
    JsonObject? selected;
    int pageIndex;

    public ThemeGallery(JsonArray list, string cacheDir, string? current)
    {
        themes = [.. list.OfType<JsonObject>()];
        cache = cacheDir;
        selected = themes.FirstOrDefault(t => (string?)t["name"] == current);
        if (selected is not null) pageIndex = themes.IndexOf(selected) / PageSize;
        Title = "Temas del menú de arranque";
        Width = 1040; Height = 700; MinWidth = 700; MinHeight = 480;
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        ShowInTaskbar = false;

        previous = Ui.Button("← Anteriores", () => { pageIndex--; Fill(); });
        following = Ui.Button("Más temas →", () => { pageIndex++; Fill(); });
        use = Ui.Button("Usar este tema", () => Close(selected?.DeepClone().AsObject()), primary: true);
        search.TextChanged += (_, _) => { pageIndex = 0; Fill(); };

        var top = Stack(8, Ui.Title("Elige un tema"), Muted("Temas de chris1111. Se descargan de su página al usarlos."), Row(search, count));
        count.VerticalAlignment = VerticalAlignment.Center;
        top.Margin = new Thickness(0, 0, 0, 12);
        var bottom = new DockPanel { Margin = new Thickness(0, 12, 0, 0) };
        var choose = Row(Ui.Button("Cancelar", () => Close(null)), use);
        DockPanel.SetDock(choose, Dock.Right);
        bottom.Children.Add(choose);
        bottom.Children.Add(Row(previous, following));
        var layout = new DockPanel { Margin = new Thickness(20) };
        DockPanel.SetDock(top, Dock.Top);
        DockPanel.SetDock(bottom, Dock.Bottom);
        scroll.Content = grid;
        layout.Children.AddRange([top, bottom, scroll]);
        Content = layout;
        Fill();
        Opened += (_, _) => grid.Children.OfType<Button>().FirstOrDefault(t => ReferenceEquals(t.Tag, selected))?.BringIntoView();
    }

    void Fill()
    {
        var text = search.Text?.Trim() ?? "";
        var found = themes.Where(t => ((string?)t["name"] ?? "").Contains(text, StringComparison.OrdinalIgnoreCase)).ToList();
        var pages = Math.Max(1, (found.Count + PageSize - 1) / PageSize);
        pageIndex = Math.Clamp(pageIndex, 0, pages - 1);
        count.Text = found.Count == 0 ? "Ningún tema con ese nombre" : $"{found.Count} temas · página {pageIndex + 1} de {pages}";
        previous.IsEnabled = pageIndex > 0;
        following.IsEnabled = pageIndex < pages - 1;
        grid.Children.Clear();
        foreach (var theme in found.Skip(pageIndex * PageSize).Take(PageSize)) grid.Children.Add(Tile(theme));
        scroll.Offset = default;
        Mark();
    }

    Button Tile(JsonObject theme)
    {
        var image = new Image { Width = 288, Height = 180, Stretch = Stretch.Uniform };
        var name = Text((string?)theme["name"] ?? "", 13, FontWeight.SemiBold);
        name.MaxWidth = 288;
        name.MaxLines = 2;
        name.TextTrimming = TextTrimming.CharacterEllipsis;
        var tile = new Button { Tag = theme, Content = Stack(6, image, name), Padding = new Thickness(8), Margin = new Thickness(6), BorderThickness = new Thickness(2), VerticalContentAlignment = VerticalAlignment.Top };
        tile.Click += (_, _) => { selected = theme; Mark(); };
        tile.DoubleTapped += (_, _) => Close(theme.DeepClone().AsObject());
        _ = LoadPreview(image, (string)theme["image"]!, cache, 576);
        return tile;
    }

    void Mark()
    {
        foreach (var tile in grid.Children.OfType<Button>())
            tile.Res(BorderBrushProperty, ReferenceEquals(tile.Tag, selected) ? "AccentBrush" : "OutlineBrush");
        use.IsEnabled = selected is not null;
    }

    /// <summary>Shows a preview, downloading it once. Without it the theme can still be chosen by name.</summary>
    public static async Task LoadPreview(Image target, string url, string cacheDir, int width)
    {
        try
        {
            var file = Path.Combine(cacheDir, Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(url)))[..24]);
            await Slots.WaitAsync();
            try
            {
                if (!File.Exists(file))
                {
                    var data = await Http.GetByteArrayAsync(url);
                    Directory.CreateDirectory(cacheDir);
                    var partial = file + "." + Guid.NewGuid().ToString("N");
                    await File.WriteAllBytesAsync(partial, data);
                    File.Move(partial, file, overwrite: true);
                }
                target.Source = await Task.Run(() => { using var s = File.OpenRead(file); return Bitmap.DecodeToWidth(s, width); });
            }
            finally { Slots.Release(); }
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException or IOException or UnauthorizedAccessException or ArgumentException or InvalidOperationException)
        {
            ToolTip.SetTip(target, "No se pudo cargar la vista previa");
        }
    }
}
