# FH6 I4 (4-cilinder) Sound Bulk Tweaker
# Past alle I4 motorgeluiden aan per categorie

param(
    [string]$SourceDir = "C:\Games\Forza Horizon 6\mediapc\Audio\EngineSynth",
    [switch]$DryRun = $false,
    [switch]$Verbose = $true
)

# Categorie-specifieke volume multipliers
$Tweaks = @{
    "Race" = @{
        MasterVolumeMult = 1.35
        GearCrackVolMult = 1.40
        GearCrackAmpMult = 1.30
        AttackLengthMult = 0.70
        EnableDownshift = $true
        Description = "Race I4 - agressief, harde shifts"
    }
    "Rally" = @{
        MasterVolumeMult = 1.30
        GearCrackVolMult = 1.35
        GearCrackAmpMult = 1.25
        AttackLengthMult = 0.75
        EnableDownshift = $true
        Description = "Rally I4 - ruig, met pops"
    }
    "Sport" = @{
        MasterVolumeMult = 1.22
        GearCrackVolMult = 1.25
        GearCrackAmpMult = 1.20
        AttackLengthMult = 0.80
        EnableDownshift = $true
        Description = "Sport I4 - gebalanceerd sportief"
    }
    "Sportscar" = @{
        MasterVolumeMult = 1.25
        GearCrackVolMult = 1.30
        GearCrackAmpMult = 1.22
        AttackLengthMult = 0.78
        EnableDownshift = $true
        Description = "Sportscar I4 - tussen Sport en Race"
    }
    "TrackToy" = @{
        MasterVolumeMult = 1.28
        GearCrackVolMult = 1.35
        GearCrackAmpMult = 1.25
        AttackLengthMult = 0.75
        EnableDownshift = $true
        Description = "TrackToy I4 - track-gefocusseerd"
    }
    "Street" = @{
        MasterVolumeMult = 1.12
        GearCrackVolMult = 1.15
        GearCrackAmpMult = 1.10
        AttackLengthMult = 0.88
        EnableDownshift = $false
        Description = "Street I4 - subtiel, dagelijks"
    }
    "Saloon" = @{
        MasterVolumeMult = 1.08
        GearCrackVolMult = 1.10
        GearCrackAmpMult = 1.05
        AttackLengthMult = 0.92
        EnableDownshift = $false
        Description = "Saloon I4 - comfort"
    }
    "Hatchback" = @{
        MasterVolumeMult = 1.15
        GearCrackVolMult = 1.18
        GearCrackAmpMult = 1.12
        AttackLengthMult = 0.85
        EnableDownshift = $false
        Description = "Hatchback I4 - levendig"
    }
    "Truck" = @{
        MasterVolumeMult = 1.10
        GearCrackVolMult = 1.12
        GearCrackAmpMult = 1.08
        AttackLengthMult = 0.90
        EnableDownshift = $false
        Description = "Truck I4 - werkpaard"
    }
    "SUV" = @{
        MasterVolumeMult = 1.10
        GearCrackVolMult = 1.12
        GearCrackAmpMult = 1.08
        AttackLengthMult = 0.90
        EnableDownshift = $false
        Description = "SUV I4 - comfort met presence"
    }
    "Buggy" = @{
        MasterVolumeMult = 1.18
        GearCrackVolMult = 1.22
        GearCrackAmpMult = 1.15
        AttackLengthMult = 0.82
        EnableDownshift = $true
        Description = "Buggy I4 - off-road karakter"
    }
    "Motorbike" = @{
        MasterVolumeMult = 1.20
        GearCrackVolMult = 1.25
        GearCrackAmpMult = 1.18
        AttackLengthMult = 0.80
        EnableDownshift = $true
        Description = "Motorbike I4 - hoogtoerig"
    }
    "Kei" = @{
        MasterVolumeMult = 1.05
        GearCrackVolMult = 1.08
        GearCrackAmpMult = 1.05
        AttackLengthMult = 0.95
        EnableDownshift = $false
        Description = "Kei I4 - klein en subtiel"
    }
}

