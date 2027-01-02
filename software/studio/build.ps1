param(
    [Parameter(Mandatory)] [string] $Python,
    [Parameter(Mandatory)] [string] $WebViewSDK,
    [Parameter(Mandatory)] [string] $OutputDir
)
$ErrorActionPreference = "Stop"
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$sdk = (Resolve-Path -LiteralPath $WebViewSDK).Path
$dist = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
if (Test-Path -LiteralPath $dist) { throw "Choose an unused output folder" }
New-Item -ItemType Directory -Path $dist | Out-Null
$stage = Join-Path $dist "JumperFree Studio"
$hostSrc = (Resolve-Path -LiteralPath "$PSScriptRoot/../host/src").Path
$bridge = Join-Path $PSScriptRoot 'bridge'
$previousPath = $env:PYTHONPATH
$env:PYTHONPATH = "$hostSrc;$bridge"
Push-Location $PSScriptRoot
try {
    foreach ($scriptFile in Get-ChildItem -LiteralPath ui -File -Filter '*.js') {
        & node --check $scriptFile.FullName
        if ($LASTEXITCODE) { throw "Invalid script: $scriptFile" }
    }
    & $pythonPath -m unittest discover -s tests
    if ($LASTEXITCODE) { throw "Studio tests failed" }
    & $pythonPath -m PyInstaller --log-level WARN --onedir --console --noupx --name jumperfree-mcp --paths $hostSrc --collect-data jumperfree.board --add-data "$bridge/library.json:." --hidden-import serial.tools.list_ports_windows --distpath $dist --workpath "$dist/build" --specpath $dist "$bridge/host.py"
    if ($LASTEXITCODE) {throw "Host build failed"}
    Rename-Item -LiteralPath "$dist/jumperfree-mcp" -NewName "JumperFree Studio"
    # WebView2 loader and the .NET Framework Windows control.
    Copy-Item "$sdk/lib/net462/Microsoft.Web.WebView2.Core.dll","$sdk/lib/net462/Microsoft.Web.WebView2.WinForms.dll","$sdk/runtimes/win-x64/native/WebView2Loader.dll" $stage
    New-Item -ItemType Directory -Path "$stage/licenses" | Out-Null
    Copy-Item "$PSScriptRoot/ui/vendor/uPlot.LICENSE" "$stage/licenses/uPlot.txt"
    Copy-Item "$sdk/LICENSE.txt" "$stage/licenses/WebView2.txt"
    Copy-Item "$sdk/NOTICE.txt" "$stage/licenses/WebView2-notice.txt"
    $license = & $pythonPath -c "import sys; print(sys.base_prefix)"
    Copy-Item "$license/LICENSE.txt" "$stage/licenses/Python.txt"
    Copy-Item "$PSScriptRoot/ui/vendor/Inter.LICENSE" "$stage/licenses/Inter.txt"
    Copy-Item "$PSScriptRoot/ui/vendor/kubai.LICENSE" "$stage/licenses/kubai.txt"
    New-Item -ItemType Directory -Path "$stage/ui/vendor" -Force | Out-Null
    Copy-Item ui/*.css,ui/*.js,ui/index.html,ui/mark.svg -Destination "$stage/ui"
    Copy-Item ui/vendor/uPlot.min.css,ui/vendor/uPlot.iife.min.js,ui/vendor/inter.woff,ui/vendor/kubai.js -Destination "$stage/ui/vendor"
    Copy-Item "$PSScriptRoot/使用说明.txt" $stage
    Add-Type -AssemblyName System.Drawing
    $bmp = [Drawing.Bitmap]::new(128,128)
    $g = [Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'
    $g.FillEllipse([Drawing.Brushes]::FloralWhite,0,0,128,128)
    $pen = [Drawing.Pen]::new([Drawing.ColorTranslator]::FromHtml("#343530"),15)
    $pen.StartCap = $pen.EndCap = 'Round'
    $g.DrawLine($pen,32,28,32,53)
    $g.DrawLine($pen,60,28,60,53)
    $g.DrawLine($pen,96,52,96,70)
    $g.DrawArc($pen,31,34,65,71,0,166)
    $g.FillEllipse([Drawing.Brushes]::OrangeRed,85,16,22,22)
    $ico = [Drawing.Icon]::FromHandle($bmp.GetHicon())
    $file = [IO.File]::Create("$dist/icon.ico")
    $ico.Save($file)
    $file.Close()
    $ico.Dispose()
    $g.Dispose()
    $bmp.Dispose()
    & "$env:Windir/Microsoft.NET/Framework64/v4.0.30319/csc.exe" /nologo /platform:x64 /target:winexe "/win32manifest:$PSScriptRoot\windows\studio.manifest" "/win32icon:$dist/icon.ico" "/out:$stage/JumperFree Studio.exe" "/reference:$stage/Microsoft.Web.WebView2.Core.dll" "/reference:$stage/Microsoft.Web.WebView2.WinForms.dll" "$PSScriptRoot\windows\Studio.cs" "$PSScriptRoot\windows\Presentation.cs" "$PSScriptRoot\windows\WindowFrame.cs"
    if ($LASTEXITCODE) { throw "Windows build failed" }
    # Ship a portable build alongside a per-user launcher with the same payload.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = Join-Path $dist 'Studio.zip'
    [IO.Compression.ZipFile]::CreateFromDirectory($stage, $zip)
    & "$env:Windir/Microsoft.NET/Framework64/v4.0.30319/csc.exe" /nologo /platform:x64 /target:winexe "/win32manifest:$PSScriptRoot\windows\studio.manifest" "/win32icon:$dist/icon.ico" "/out:$dist/JumperFree Studio Setup.exe" "/resource:$zip,Studio.zip" /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll /reference:Microsoft.CSharp.dll "$PSScriptRoot\windows\Setup.cs"
    if ($LASTEXITCODE) { throw "Installer build failed" }
    Write-Output $stage
} finally {
    Pop-Location
    $env:PYTHONPATH = $previousPath
}
