# ============================================================================
# FH6 V10 Engine Sound Bulk Tweaker
# Past alle V10 motor geluiden aan per categorie
# Categorieen: Race, Supercar, Sport, Street, Saloon
# ============================================================================

param(
    [string]$SourceDir = "C:\Games\Forza Horizon 6\mediapc\Audio\EngineSynth",
    [switch]$DryRun = $false,
    [switch]$Verbose = $true
)

# ===== CATEGORIE TWEAKS =====
$Tweaks = @{
    "Race" = @{
        MasterVolumeMult = 1.35
        GearCrackVolumeMult = 1.60
        GearCrackAmpMult = 1.40
        AttackLengthMult = 0.65
        EnableDownshift = $true
        Description = "Race V10 - agressief, harde pops bij up- en downshift"
    }
    "Supercar" = @{
        MasterVolumeMult = 1.30
        GearCrackVolumeMult = 1.50
        GearCrackAmpMult = 1.35
        AttackLengthMult = 0.70
        EnableDownshift = $true
        Description = "Supercar V10 - krachtig, duidelijk aanwezig"
    }
    "Sport" = @{
        MasterVolumeMult = 1.22
        GearCrackVolumeMult = 1.40
        GearCrackAmpMult = 1.30
        AttackLengthMult = 0.75
        EnableDownshift = $true
        Description = "Sport V10 - gebalanceerd sportief"
    }
    "Street" = @{
        MasterVolumeMult = 1.15
        GearCrackVolumeMult = 1.25
        GearCrackAmpMult = 1.20
        AttackLengthMult = 0.85
        EnableDownshift = $false
        Description = "Street V10 - mild, straat-legaal gevoel"
    }
    "Saloon" = @{
        MasterVolumeMult = 1.10
        GearCrackVolumeMult = 1.15
        GearCrackAmpMult = 1.10
        AttackLengthMult = 0.90
        EnableDownshift = $false
        Description = "Saloon V10 - subtiel, comfort-georienteerd"
    }
    "Sportscar" = @{
        MasterVolumeMult = 1.20
        GearCrackVolumeMult = 1.35
        GearCrackAmpMult = 1.25
        AttackLengthMult = 0.78
        EnableDownshift = $true
        Description = "Sportscar V10 - tussen Sport en Supercar"
    }
}

# ===== FUNCTIES =====

function Get-V10Category {
    param([string]$FileName)
    
    # Volgorde is belangrijk - specifiekere eerst
    if ($FileName -match "Supercar") { return "Supercar" }
    if ($FileName -match "Sportscar") { return "Sportscar" }
    if ($FileName -match "Race") { return "Race" }
    if ($FileName -match "Saloon") { return "Saloon" }
    if ($FileName -match "Street") { return "Street" }
    if ($FileName -match "Sport") { return "Sport" }
    return "Unknown"
}

function Update-V10Sound {
    param(
        [string]$FilePath,
        [hashtable]$TweakParams
    )
    
    try {
        [xml]$xml = Get-Content $FilePath -Raw -Encoding UTF8
        $changed = $false
        
        # === Channel MasterVolume ===
        $channel = $xml.EngineSynthParameters.Channel
        if ($channel) {
            $oldVol = [double]$channel.MasterVolume
            $newVol = [math]::Round($oldVol * $TweakParams.MasterVolumeMult, 7)
            $channel.SetAttribute("MasterVolume", $newVol.ToString())
            if ($Verbose) {
                Write-Host "  MasterVolume: $oldVol -> $newVol" -ForegroundColor Cyan
            }
            $changed = $true
        }
        
        # === GearCrack ===
        $gearCrack = $xml.EngineSynthParameters.GearCrack
        if ($gearCrack) {
            # Volume
            $oldGCVol = [double]$gearCrack.Volume
            $newGCVol = [math]::Round($oldGCVol * $TweakParams.GearCrackVolumeMult, 4)
            $gearCrack.SetAttribute("Volume", $newGCVol.ToString())
            
            # AttackAmplitude
            $oldAmp = [double]$gearCrack.AttackAmplitude
            $newAmp = [math]::Round($oldAmp * $TweakParams.GearCrackAmpMult, 4)
            $gearCrack.SetAttribute("AttackAmplitude", $newAmp.ToString())
            
            # AttackLength (korter = sneller)
            $oldAttack = [double]$gearCrack.AttackLength
            $newAttack = [math]::Round($oldAttack * $TweakParams.AttackLengthMult, 1)
            $gearCrack.SetAttribute("AttackLength", $newAttack.ToString())
            
            # OnGearDownToo
            if ($TweakParams.EnableDownshift) {
                $gearCrack.SetAttribute("OnGearDownToo", "True")
            }
            
            if ($Verbose) {
                Write-Host "  GearCrack Volume: $oldGCVol -> $newGCVol" -ForegroundColor Green
                Write-Host "  GearCrack Amplitude: $oldAmp -> $newAmp" -ForegroundColor Green
                Write-Host "  GearCrack Attack: $oldAttack -> $newAttack ms" -ForegroundColor Green
                if ($TweakParams.EnableDownshift) {
                    Write-Host "  Downshift pops: AAN" -ForegroundColor Green
                }
            }
            $changed = $true
        }
        
        # === Save ===
        if ($changed -and -not $DryRun) {
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            $writer = New-Object System.IO.StreamWriter($FilePath, $false, $utf8NoBom)
            $xml.Save($writer)
            $writer.Close()
        }
        
        return $true
    }
    catch {
        Write-Warning "Fout bij verwerken van $FilePath : $_"
        return $false
    }
}

