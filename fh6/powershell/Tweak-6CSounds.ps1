# FH6 I6 (Inline-6) Sound Bulk Tweaker
# Past alle I6 motorgeluiden aan per categorie

param(
    [string]$SourceDir = "C:\Games\Forza Horizon 6\mediapc\Audio\EngineSynth",
    [switch]$DryRun = $false,
    [switch]$Verbose = $true
)

$Tweaks = @{
    "Race" = @{
        MasterVolumeMult = 1.30
        GearCrackVolMult = 1.40
        GearCrackAmpMult = 1.25
        AttackLengthMult = 0.72
        EnableDownshift = $true
        Description = "Race I6 - agressief, track-georienteerd"
    }
    "TrackToy" = @{
        MasterVolumeMult = 1.28
        GearCrackVolMult = 1.38
        GearCrackAmpMult = 1.22
        AttackLengthMult = 0.75
        EnableDownshift = $true
        Description = "TrackToy I6 - circuit-gefocusseerd"
    }
    "Sport" = @{
        MasterVolumeMult = 1.22
        GearCrackVolMult = 1.28
        GearCrackAmpMult = 1.20
        AttackLengthMult = 0.80
        EnableDownshift = $true
        Description = "Sport I6 - BMW M, Skyline GT-R karakter"
    }
    "Truck" = @{
        MasterVolumeMult = 1.12
        GearCrackVolMult = 1.15
        GearCrackAmpMult = 1.08
        AttackLengthMult = 0.90
        EnableDownshift = $false
        Description = "Truck I6 - koppelrijk, laag toerental"
    }
    "Street" = @{
        MasterVolumeMult = 1.15
        GearCrackVolMult = 1.18
        GearCrackAmpMult = 1.12
        AttackLengthMult = 0.85
        EnableDownshift = $false
        Description = "Street I6 - verfijnd, lineair"
    }
    "Saloon" = @{
        MasterVolumeMult = 1.10
        GearCrackVolMult = 1.12
        GearCrackAmpMult = 1.06
        AttackLengthMult = 0.92
        EnableDownshift = $false
        Description = "Saloon I6 - comfortabel, subtiel"
    }
}

function Get-I6Category {
    param([string]$filename)
    if ($filename -match "Race") { return "Race" }
    if ($filename -match "TrackToy") { return "TrackToy" }
    if ($filename -match "Sport") { return "Sport" }
    if ($filename -match "Truck") { return "Truck" }
    if ($filename -match "Street") { return "Street" }
    if ($filename -match "Saloon") { return "Saloon" }
    return "Unknown"
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host " FH6 I6 (Inline-6) Sound Tweaker" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

if ($DryRun) {
    Write-Host "[DRY RUN - Geen bestanden worden gewijzigd]" -ForegroundColor Yellow
    Write-Host ""
}

if (-not (Test-Path $SourceDir)) {
    Write-Error "Directory niet gevonden: $SourceDir"
    exit 1
}

$I6Files = Get-ChildItem -Path $SourceDir -Filter "G_I6*.xml" |
    Where-Object { $_.Name -notmatch "\.backup$" }

Write-Host "Gevonden: $($I6Files.Count) I6 geluidsbestanden" -ForegroundColor Cyan
Write-Host ""

if ($I6Files.Count -eq 0) {
    Write-Host "Geen I6 bestanden gevonden." -ForegroundColor Red
    exit 1
}

$Categories = @{}
$UnknownFiles = @()
foreach ($file in $I6Files) {
    $cat = Get-I6Category $file.Name
    if ($cat -eq "Unknown") {
        $UnknownFiles += $file
        continue
    }
    if (-not $Categories.ContainsKey($cat)) {
        $Categories[$cat] = @()
    }
    $Categories[$cat] += $file
}

Write-Host "Categorieen gevonden:" -ForegroundColor Yellow
foreach ($cat in ($Categories.Keys | Sort-Object)) {
    $count = $Categories[$cat].Count
    $tweak = $Tweaks[$cat]
    Write-Host "  $cat : $count bestanden" -NoNewline
    if ($tweak) {
        Write-Host " - $($tweak.Description)" -ForegroundColor Gray
    }
}
if ($UnknownFiles.Count -gt 0) {
    Write-Host "  Onbekend: $($UnknownFiles.Count) bestanden (overgeslagen)" -ForegroundColor DarkGray
}
Write-Host ""

$BackupDir = Join-Path $SourceDir "I6_Backups_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
if (-not $DryRun) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    Write-Host "Backup directory: $BackupDir" -ForegroundColor Gray
    Write-Host ""
}

$TotalProcessed = 0
$TotalSuccess = 0
$TotalFailed = 0