# Functie om categorie te bepalen uit bestandsnaam
function Get-Category {
    param([string]$filename)
    
    # Volgorde is belangrijk - specifiekere patronen eerst
    if ($filename -match "Race") { return "Race" }
    if ($filename -match "Rally") { return "Rally" }
    if ($filename -match "TrackToy") { return "TrackToy" }
    if ($filename -match "Sportscar") { return "Sportscar" }
    if ($filename -match "Sport") { return "Sport" }
    if ($filename -match "Motorbike") { return "Motorbike" }
    if ($filename -match "Hatchback") { return "Hatchback" }
    if ($filename -match "Buggy") { return "Buggy" }
    if ($filename -match "Truck") { return "Truck" }
    if ($filename -match "SUV") { return "SUV" }
    if ($filename -match "Saloon") { return "Saloon" }
    if ($filename -match "Street") { return "Street" }
    if ($filename -match "Kei") { return "Kei" }
    
    return "Unknown"
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host " FH6 I4 (4-cilinder) Sound Tweaker" -ForegroundColor Cyan
Write-Host " 222 bestanden | 13 categorieen" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

if ($DryRun) {
    Write-Host "[DRY RUN - Geen bestanden worden gewijzigd]" -ForegroundColor Yellow
    Write-Host ""
}

# Check directory
if (-not (Test-Path $SourceDir)) {
    Write-Error "Directory niet gevonden: $SourceDir"
    exit 1
}

# Vind alle I4 XML bestanden
$I4Files = Get-ChildItem -Path $SourceDir -Filter "G_I4*.xml" | 
    Where-Object { $_.Name -notmatch "\.backup$" }

Write-Host "Gevonden: $($I4Files.Count) I4 geluidsbestanden" -ForegroundColor Cyan
Write-Host ""

if ($I4Files.Count -eq 0) {
    Write-Host "Geen I4 bestanden gevonden." -ForegroundColor Red
    exit 1
}

# Groepeer per categorie
$Categories = @{}
$UnknownFiles = @()
foreach ($file in $I4Files) {
    $cat = Get-Category $file.Name
    if ($cat -eq "Unknown") {
        $UnknownFiles += $file
        continue
    }
    if (-not $Categories.ContainsKey($cat)) {
        $Categories[$cat] = @()
    }
    $Categories[$cat] += $file
}

# Toon overzicht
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

# Backup directory aanmaken
$BackupDir = Join-Path $SourceDir "I4_Backups_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
if (-not $DryRun) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    Write-Host "Backup directory: $BackupDir" -ForegroundColor Gray
    Write-Host ""
}

# Verwerk per categorie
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
            # Backup maken
            if (-not $DryRun) {
                $backupPath = Join-Path $BackupDir $file.Name
                Copy-Item $file.FullName $backupPath -Force
            }
            
            # XML laden
            [xml]$xml = Get-Content $file.FullName -Raw -Encoding UTF8
            
            $changed = $false
            
            # === Channel MasterVolume ===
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
            
            # === GearCrack ===
            $gearCrack = $xml.SelectSingleNode("//GearCrack")
            if ($gearCrack) {
                # Volume
                $oldGCVol = [double]$gearCrack.GetAttribute("Volume")
                $newGCVol = [math]::Round($oldGCVol * $tweak.GearCrackVolMult, 4)
                $gearCrack.SetAttribute("Volume", $newGCVol.ToString())
                
                # AttackAmplitude
                $oldAmp = [double]$gearCrack.GetAttribute("AttackAmplitude")
                $newAmp = [math]::Round($oldAmp * $tweak.GearCrackAmpMult, 4)
                $gearCrack.SetAttribute("AttackAmplitude", $newAmp.ToString())
                
                # AttackLength (korter = sneller)
                $oldLen = [double]$gearCrack.GetAttribute("AttackLength")
                $newLen = [math]::Round($oldLen * $tweak.AttackLengthMult, 0)
                $gearCrack.SetAttribute("AttackLength", $newLen.ToString())
                
                # OnGearDownToo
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
            
            # Opslaan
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

# Samenvatting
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
    Write-Host "Populaire I4 auto's om te testen:" -ForegroundColor Cyan
    Write-Host "  - Honda Civic Type R (alle generaties)" -ForegroundColor White
    Write-Host "  - Subaru WRX STI" -ForegroundColor White
    Write-Host "  - Mitsubishi Lancer Evolution" -ForegroundColor White
    Write-Host "  - VW Golf R / GTI" -ForegroundColor White
    Write-Host "  - Ford Focus RS" -ForegroundColor White
    Write-Host "  - Toyota GR Yaris / GR Corolla" -ForegroundColor White
}
else {
    if ($DryRun) {
        Write-Host ""
        Write-Host "[DRY RUN] Geen bestanden zijn gewijzigd." -ForegroundColor Yellow
        Write-Host "Verwijder -DryRun parameter om wijzigingen toe te passen." -ForegroundColor Yellow
    }
}
Write-Host ""