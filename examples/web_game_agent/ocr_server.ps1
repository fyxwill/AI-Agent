param()

# Persistent OCR server: reads one JSON request per line from stdin,
# writes one JSON response line to stdout.
#   request : {"id":1,"path":"C:\\a.png","crop":[x,y,w,h],"zoom":1.4,"grayscale":false,"threshold":0}
#   response: {"id":1,"ok":true,"backend":"windows","ms":123,"text":"...","lines":[...]}
# Coordinates are mapped back to the ORIGINAL image.
# NOTE: keep this file ASCII-only. Windows PowerShell 5.1 reads BOM-less files as ANSI
# and non-ASCII bytes can break the parser.
$ErrorActionPreference = "Stop"
$stdout = New-Object System.IO.StreamWriter([Console]::OpenStandardOutput(), (New-Object System.Text.UTF8Encoding($false)))
$stdin = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), (New-Object System.Text.UTF8Encoding($false)))
$stdout.AutoFlush = $true
Add-Type -AssemblyName System.Drawing | Out-Null
Add-Type -AssemblyName System.Runtime.WindowsRuntime | Out-Null
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($winRtTask, $resultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($resultType)
    $netTask = $asTask.Invoke($null, @($winRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

# Build the OCR engine once (main speedup: no per-call WinRT init)
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    try {
        $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language("zh-Hans-CN")))
    }
    catch { }
}
if ($null -eq $engine) {
    $avail = ""
    try { $avail = ([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }) -join "," } catch { }
    $stdout.WriteLine('{"id":0,"ok":false,"error":"NO_OCR_ENGINE","langs":"' + $avail + '"}')
    $stdout.Flush()
    exit 1
}

