# FH6 V12 Sound Tweaker - Alle V12 motor geluiden aanpassen
# Maakt automatisch backups

param(
    [string]$SourceDir = "C:\Games\Forza Horizon 6\mediapc\Audio\EngineSynth",
    [switch]$DryRun = $false,
    [switch]$Verbose = $true
)

# ===== TWEAK INSTELLINGEN =====
$VolumeBoost = 1.35          # MasterVolume x1.35 (35% luider)
$GearCrackVolBoost = 1.6     # GearCrack Volume x1.6
$GearCrackAmpBoost = 1.5     # GearCrack AttackAmplitude x1.5
$AttackSpeedup = 0.7         # AttackLength x0.7 (snellere attack)
$EnableDownshift = $true     # OnGearDownToo = True

Write-Host ""
Write-Host "========================================" -ForegroundColor Magenta
Write-Host " FH6 V12 Engine Sound Tweaker" -ForegroundColor Magenta
Write-Host "========================================" -ForegroundColor Magenta
Write-Host ""

if ($DryRun) {
    Write-Host "[DRY RUN - Geen bestanden worden gewijzigd]" -ForegroundColor Yellow
    Write-Host ""
}

# Check directory
if (-not (Test-Path $SourceDir)) {
    Write-Host "FOUT: Directory niet gevonden: $SourceDir" -ForegroundColor Red
    exit 1
}

# Vind alle V12 XML bestanden
$V12Files = Get-ChildItem -Path $SourceDir -Filter "G_V12*.xml" | Where-Object { $_.Name -notmatch "\.backup$" }

Write-Host "Gevonden: $($V12Files.Count) V12 geluidsbestanden" -ForegroundColor Cyan
Write-Host ""

if ($V12Files.Count -eq 0) {
    Write-Host "Geen V12 bestanden gevonden. Controleer het pad." -ForegroundColor Red
    exit 1
}

# Maak backup directory
$BackupDir = Join-Path $SourceDir "V12_Backups_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
if (-not $DryRun) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    Write-Host "Backup directory: $BackupDir" -ForegroundColor Gray
    Write-Host ""
}

# Verwerk elk bestand
$Processed = 0
$Success = 0
$Failed = 0

foreach ($file in $V12Files) {
    $Processed++
    
    if ($Verbose) {
        Write-Host "[$Processed/$($V12Files.Count)] $($file.Name)" -ForegroundColor White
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
        $channel = $xml.EngineSynthParameters.Channel
        if ($channel) {
            $oldVol = [double]$channel.MasterVolume
            $newVol = [math]::Round($oldVol * $VolumeBoost, 7)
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
            $newGCVol = [math]::Round($oldGCVol * $GearCrackVolBoost, 4)
            $gearCrack.SetAttribute("Volume", $newGCVol.ToString())
            
            # AttackAmplitude
            $oldAmp = [double]$gearCrack.AttackAmplitude
            $newAmp = [math]::Round($oldAmp * $GearCrackAmpBoost, 4)
            $gearCrack.SetAttribute("AttackAmplitude", $newAmp.ToString())
            
            # AttackLength (korter = sneller)
            $oldAttack = [double]$gearCrack.AttackLength
            $newAttack = [math]::Round($oldAttack * $AttackSpeedup, 1)
            $gearCrack.SetAttribute("AttackLength", $newAttack.ToString())
            
            # OnGearDownToo
            if ($EnableDownshift) {
                $gearCrack.SetAttribute("OnGearDownToo", "True")
            }
            
            if ($Verbose) {
                Write-Host "  GearCrack Volume: $oldGCVol -> $newGCVol" -ForegroundColor Green
                Write-Host "  GearCrack Amplitude: $oldAmp -> $newAmp" -ForegroundColor Green
                Write-Host "  GearCrack Attack: $oldAttack -> $newAttack ms" -ForegroundColor Green
                if ($EnableDownshift) {
                    Write-Host "  Downshift pops: AAN" -ForegroundColor Green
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
        
        $Success++
        if ($Verbose) {
            Write-Host "  OK" -ForegroundColor Green
        }
    }
    catch {
        $Failed++
        Write-Host "  FOUT: $_" -ForegroundColor Red
    }
}

# Samenvatting
Write-Host ""
Write-Host "========================================" -ForegroundColor Magenta
Write-Host " Samenvatting" -ForegroundColor Magenta
Write-Host "========================================" -ForegroundColor Magenta
Write-Host "Totaal verwerkt: $Processed" -ForegroundColor Cyan
Write-Host "Succesvol: $Success" -ForegroundColor Green
if ($Failed -gt 0) {
    Write-Host "Mislukt: $Failed" -ForegroundColor Red
}

if (-not $DryRun -and $Success -gt 0) {
    Write-Host ""
    Write-Host "Backups opgeslagen in: $BackupDir" -ForegroundColor Gray
    Write-Host ""
    Write-Host "Herstart FH6 om de wijzigingen te horen." -ForegroundColor Yellow
}
else {
    if ($DryRun) {
        Write-Host ""
        Write-Host "[DRY RUN] Geen bestanden zijn gewijzigd." -ForegroundColor Yellow
        Write-Host "Verwijder -DryRun om de wijzigingen toe te passen." -ForegroundColor Yellow
    }
}
Write-Host ""