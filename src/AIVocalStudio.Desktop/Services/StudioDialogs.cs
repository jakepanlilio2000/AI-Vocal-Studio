using System.Diagnostics;
using System.IO;
using System.Windows;
using Microsoft.Win32;
using AIVocalStudio.Core;

namespace AIVocalStudio.Desktop.Services;

public interface IStudioDialogs
{
    string[] ChooseAudio(bool includeMedia = false);
    string[] ChooseAudio(IReadOnlyList<string> testedExtensions, bool includeMedia) => ChooseAudio(includeMedia);
    string? ChooseDirectory(string title);
    string? ChooseExecutable(string name);
    void OpenDirectory(string path);
    bool Confirm(string title, string message) => false;
}

public sealed class StudioDialogs : IStudioDialogs
{
    public string[] ChooseAudio(IReadOnlyList<string> testedExtensions, bool includeMedia)
    {
        var extensions = testedExtensions.Where(x => x.StartsWith('.') && x.All(c => char.IsAsciiLetterOrDigit(c) || c == '.')).Distinct();
        var patterns = string.Join(';', extensions.Select(x => "*" + x));
        var dialog = new OpenFileDialog { Filter = (patterns.Length > 0 ? "Validated audio formats|" + patterns + "|" : "") + "All files (probe contents)|*.*", Multiselect = true, CheckFileExists = true };
        return dialog.ShowDialog(Application.Current.MainWindow) == true ? dialog.FileNames : [];
    }
    public bool Confirm(string title, string message) => MessageBox.Show(Application.Current.MainWindow, message, title,
        MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;
    public string[] ChooseAudio(bool includeMedia = false)
    {
        var dialog = new OpenFileDialog { Filter = AudioFormats.PickerFilter(includeMedia), Multiselect = true, CheckFileExists = true };
        return dialog.ShowDialog(Application.Current.MainWindow) == true ? dialog.FileNames : [];
    }

    public string? ChooseDirectory(string title)
    {
        var dialog = new OpenFolderDialog { Title = title, Multiselect = false };
        return dialog.ShowDialog(Application.Current.MainWindow) == true ? dialog.FolderName : null;
    }

    public string? ChooseExecutable(string name)
    {
        var dialog = new OpenFileDialog { Filter = $"{name}|{name}|Executables|*.exe", CheckFileExists = true };
        return dialog.ShowDialog(Application.Current.MainWindow) == true ? dialog.FileName : null;
    }

    public void OpenDirectory(string path)
    {
        var full = Path.GetFullPath(path);
        if (!Directory.Exists(full)) throw new DirectoryNotFoundException("The output folder has moved or is no longer available.");
        Process.Start(new ProcessStartInfo(full) { UseShellExecute = true });
    }
}
