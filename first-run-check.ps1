<#
    Local ATS - first run on a PC that has never had it
    ===================================================

    This checks the one thing that cannot be checked on the machine the exe was
    built on: what happens on a PC with no Ollama and no Tesseract installed.

    Copy this file and LocalATS.exe into the same folder on the other PC, then
    right-click this file and choose "Run with PowerShell". Or in a terminal:

        powershell -ExecutionPolicy Bypass -File .\first-run-check.ps1

    It installs nothing and downloads nothing. Where the program offers to
    fetch Ollama, this script gives it no answer, which the program is
    supposed to read as "no" - that refusal is part of what is being tested.

    It writes everything it finds to first-run-report.txt. Send that file back
    and it says whether the exe stands on its own.
#>

param(
    [string]$Exe = ".\LocalATS.exe",
    [int]$Port = 8747
)

$ErrorActionPreference = "Continue"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $here) { $here = (Get-Location).Path }

$exePath = Join-Path $here (Split-Path -Leaf $Exe)
if (-not (Test-Path $exePath)) {
    Write-Host "Cannot find $exePath" -ForegroundColor Red
    Write-Host "Put this script in the same folder as LocalATS.exe and run it again."
    exit 1
}

$work = Join-Path $here "first-run-check"
if (Test-Path $work) { Remove-Item -Recurse -Force $work -Confirm:$false }
New-Item -ItemType Directory -Path $work | Out-Null
$run = Join-Path $work "run"
New-Item -ItemType Directory -Path $run | Out-Null

$report = Join-Path $here "first-run-report.txt"
$lines = New-Object System.Collections.ArrayList
$results = New-Object System.Collections.ArrayList

# Anything already running before this script started belongs to whoever
# started it. Only processes this script is responsible for get stopped.
$preExisting = @(Get-Process -Name "LocalATS" -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })

function Stop-OurProcesses {
    $ours = @(Get-Process -Name "LocalATS" -ErrorAction SilentlyContinue |
        Where-Object { $preExisting -notcontains $_.Id })
    foreach ($process in $ours) {
        try { Stop-Process -Id $process.Id -Force -Confirm:$false } catch { }
    }
    return $ours.Count
}

function Add-Line {
    param([string]$Text)
    [void]$lines.Add($Text)
}

function Write-Note {
    param([string]$Text)
    Write-Host "       $Text" -ForegroundColor DarkGray
    Add-Line "       $Text"
}

function Write-Result {
    param([string]$Name, [string]$Verdict, [string]$Detail = "")
    $tag = "[$Verdict]".PadRight(8)
    $colour = "Gray"
    if ($Verdict -eq "PASS") { $colour = "Green" }
    if ($Verdict -eq "FAIL") { $colour = "Red" }
    if ($Verdict -eq "INFO") { $colour = "Cyan" }
    if ($Verdict -eq "N/A")  { $colour = "Yellow" }
    $text = "  $tag $Name"
    if ($Detail) { $text = "$text - $Detail" }
    Write-Host $text -ForegroundColor $colour
    Add-Line $text
    [void]$results.Add([pscustomobject]@{ Name = $Name; Verdict = $Verdict })
}

function Write-Heading {
    param([string]$Text)
    Write-Host ""
    Write-Host "== $Text ==" -ForegroundColor White
    Add-Line ""
    Add-Line "== $Text =="
}

Add-Line "Local ATS - first run report"
Add-Line "generated $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Add-Line ""

# ---------------------------------------------------------------------------
Write-Heading "1. the machine"

$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$ramGb = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
$drive = (Get-Item $exePath).PSDrive.Name
$freeGb = [math]::Round((Get-PSDrive $drive).Free / 1GB, 1)

Write-Note "windows      : $($os.Caption) $($os.Version)"
Write-Note "cpu          : $($cpu.Name.Trim()), $($cpu.NumberOfCores) cores"
Write-Note "memory       : $ramGb GB"
Write-Note "free on ${drive}: $freeGb GB"
Write-Note "exe          : $exePath, $('{0:N0}' -f (Get-Item $exePath).Length) bytes"

$hash = (Get-FileHash -Path $exePath -Algorithm SHA256).Hash.ToLower()
Write-Note "sha256       : $hash"
if ($hash -eq "7986463db109723085a6b1a548aa738ccd27426e5bd21c4d846d856383c6f3ab") {
    Write-Result "the exe is the 9 December build these checks were written for" "PASS"
} else {
    Write-Result "the exe is a build these checks know" "INFO" "unrecognised hash - results still stand, just note which build"
}

