# ModLab - one-line install / update for Windows (PowerShell 5.1 or 7)
#   irm https://docs.jbogaert.be/modlab/install.ps1 | iex
# Running the same command again updates ModLab: the existing .env (your secrets) is never overwritten.
#
# Options (environment variables, set before running):
#   $env:NONINTERACTIVE = '1'      never ask; install Docker Desktop automatically if it is missing
#   $env:MODLAB_DIR = 'D:\modlab'  install folder (default %USERPROFILE%\modlab)
#   $env:MODLAB_PORT = '8000'      web port (only used when .env is created)
#   $env:MODLAB_BRANCH = 'main'    branch of jbogaert-labs/modlab to take compose.yaml from
#   $env:MODLAB_COMPOSE_URL = ...  take compose.yaml from another URL (testing)
#
# Everything runs inside one script block, so an error never closes your PowerShell window.

& {
    $ErrorActionPreference = 'Stop'
    Set-StrictMode -Version 2.0
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $Repo    = 'modlab'
    $Org     = 'jbogaert-labs'
    $Branch  = if ($env:MODLAB_BRANCH) { $env:MODLAB_BRANCH } else { 'main' }
    $Dir     = if ($env:MODLAB_DIR) { $env:MODLAB_DIR } else { Join-Path $env:USERPROFILE $Repo }
    $Port    = if ($env:MODLAB_PORT) { $env:MODLAB_PORT } else { '8000' }
    $DocsUrl = "https://docs.jbogaert.be/$Repo/"
    $ComposeUrl = if ($env:MODLAB_COMPOSE_URL) { $env:MODLAB_COMPOSE_URL } else { "https://raw.githubusercontent.com/$Org/$Repo/$Branch/compose.yaml" }
    $NonInteractive = ($env:NONINTERACTIVE -eq '1')

    # Requirements "without optional parts" (same values as the first table in README.md and docs/install.md).
    # ModLab itself needs ~170 MB RAM; Windows needs more because Docker Desktop runs a WSL 2 virtual machine.
    # Local AI on the same PC: see "With everything" (8 GB minimum, 16 GB recommended).
    $MinCpus = 2;     $RecCpus = 4
    $MinRamGB = 4;    $RecRamGB = 8
    $MinDiskGB = 5;   $RecDiskGB = 20

    function Info($m) { Write-Host "==> $m" -ForegroundColor Cyan }
    function Ok($m)   { Write-Host " v  $m" -ForegroundColor Green }
    function Warn($m) { Write-Host " !  $m" -ForegroundColor Yellow }
    function Fail($m) { throw $m }
    function AskYes($q) {
        if ($NonInteractive) { return $true }
        $a = Read-Host "$q [Y/n]"
        return ($a -eq '' -or $a -match '^(y|yes|j|ja)$')
    }
    # run a native command without PowerShell turning its stderr into errors; returns the exit code
    function Native([scriptblock]$cmd) {
        $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        try { & $cmd *> $null; return $LASTEXITCODE } catch { return 1 } finally { $ErrorActionPreference = $old }
    }
    function RandomBytes([int]$n) {
        $b = New-Object byte[] $n
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($b) } finally { $rng.Dispose() }
        return ,$b
    }
    function FernetKey { [Convert]::ToBase64String((RandomBytes 32)).Replace('+', '-').Replace('/', '_') }
    function RandomHex([int]$n) { -join ((RandomBytes $n) | ForEach-Object { $_.ToString('x2') }) }

    try {
        Write-Host "ModLab installer  ($DocsUrl)" -ForegroundColor White

        # 1. CPU
        $arch = $env:PROCESSOR_ARCHITECTURE
        if ($arch -ne 'AMD64' -and $arch -ne 'ARM64') { Fail "CPU architecture $arch is not supported (64-bit x86 or ARM needed)." }
        $cpus = [Environment]::ProcessorCount
        if ($cpus -lt $MinCpus) { Fail "$cpus CPU core(s); ModLab needs at least $MinCpus." }
        if ($cpus -lt $RecCpus) { Warn "$cpus CPU cores; $RecCpus or more recommended." }
        Ok "CPU: $arch, $cpus cores"

        # 2. RAM (reported total is a bit below the nominal size, so allow 10% margin)
        $ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
        if ($ramGB -lt ($MinRamGB * 0.9)) { Fail "$ramGB GB RAM; ModLab with Docker Desktop needs at least $MinRamGB GB." }
        if ($ramGB -lt ($RecRamGB * 0.9)) { Warn "$ramGB GB RAM; $RecRamGB GB recommended (local AI on this PC: 16 GB)." }
        Ok "RAM: $ramGB GB"

        # 3. Free disk space on the drive of the install folder
        $drive = (Split-Path -Qualifier ([IO.Path]::GetFullPath($Dir))).TrimEnd(':')
        $freeGB = [math]::Floor((Get-PSDrive -Name $drive -PSProvider FileSystem).Free / 1GB)
        if ($freeGB -lt $MinDiskGB) { Fail "Drive ${drive}: $freeGB GB free; at least $MinDiskGB GB needed." }
        if ($freeGB -lt $RecDiskGB) { Warn "Drive ${drive}: $freeGB GB free; $RecDiskGB GB recommended." }
        Ok "Disk ${drive}: $freeGB GB free"

        # 4. Docker Desktop
        if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
            Warn 'Docker Desktop is not installed (it needs WSL 2; the installer sets that up).'
            if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
                Fail 'winget is missing. Install Docker Desktop from https://www.docker.com/products/docker-desktop/ and run this command again.'
            }
            if (AskYes 'Install Docker Desktop now with winget?') {
                Info 'Installing Docker Desktop (winget install -e --id Docker.DockerDesktop)...'
                $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
                winget install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements
                $ErrorActionPreference = $old
                Write-Host ''
                Warn 'Docker Desktop is installed. Restart Windows if it asks, start Docker Desktop once and wait until it says "Engine running".'
                Warn 'Then open a NEW PowerShell window and run the same command again:'
                Write-Host "    irm $($DocsUrl)install.ps1 | iex"
                return
            }
            Fail 'Docker Desktop is needed. Install it and run this command again.'
        }
        if ((Native { docker info }) -ne 0) {
            Fail 'Docker is installed but not running. Start Docker Desktop, wait until it says "Engine running", then run this command again.'
        }
        Ok 'Docker is running'

        # 5. Compose v2
        if ((Native { docker compose version }) -ne 0) {
            Fail "Docker Compose v2 ('docker compose') is missing. Update Docker Desktop and run this command again."
        }
        Ok 'Docker Compose v2'

        # 6. compose.yaml
        Info "Getting compose.yaml from $Org/$Repo ($Branch) into $Dir"
        New-Item -ItemType Directory -Force -Path (Join-Path $Dir 'data') | Out-Null
        $composeFile = Join-Path $Dir 'compose.yaml'
        $yaml = (Invoke-WebRequest -UseBasicParsing -Uri $ComposeUrl).Content
        if ($yaml -is [byte[]]) { $yaml = [Text.Encoding]::UTF8.GetString($yaml) }
        if ($yaml -notmatch '(?m)^services:') { Fail "Downloaded compose.yaml is not valid ($ComposeUrl)." }
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [IO.File]::WriteAllText($composeFile, $yaml, $utf8)

        # 7. .env with random secrets - never overwrite an existing one
        $envFile = Join-Path $Dir '.env'
        if (Test-Path $envFile) {
            Ok 'Existing .env kept (update)'
        } else {
            Info 'Creating .env with random secrets'
            $lines = @(
                "# ModLab settings - created by install.ps1 on $((Get-Date).ToUniversalTime().ToString('yyyy-MM-dd')). Keep this file private.",
                "MODLAB_PORT=$Port",
                'MODLAB_TAG=latest',
                '# encrypts stored API keys; keep it with your backups of the data folder',
                "MODLAB_SECRET_KEY=$(FernetKey)",
                '# shared secret between ModLab and the optional AI worker (use the same value as AI_WORKER_TOKEN there)',
                "MODLAB_AI_WORKER_TOKEN=$(RandomHex 32)",
                '# optional',
                'FREESOUND_API_KEY=',
                'MODLAB_OLLAMA_URL=http://host.docker.internal:11434',
                'MODLAB_AI_WORKER_URL=',
                'TZ=Europe/Brussels'
            )
            [IO.File]::WriteAllText($envFile, (($lines -join "`n") + "`n"), $utf8)
            # only the current user may read it (like chmod 600)
            if (Get-Command icacls.exe -ErrorAction SilentlyContinue) {
                Native { icacls.exe $envFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" } | Out-Null
            }
            Ok '.env created (readable by you only)'
        }

        # 8. Pull and start
        Info 'Pulling the image and starting ModLab'
        Push-Location $Dir
        try {
            $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
            docker compose pull
            if ($LASTEXITCODE -ne 0) { $ErrorActionPreference = $old; Fail 'docker compose pull failed (see above).' }
            docker compose up -d
            if ($LASTEXITCODE -ne 0) { $ErrorActionPreference = $old; Fail 'docker compose up failed (see above).' }
            $ErrorActionPreference = $old
        } finally { Pop-Location }

        $portNow = $Port
        $m = Select-String -Path $envFile -Pattern '^MODLAB_PORT=(\d+)' | Select-Object -Last 1
        if ($m) { $portNow = $m.Matches[0].Groups[1].Value }
        $url = "http://localhost:$portNow/"
        Write-Host ''
        Ok 'ModLab is running.'
        Write-Host "   Open:   $url"
        Write-Host "   Docs:   $DocsUrl"
        Write-Host "   Folder: $Dir  (update: run the same command again)"
        Write-Host '   Next:   share your game folder over SMB and add it in ModLab (see the docs).'
        Write-Host '   Tip:    local AI and the game share the same VRAM - pause the AI in ModLab while you play.'
        if (-not $NonInteractive) { Start-Process $url }
    } catch {
        Write-Host ''
        Write-Host " x  $($_.Exception.Message)" -ForegroundColor Red
        Write-Host "    Help: $DocsUrl" -ForegroundColor Red
    }
}