foreach ($cat in ($Categories.Keys | Sort-Object)) {
    $files = $Categories[$cat]
    $tweak = $Tweaks[$cat]
    if (-not $tweak) { continue }

    Write-Host ""
    Write-Host "[$cat] - $($tweak.Description)" -ForegroundColor Yellow
    Write-Host ("=" * 60) -ForegroundColor DarkGray

    foreach ($file in $files) {
        $TotalProcessed++

        if ($Verbose) {
            Write-Host ""
            Write-Host "  $($file.Name)" -ForegroundColor White
        }

        try {
            if (-not $DryRun) {
                $backupPath = Join-Path $BackupDir $file.Name
                Copy-Item $file.FullName $backupPath -Force
            }

            [xml]$xml = Get-Content $file.FullName -Raw -Encoding UTF8
            $changed = $false

            $channel = $xml.SelectSingleNode("//Channel")
            if ($channel) {
                $oldVol = [double]$channel.GetAttribute("MasterVolume")
                $newVol = [math]::Round($oldVol * $tweak.MasterVolumeMult, 7)
                $channel.SetAttribute("MasterVolume", $newVol.ToString())
                if ($Verbose) {
                    Write-Host "    MasterVolume: $oldVol -> $newVol" -ForegroundColor Cyan
                }
                $changed = $true
            }

            $gearCrack = $xml.SelectSingleNode("//GearCrack")
            if ($gearCrack) {
                $oldGCVol = [double]$gearCrack.GetAttribute("Volume")
                $newGCVol = [math]::Round($oldGCVol * $tweak.GearCrackVolMult, 4)
                $gearCrack.SetAttribute("Volume", $newGCVol.ToString())

                $oldAmp = [double]$gearCrack.GetAttribute("AttackAmplitude")
                $newAmp = [math]::Round($oldAmp * $tweak.GearCrackAmpMult, 4)
                $gearCrack.SetAttribute("AttackAmplitude", $newAmp.ToString())

                $oldLen = [double]$gearCrack.GetAttribute("AttackLength")
                $newLen = [math]::Round($oldLen * $tweak.AttackLengthMult, 0)
                $gearCrack.SetAttribute("AttackLength", $newLen.ToString())

                if ($tweak.EnableDownshift) {
                    $gearCrack.SetAttribute("OnGearDownToo", "True")
                }

                if ($Verbose) {
                    Write-Host "    GearCrack Volume: $oldGCVol -> $newGCVol" -ForegroundColor Green
                    Write-Host "    GearCrack Amplitude: $oldAmp -> $newAmp" -ForegroundColor Green
                    Write-Host "    GearCrack Attack: $oldLen -> $newLen ms" -ForegroundColor Green
                    if ($tweak.EnableDownshift) {
                        Write-Host "    Downshift pops: AAN" -ForegroundColor Green
                    }
                }
                $changed = $true
            }

            if ($changed -and -not $DryRun) {
                $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
                $writer = New-Object System.IO.StreamWriter($file.FullName, $false, $utf8NoBom)
                $xml.Save($writer)
                $writer.Close()
            }

            $TotalSuccess++
            if ($Verbose) {
                Write-Host "    OK" -ForegroundColor Green
            }
        }
        catch {
            $TotalFailed++
            Write-Host "    FOUT: $($_.Exception.Message)" -ForegroundColor Red
        }
    }
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host " Samenvatting" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Totaal verwerkt: $TotalProcessed" -ForegroundColor White
Write-Host "Succesvol: $TotalSuccess" -ForegroundColor Green
if ($TotalFailed -gt 0) {
    Write-Host "Mislukt: $TotalFailed" -ForegroundColor Red
}
if ($UnknownFiles.Count -gt 0) {
    Write-Host "Overgeslagen (onbekende categorie): $($UnknownFiles.Count)" -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "Per categorie:" -ForegroundColor Yellow
foreach ($cat in ($Categories.Keys | Sort-Object)) {
    $count = $Categories[$cat].Count
    $tweak = $Tweaks[$cat]
    if ($tweak) {
        $volPct = [math]::Round(($tweak.MasterVolumeMult - 1) * 100)
        $crackPct = [math]::Round(($tweak.GearCrackVolMult - 1) * 100)
        $ds = if ($tweak.EnableDownshift) { "downshift ON" } else { "downshift OFF" }
        Write-Host "  $cat ($count bestanden): +$volPct% vol, +$crackPct% gear crack, $ds" -ForegroundColor White
    }
}

if (-not $DryRun -and $TotalSuccess -gt 0) {
    Write-Host ""
    Write-Host "Backups opgeslagen in: $BackupDir" -ForegroundColor Gray
    Write-Host ""
    Write-Host "Herstart FH6 om de wijzigingen te horen." -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Populaire I6 auto's om te testen:" -ForegroundColor Cyan
    Write-Host "  - BMW M3 (E46, E92) - sport/tracktoy" -ForegroundColor White
    Write-Host "  - BMW M5 E39 - saloon/sport" -ForegroundColor White
    Write-Host "  - Nissan Skyline GT-R (R32, R34) - street/sport" -ForegroundColor White
    Write-Host "  - Toyota Supra (A80, A90) - sport" -ForegroundColor White
    Write-Host "  - Nissan 240SX / Silvia - street/sport" -ForegroundColor White
}
else {
    if ($DryRun) {
        Write-Host ""
        Write-Host "[DRY RUN] Geen bestanden zijn gewijzigd." -ForegroundColor Yellow
        Write-Host "Verwijder -DryRun parameter om wijzigingen toe te passen." -ForegroundColor Yellow
    }
}
Write-Host ""