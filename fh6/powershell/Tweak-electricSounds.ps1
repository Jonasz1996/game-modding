# FH6 Electric Vehicle Sound Tweaker
# Maakt EV motorgeluiden prominenter en realistischer

param(
    [string]$SourceDir = "C:\Games\Forza Horizon 6\mediapc\Audio\EngineSynth",
    [switch]$DryRun = $false,
    [switch]$Verbose = $true
)

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host " FH6 EV Sound Tweaker" -ForegroundColor Cyan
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

# Vind alle EV bestanden (E_E0NM prefix = Electric)
$EVFiles = Get-ChildItem -Path $SourceDir -Filter "E_E0NM*.xml"

Write-Host "Gevonden: $($EVFiles.Count) EV geluidsbestanden" -ForegroundColor Cyan
Write-Host ""

if ($EVFiles.Count -eq 0) {
    Write-Host "Geen EV bestanden gevonden." -ForegroundColor Red
    exit 1
}

# Backup directory
$BackupDir = Join-Path $SourceDir "EV_Backups_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
if (-not $DryRun) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    Write-Host "Backup directory: $BackupDir" -ForegroundColor Gray
    Write-Host ""
}

# Verwerk elk bestand
$Processed = 0
$Success = 0

foreach ($file in $EVFiles) {
    $Processed++
    
    if ($Verbose) {
        Write-Host "[$Processed/$($EVFiles.Count)] $($file.Name)" -ForegroundColor White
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
        
        # === Channel MasterVolume verhogen ===
        $channel = $xml.EngineSynthParameters.Channel
        if ($channel) {
            $oldVolume = [double]$channel.MasterVolume
            $newVolume = [math]::Round($oldVolume * 1.5, 7)
            $channel.SetAttribute("MasterVolume", $newVolume.ToString())
            
            if ($Verbose) {
                Write-Host "  MasterVolume: $oldVolume -> $newVolume (+50%)" -ForegroundColor Cyan
            }
            $changed = $true
        }
        
        # === VolumeCurves aanpassen voor meer presence ===
        $volumeCurves = $xml.SelectNodes("//VolumeCurve")
        foreach ($curve in $volumeCurves) {
            $inputType = $curve.GetAttribute("InputType")
            
            if ($inputType -eq "Throttle") {
                $points = $curve.SelectNodes("Point")
                foreach ($point in $points) {
                    $key = [double]$point.GetAttribute("Key")
                    $value = [double]$point.GetAttribute("Value")
                    
                    # Verhoog volume bij lage throttle voor meer directheid
                    if ($key -lt 0.3) {
                        $newValue = [math]::Min($value * 1.3, 1.0)
                        $point.SetAttribute("Value", $newValue.ToString())
                        if ($Verbose -and $newValue -ne $value) {
                            Write-Host "  Throttle curve @ $key : $value -> $newValue" -ForegroundColor Green
                        }
                    }
                }
            }
            
            if ($inputType -eq "NormEngineRPM") {
                $points = $curve.SelectNodes("Point")
                foreach ($point in $points) {
                    $key = [double]$point.GetAttribute("Key")
                    $value = [double]$point.GetAttribute("Value")
                    
                    # Verhoog volume bij lage RPM voor meer whine karakter
                    if ($key -lt 0.4) {
                        $newValue = [math]::Min($value * 1.25, 1.2)
                        $point.SetAttribute("Value", $newValue.ToString())
                        if ($Verbose -and $newValue -ne $value) {
                            Write-Host "  NormEngineRPM curve @ $key : $value -> $newValue" -ForegroundColor Green
                        }
                    }
                }
            }
        }
        
        # === GearCrack minimaliseren (EV's hebben nauwelijks versnellingsbak geluid) ===
        $gearCrack = $xml.EngineSynthParameters.GearCrack
        if ($gearCrack) {
            $oldVolume = [double]$gearCrack.Volume
            $newVolume = [math]::Round($oldVolume * 0.3, 4)
            $gearCrack.SetAttribute("Volume", $newVolume.ToString())
            
            $oldAmp = [double]$gearCrack.AttackAmplitude
            $newAmp = [math]::Round($oldAmp * 0.4, 4)
            $gearCrack.SetAttribute("AttackAmplitude", $newAmp.ToString())
            
            if ($Verbose) {
                Write-Host "  GearCrack Volume: $oldVolume -> $newVolume (-70%)" -ForegroundColor Yellow
                Write-Host "  GearCrack Amplitude: $oldAmp -> $newAmp (-60%)" -ForegroundColor Yellow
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
        Write-Host "  FOUT: $_" -ForegroundColor Red
    }
}

# Samenvatting
Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host " Samenvatting" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Totaal verwerkt: $Processed" -ForegroundColor White
Write-Host "Succesvol: $Success" -ForegroundColor Green
Write-Host "Mislukt: $($Processed - $Success)" -ForegroundColor $(if ($Processed -eq $Success) { "Green" } else { "Red" })

if (-not $DryRun -and $Success -gt 0) {
    Write-Host ""
    Write-Host "Backups opgeslagen in: $BackupDir" -ForegroundColor Gray
    Write-Host ""
    Write-Host "Herstart FH6 om de wijzigingen te horen." -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Verwacht resultaat:" -ForegroundColor Cyan
    Write-Host "  - EV motorgeluiden zijn luider en prominenter" -ForegroundColor White
    Write-Host "  - Meer karakteristieke whine bij lage snelheden" -ForegroundColor White
    Write-Host "  - Directere respons bij acceleratie" -ForegroundColor White
    Write-Host "  - Subtielere shift geluiden (realistischer voor EV's)" -ForegroundColor White
}
else {
    if ($DryRun) {
        Write-Host ""
        Write-Host "[DRY RUN] Geen bestanden zijn gewijzigd." -ForegroundColor Yellow
        Write-Host "Verwijder -DryRun parameter om wijzigingen toe te passen." -ForegroundColor Yellow
    }
}
Write-Host ""