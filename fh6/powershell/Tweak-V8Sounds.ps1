# ============================================================================
# FH6 V8 Engine Sound Bulk Tweaker
# Past alle V8 motor geluiden aan per categorie
# ============================================================================

param(
    [string]$SourceDir = "C:\Games\Forza Horizon 6\mediapc\Audio\EngineSynth",
    [switch]$DryRun = $false,
    [switch]$Verbose = $true
)

# ===== CATEGORIE TWEAKS =====
$Tweaks = @{
    "Hypercar" = @{
        MasterVolumeMult = 1.25
        GearCrackVolumeMult = 1.55
        GearCrackAmpMult = 1.40
        AttackLengthMult = 0.70
        EnableDownshift = $true
        Description = "Hypercar V8 - agressief, McLaren/Ferrari F80 niveau"
    }
    "Supercar" = @{
        MasterVolumeMult = 1.20
        GearCrackVolumeMult = 1.45
        GearCrackAmpMult = 1.35
        AttackLengthMult = 0.75
        EnableDownshift = $true
        Description = "Supercar V8 - krachtig, Corvette Z06 / AMG GT"
    }
    "Race" = @{
        MasterVolumeMult = 1.30
        GearCrackVolumeMult = 1.60
        GearCrackAmpMult = 1.50
        AttackLengthMult = 0.65
        EnableDownshift = $true
        Description = "Race V8 - hardste pops, sequentieel gevoel"
    }
    "Muscle" = @{
        MasterVolumeMult = 1.25
        GearCrackVolumeMult = 1.50
        GearCrackAmpMult = 1.40
        AttackLengthMult = 0.72
        EnableDownshift = $true
        Description = "American Muscle - V8 rumble met scherpe shifts"
    }
    "HotRod" = @{
        MasterVolumeMult = 1.30
        GearCrackVolumeMult = 1.55
        GearCrackAmpMult = 1.45
        AttackLengthMult = 0.70
        EnableDownshift = $true
        Description = "Hot Rod - rauw, agressief, old school"
    }
    "Sport" = @{
        MasterVolumeMult = 1.15
        GearCrackVolumeMult = 1.35
        GearCrackAmpMult = 1.25
        AttackLengthMult = 0.80
        EnableDownshift = $true
        Description = "Sport V8 - gebalanceerd, BMW M / Mercedes AMG"
    }
    "Street" = @{
        MasterVolumeMult = 1.10
        GearCrackVolumeMult = 1.20
        GearCrackAmpMult = 1.15
        AttackLengthMult = 0.88
        EnableDownshift = $false
        Description = "Street V8 - subtiel, dagelijks rijdbaar"
    }
    "Truck" = @{
        MasterVolumeMult = 1.12
        GearCrackVolumeMult = 1.25
        GearCrackAmpMult = 1.18
        AttackLengthMult = 0.85
        EnableDownshift = $false
        Description = "Truck V8 - diep, zwaar karakter"
    }
    "Buggy" = @{
        MasterVolumeMult = 1.15
        GearCrackVolumeMult = 1.30
        GearCrackAmpMult = 1.25
        AttackLengthMult = 0.78
        EnableDownshift = $true
        Description = "Buggy V8 - off-road, mechanisch"
    }
    "SUV" = @{
        MasterVolumeMult = 1.10
        GearCrackVolumeMult = 1.20
        GearCrackAmpMult = 1.12
        AttackLengthMult = 0.88
        EnableDownshift = $false
        Description = "SUV V8 - comfort met presence"
    }
    "Saloon" = @{
        MasterVolumeMult = 1.08
        GearCrackVolumeMult = 1.15
        GearCrackAmpMult = 1.10
        AttackLengthMult = 0.90
        EnableDownshift = $false
        Description = "Saloon V8 - verfijnd, Mercedes/Audi"
    }
    "Van" = @{
        MasterVolumeMult = 1.05
        GearCrackVolumeMult = 1.10
        GearCrackAmpMult = 1.05
        AttackLengthMult = 0.92
        EnableDownshift = $false
        Description = "Van V8 - mild, werkpaard"
    }
}

# ===== FUNCTIES =====

function Get-V8Category {
    param([string]$FileName)
    # Volgorde belangrijk: specifiekere eerst
    if ($FileName -match "Hypercar") { return "Hypercar" }
    if ($FileName -match "Supercar") { return "Supercar" }
    if ($FileName -match "Race") { return "Race" }
    if ($FileName -match "HotRod") { return "HotRod" }
    if ($FileName -match "Muscle") { return "Muscle" }
    if ($FileName -match "Truck") { return "Truck" }
    if ($FileName -match "Buggy") { return "Buggy" }
    if ($FileName -match "SUV") { return "SUV" }
    if ($FileName -match "Saloon") { return "Saloon" }
    if ($FileName -match "Van") { return "Van" }
    if ($FileName -match "Sport") { return "Sport" }
    if ($FileName -match "Street") { return "Street" }
    return "Unknown"
}