if ($ramGb -ge 15) {
    Write-Result "enough memory for the model" "PASS" "$ramGb GB"
} else {
    Write-Result "enough memory for the model" "FAIL" "$ramGb GB - the model wants about 8.8 GB resident; below 16 GB it pages and looks hung"
}

# ---------------------------------------------------------------------------
Write-Heading "2. is this PC actually clean?"

# Everything below only means something if these two are absent.
$ollamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
$ollamaDirs = @(
    (Join-Path $env:LOCALAPPDATA "Programs\Ollama"),
    "C:\Program Files\Ollama"
) | Where-Object { Test-Path $_ }

$ollamaUp = $false
try {
    $null = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5
    $ollamaUp = $true
} catch {
    $ollamaUp = $false
}

if ($ollamaCmd) { Write-Note "ollama on PATH   : $($ollamaCmd.Source)" } else { Write-Note "ollama on PATH   : not found" }
if ($ollamaDirs) { Write-Note "ollama installed : $($ollamaDirs -join ', ')" } else { Write-Note "ollama installed : no install folder found" }
Write-Note "ollama running   : $ollamaUp"

$ollamaAbsent = (-not $ollamaCmd) -and (-not $ollamaDirs) -and (-not $ollamaUp)
if ($ollamaAbsent) {
    Write-Result "Ollama is absent, so the first-run offer can be tested" "PASS"
} else {
    Write-Result "Ollama is absent" "N/A" "it is present on this PC, so section 5 cannot test the offer"
}

$tessCmd = Get-Command tesseract -ErrorAction SilentlyContinue
$tessDirs = @(
    "C:\Program Files\Tesseract-OCR\tesseract.exe",
    "C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"
) | Where-Object { Test-Path $_ }

if ($tessCmd) { Write-Note "tesseract on PATH   : $($tessCmd.Source)" } else { Write-Note "tesseract on PATH   : not found" }
if ($tessDirs) { Write-Note "tesseract installed : $($tessDirs -join ', ')" } else { Write-Note "tesseract installed : not found" }
if ($env:TESSERACT_CMD) { Write-Note "TESSERACT_CMD set   : $env:TESSERACT_CMD" }

$tessAbsent = (-not $tessCmd) -and (-not $tessDirs) -and (-not $env:TESSERACT_CMD)
if ($tessAbsent) {
    Write-Result "Tesseract is absent, so recognition can only come from the exe" "PASS"
} else {
    Write-Result "Tesseract is absent" "N/A" "it is present on this PC, so a bundled-only result is weaker here"
}

# ---------------------------------------------------------------------------
Write-Heading "3. the server, and where recognition comes from"

Copy-Item -Path $exePath -Destination $run
$localExe = Join-Path $run (Split-Path -Leaf $exePath)

$env:APP_PORT = "$Port"
$base = "http://127.0.0.1:$Port"

