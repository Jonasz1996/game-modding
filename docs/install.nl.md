# ModLab installeren

*[English](install.md) · Nederlands*

## In één regel

**Linux** (amd64/arm64):

```bash
curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash
```

**Windows** (PowerShell, als je gewone gebruiker):

```powershell
irm https://docs.jbogaert.be/modlab/install.ps1 | iex
```

Hetzelfde commando opnieuw draaien = **bijwerken**. De installer overschrijft nooit een bestaande `.env` (je
geheimen) of de map `data` (banken, opnames, instellingen).

## Minimale vereisten

Gemeten op een verse installatie (Debian 13, in rust na het inrichten): ongeveer **170 MB RAM** en **1,8 GB schijf**.
Het minimum is dat plus marge; de aanbevolen waarden zijn comfortabel met echte data en zware audio-analyses.

**Zonder optionele onderdelen** — ModLab zelf: alle FH6- en ReShade-tools, audio-analyse en bouwen; AI uit of via
een cloud-API. Dit is wat de 1-regel-installers opzetten en controleren.

| | Minimum | Aanbevolen |
|---|---|---|
| CPU | 2 kernen, 64-bit (amd64 of arm64) | 4 kernen |
| RAM, Linux | 512 MB | 2 GB (audio-analyse) |
| RAM, Windows (Docker Desktop + WSL 2) | 4 GB | 8 GB |
| Vrije schijfruimte | 5 GB | 20 GB (opnames, banken, back-ups) |
| Software, Linux | Docker Engine met Compose v2 | nieuwste Docker Engine |
| Software, Windows | Windows 10 22H2 of 11 (64-bit), Docker Desktop met WSL 2 | Windows 11, nieuwste Docker Desktop |

**Met alles** — het bovenstaande plus lokale AI op dezelfde machine (Ollama en de AI-worker voor texturen opschalen
en opnames opschonen). De AI-waarden hangen af van het model en zijn schattingen, geen metingen.

| | Minimum | Aanbevolen |
|---|---|---|
| CPU | 4 kernen | 8 kernen |
| RAM, Linux | 4 GB (klein model, bv. qwen3:0.6b ≈ 0,5 GB) | 16 GB (8B-model ≈ 5-6 GB) |
| RAM, Windows (Docker Desktop + WSL 2) | 8 GB | 16 GB of meer |
| GPU | geen (AI op de CPU, traag) | NVIDIA met 8 GB VRAM (niet tegelijk door een game gebruikt) |
| Vrije schijfruimte | 20 GB (modellen, worker-image) | 50 GB |

ModLab uit broncode bouwen (`docker compose up -d --build`) vraagt tijdelijk ongeveer 2 GB vrij RAM; de
1-regel-installers halen in plaats daarvan een kant-en-klare image op. Onder het minimum van de eerste tabel stoppen
de installers; onder de aanbevolen waarde waarschuwen ze.

## Wat de Linux-installer doet

1. Controleert CPU (amd64/arm64), RAM en vrije schijfruimte (installatiemap en `/var/lib/docker`).
2. Ontbreekt Docker, dan vraagt hij (in je terminal) of hij het mag installeren met het officiële script van
   get.docker.com. `NONINTERACTIVE=1` slaat de vraag over en installeert meteen.
3. Controleert of Docker draait en of Compose v2 (`docker compose`) er is.
4. Haalt `compose.yaml` uit `jbogaert-labs/modlab` (branch `main`) naar `/opt/modlab`.
5. Maakt `/opt/modlab/.env` met willekeurige geheimen (`chmod 600`), alleen als die nog niet bestaat.
6. Draait `docker compose pull` en `docker compose up -d` en toont de URL en deze documentatie.

Opties: `MODLAB_DIR` (installatiemap), `MODLAB_PORT` (webpoort voor een nieuwe `.env`), `MODLAB_BRANCH`,
`NONINTERACTIVE=1`. Voorbeeld: `curl -fsSL https://docs.jbogaert.be/modlab/install.sh | MODLAB_PORT=8080 bash`.

## Wat de Windows-installer doet