# ===== HOOFDSCRIPT =====

Write-Host ""
Write-Host "========================================" -ForegroundColor Magenta
Write-Host " FH6 V10 Engine Sound Tweaker" -ForegroundColor Magenta
Write-Host "========================================" -ForegroundColor Magenta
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

# Vind alle V10 XML bestanden (exclusief backups)
$V10Files = Get-ChildItem -Path $SourceDir -Filter "G_V10*.xml" | 
    Where-Object { $_.Name -notmatch "\.vortex_backup$" -and $_.Name -notmatch "\.backup$" }

Write-Host "Gevonden: $($V10Files.Count) V10 geluidsbestanden" -ForegroundColor Cyan
Write-Host ""

if ($V10Files.Count -eq 0) {
    Write-Host "Geen V10 bestanden gevonden. Controleer het pad." -ForegroundColor Red
    exit 1
}

# Groepeer per categorie
$Categories = @{}
foreach ($file in $V10Files) {
    $cat = Get-V10Category $file.Name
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
    } else {
        Write-Host " - GEEN TWEAK GEDEFINIEERD" -ForegroundColor DarkGray
    }
}
Write-Host ""

# Backup directory
$BackupDir = Join-Path $SourceDir "V10_Backups_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
if (-not $DryRun) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    Write-Host "Backup directory: $BackupDir" -ForegroundColor Gray
    Write-Host ""
}

# ===== VERWERK PER CATEGORIE =====
$TotalProcessed = 0
$TotalSuccess = 0
$TotalFailed = 0
$SkippedCategories = @()

foreach ($cat in ($Categories.Keys | Sort-Object)) {
    $files = $Categories[$cat]
    $tweak = $Tweaks[$cat]
    
    if (-not $tweak) {
        Write-Host "[$cat] OVERGESLAGEN - geen tweak gedefinieerd" -ForegroundColor DarkGray
        $SkippedCategories += $cat
        continue
    }
    
    Write-Host ""
    Write-Host "[$cat] - $($tweak.Description)" -ForegroundColor Yellow
    Write-Host ("=" * 60) -ForegroundColor DarkGray
    
    foreach ($file in $files) {
        $TotalProcessed++
        
        if ($Verbose) {
            Write-Host ""
            Write-Host "Processing: $($file.Name)" -ForegroundColor White
        }
        
        # Backup
        if (-not $DryRun) {
            $backupPath = Join-Path $BackupDir $file.Name
            Copy-Item $file.FullName $backupPath -Force
        }
        
        # Tweaks toepassen
        $success = Update-V10Sound -FilePath $file.FullName -TweakParams $tweak
        
        if ($success) {
            $TotalSuccess++
            if ($Verbose) {
                Write-Host "  OK" -ForegroundColor Green
            }
        } else {
            $TotalFailed++
            Write-Host "  MISLUKT" -ForegroundColor Red
        }
    }
}

# ===== SAMENVATTING =====

Write-Host ""
Write-Host "========================================" -ForegroundColor Magenta
Write-Host " Samenvatting" -ForegroundColor Magenta
Write-Host "========================================" -ForegroundColor Magenta
Write-Host "Totaal verwerkt: $TotalProcessed" -ForegroundColor Cyan
Write-Host "Succesvol: $TotalSuccess" -ForegroundColor Green
if ($TotalFailed -gt 0) {
    Write-Host "Mislukt: $TotalFailed" -ForegroundColor Red
}
if ($SkippedCategories.Count -gt 0) {
    Write-Host "Overgeslagen categorieen: $($SkippedCategories -join ', ')" -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "Per categorie:" -ForegroundColor Yellow
foreach ($cat in ($Categories.Keys | Sort-Object)) {
    $count = $Categories[$cat].Count
    $tweak = $Tweaks[$cat]
    if ($tweak) {
        $volBoost = [math]::Round(($tweak.MasterVolumeMult - 1) * 100)
        Write-Host "  $cat ($count bestanden): +$volBoost% volume, GearCrack x$($tweak.GearCrackVolumeMult)" -ForegroundColor White
    } else {
        Write-Host "  $cat ($count bestanden): overgeslagen" -ForegroundColor DarkGray
    }
}

if (-not $DryRun -and $TotalSuccess -gt 0) {
    Write-Host ""
    Write-Host "Backups opgeslagen in: $BackupDir" -ForegroundColor Gray
    Write-Host ""
    Write-Host "Herstart FH6 om de wijzigingen te horen." -ForegroundColor Yellow
    Write-Host ""
    Write-Host "TIP: Rij met een V10 auto (bv. Audi R8, Lamborghini Huracan," -ForegroundColor Cyan
    Write-Host "     Dodge Viper, Lexus LFA) en test in tunnel voor maximale echo." -ForegroundColor Cyan
}
else {
    if ($DryRun) {
        Write-Host ""
        Write-Host "[DRY RUN] Geen bestanden zijn gewijzigd." -ForegroundColor Yellow
        Write-Host "Verwijder -DryRun om de wijzigingen toe te passen." -ForegroundColor Yellow
    }
}
Write-Host ""