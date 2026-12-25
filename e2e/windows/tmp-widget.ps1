# Temporary: looks at the screen around the small recording window over a light and a dark colour.
param([uint32]$Process, [string]$Out)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @'
using System; using System.Drawing; using System.Drawing.Imaging; using System.Runtime.InteropServices; using System.Text;
public static class Look {
  delegate bool Each(IntPtr w, IntPtr u);
  [StructLayout(LayoutKind.Sequential)] public struct Rect { public int L, T, R, B; }
  [DllImport("user32.dll")] static extern bool EnumWindows(Each e, IntPtr u);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr w, out uint p);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr w);
  [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr w, out Rect r);
  [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr w, int how);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassNameW(IntPtr w, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr w);
  [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr w, IntPtr dc);
  [DllImport("gdi32.dll")] static extern bool BitBlt(IntPtr to, int x, int y, int w, int h, IntPtr from, int fx, int fy, uint how);
  [DllImport("user32.dll")] static extern int GetWindowLongW(IntPtr w, int i);
  public static string Style(uint process) { return GetWindowLongW(Pick(process, true), -20).ToString("x"); }
  static IntPtr Pick(uint process, bool small) {
    var found = IntPtr.Zero;
    EnumWindows((w, u) => { uint p; GetWindowThreadProcessId(w, out p); Rect r; GetWindowRect(w, out r);
      var name = new StringBuilder(200); GetClassNameW(w, name, 200);
      if (p != process || !IsWindowVisible(w) || r.R - r.L < 100 || r.B - r.T < 20 || r.L < -10000) return true;
      if (small == (r.B - r.T < 200)) { found = w; return false; } return true; }, IntPtr.Zero);
    return found;
  }
  public static bool Minimize(uint process) { var w = Pick(process, false); return w != IntPtr.Zero && ShowWindow(w, 6); }
  public static int[] Small(uint process) { var w = Pick(process, true); if (w == IntPtr.Zero) return null; Rect r; GetWindowRect(w, out r); return new[] { r.L, r.T, r.R - r.L, r.B - r.T }; }
  // Of the outer 3 pixels of the window: how many are not the colour behind, and the first of them.
  public static string Shoot(int[] at, Color behind, string file) {
    using (var b = new Bitmap(at[2] + 40, at[3] + 40, PixelFormat.Format32bppArgb)) {
      using (var g = Graphics.FromImage(b)) {
        IntPtr to = g.GetHdc(), from = GetDC(IntPtr.Zero);
        // SRCCOPY and CAPTUREBLT: with the see-through windows.
        if (!BitBlt(to, 0, 0, b.Width, b.Height, from, at[0] - 20, at[1] - 20, 0x40CC0020)) throw new Exception("no picture");
        ReleaseDC(IntPtr.Zero, from); g.ReleaseHdc(to);
      }
      if (file != null) b.Save(file, ImageFormat.Png);
      int edge = 0, all = 0, other = 0, outside = 0; string first = "";
      for (int y = 0; y < b.Height; y++) for (int x = 0; x < b.Width; x++) {
        int wx = x - 20, wy = y - 20; var c = b.GetPixel(x, y); bool same = Math.Abs(c.R - behind.R) + Math.Abs(c.G - behind.G) + Math.Abs(c.B - behind.B) < 6;
        if (wx < 0 || wy < 0 || wx >= at[2] || wy >= at[3]) { if (!same) outside++; continue; }
        if (!same) other++;
        bool corner = (wx < 3 || wx >= at[2] - 3) && (wy < 3 || wy >= at[3] - 3);
        if (corner) { all++; if (!same) { edge++; if (first == "") first = " first " + c.R + "," + c.G + "," + c.B; } }
      }
      return "corners " + edge + "/" + all + first + ", inside " + other + "/" + (at[2] * at[3]) + ", outside " + outside;
    }
  }
}
'@
New-Item -ItemType Directory -Force $Out | Out-Null
$white = [System.Drawing.Color]::White; $dark = [System.Drawing.Color]::FromArgb(20, 60, 160)
$form = New-Object System.Windows.Forms.Form
$form.FormBorderStyle = 'None'; $form.WindowState = 'Maximized'; $form.BackColor = $white; $form.Text = 'behind'
function Screen($name) {
  $all = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  [Look]::Shoot(@(20, 20, ($all.Width - 40), ($all.Height - 40)), $white, "$Out/$name.png") | Out-Null
  $image = [System.Drawing.Image]::FromFile("$Out/$name.png"); $memory = New-Object IO.MemoryStream
  $image.Save($memory, [System.Drawing.Imaging.ImageFormat]::Jpeg); $image.Dispose()
  Write-Output "PICTURE $name $([Convert]::ToBase64String($memory.ToArray()))"
}
function Say($text) { Write-Output "::notice title=$env:LOOK_NAME::$text" }
Screen 'screen-first'
Say "minimized: $([Look]::Minimize($Process))"
$form.Show(); [System.Windows.Forms.Application]::DoEvents()
$form.Activate()
$watch = [Diagnostics.Stopwatch]::StartNew(); $at = $null
while (-not $at) { if ($watch.Elapsed.TotalSeconds -gt 30) { throw 'no small window in 30 seconds' }; [System.Windows.Forms.Application]::DoEvents(); $at = [Look]::Small($Process) }
$opened = $watch.ElapsedMilliseconds; $frames = @(); $n = 0
$end = $opened + 4000
while ($watch.ElapsedMilliseconds -lt $end) {
  [System.Windows.Forms.Application]::DoEvents()
  $ms = $watch.ElapsedMilliseconds - $opened
  $frames += "$ms ms: $([Look]::Shoot($at, $white, "$Out/open-$('{0:d3}' -f $n).png"))"; $n++
}
Say "window $($at -join ' '), style $([Look]::Style($Process))"
# Only where something changed.
$last = ''; $kept = foreach ($f in $frames) { $r = $f -replace '^\d+ ms: ', ''; if ($r -ne $last) { $f }; $last = $r }
Say ("while opening, $n pictures: " + (($kept | Select-Object -First 25) -join ' | '))
foreach ($step in @(@('white', $white), @('dark', $dark), @('white-again', $white))) {
  $form.BackColor = $step[1]; $form.Refresh()
  foreach ($i in 1..20) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100 }
  Say "$($step[0]): $([Look]::Shoot($at, $step[1], "$Out/$($step[0]).png"))"
}
foreach ($p in 'open-000','open-003','open-010','white','dark') { Write-Output "PICTURE $p $([Convert]::ToBase64String([IO.File]::ReadAllBytes("$Out/$p.png")))" }
$form.Close(); foreach ($i in 1..10) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100 }
Screen 'screen-last'
exit 0