1. Controleert RAM en vrije schijfruimte.
2. Ontbreekt Docker Desktop, dan biedt hij `winget install -e --id Docker.DockerDesktop` aan. Daarna: herstarten als
   Windows dat vraagt, Docker Desktop één keer starten, wachten op "Engine running", een nieuw PowerShell-venster
   openen en de 1-regel opnieuw draaien.
3. Stopt met een duidelijke melding als Docker wel geïnstalleerd is maar niet draait.
4. Installeert in `%USERPROFILE%\modlab`: `compose.yaml` en een `.env` met geheimen uit `RandomNumberGenerator`
   (alleen leesbaar voor jouw gebruiker).
5. Draait `docker compose pull` en `up -d` en opent ModLab in je browser.

## Windows: de gamemap delen via SMB

ModLab leest en schrijft de gamebestanden via een SMB-share op de game-pc. Dat werkt zowel als ModLab op de game-pc
zelf draait als op een andere machine.

1. **Maak een eigen lokale gebruiker** voor ModLab: Instellingen → Accounts → Andere gebruikers → *Account toevoegen*
   → "Ik beschik niet over de aanmeldingsgegevens van deze persoon" → *Een gebruiker zonder Microsoft-account
   toevoegen*. Bijvoorbeeld `modlab`, met een sterk wachtwoord.
2. Rechtsklik op de map waarin je game staat (bijvoorbeeld `D:\Games`) → **Eigenschappen** → tab **Delen** →
   **Geavanceerd delen…**
3. Vink **Deze map delen** aan, sharenaam `Mods`.
4. **Machtigingen** → *Iedereen* verwijderen → **Toevoegen…** → `modlab` → **Wijzigen** en **Lezen** aanvinken → OK.
5. Tab **Beveiliging** → **Bewerken…** → **Toevoegen…** → `modlab` → **Wijzigen** toestaan → OK.
6. Je share is nu `\\GAME-PC\Mods`, waarbij `GAME-PC` de computernaam is (Instellingen → Systeem → Info) of het
   IP-adres. Draait ModLab op een andere machine, sta dan *Bestands- en printerdeling* toe in de Windows-firewall
   voor je privénetwerk.

## De share toevoegen in ModLab

Open ModLab → **Forza Horizon 6** → **FH6 Audio** → **01 · Game-bron**:

- Soort bron: **SMB (Windows-share)**
- Server: `GAME-PC`
- Share: `Mods`
- Gebruiker / wachtwoord: de lokale gebruiker uit stap 1
- Game-map op de share: bv. `Forza Horizon 6` (de map met `media` en `mediapc`)

Klik **Test verbinding** en daarna **Opslaan**. Alle FH6-tools gebruiken deze bron en maken een back-up op de game-pc
voordat ze iets schrijven.

## FH6-telemetrie

In FH6: Settings → HUD and Gameplay → Data Out = On, IP = de machine waar ModLab draait, poort 5685 (UDP).

## Lokale AI (optioneel)

De AI-assistent kan Ollama op je eigen Windows-pc gebruiken, met de GPU via WSL. ModLab vindt Ollama op dezelfde
machine via `http://host.docker.internal:11434` (in `.env` als `MODLAB_OLLAMA_URL`, ook aan te passen op de AI-pagina).

Liever **niet tijdens het gamen**: de game en de AI delen hetzelfde VRAM, waardoor de game hapert of crasht en de AI
traag wordt. Klik op de AI-pagina op **⏸ AI pauzeren (gamen)** voor je een game start; AI-taken wachten dan in de
wachtrij tot je hervat. Een cloud-API (Anthropic of OpenAI-compatibel) heeft geen GPU nodig.

## Bestanden

| Pad | Wat |
|---|---|
| `/opt/modlab/compose.yaml` of `%USERPROFILE%\modlab\compose.yaml` | wordt bij elke run van de installer bijgewerkt |
| `.env` | je instellingen en geheimen; één keer aangemaakt, nooit overschreven |
| `data/` | alle ModLab-data; maak er samen met `.env` een back-up van |

ModLab heeft zelf geen login. Zet poort 8000 niet rechtstreeks open naar internet: zet er een reverse proxy met
authenticatie voor.
