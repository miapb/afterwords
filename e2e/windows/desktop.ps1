# What a person does to AfterWords outside its page, for rig/installed-app.ts:
#   desktop.ps1 end-session <process>      Windows ends the session, as when the person signs out
#   desktop.ps1 tray-quit <process>        Quit in the menu of the tray icon
#   desktop.ps1 question <process>         the text of the question box that is open, or nothing
#   desktop.ps1 answer <process> <button>  presses that button in it: 6 is Yes, 7 is No
#   desktop.ps1 pick <process> <file>      until the process ends: answers each folder or file dialog with the path
#                                          that is in the file at that moment
param([string]$Do, [uint32]$Process, [string]$With)
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class Desktop {
  delegate bool Each(IntPtr window, IntPtr unused);
  [DllImport("user32.dll")] static extern bool EnumWindows(Each each, IntPtr unused);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr window, Each each, IntPtr unused);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassNameW(IntPtr window, StringBuilder name, int size);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextW(IntPtr window, StringBuilder text, int size);
  [DllImport("user32.dll")] static extern IntPtr GetDlgItem(IntPtr window, int item);
  [DllImport("user32.dll")] static extern int GetDlgCtrlID(IntPtr window);
  [DllImport("user32.dll")] static extern bool PostMessageW(IntPtr window, uint message, IntPtr w, IntPtr l);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr SendMessageTimeoutW(IntPtr window, uint message, IntPtr w, string l, uint flags, uint milliseconds, out IntPtr result);
  [DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW")] static extern IntPtr SendNumberTimeoutW(IntPtr window, uint message, IntPtr w, IntPtr l, uint flags, uint milliseconds, out IntPtr result);

  const uint BM_CLICK = 0xF5, WM_SETTEXT = 0x0C, WM_ENDSESSION = 0x16, WM_KEYDOWN = 0x100, WM_COMMAND = 0x111, WM_RBUTTONUP = 0x205;
  // The message the tray icon's own window gets from Windows for a click (the tray-icon crate).
  const uint TRAY_CLICK = 6002;

  static string ClassOf(IntPtr window) { var name = new StringBuilder(200); GetClassNameW(window, name, 200); return name.ToString(); }
  static IntPtr Find(uint process, string name, bool visible) {
    var found = IntPtr.Zero;
    EnumWindows((window, unused) => {
      uint owner; GetWindowThreadProcessId(window, out owner);
      if (owner == process && ClassOf(window) == name && (!visible || IsWindowVisible(window))) { found = window; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static void EndSession(uint process) {
    EnumWindows((window, unused) => {
      uint owner; IntPtr result; GetWindowThreadProcessId(window, out owner);
      if (owner == process) SendNumberTimeoutW(window, WM_ENDSESSION, (IntPtr)1, IntPtr.Zero, 0, 40000, out result);
      return true;
    }, IntPtr.Zero);
  }
  public static void OpenTrayMenu(uint process) {
    var tray = Find(process, "tray_icon_app", false);
    if (tray == IntPtr.Zero) throw new Exception("AfterWords has no tray icon");
    PostMessageW(tray, TRAY_CLICK, IntPtr.Zero, (IntPtr)WM_RBUTTONUP);
  }
  // The class of every open menu in Windows.
  public static bool MenuIsOpen(uint process) { return Find(process, "#32768", true) != IntPtr.Zero; }
  [DllImport("user32.dll")] static extern int GetMenuItemCount(IntPtr menu);
  [DllImport("user32.dll")] static extern uint GetMenuState(IntPtr menu, uint item, uint flags);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetMenuStringW(IntPtr menu, uint item, StringBuilder text, int size, uint flags);
  public static string Look(uint process) {
    var window = Find(process, "#32768", true); IntPtr menu;
    if (window == IntPtr.Zero) return "closed";
    SendNumberTimeoutW(window, 0x1E1, IntPtr.Zero, IntPtr.Zero, 0, 2000, out menu);
    var count = GetMenuItemCount(menu); var text = new StringBuilder("items " + count);
    for (uint i = 0; i < count; i++) { var words = new StringBuilder(100); GetMenuStringW(menu, i, words, 100, 0x400); text.Append(" [" + words + " " + GetMenuState(menu, i, 0x400).ToString("x") + "]"); }
    return text.ToString();
  }
  public static void TrayKey(uint process, int key) { PostMessageW(Find(process, "tray_icon_app", false), WM_KEYDOWN, (IntPtr)key, IntPtr.Zero); }
  public static string Question(uint process) {
    var box = Find(process, "#32770", true);
    var text = new StringBuilder(2000);
    if (box != IntPtr.Zero) GetWindowTextW(GetDlgItem(box, 0xFFFF), text, 2000);
    return text.ToString();
  }
  public static void Press(uint process, int button) { PostMessageW(Find(process, "#32770", true), WM_COMMAND, (IntPtr)button, IntPtr.Zero); }
  public static string Describe(uint process) {
    var text = new StringBuilder();
    EnumWindows((window, unused) => {
      uint owner; GetWindowThreadProcessId(window, out owner);
      if (owner != process || !IsWindowVisible(window)) return true;
      var title = new StringBuilder(200); GetWindowTextW(window, title, 200);
      text.AppendLine(ClassOf(window) + " '" + title + "'");
      if (ClassOf(window) == "#32770") EnumChildWindows(window, (child, none) => {
        var words = new StringBuilder(200); GetWindowTextW(child, words, 200);
        text.AppendLine("    " + GetDlgCtrlID(child) + " " + ClassOf(child) + (IsWindowVisible(child) ? "" : " hidden") + " '" + words + "'"); return true;
      }, IntPtr.Zero);
      return true;
    }, IntPtr.Zero);
    return text.ToString();
  }
  // A folder or file dialog is a box with a field to type a path in; a question has none. A path that is typed first
  // takes a folder dialog into that folder: then the button chooses it when nothing is typed.
  public static bool Pick(uint process, string path) {
    var box = Find(process, "#32770", true); var field = IntPtr.Zero; IntPtr result;
    if (box == IntPtr.Zero) return false;
    EnumChildWindows(box, (window, unused) => { if (ClassOf(window) == "Edit" && IsWindowVisible(window)) field = window; return true; }, IntPtr.Zero);
    if (field == IntPtr.Zero) return false;
    SendMessageTimeoutW(field, WM_SETTEXT, IntPtr.Zero, path, 0, 5000, out result);
    PostMessageW(GetDlgItem(box, 1), BM_CLICK, IntPtr.Zero, IntPtr.Zero);
    return true;
  }
}
'@
# A busy computer takes a while. Keys that come before the menu would go nowhere.
function WaitForMenu([bool]$Open) {
  $end = (Get-Date).AddSeconds(20)
  while ([Desktop]::MenuIsOpen($Process) -ne $Open) {
    if ((Get-Date) -gt $end) { throw "The tray menu did not $(if ($Open) { 'open' } else { 'close' }) in 20 seconds. Open: $([Desktop]::Describe($Process))" }
    Start-Sleep -Milliseconds 100
  }
}
switch ($Do) {
  'end-session' { [Desktop]::EndSession($Process) }
  'tray-quit' {
    [Desktop]::OpenTrayMenu($Process)
    WaitForMenu $true
    # Up from nothing chooses the last item, which is Quit.
    [Desktop]::TrayKey($Process, 0x26)
    Start-Sleep -Milliseconds 400
    if (-not [Desktop]::MenuIsOpen($Process)) { throw "The tray menu closed by itself. Open: $([Desktop]::Describe($Process))" }
    [Desktop]::TrayKey($Process, 0x0D)
    WaitForMenu $false
  }
  'tray-look' {
    [Desktop]::OpenTrayMenu($Process)
    WaitForMenu $true
    $clock = [Diagnostics.Stopwatch]::StartNew()
    Write-Output "  0 $([Desktop]::Look($Process))"
    [Desktop]::TrayKey($Process, 0x26)
    $before = ''
    while ($clock.ElapsedMilliseconds -lt 9000) {
      $now = [Desktop]::Look($Process)
      if ($now -ne $before) { Write-Output "  $($clock.ElapsedMilliseconds) $now"; $before = $now }
      Start-Sleep -Milliseconds 15
    }
    [Desktop]::TrayKey($Process, 0x0D)
    WaitForMenu $false
    Write-Output "  $($clock.ElapsedMilliseconds) Enter, and the menu is closed"
  }
  'question' { [Desktop]::Question($Process) }
  'answer' { [Desktop]::Press($Process, [int]$With) }
  'pick' {
    Write-Output "waiting for dialogs of $Process, answer in $With"
    $seen = ''
    $typed = $false
    while (Get-Process -Id $Process -ErrorAction SilentlyContinue) {
      $now = [Desktop]::Describe($Process)
      if ($now -ne $seen) { Write-Output "$(Get-Date -Format HH:mm:ss)`n$now"; $seen = $now }
      $answer = if (-not (Test-Path $With)) { $null } elseif ($typed) { '' } else { Get-Content -Raw -Encoding UTF8 $With }
      $typed = ($null -ne $answer) -and [Desktop]::Pick($Process, $answer) -and -not $typed
      if ($typed) { Write-Output "typed $answer"; Start-Sleep -Milliseconds 1200 }
      Start-Sleep -Milliseconds 300
    }
  }
  default { throw "Unknown: $Do" }
}
exit 0