function Get-Brightness($req) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $img = [System.Drawing.Image]::FromFile([string]$req.path)
    try {
        $rx = 0; $ry = 0; $rw = $img.Width; $rh = $img.Height
        if ($req.crop -and $req.crop.Count -eq 4) {
            $rx = [int]$req.crop[0]; $ry = [int]$req.crop[1]
            $rw = [int]$req.crop[2]; $rh = [int]$req.crop[3]
            if ($rx -lt 0) { $rx = 0 }
            if ($ry -lt 0) { $ry = 0 }
            if ($rx + $rw -gt $img.Width) { $rw = $img.Width - $rx }
            if ($ry + $rh -gt $img.Height) { $rh = $img.Height - $ry }
        }
        $bmp = New-Object System.Drawing.Bitmap($rw, $rh)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.DrawImage($img, (New-Object System.Drawing.Rectangle(0,0,$rw,$rh)), (New-Object System.Drawing.Rectangle($rx,$ry,$rw,$rh)), [System.Drawing.GraphicsUnit]::Pixel)
        $g.Dispose()
        $sx = [Math]::Max(1, [int]($rw / 40)); $sy = [Math]::Max(1, [int]($rh / 40))
        $sum = 0.0; $n = 0
        for ($y = 0; $y -lt $rh; $y += $sy) {
            for ($x = 0; $x -lt $rw; $x += $sx) {
                $c = $bmp.GetPixel($x, $y)
                $sum += ($c.R + $c.G + $c.B) / 3.0
                $n++
            }
        }
        $bmp.Dispose()
        $sw.Stop()
        return [pscustomobject]@{ ok = $true; brightness = [math]::Round($sum / [Math]::Max(1,$n), 1); ms = [int]$sw.ElapsedMilliseconds }
    }
    finally { $img.Dispose() }
}
function Invoke-Ocr($req) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $img = [System.Drawing.Image]::FromFile([string]$req.path)
    $tmp = [System.IO.Path]::GetTempFileName() + ".png"
    try {
        $rx = 0; $ry = 0; $rw = $img.Width; $rh = $img.Height
        if ($req.crop -and $req.crop.Count -eq 4) {
            $rx = [int]$req.crop[0]; $ry = [int]$req.crop[1]
            $rw = [int]$req.crop[2]; $rh = [int]$req.crop[3]
            if ($rx -lt 0) { $rx = 0 }
            if ($ry -lt 0) { $ry = 0 }
            if ($rx + $rw -gt $img.Width) { $rw = $img.Width - $rx }
            if ($ry + $rh -gt $img.Height) { $rh = $img.Height - $ry }
        }
        $zoom = 1.0
        if ($req.zoom) { $zoom = [double]$req.zoom }
        $outW = [int]($rw * $zoom); $outH = [int]($rh * $zoom)

        $bmp = New-Object System.Drawing.Bitmap($outW, $outH)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
        $srcRect = New-Object System.Drawing.Rectangle($rx, $ry, $rw, $rh)
        $dstRect = New-Object System.Drawing.Rectangle(0, 0, $outW, $outH)
        $g.DrawImage($img, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel)
        if ($req.grayscale -or ($req.threshold -and [int]$req.threshold -gt 0)) {
            $mat = New-Object System.Drawing.Imaging.ColorMatrix
            $mat.Matrix00 = 0.299; $mat.Matrix01 = 0.299; $mat.Matrix02 = 0.299
            $mat.Matrix10 = 0.587; $mat.Matrix11 = 0.587; $mat.Matrix12 = 0.587
            $mat.Matrix20 = 0.114; $mat.Matrix21 = 0.114; $mat.Matrix22 = 0.114
            $mat.Matrix33 = 1; $mat.Matrix44 = 1
            $attrs = New-Object System.Drawing.Imaging.ImageAttributes
            $attrs.SetColorMatrix($mat)
            $g.DrawImage($bmp, $dstRect, 0, 0, $outW, $outH, [System.Drawing.GraphicsUnit]::Pixel, $attrs)
        }
        $g.Dispose()
        $bmp.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
        $bmp.Dispose()

        $bytes = [System.IO.File]::ReadAllBytes($tmp)
        $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
        $writer = New-Object Windows.Storage.Streams.DataWriter($stream)
        $writer.WriteBytes($bytes)
        Await ($writer.StoreAsync()) ([uint32]) | Out-Null
        Await ($writer.FlushAsync()) ([bool]) | Out-Null
        $null = $writer.DetachStream()
        $stream.Seek(0) | Out-Null
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

        $lines = New-Object System.Collections.ArrayList
        foreach ($line in $result.Lines) {
            $words = @($line.Words)
            $bx = 0.0; $by = 0.0; $bw = 0.0; $bh = 0.0
            if ($words.Count -gt 0) {
                $r0 = $words[0].BoundingRect
                $bx = [double]$r0.X; $by = [double]$r0.Y; $bw = [double]$r0.Width; $bh = [double]$r0.Height
            }
            $null = $lines.Add([pscustomobject]@{
                text = ([string]$line.Text).Replace(" ", "")
                x = [math]::Round($bx / $zoom + $rx, 1)
                y = [math]::Round($by / $zoom + $ry, 1)
                w = [math]::Round($bw / $zoom, 1)
                h = [math]::Round($bh / $zoom, 1)
            })
        }
        $sw.Stop()
        return [pscustomobject]@{
            ok = $true; backend = "windows"; ms = [int]$sw.ElapsedMilliseconds
            text = [string]$result.Text; lines = @($lines); error = $null
        }
    }
    finally {
        $img.Dispose()
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    }
}

# Warmup: pay JIT / init cost once, before Python starts timing
$warm = [System.IO.Path]::GetTempFileName() + ".png"
$wb = New-Object System.Drawing.Bitmap(16, 16)
$wb.Save($warm, [System.Drawing.Imaging.ImageFormat]::Png); $wb.Dispose()
try { $null = Invoke-Ocr ([pscustomobject]@{ path = $warm; zoom = 1.0 }) } catch { }
Remove-Item $warm -Force -ErrorAction SilentlyContinue
$stdout.WriteLine('{"id":0,"ok":true,"ready":true}')
$stdout.Flush()

while ($true) {
    $line = $stdin.ReadLine()
    if ($null -eq $line) { break }
    if ($line.Trim() -eq "") { continue }
    $req = $null
    try {
        $req = $line | ConvertFrom-Json
        if ($req.op -eq 'brightness') { $res = Get-Brightness $req } else { $res = Invoke-Ocr $req }
    }
    catch {
        $msg = $_.Exception.Message
        $res = [pscustomobject]@{ ok = $false; backend = "windows"; ms = 0; text = ""; lines = @(); error = $msg }
    }
    $rid = 0
    if ($req -and $req.id) { $rid = [int]$req.id }
    $res | Add-Member -NotePropertyName id -NotePropertyValue $rid -Force
    $stdout.WriteLine(($res | ConvertTo-Json -Depth 6 -Compress))
    $stdout.Flush()
}