$server = Start-Process -FilePath $localExe -ArgumentList "--server" `
    -WorkingDirectory $run -PassThru -WindowStyle Hidden

$up = $false
$deadline = (Get-Date).AddMinutes(5)
while ((Get-Date) -lt $deadline) {
    if ($server.HasExited) { break }
    try {
        $health = Invoke-RestMethod -Uri "$base/api/system/health" -TimeoutSec 5
        if ($health.status -eq "ok") { $up = $true; break }
    } catch {
        Start-Sleep -Seconds 3
    }
}

if ($up) {
    Write-Result "the server starts on this PC" "PASS" "version $($health.version)"
} else {
    Write-Result "the server starts on this PC" "FAIL" "it did not answer within 5 minutes"
}

$ocr = $null
$bundledPath = ""
if ($up) {
    try {
        $ocr = Invoke-RestMethod -Uri "$base/api/system/ocr" -TimeoutSec 120
        Write-Note "tesseract_available : $($ocr.tesseract_available)"
        Write-Note "tesseract_source    : $($ocr.tesseract_source)"
        Write-Note "windows_available   : $($ocr.windows_available)"
        Write-Note "install_hint        : $($ocr.install_hint)"
    } catch {
        Write-Note "could not read the OCR status: $($_.Exception.Message)"
    }

    if ($ocr -and $ocr.tesseract_available -eq $true) {
        Write-Result "recognition is available" "PASS"
    } else {
        Write-Result "recognition is available" "FAIL" "the exe reports no Tesseract"
    }

    if ($ocr -and $ocr.tesseract_source -eq "bundled") {
        Write-Result "it came from inside the exe, not this PC" "PASS" "source = bundled"
    } else {
        Write-Result "it came from inside the exe, not this PC" "FAIL" "source = $($ocr.tesseract_source)"
    }

    # The log says which binary it actually resolved, which settles it.
    $log = Join-Path $run "logs\app.log"
    if (Test-Path $log) {
        $resolver = Select-String -Path $log -Pattern "Tesseract .* ready at" | Select-Object -Last 1
        if ($resolver) {
            Write-Note $resolver.Line.Trim()
            if ($resolver.Line -match "ready at (.+?) \(") { $bundledPath = $matches[1].Trim() }
        }
    }
    if ($bundledPath -and $bundledPath -like "*_MEI*") {
        Write-Result "the binary it ran is inside its own unpacked bundle" "PASS"
    } else {
        Write-Result "the binary it ran is inside its own unpacked bundle" "FAIL" "resolved to '$bundledPath'"
    }
}

# ---------------------------------------------------------------------------
Write-Heading "4. that copy reading something, here on this PC"

# The bundled copy only exists on disk while the exe is running, so this has
# to happen before the server is stopped.
if ($bundledPath -and (Test-Path $bundledPath)) {
    Add-Type -AssemblyName System.Drawing

    $wanted = @("Marit Solberg", "Senior Welding Engineer", "NS-EN ISO 9606-1")
    $bitmap = New-Object System.Drawing.Bitmap 1400, 420
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    $graphics.Clear([System.Drawing.Color]::White)
    $font = New-Object System.Drawing.Font("Arial", 30)
    $top = 40
    foreach ($text in $wanted) {
        $graphics.DrawString($text, $font, [System.Drawing.Brushes]::Black, 50, $top)
        $top += 110
    }
    $graphics.Dispose()
    $bitmap.SetResolution(200, 200)
    $probe = Join-Path $work "probe.png"
    $bitmap.Save($probe, [System.Drawing.Imaging.ImageFormat]::Png)
    $bitmap.Dispose()

    $env:TESSDATA_PREFIX = Join-Path (Split-Path -Parent $bundledPath) "tessdata"
    $readBack = & $bundledPath $probe stdout --psm 3
    $readText = ($readBack -join "`n")

    foreach ($entry in ($readText -split "`n")) {
        if ($entry.Trim()) { Write-Note "> $($entry.Trim())" }
    }

    $missing = @($wanted | Where-Object { $readText -notlike "*$_*" })
    if ($missing.Count -eq 0) {
        Write-Result "the bundled copy read text on this PC" "PASS" "all three lines came back"
    } else {
        Write-Result "the bundled copy read text on this PC" "FAIL" "missing: $($missing -join '; ')"
    }
} else {
    Write-Result "the bundled copy read text on this PC" "N/A" "no bundled binary to run"
}

# ---------------------------------------------------------------------------
Write-Heading "stopping the server"

