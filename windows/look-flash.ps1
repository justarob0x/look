# Flashes the taskbar button of the Chrome window whose title contains the given text (base64, UTF-8).
# If no window matches (the tab is not the active one in its window), every Chrome window flashes.
# Must run in the signed-in desktop session; a program started over SSH cannot reach the desktop's windows.
param([string]$TitleB64 = "", [int]$Count = 10)
$want = if ($TitleB64) { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($TitleB64)) } else { "" }
Add-Type @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public static class LookFlash {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [StructLayout(LayoutKind.Sequential)] struct FLASHWINFO { public uint cbSize; public IntPtr hwnd; public uint dwFlags; public uint uCount; public uint dwTimeout; }
  [DllImport("user32.dll")] static extern bool FlashWindowEx(ref FLASHWINFO f);
  public static List<KeyValuePair<IntPtr,string>> Chromes() {
    var r = new List<KeyValuePair<IntPtr,string>>();
    EnumWindows((h, l) => { if (!IsWindowVisible(h)) return true;
      var c = new StringBuilder(64); GetClassName(h, c, 64); if (c.ToString() != "Chrome_WidgetWin_1") return true;
      var t = new StringBuilder(512); GetWindowText(h, t, 512);
      if (t.ToString().EndsWith("Google Chrome")) r.Add(new KeyValuePair<IntPtr,string>(h, t.ToString())); return true; }, IntPtr.Zero);
    return r; }
  public static void Flash(IntPtr h, uint n) { var f = new FLASHWINFO(); f.cbSize = (uint)Marshal.SizeOf(f); f.hwnd = h; f.dwFlags = 3; f.uCount = n; f.dwTimeout = 0; FlashWindowEx(ref f); }
}
"@
# The tab's title blinks while this runs, so the window shows the real title only part of the time: keep looking.
$hit = @()
for ($i = 0; $i -lt 20 -and $hit.Count -eq 0; $i++) {
  $all = [LookFlash]::Chromes()
  $hit = @($all | Where-Object { $want -and $_.Value.Contains($want) })
  if ($hit.Count -eq 0 -and $want) { Start-Sleep -Milliseconds 150 }
}
if ($hit.Count -eq 0) { $hit = $all }
foreach ($w in $hit) { [LookFlash]::Flash($w.Key, $Count) }
