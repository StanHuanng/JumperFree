# Compile only the pure geometry methods. No WinForms window, WebView, settings or USB.
$ErrorActionPreference = 'Stop'
$src = Get-Content -Raw -LiteralPath "$PSScriptRoot/../windows/WindowFrame.cs"
$methods = foreach ($name in 'FitBounds','DefaultBounds','MinimumFor') {
    $match = [regex]::Match($src, "(?ms)^    static (Rectangle|Size) $name\(.*?^    \}")
    if (!$match.Success) { throw "Missing $name" }
    $match.Value
}
Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @"
using System;
using System.Drawing;
public static class StudioBoundsTests {
    $($methods -join [Environment]::NewLine)
    public static void Check() {
        var work = new Rectangle(0, 0, 1920, 1032);
        var home = DefaultBounds(work, 1, false);
        if (home != new Rectangle(390, 121, 1140, 790)) throw new Exception("primary");
        foreach (var area in new [] { work, new Rectangle(-1920, 38, 1920, 1042), new Rectangle(48, 0, 1232, 720) })
        foreach (bool compact in new [] {false, true})
        foreach (int dpi in new [] {96, 120, 144, 192}) {
            var anchor = DefaultBounds(area, dpi / 96.0, compact);
            foreach (int next in new [] {120, 144, 96, dpi}) {
                var rect = FitBounds(anchor, area, area, dpi, next, compact);
                var minimum = MinimumFor(area, next / 96.0, compact);
                if (!area.Contains(rect) || rect.Width < minimum.Width || rect.Height < minimum.Height)
                    throw new Exception("work area");
                if (dpi == next && rect != anchor) throw new Exception("placement drift");
            }
        }
        var custom = new Rectangle(80, 67, 1031, 691);
        if (FitBounds(custom, work, work, 96, 96, false) != custom) throw new Exception("user resize");
        if (DefaultBounds(work,1.5,true).Size != new Size(1050,810)) throw new Exception("compact 150%");
    }
}
"@
[StudioBoundsTests]::Check()
Write-Output 'PASS 96 geometry checks plus primary, custom and compact sizing'