function Update-V8Sound {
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
                Write-Host "  GearCrack Vol: $oldGCVol -> $newGCVol | Amp: $oldAmp -> $newAmp | Attack: $oldAttack -> $newAttack ms" -ForegroundColor Green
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
Write-Host " FH6 V8 Engine Sound Bulk Tweaker" -ForegroundColor Magenta
Write-Host " 263 bestanden | 12 categorieen" -ForegroundColor Magenta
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

# Vind alle V8 XML bestanden (exclusief backups)
$V8Files = Get-ChildItem -Path $SourceDir -Filter "G_V8*.xml" |
    Where-Object { $_.Name -notmatch "\.vortex_backup$" -and $_.Name -notmatch "\.backup$" }

Write-Host "Gevonden: $($V8Files.Count) V8 geluidsbestanden" -ForegroundColor Cyan
Write-Host ""

if ($V8Files.Count -eq 0) {
    Write-Host "Geen V8 bestanden gevonden. Controleer het pad." -ForegroundColor Red
    exit 1
}

# Groepeer per categorie
$Categories = @{}
$UnknownFiles = @()
foreach ($file in $V8Files) {
    $cat = Get-V8Category $file.Name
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
    $volPct = [math]::Round(($tweak.MasterVolumeMult - 1) * 100)
    Write-Host "  $cat ($count bestanden): +$volPct% volume" -ForegroundColor White
}
if ($UnknownFiles.Count -gt 0) {
    Write-Host "  Onbekend ($($UnknownFiles.Count) bestanden): OVERGESLAGEN" -ForegroundColor DarkGray
}
Write-Host ""

# Backup directory
$BackupDir = Join-Path $SourceDir "V8_Backups_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
if (-not $DryRun) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    Write-Host "Backup directory: $BackupDir" -ForegroundColor Gray
    Write-Host ""
}

# ===== VERWERK PER CATEGORIE =====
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

        # Backup
        if (-not $DryRun) {
            $backupPath = Join-Path $BackupDir $file.Name
            Copy-Item $file.FullName $backupPath -Force
        }

        # Tweaks toepassen
        $success = Update-V8Sound -FilePath $file.FullName -TweakParams $tweak

        if ($success) {
            $TotalSuccess++
            if ($Verbose) {
                Write-Host "    OK" -ForegroundColor Green
            }
        } else {
            $TotalFailed++
            Write-Host "    MISLUKT" -ForegroundColor Red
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
if ($UnknownFiles.Count -gt 0) {
    Write-Host "Overgeslagen (onbekende categorie): $($UnknownFiles.Count)" -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "Per categorie:" -ForegroundColor Yellow
foreach ($cat in ($Categories.Keys | Sort-Object)) {
    $count = $Categories[$cat].Count
    $tweak = $Tweaks[$cat]
    $volPct = [math]::Round(($tweak.MasterVolumeMult - 1) * 100)
    $gcMult = $tweak.GearCrackVolumeMult
    $atkPct = [math]::Round((1 - $tweak.AttackLengthMult) * 100)
    $ds = if ($tweak.EnableDownshift) { "downshift ON" } else { "downshift OFF" }
    Write-Host "  $cat ($count): +$volPct% vol | gearcrack x$gcMult | attack -${atkPct}% | $ds" -ForegroundColor White
}

if (-not $DryRun -and $TotalSuccess -gt 0) {
    Write-Host ""
    Write-Host "Backups opgeslagen in: $BackupDir" -ForegroundColor Gray
    Write-Host ""
    Write-Host "Herstart FH6 om de wijzigingen te horen." -ForegroundColor Yellow
    Write-Host ""
    Write-Host "TIP: Test met een V8 auto in elke categorie:" -ForegroundColor Cyan
    Write-Host "  Muscle:  Dodge Charger R/T, Mustang GT, Camaro SS" -ForegroundColor Cyan
    Write-Host "  Super:   Corvette Z06, Mercedes AMG GT" -ForegroundColor Cyan
    Write-Host "  Race:    Corvette C8.R, Ford GT race" -ForegroundColor Cyan
    Write-Host "  HotRod:  Ford Deberti F-150, PLY_Barracuda" -ForegroundColor Cyan
    Write-Host "  Street:  VW Golf R, Mercedes C63 AMG" -ForegroundColor Cyan
}
else {
    if ($DryRun) {
        Write-Host ""
        Write-Host "[DRY RUN] Geen bestanden zijn gewijzigd." -ForegroundColor Yellow
        Write-Host "Verwijder -DryRun om de wijzigingen toe te passen." -ForegroundColor Yellow
    }
}
Write-Host ""