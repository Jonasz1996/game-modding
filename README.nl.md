> [!IMPORTANT]
> **Archief.** De ontwikkeling van ModLab is op 20-12-2026 verhuisd naar [jbogaert-labs/modlab](https://github.com/jbogaert-labs/modlab). Deze repo wordt niet meer bijgewerkt; issues en pull requests graag daar.

<p align="center">
  <img src="docs/assets/logo.svg" alt="ModLab" width="96">
</p>

<h1 align="center">ModLab</h1>

<p align="center">
  <b>Een modding-werkbank voor Forza Horizon 6 op je eigen pc: motorgeluid, handling, textures en modgezondheid, met automatische back-ups.</b><br>
  <a href="README.md">English</a> · Nederlands
</p>

<p align="center">
  <a href="https://github.com/jbogaert-labs/modlab/releases"><img src="https://img.shields.io/github/v/release/jbogaert-labs/modlab?include_prereleases" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/jbogaert-labs/modlab" alt="License"></a>
  <!-- Activated after the security test round:
  <a href="https://scorecard.dev/viewer/?uri=github.com/jbogaert-labs/modlab"><img src="https://api.scorecard.dev/projects/github.com/jbogaert-labs/modlab/badge" alt="OpenSSF Scorecard"></a>
  <a href="https://github.com/jbogaert-labs/modlab/actions/workflows/codeql.yml"><img src="https://github.com/jbogaert-labs/modlab/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="https://www.bestpractices.dev/projects/PROJECT_ID"><img src="https://www.bestpractices.dev/projects/PROJECT_ID/badge" alt="OpenSSF Best Practices"></a>
  -->
</p>

<p align="center">
  <a href="https://docs.jbogaert.be/modlab/"><b>📖 Documentatie</b></a> ·
  <a href="https://github.com/orgs/jbogaert-labs/discussions">💬 Vragen &amp; ideeën</a> ·
  <a href="https://github.com/sponsors/Jonasz1996">💖 Sponsor</a> ·
  <a href="https://buymeacoffee.com/jbogaertlabs">☕ Trakteer op een koffie</a>
</p>

<p align="center">
  <img src="docs/assets/screenshots/home.png" alt="ModLab-startpagina" width="900">
</p>

<details>
<summary>Meer screenshots</summary>

| | |
|---|---|
| ![Audio](docs/assets/screenshots/audio.png) | ![Motorgeluid-werkbank](docs/assets/screenshots/engine-sound-workbench.png) |
| ![Handling](docs/assets/screenshots/handling.png) | ![Modgezondheid](docs/assets/screenshots/mod-health.png) |

</details>

> [!WARNING]
> **Experimenteel.** Veel plugins zijn nog in een **vroeg stadium**: ze hebben in de app het label *Experimenteel*. ModLab schrijft in je gamebestanden, dus **maak eerst een back-up van je mods en saves** (ModLab heeft een back-uppagina). Niet verbonden aan of goedgekeurd door Microsoft, Xbox Game Studios of Playground Games.

## Belangrijkste functies

- **Motorgeluid**: geluid per auto, een motorgeluid-werkbank en automatische audiomods.
- **Handling en textures**: tuning-advies uit live telemetrie, grip en force feedback; auto-texturen bekijken, vervangen en opschalen.
- **Modgezondheid**: vindt kapotte of botsende bestanden en biedt een herstel aan waar dat kan.
- **Telemetrie**: live data uit de game terwijl je rijdt.
- **Back-ups** vóór elke wijziging, herstellen met één klik.
- **Optionele AI**-voorstellen via een lokale Ollama-server of een cloud-API (zie ook [Lokale AI](https://github.com/jbogaert-labs/lokale-ai)).
- Nederlandse en Engelse interface.

## Snel starten

**Linux** (Debian, Ubuntu, Proxmox LXC, … met of zonder Docker):
```bash
curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash
```

**Windows** (PowerShell, Docker Desktop):
```powershell
irm https://docs.jbogaert.be/modlab/install.ps1 | iex
```

Het script controleert je systeem, biedt aan Docker te installeren, maakt een `.env` met willekeurige geheimen en start ModLab.
Hetzelfde commando opnieuw draaien werkt het bij; je `.env` wordt nooit overschreven.
Open daarna de URL die het toont.

## Windows instellen

1. **Docker Desktop** (met WSL 2) is nodig. De Windows-1-regel biedt aan het met `winget` te installeren.
2. **Deel je mods-/gamemap via SMB** op de game-pc: rechtsklik op de map → *Eigenschappen* → *Delen* → *Geavanceerd delen* → *Deze map delen*, en geef toegang aan een aparte **lokale** gebruiker (niet je Microsoft-account).
3. In ModLab: *Forza Horizon 6 → FH6 Audio → 01 · Game-bron* → soort bron SMB, server `GAME-PC`, share `Mods` (`\\GAME-PC\Mods`) met die gebruiker. Alle FH6-tools gebruiken deze bron.
4. **Lokale AI op dezelfde pc werkt** (GPU via Docker Desktop/WSL), maar **niet tijdens het gamen**: de game en de AI delen hetzelfde videogeheugen en haperen allebei. De AI-pagina heeft een pauzeknop en een tip om de AI te pauzeren terwijl er een game draait.

## Vereisten

| | Minimum | Aanbevolen | Met lokale AI op dezelfde machine |
|---|---|---|---|
| CPU | 2 kernen (amd64 of arm64) | 4 kernen (audio-analyse) | 4–8 kernen |
| RAM | 512 MB (Windows: 4 GB voor Docker Desktop) | 2 GB (Windows: 8 GB) | 4–16 GB, hangt af van het model |
| Schijf | 5 GB | 20 GB | 20–50 GB |
| GPU | geen | geen | optioneel: NVIDIA met 8 GB VRAM |
| Software | Windows 10/11 met Docker Desktop (WSL 2), of Linux met Docker en Compose v2 | | |

Gemeten in rust na een verse installatie: ongeveer 170 MB RAM en 1,8 GB schijf. Details: [Installeren](https://docs.jbogaert.be/modlab/install.nl/).

## Andere manieren om te installeren

- **Docker Compose met de hand**: download [`compose.yaml`](compose.yaml) en [`.env.example`](.env.example) (bewaar als `.env` en vul de geheimen in), `docker compose up -d`. Zie [Installeren](https://docs.jbogaert.be/modlab/install.nl/).
- **Aparte server**: ModLab kan ook op een Linux-server of een ClusterForge-host draaien en je game-pc via SMB bereiken.

## Documentatie

[Installeren](https://docs.jbogaert.be/modlab/install.nl/) ·
[Windows & SMB](https://docs.jbogaert.be/modlab/windows.nl/) ·
[Audiomods](https://docs.jbogaert.be/modlab/audio.nl/) ·
[Back-ups](https://docs.jbogaert.be/modlab/backups.nl/) ·
[Bijwerken](https://docs.jbogaert.be/modlab/updating.nl/)

## Beveiliging

Een kwetsbaarheid gevonden? Open **geen** publiek issue. Meld het privé zoals beschreven in het [beveiligingsbeleid](https://github.com/jbogaert-labs/modlab/security/policy).

## Steun het project

ModLab is gratis. Heb je er iets aan, dan kun je [💖 me sponsoren op GitHub](https://github.com/sponsors/Jonasz1996) of [☕ me trakteren op een koffie](https://buymeacoffee.com/jbogaertlabs). Zo blijven de updates komen.

## Over dit project

Gebouwd door een sysadmin als homelab-hobby, ontwikkeld met hulp van AI (Claude) en dagelijks getest op een Proxmox-cluster met meerdere nodes.
De code is grotendeels "gevibe-codet" met Claude: ik ontwerp, test en draai het, de AI schrijft de meeste code. Bekijk het zoals elk jong project voor je het belangrijke data toevertrouwt.

## Licentie

[GNU AGPL-3.0](LICENSE). Je mag het gebruiken, aanpassen en delen; bied je een aangepaste versie aan als dienst, dan moet je je wijzigingen ook delen. Code van derden in `vendor/` houdt zijn eigen licentie.
