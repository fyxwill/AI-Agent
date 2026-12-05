param(
    [Parameter(Mandatory = $true)][string]$ImagePath,
    [Parameter(Mandatory = $true)][string]$OutJson,
    [string]$Crop = "",          # "x,y,w,h" in pixels; empty = whole image
    [double]$Zoom = 1.0,         # upscale factor, 2~4 helps small fonts
    [switch]$Grayscale,          # convert to grayscale
    [int]$Threshold = 0          # 0 = no binarization; 1..254 = threshold
)

# OCR with the OCR engine built into Windows (offline, free, no third-party libs).
# Output UTF-8 JSON: { ok, engine, ms, width, height, text, lines:[{text,x,y,w,h}] }
# NOTE: keep this file ASCII-only. Windows PowerShell 5.1 reads BOM-less files as ANSI
# and would garble non-ASCII characters.
$ErrorActionPreference = "Stop"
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

$tmpPng = [System.IO.Path]::GetTempFileName() + ".png"
$outWriter = New-Object System.Text.UTF8Encoding($false)

try {
    # ---------- 1. load / crop / zoom / grayscale ----------
    $src = [System.Drawing.Image]::FromFile($ImagePath)
    try {
        $rx = 0; $ry = 0; $rw = $src.Width; $rh = $src.Height
        if ($Crop -ne "") {
            $parts = $Crop -split ','
            if ($parts.Count -ne 4) { throw "Crop must be x,y,w,h" }
            $rx = [int]$parts[0]; $ry = [int]$parts[1]; $rw = [int]$parts[2]; $rh = [int]$parts[3]
            if ($rx -lt 0) { $rx = 0 }
            if ($ry -lt 0) { $ry = 0 }
            if ($rx + $rw -gt $src.Width) { $rw = $src.Width - $rx }
            if ($ry + $rh -gt $src.Height) { $rh = $src.Height - $ry }
            if ($rw -le 0 -or $rh -le 0) { throw "Crop rectangle is empty" }
        }

        $outW = [int]($rw * $Zoom)
        $outH = [int]($rh * $Zoom)
        $bmp = New-Object System.Drawing.Bitmap($outW, $outH)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
        $dstRect = New-Object System.Drawing.Rectangle(0, 0, $outW, $outH)
        $srcRect = New-Object System.Drawing.Rectangle($rx, $ry, $rw, $rh)
        $g.DrawImage($src, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel)

        if ($Grayscale -or $Threshold -gt 0) {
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
        $bmp.Save($tmpPng, [System.Drawing.Imaging.ImageFormat]::Png)
        $bmp.Dispose()
    }
    finally {
        $src.Dispose()
    }

    # ---------- 2. OCR ----------
    $bytes = [System.IO.File]::ReadAllBytes($tmpPng)
    $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $writer = New-Object Windows.Storage.Streams.DataWriter($stream)
    $writer.WriteBytes($bytes)
    Await ($writer.StoreAsync()) ([uint32]) | Out-Null
    Await ($writer.FlushAsync()) ([bool]) | Out-Null
    $null = $writer.DetachStream()
    $stream.Seek(0) | Out-Null

    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if ($null -eq $engine) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language("zh-Hans-CN")))
    }
    if ($null -eq $engine) { throw "NO_OCR_ENGINE (no OCR language pack installed)" }

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $sw.Stop()

    # ---------- 3. map boxes back to original image coordinates ----------
    $lines = New-Object System.Collections.ArrayList
    foreach ($line in $result.Lines) {
        $words = @($line.Words)
        $bx = 0.0; $by = 0.0; $bw = 0.0; $bh = 0.0
        if ($words.Count -gt 0) {
            $r = $words[0].BoundingRect
            $bx = [double]$r.X; $by = [double]$r.Y; $bw = [double]$r.Width; $bh = [double]$r.Height
        }
        $null = $lines.Add([pscustomobject]@{
            text = ([string]$line.Text).Replace(" ", "")
            x = [math]::Round($bx / $Zoom + $rx, 1)
            y = [math]::Round($by / $Zoom + $ry, 1)
            w = [math]::Round($bw / $Zoom, 1)
            h = [math]::Round($bh / $Zoom, 1)
        })
    }

    $payload = [pscustomobject]@{
        ok = $true
        engine = [string]$engine.RecognizerLanguage.LanguageTag
        ms = [int]$sw.ElapsedMilliseconds
        width = [int]$src.Width
        height = [int]$src.Height
        crop = $Crop
        zoom = $Zoom
        text = [string]$result.Text
        lines = @($lines)
    }
    [System.IO.File]::WriteAllText($OutJson, ($payload | ConvertTo-Json -Depth 6), $outWriter)
    Write-Output ("OK lines=" + $lines.Count + " ms=" + $payload.ms)
}
catch {
    $msg = $_.Exception.Message
    if ($_.Exception.InnerException) { $msg = $msg + " | " + $_.Exception.InnerException.Message }
    [System.IO.File]::WriteAllText($OutJson, (@{ ok = $false; error = $msg } | ConvertTo-Json), $outWriter)
    Write-Output ("FAIL " + $msg)
    exit 1
}
finally {
    Remove-Item $tmpPng -Force -ErrorAction SilentlyContinue
}