if ($up) {
    try {
        $body = '{"confirm":true}'
        $null = Invoke-RestMethod -Uri "$base/api/system/shutdown" -Method Post `
            -ContentType "application/json" -Body $body -TimeoutSec 30
        Write-Note "asked it to stop, the way Settings does"
    } catch {
        Write-Note "the shutdown call did not answer: $($_.Exception.Message)"
    }
}
Start-Sleep -Seconds 5
$stillThere = @(Get-Process -Name "LocalATS" -ErrorAction SilentlyContinue |
    Where-Object { $preExisting -notcontains $_.Id })
if ($stillThere.Count -eq 0) {
    Write-Result "it stops and leaves nothing running" "PASS" "asking it to stop was enough"
} else {
    $killed = Stop-OurProcesses
    Write-Result "it stops and leaves nothing running" "FAIL" "$killed had to be forced"
}

# ---------------------------------------------------------------------------
Write-Heading "5. what it does about Ollama, with none installed"

if (-not $ollamaAbsent) {
    Write-Result "it offers the download and takes silence for no" "N/A" "Ollama is installed on this PC"
} else {
    # No answer is given on purpose. The program should read that as "no" and
    # carry on without fetching anything.
    $emptyInput = Join-Path $work "no-answer.txt"
    New-Item -ItemType File -Path $emptyInput | Out-Null
    $launchOut = Join-Path $work "launcher-output.txt"

    $launchRun = Join-Path $work "launch"
    New-Item -ItemType Directory -Path $launchRun | Out-Null
    Copy-Item -Path $exePath -Destination $launchRun
    $launchExe = Join-Path $launchRun (Split-Path -Leaf $exePath)

    Write-Note "starting it the ordinary way, with no answer given to any question"
    $launcher = Start-Process -FilePath $launchExe -WorkingDirectory $launchRun `
        -RedirectStandardInput $emptyInput -RedirectStandardOutput $launchOut `
        -PassThru -WindowStyle Hidden
    $null = $launcher | Wait-Process -Timeout 600 -ErrorAction SilentlyContinue

    $printed = ""
    if (Test-Path $launchOut) { $printed = Get-Content $launchOut -Raw }
    foreach ($entry in ($printed -split "`r?`n")) {
        if ($entry.Trim()) { Write-Note "| $($entry.Trim())" }
    }

    if ($printed -match "(?i)ollama") {
        Write-Result "it says something about Ollama rather than failing silently" "PASS"
    } else {
        Write-Result "it says something about Ollama rather than failing silently" "FAIL" "nothing in its output mentions Ollama"
    }

    if ($printed -match "(?i)(download|install|GB)") {
        Write-Result "it names what it would fetch before fetching it" "PASS"
    } else {
        Write-Result "it names what it would fetch before fetching it" "FAIL" "no mention of a download or its size"
    }

    # Nothing may have been installed by a run that was never answered.
    $ollamaAfter = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Ollama"),
        "C:\Program Files\Ollama"
    ) | Where-Object { Test-Path $_ }
    if (-not $ollamaAfter) {
        Write-Result "nothing was downloaded or installed without an answer" "PASS"
    } else {
        Write-Result "nothing was downloaded or installed without an answer" "FAIL" "found $($ollamaAfter -join ', ')"
    }

    # The launcher leaves a detached server running on purpose; stop it.
    $null = Stop-OurProcesses
}

# ---------------------------------------------------------------------------
Write-Heading "verdict"

$passed = @($results | Where-Object { $_.Verdict -eq "PASS" }).Count
$failed = @($results | Where-Object { $_.Verdict -eq "FAIL" }).Count
$skipped = @($results | Where-Object { $_.Verdict -eq "N/A" }).Count

Add-Line ""
if ($failed -eq 0) {
    Write-Host "  $passed passed, 0 failed, $skipped not applicable" -ForegroundColor Green
    Add-Line "  $passed passed, 0 failed, $skipped not applicable"
    if ($tessAbsent) {
        Write-Host "  This PC has no Tesseract and the exe read text anyway." -ForegroundColor Green
        Add-Line "  This PC has no Tesseract and the exe read text anyway."
    }
} else {
    Write-Host "  $passed passed, $failed FAILED, $skipped not applicable" -ForegroundColor Red
    Add-Line "  $passed passed, $failed FAILED, $skipped not applicable"
    foreach ($bad in ($results | Where-Object { $_.Verdict -eq "FAIL" })) {
        Write-Host "    failed: $($bad.Name)" -ForegroundColor Red
        Add-Line "    failed: $($bad.Name)"
    }
}

Add-Line ""
Add-Line "Not covered here: reading an actual CV, which needs Ollama and a model"
Add-Line "and takes about half an hour. Install Ollama, open the program normally,"
Add-Line "add a CV, and let it run if you want that too."

$lines -join "`r`n" | Set-Content -Path $report -Encoding utf8

Write-Host ""
Write-Host "Written to $report" -ForegroundColor White
Write-Host "Send that file back."
Write-Host ""
Write-Host "Not covered: reading a real CV, which needs Ollama and a model and takes" -ForegroundColor DarkGray
Write-Host "about half an hour. This checks that the program stands up on a bare PC." -ForegroundColor DarkGray

Remove-Item Env:\APP_PORT -ErrorAction SilentlyContinue
Remove-Item Env:\TESSDATA_PREFIX -ErrorAction SilentlyContinue
