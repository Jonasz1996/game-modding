# Windows & SMB

*[English](windows.md) · Nederlands*

## Docker Desktop (WSL 2)

ModLab draait in Docker. Op Windows is dat **Docker Desktop met WSL 2**. De Windows-1-regel biedt
`winget install -e --id Docker.DockerDesktop` aan; herstart als Windows dat vraagt, start Docker Desktop één keer,
wacht op "Engine running" en draai de 1-regel opnieuw.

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
