# ModLab

*[English](README.md) · Nederlands*

Universele webinterface voor modding-tools. Draait in Docker, achter Nginx Proxy Manager met Authentik als login.

## Installeren in één regel

Linux: `curl -fsSL https://docs.jbogaert.be/modlab/install.sh | bash` · Windows (PowerShell):
`irm https://docs.jbogaert.be/modlab/install.ps1 | iex`. Vereisten, SMB-share en lokale AI:
[docs/install.nl.md](docs/install.nl.md).

## Vereisten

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

## Wat het doet

ModLab bundelt een reeks modding-tools achter één webpagina. Op de startpagina staan twee kaarten: **Forza Horizon 6
modding tool** (`ui/fh6.html`, alle FH6-tools hieronder) en **ReShade**. De pagina's zijn NL/EN (`ui/i18n.js`).


- **FH6 Engine Audio** (`plugins/fh6_audio.py`, `plugins/audio_workbench.py`, `plugins/fh6_cars.py`):
  eigen motorgeluid maken voor Forza Horizon 6. Opname kiezen (eigen wav, Freesound of YouTube), toerentalcurve
  analyseren, Idle/Acc/Dec-stukken knippen, loops en granules bouwen, MS-ADPCM-zip + EngineSynth-xml maken,
  vergelijken met het origineel en (met back-up) in de game-map zetten inclusief `zipmanifest.user.xml`.
  Onder de motorkap draait de CLI-tool `vendor/fh6synth`. "Dec luider (dB)" in stap 04 (standaard +6) zet gas los
  luider dan de in-game maatstaf (Dec ~3 dB onder Acc), omdat Dec in-game anders nauwelijks hoorbaar was; 0 = maatstaf.
  Een bestaande build kan dat ook via "Herbouwen met nieuwe instellingen" (Dec-niveau dB).
- **FH6 Opname zoeken** (`plugins/fh6_recsearch.py`, stap 03 van FH6 Audio): zoektermen per rol (Acc/Idle/Dec)
  met het model van de auto (standaard met "stock"), een voor-score op titel, kanaal en duur met badges (onboard,
  muziek, praten, aftermarket-uitlaat, Doppler), de kaart "Aanbevolen voor deze auto" (startlijst
  `plugins/fh6_recsearch_known.json` met beoordeelde video's, alleen metadata, plus de opnames uit eerdere builds) met
  instelbare voorkeurskanalen, en na het downloaden een score per rol met het beste stuk als voorstel.
  Knop "rustig optrekken 1000–3500 rpm" (uitgelicht bij turbo's: volgas-opnames zijn daar vaak pas vanaf ~3700 rpm
  bruikbaar): zoekt ook "POV drive", score "Acc laag" na download, en zo'n stuk gaat met het vinkje "als extra stuk
  voor laag toerental" als extra Acc-stuk mee in de build (naast het volgas-stuk uit een andere opname).
  Modelnaam en fabriekswaarde (pk) worden per auto bewaard (standaard uit de startlijst, anders afgeleid uit de
  autocode; de game-database is versleuteld en wordt niet gelezen). Tuning kost punten in de voor-score: stage 1-3,
  remap, E85 en een vermogen in de titel boven de fabriekswaarde −20, een andere uitlaat (ook een kanaal van een
  uitlaatmerk als Armytrix of Akrapovic) −30; het vinkje "ook aftermarket" haalt die strafpunten weg.
  Een build bewaart per ruwe opname het geknipte stuk per rol (tijd en toerental); "Aanbevolen" toont dat later samen
  met de bruikbare cycli uit het buildlog (bij oudere builds alleen toerental en bruikbare cycli).
  De score na download draait als achtergrondtaak met voortgangsbalk (`POST /api/recsearch/score` met `async`,
  daarna `GET /api/recsearch/score/status`); bij opnames vanaf 90 s komt eerst een voorlopige score op een kwart van
  de meetpunten (~1/5 van de rekentijd), daarna de volledige. Stap 04 toont hoe ver de RPM-curve is
  (`/api/audio/rpm-curve/progress`). "Toepassen en knippen" zet het voorstel per rol in de editors en knipt het meteen.
  Kiest de score een ander stuk dan in de editor staat, dan biedt elk rolpaneel "Gebruik het stuk van de score" aan.
  Lange opnames (tot 30 min): de RPM-curve loopt op de achtergrond (`GET /api/audio/rpm-curve?bg=1` geeft 202 met
  voortgang tot de curve klaar is), zonder lang open verzoek dat een proxy kan afbreken. Zware analyses delen een
  geheugenbudget (`MODLAB_ANALYSIS_MB`, standaard 2000; ~1 MB per seconde audio): daarboven wachten ze op volgorde.
  De autolijst toont de aanzuiging van de auto: zegt de auto-xml turbo of compressor, dan beslist de bank van de auto
  welke (bv. Supra RZ: xml compressor, bank biturbo); werkt ook op een oude scan zonder opnieuw te scannen.
  Test: `python tests/test_fh6_recsearch.py` en `python tests/test_ui_recsearch.py`.
- **FH6 Handling** (`plugins/fh6_handling.py`): live telemetrie via de officiële Data Out (UDP) met
  tuning-advies, editor voor grip/stuurgevoel per ondergrond (`NatalSurfaceTypes.xml`) en force feedback per
  stuur, en "Inpakken en installeren" van een automap naar `mediapc/Cars` (zoals FTS Zipper). Versleutelde
  game-bestanden (o.a. `gamedbRC.slt`) worden bewust niet ontsleuteld. Test: `python tests/test_fh6_handling.py`.
  Schrijven naar de game maakt eerst een back-up op de game-pc (zelfde map en manifest als "Back-up alles"), toont
  vooraf een diff t.o.v. wat de game nu gebruikt en weigert als `forzahorizon6.exe` draait. Tab **Per auto**
  (`plugins/fh6_handling_overview.py`): welke auto's een eigen car-zip of motor-xml in `mediapc` hebben, plus de
  globale overrides. Tab **Tuning-blad** (`plugins/fh6_tuning.py`): per auto advieswaarden voor het tuningmenu van de
  game uit de telemetrie (banden, uitlijning, ARB, veren, demping, aero, remmen, diff, eindoverbrenging), met reden,
  eigen waarden en export als CSV/JSON/afdrukbare pagina; raakt geen game-bestanden. De echte rij-eigenschappen per
  auto staan in de versleutelde `gamedbRC.slt` en zijn dus niet als bestand te bewerken.
  Test: `python tests/test_fh6_handling_game.py`.
- **FH6 Geluid per auto** (`plugins/fh6_sounds.py`, `ui/fh6-sounds.html`): tabel van alle auto's met hun huidige
  Engine/Exhaust/Intake (per level), Backfire, TurboBOV, GearCrack en Limiter uit de ModularCar-xml. "Uniek toewijzen"
  geeft elke auto een eigen combinatie binnen hetzelfde motortype (afgeleid uit de naam, bv. `G_V8TTM_…` → V8), met
  vaste seed zodat het herhaalbaar is; per auto met de hand aan te passen (wordt dan "vast"). Pool = namen uit alle
  auto-xml's (game, `data/uploads`, `data/cars`) die echt als EngineSynth in de game staan. Toepassen schrijft alleen
  gewijzigde xml's naar `mediapc/Audio/ModularCars`, met back-up op de server (terug te zetten via de lijst) en een
  `.bak` naast het bestand; alleen attribuutwaarden veranderen (provenance-comments blijven). CSV export/import om na
  een game-update opnieuw toe te passen. Test: `python tests/test_fh6_sounds.py`.
- **FH6 Back-up alles** (`plugins/fh6_backup.py`, `ui/fh6-backup.html`): volledige kopie van
  `mediapc/Audio/EngineSynth`, `mediapc/Audio/ModularCars` en `zipmanifest.user.xml` (optioneel ook de car-zips in
  `media/Cars`, ±17 GB) met sha256-manifest, standaard op de game-pc zelf in `<ouder van de game-map>/ModLab-backups/<stempel>/`.
  Herstel maakt eerst automatisch een back-up van de huidige staat en zet alleen gewijzigde bestanden terug.
  Weigert als `forzahorizon6.exe` in gebruik is (SMB). Test: `python tests/test_fh6_backup.py`.
- **FH6 Game-instellingen** (`plugins/fh6_settings.py`, `ui/fh6-settings.html`): het grafische menu en verborgen
  waarden (FOV per camera, spiegels, cubemaps) uit `Users/<gebruiker>/AppData/Local/ForzaHorizon6/LocalStorage_Shared/
  ForzaUserConfigSelections/UserConfigSelections` op de share, plus de platte XML's voor weer en tijd
  (`Weather`, `TimeOfDay`, `Sky`) en rendering (`Rendering`, `LensFlare`, `Water`, `Tracks`). Bewerkt per attribuut in
  de tekst zelf (opmaak, commentaar, BOM en CRLF blijven), originelen in `media/` worden nooit overschreven (eigen
  versie in `mediapc/`), versleutelde bestanden worden alleen als 'niet leesbaar' getoond. Vóór elke schrijfactie een
  back-up met sha256 in `ModLab-backups/instellingen/<stempel>/`, herstel per back-up. Weigert als de game draait.
  Test: `python tests/test_fh6_settings.py`.
  - *Presets* (`plugins/fh6_settings_presets.py`): Realistisch, Spektakel, Helder zicht, Filmisch, Lichter voor de pc
    en eigen presets (`data/fh6_settings/presets.json`). Regels zoeken een instelling op naam (set/mul/atmost/atleast);
    wat niet bestaat wordt overgeslagen. Eerst rijen met vinkjes + diff, dan één back-up van alle bestanden.
  - *AI-hulp* (`plugins/ai_settings.py`, AI-taak `settings`): probleem in gewone taal -> ModLab kiest zelf de passende
    instellingen uit een index (`data/fh6_settings/index.json`, licht en na elkaar gelezen, 12 u geldig), het model
    zegt welke van X naar Y met uitleg NL/EN, ModLab controleert (refs, soort, bereik). Toepassen pas na bevestiging,
    via `/api/settings/plan/apply` (back-up, eigen kopie in mediapc). Test: `python tests/test_fh6_settings_presets_ai.py`.
- **Zoeken op autolijsten** (`ui/carsearch.js`, `/api/cars/makes`): Geluid per auto, Handling, Textures en de
  autolijst bij FH6 Audio hebben een zoekveld met 🔍 en ✕ (Enter zoekt, Esc wist). Elk woord moet voorkomen in de
  code, de merknaam (AUD = Audi) of de motornamen: `audi r8`, `nissan`, `v10`. Test: `python tests/test_carsearch.py`.
- **FH6 Addon** (`plugins/fh6_addon.py`, `plugins/fh6_addon_build.py`, `ui/fh6-addon.html`): eigen tab in het
  pauzemenu en eigen pauzepagina's, bovenop de Season Changer-mod in `mediapc/` (`Stateflow/pause.xml`,
  `UI/Scenes/Anthem/A_PauseMenu.xaml`, `A_Placeholder.xaml`). Tab: tot 10 tegels met bestaande pauzecommando's
  (eigen pagina, weer & tijd via fotomodus, instellingen, drone, foto's, garage, claxon, statistieken). Pagina's: tot 5
  kaarten (seizoen wisselen, live seizoen, snelkoppelingen, subpagina's). Optie: weer en tijd uit fotomodus blijven
  offline staan. Installeert via de game-bron (SMB of lokaal) vanuit een bewaarde basis, met back-up in
  `ModLab-backups/addon/`, weigert als de game draait; Verwijderen zet de basis terug. Gebruikt alleen states die al in
  `pause.xml` of in de game zelf zitten, niets online. Kaarten voor weer (helder, bewolkt, regen, storm), tijd van de
  dag, verkeer uit/aan, nummerplaat en live weer/tijd terug: alleen buiten een netwerksessie (online doet de kaart
  niets). Tot 9 kaarten per pagina. **Menu-mod uit een zip**: een zelf gedownloade menu-mod (bv. Endgame Mod Menu)
  ongewijzigd in `mediapc` zetten en weer verwijderen, met back-up; alleen XML/XAML/swatchbin, dll/exe geweigerd.
  Test: `python tests/test_fh6_addon.py`.
- **FH6 Radio** (`plugins/fh6_radio.py`, `ui/fh6-radio.html`): installeert de mod **FH6 Universal Radio** (g0ldyy,
  Nexus 215, GPLv3): eigen radiozender via Streamer Mode met YouTube-links, internetradio, eigen muziek, Spotify en
  Jellyfin (dashboard op poort 8420 van de game-pc). Versie 1.1.10 zit ongewijzigd in `vendor/universal-radio/` met
  licentie en bronlink; een nieuwere release-zip upload je op de pagina. Zet `version.dll` en `fh6-radio/` naast
  `forzahorizon6.exe` via de game-bron, met gerichte back-up op de game-pc, weigert als de game draait, vervangt een
  `version.dll` van een andere mod alleen na bevestiging en laat `fh6-radio/config.toml` (jouw instellingen) staan.
  Verwijderen haalt de bestanden weer weg (optie: alles opruimen). Test: `python tests/test_fh6_radio.py`.
- **FH6 Paint jobs** (`plugins/fh6_livery.py`, `plugins/fh6_livery_format.py`, `plugins/fh6_livery_planner.py`,
  `ui/fh6-livery.html`): leest via de game-bron de onversleutelde zips in `media/Livery` (Grub-bundles).
  **Bibliotheek**: alle vinyl-vormen (`Vinyls.zip`, 2D-meshes → SVG, per set, eigen kleur) en decals (`Decals.zip`,
  BC7-texturen → PNG), te downloaden. **Vinyl-planner**: afbeelding → ellipsen/rechthoeken (zoals geometrize), met
  voorbeeld, CSV-stappenlijst om in de editor na te bouwen en geometrize-JSON; zet niets in de draaiende game (geen
  geheugen-injectie). **Eigen decals** (experimenteel, niet in-game getest): eigen afbeelding in plaats van een
  decal-textuur, als BC3 in een kopie van `Decals.zip` naar `mediapc/Livery/Decals.zip` plus regel in
  `zipmanifest.user.xml`; eerst back-up op de game-pc (en kopie van het manifest op de server), weigert als de game
  draait, ook weer te verwijderen. **Decal-test**: zet een opvallend testbeeld op een decal om te zien of de game de
  override laadt. Planner op maat: zijde van de auto, laaglimiet per zijde (3000 = aanname), gespiegelde kopie voor de
  andere kant, overzicht en zip-export per zijde, checklistmodus (stap voor stap afvinken, voorbeeld tot de huidige laag).
  Eigen vinyl groups en liveries staan in de versleutelde save/online en zijn geen bestand; dat legt de pagina ook uit.
  Test: `python tests/test_fh6_livery.py`.
- **FH6 Onderdelen & tuning** (`plugins/fh6_parts.py`, `ui/fh6-parts.html`). **Velgen-wisselaar** (experimenteel,
  niet in-game getest): velg X krijgt het model van velg Y. Kopie van `media/Cars/_library/scene/wheels/<Y>.zip` met
  hernoemde bestanden naar `mediapc/Cars/_library/scene/wheels/<X>.zip` plus regel in `zipmanifest.user.xml`, met
  back-up, weigert als de game draait, terug te zetten; of als downloadpakket om zelf te plaatsen. Puur uiterlijk.
  **Onderdelen per auto**: `Manifest.xml` uit de car-zip (alleen lezen), wisselbare onderdelen en hun modellen.
  **Tune-calculator**: startwaarden voor het tuningmenu uit gewicht, verdeling, aandrijving, doel en de
  schuifbereiken uit de game; aandrijving/vermogen uit de telemetrie; opslaan als basis in het tuning-blad. Schrijft
  niets in de game of de save. Upgrades, prijzen en PI staan in de versleutelde gamedb en worden niet gelezen.
  Test: `python tests/test_fh6_parts.py`.
- **FH6 Textures** (`plugins/fh6_textures.py`, `plugins/fh6_textures_format.py`, `ui/fh6-textures.html`): texturen
  (`.swatchbin`) uit onversleutelde zips bekijken, vooral `media/Cars/<auto>.zip` en `media/WeatherTextures.zip`.
  Leest via de game-bron alleen de inhoudsopgave en de texturen die je opent, na elkaar (licht voor de game-pc).
  Per texture: voorbeeld en PNG-export, nieuwe versie uit een eigen PNG of door 2x/4x op te schalen (Lanczos met
  lichte verscherping, of AI via een aparte GPU-container, zie `upscaler/`), ook voor een hele auto in één keer.
  ModLab schrijft de texture terug in hetzelfde formaat (BC7/BC5/BC4/BC3/BC1/R8/RGBA8 via `etcpak`) met een nieuwe
  mip-keten en aangepaste TXCH-header. **Installeren** zet de klaargezette texturen als losse bestanden in
  `mediapc/<zipmap>/<pad in de zip>` (zoals community-mods, bv. `mediapc/WeatherTextures/raindrops/swatches/…`), met
  eerst een gerichte back-up op de game-pc; weigert als de game draait, ook weer te verwijderen. Xbox-texturen
  (header-versie 2, getegeld) en versleutelde zips worden alleen herkend. Losse texturen voor auto's zijn nog niet
  in-game getest: gebruik eerst 'Proef: alleen deze in de game zetten' (met checklist). Stond er al een bestand (bv. een
  community-mod), dan bewaart ModLab dat en zet het bij 'Verwijderen' terug. 'Alles opschalen' toont eerst een plan
  (aantal, MB, extra videogeheugen); maskers en één-kanaals texturen (BC4/R8) tellen als 'overige', niet als kleur. AI: `MODLAB_UPSCALE_URL=http://<gpu-host>:7860` of het adres op de pagina.
  Test: `python tests/test_fh6_textures.py`.
- **FH6 Logo's & laadschermen** (`plugins/fh6_branding.py`, `ui/fh6-branding.html`): splash, UI-afbeeldingen en
  laadvideo's vervangen. Eigen afbeeldingen voeg je toe met **Uploaden** op de pagina. Via de API
  (`POST /api/branding/library/upload {"upload": pad}`) werkt alleen een pad **in de container onder `/data`**, zoals
  `POST /api/uploads` het teruggeeft; een pad op de host of de game-pc wordt geweigerd met die uitleg.
  Test: `python tests/test_fh6_branding.py`.
- **FH6 Lichten** (`plugins/fh6_lights.py`, `fh6_lights_build.py`, `ui/fh6-lights.html`): lichtregeling voor alle
  auto's via `Cars/_library/DefaultLightControllers.xml` (plat XML): helderheid per lampgroep, LED/gloeilamp (slew),
  knippertempo, noodremlicht (afstellen, uit, of op alle remlichten). Eigen kopie in `mediapc/Cars/_library/` vanuit een
  basis, back-ups in `ModLab-backups/lichten/`, weigert als de game draait. Ook "licht-mod uit een zip" (ongewijzigd).
  Lichtkleur per auto staat niet hier maar in de auto-zip (`LightPresets.bin`, modelbins).
  Deel 2, lichtkleur per auto (`plugins/fh6_lightpresets.py`): kleur/sterkte van koplampen en achterlichten in
  `LightPresets.bin` (LDFB v3; namen uit `LightPresets.bin_debug`, lampen uit `Lights.bin`) en de gloed van het lampglas
  (modelbin-materiaal `EmissiveColor_TintColorParam`). Eigen kopie van de auto-zip in `mediapc/Cars/<auto>.zip` +
  regel in `zipmanifest.user.xml`; Mijn eigen kopieën, soort `lights`. Niet in-game getest.
  Test: `python tests/test_fh6_lights.py` (optioneel `FH6_LIGHTCONTROLLERS=<pad>` en `FH6_CARZIP=<auto-zip>`).
- **Bandenrook & spray** (`plugins/fh6_tirefx.py`, `ui/fh6-tirefx.html`): rook, stof, spray, sneeuw, modder
  (`media/Physics/TireEffectsDefinitions.xml`) en brokstukken (`BreakEffects.xml`) meer/minder, langer, groter of in
  een kleur. De opbouw is niet gedocumenteerd: waarden worden herkend aan naam en plek (soort x eigenschap), presets
  zijn factoren t.o.v. het media-origineel (niet opstapelen). Lezen/diff/back-up/schrijven via FH6 Game-instellingen
  (groep `effecten`), eigen kopie in `mediapc/Physics/` (Mijn eigen kopieën, soort instelling). Test:
  `python tests/test_fh6_tirefx.py`.
- **Snelstart** (`plugins/fh6_quickstart.py`, `ui/fh6-quickstart.html`): intro-video's (`T10_MS_Combined`,
  logo/legal/…) vervangen door een leeg Bink 2-filmpje (eenmalig gemaakt met RAD Video Tools en geüpload) of de
  kortste video uit de game; leest de Bink-kop voor de lengte. Installeren via fh6_branding; Mijn eigen kopieën kent
  daarvoor de soort `video`. Test: `python tests/test_fh6_quickstart.py`.
- **HUD- en knop-iconen** (`plugins/fh6_hud.py`, `ui/fh6-hud.html`): knop- en HUD-texturen in de UI-zips herkennen
  aan hun naam, Xbox-knoppen vervangen door zelf getekende PlayStation-stijl iconen (icoon geraden uit de naam,
  per texture te wijzigen) en HUD/tellers kleuren (tint, verzadiging, helderheid, dekking). Klaarzetten/installeren
  via FH6 Textures/Logo's (HiRes mee, back-up, soort texture). Test: `python tests/test_fh6_hud.py`.
- **Weergod** (`plugins/fh6_weergod.py`, `fh6_weergod_build.py`, `fh6_ppr.py`, `ui/fh6-weergod.html`): FH6-weer
  aanpassen via `mediapc/Weather/WeatherManager.ppr` (binair, niet versleuteld; lezer/schrijver in `fh6_ppr.py`) en
  `StormEffects.xml`: zichtbare bliksemschichten, onweer/regen/wind, weertype-kansen per seizoen en speciale stormen
  (experiment) met effecten uit `media/PopcornFX.zip`. Presets met eigen waarden, basis + back-up in
  `ModLab-backups/weergod/`, weigert als de game draait. Ook "weer-mod uit een zip" (ongewijzigd, met back-up).
  Test: `python tests/test_fh6_weergod.py` (optioneel `FH6_WEATHERMANAGER=<pad>` voor het echte bestand).
- **Lucht & tijd** (`plugins/fh6_lucht.py`, `fh6_lucht_build.py`, `ui/fh6-lucht.html`, experiment): bewerkt
  `TimeOfDay/TimeOfDay_Brio.ppr` (lucht, mist, zon, maan, wolken over de dag; via `fh6_ppr`). Presets (helder,
  donkere nachten, gouden uur, somber, fotomodus), schuifjes die velden op naam aanpassen (het voorbeeld telt per schuif
  hoeveel velden hij raakt) en eigen regels (patroon op type/blok/veld, mul/add/set/tint, optioneel een uurvenster) met
  een inhoudsopgave van het bestand. Zelfde basis/back-up-aanpak als Weergod (`ModLab-backups/lucht/`), eigen kopie in
  `mediapc/TimeOfDay/`, in Mijn eigen kopieën als soort `sky`. Of de game een .ppr uit mediapc laadt, is nog niet
  in-game bevestigd. Test: `python tests/test_fh6_lucht.py` (met `FH6_TIMEOFDAY=<pad>` ook het echte bestand).
- **FH6 Modbeheer & gezondheidscheck** (`plugins/fh6_mods.py`, `ui/fh6-mods.html`): alleen-lezen controle van
  `mediapc/` en `zipmanifest.user.xml` op de achtergrond (kapotte XML/.ppr, zipmanifest-regels die niet kloppen met
  de zip, zips zonder regel, regels naar ontbrekende zips, lege bestanden, `.modlab-part`, restanten, mappen die niet in
  `media/` bestaan, conflicten tussen mods). Herstel alleen voor zipmanifest, met voorbeeld en back-up
  (`ModLab-backups/modbeheer/_manifest/`). Community-mods (zip) **ongewijzigd** installeren in `mediapc/` met back-up van
  wat er stond, nieuwe zips krijgen een zipmanifest-regel; aan/uit/verwijderen, conflicten vragen bevestiging (laatste
  wint) en bij uitzetten gaat de back-up naar de mod die nu wint. Nooit in `media/`, nooit .exe/.dll/scripts. Mod-zips en
  register in `data/mods/`; in Mijn eigen kopieën als soort `mod`. Test: `python tests/test_fh6_mods.py`.
- **FH6 Telemetrie 2.0** (`plugins/fh6_telemetry2.py`, `ui/fh6-telemetry.html`, `ui/fh6-dash.html`): bouwt op de
  Data Out-ontvanger van FH6 Handling (luistert via `C.telemetry.listeners`). Telefoon-dashboard (toeren met
  schakellicht, versnelling, snelheid, pedalen, G-krachten, banden, ronde en delta), ritten met de gereden lijn
  (`data/telemetry2/sessions/`, CSV-export), rondes uit de race zelf of over een eigen start/finish-lijn in de vrije
  wereld, delta t.o.v. je beste ronde (zelfde auto en lijn) op dezelfde afstand, en de lijn op de kaarttegels van FH6
  Kaart na een ijking met 2-3 punten. Raakt geen gamebestanden. Test: `python tests/test_fh6_telemetry2.py`.
- **AI-assistent** (`plugins/ai_assistant.py`, `ai_core.py`, `ai_reshade.py`, `ai_audio.py`, `ui/ai.html`), derde kaart
  op de startpagina. Beheer: per plugin (ReShade, motorgeluid, textures) aan/uit, provider (lokaal **Ollama** op
  `http://ai-server:11434` als standaard, of **cloud**: Anthropic of OpenAI-compatibel), model en een vaste
  instructie. De cloud-sleutel staat versleuteld (Fernet, sleutel uit `MODLAB_SECRET_KEY` of `data/ai/secret.key`),
  wordt nooit teruggegeven of gelogd, alleen `…1234` is zichtbaar. Alle AI-taken gaan in één **wachtrij** met
  **GPU-venster** (altijd / alleen tussen UU:MM en UU:MM / nooit, plus een pauzeknop voor gamen); er draait één
  GPU-taak tegelijk en optioneel wordt het VRAM vrijgemaakt tussen Ollama en de worker. Staat de AI-server uit, dan
  meldt ModLab "AI niet bereikbaar" (korte timeouts, gecachete status) en kan een taak wachten tot hij terug is.
  **ReShade-generator**: beschrijving → nieuwe preset of aangepaste kopie van een bestaande (ingebouwde presets uit
  `reshade/` of die in `data/reshade`), met diff en presetcontrole; het model kiest alleen uit een kleine shader-set
  (max. 8, hard 12) en ModLab zet de waarden binnen de grenzen; bewaren = nieuw bestand in `presets/AI/`.
  **Motorgeluid**: beschrijving → zoekopdrachten, opname per rol (Idle/Acc/Dec per Exh/Eng/Int) uit de werksessie en
  mix; bewaard als plan in `data/ai/audio/` (werksessie blijft ongewijzigd). **Opnames opschonen**: vinkje
  *AI-bewerking* bij het bouwen in FH6 Audio stuurt de gekozen knipsels via de wachtrij naar de worker (`/audio/clean`:
  stemmen eruit met Demucs, ruis eruit met een filter dat motortonen spaart); de build gebruikt een opgeschoonde kopie
  in `data/ai/audio-clean/` (cache per opname en instelling), het origineel blijft staan. **Textures**: AI-opschaling via de
  AI-worker (`upscaler/`); FH6 Textures gebruikt dezelfde worker en hetzelfde GPU-venster als er geen eigen adres
  is ingesteld. Ollama krijgt `num_ctx` 8192 (instelbaar) en `think: false`; ModLab haalt alleen zijn eigen
  Ollama-modellen uit het VRAM. GPU-venster ook als "minuten van elk uur" (bv. `15-20,35-45` op een gedeelde GPU).
  Vóór een worker-taak controleert de wachtrij het vrije VRAM (standaard 2500 MB): te weinig = wachten, niet falen.
  Test: `python tests/test_ai_assistant.py`. Uitrol op de AI-server: `upscaler/DEPLOY.md` (ook zonder
  nvidia-container-toolkit: `upscaler/docker-compose.nodriver.yaml`).
- **ReShade** (`plugins/reshade.py`): preset-builder met INI-editor en bestandsbeheer.
- **Audio-bibliotheek**: originele en gemodde bestanden naast elkaar bewaren en vergelijken.

### FH6 telemetrie aanzetten

In FH6: Settings → HUD and Gameplay → Data Out = On, IP = de machine waar ModLab draait, poort 5685 (`MODLAB_TELEMETRY_PORT`, 0 = uit). `compose.yaml` zet UDP 5685 open; staat er een firewall op de server, laat UDP 5685 vanaf de game-pc toe.

## Zip-methode 22 (originele game-zips)

De EngineSynth-zips in de `media`-map van FH6 gebruiken zip-methode 22. Dat is geen gewone compressie maar
Forza's eigen versleuteling. ModLab pakt die bewust niet uit en geeft een duidelijke melding. Werkroutes:

1. dezelfde motor uit `mediapc` (mod-versies zijn gewone Deflate-zips; de game geeft `mediapc` voorrang);
2. een bestaande mod-zip als basis;
3. alleen de XML's van de auto plus eigen opnames.

Gewone zip-methodes (Stored, Deflate, Deflate64, BZip2, LZMA, Zstandard) worden wel gelezen (`vendor/fh6synth/ziputil.py`).

## Architectuur

```
/srv/modlab/
├── app.py              # FastAPI: jobs, uploads, plugin-registratie, statische UI
├── plugins/
│   ├── fh6_audio.py        # audio-analyse, review-banks, Freesound, YouTube, automod
│   ├── audio_workbench.py  # stap-voor-stap werkbank (importeren, bouwen, vergelijken)
│   ├── fh6_recsearch.py    # opname zoeken: zoektermen, voor-score, aanbevolen opnames, score per rol
│   ├── fh6_cars.py         # game-koppeling (SMB/lokaal), autolijst, installeren met back-up
│   ├── fh6_handling.py     # telemetrie + tuning-advies, ondergrond/FFB-editor, auto inpakken
│   ├── fh6_sounds.py       # geluid per auto: overzicht, uniek toewijzen, toepassen met back-up, csv
│   ├── fh6_backup.py       # back-up alles van de audio-mappen (op de game-pc) + herstel
│   ├── fh6_gamefiles.py    # gedeeld: streamend kopiëren met sha256, vrije ruimte, 'draait de game?'
│   ├── fh6_handling_overview.py  # per auto: eigen car-zips/motor-xml's in mediapc (alleen lezen)
│   ├── fh6_tuning.py       # tuning-blad per auto uit de telemetrie (geen game-bestanden)
│   ├── fh6_settings.py     # game-instellingen: grafisch menu/FOV, weer, tijd, rendering (met back-up)
│   ├── fh6_addon.py        # eigen pauzetab en pauzepagina's (op de Season Changer), met back-up
│   ├── fh6_radio.py        # Universal Radio-mod installeren/verwijderen (version.dll + fh6-radio/), met back-up
│   ├── fh6_livery*.py      # paint jobs: bibliotheek (Grub-bundles), vinyl-planner, eigen decals
│   ├── fh6_parts.py        # onderdelen & tuning: velgen-wisselaar, onderdelen per auto, tune-calculator
│   ├── ai_*.py            # AI-assistent: providers, wachtrij/GPU-venster, ReShade-generator, audio-voorstel
│   └── reshade.py
├── ui/                 # statische frontend (fh6-audio.html is de hoofdpagina voor audio)
├── vendor/fh6synth/    # CLI-tool, in de container gekopieerd naar /app/tools/fh6synth
├── vendor/universal-radio/ # release-zip FH6 Universal Radio 1.1.10 (GPLv3, LICENSE + SOURCE.md)
├── tests/              # rooktest (python tests/smoke_test.py)
├── Dockerfile
├── compose.yaml
└── data/               # runtime (gitignored): modlab.db, uploads/, jobs/, banks/, reshade/, audio-library/
```

## Eerste installatie

De container start alleen als root om `./data` schrijfbaar te maken voor de app-gebruiker (uid 10001) en laat
daarna root los. Een `data`-map die Docker als root aanmaakte werkt dus zonder handmatige `chown`.

```bash
# 1. Secrets
echo 'FREESOUND_API_KEY=jouw_key' > /srv/modlab/.env
chmod 600 /srv/modlab/.env

# 2. ReShade shader-packs (optioneel, voor de effect-lijst)
mkdir -p /srv/modlab/data/reshade/shaders && cd /srv/modlab/data/reshade/shaders
git clone --depth 1 https://github.com/crosire/reshade-shaders
git clone --depth 1 https://github.com/martymcmodding/qUINT quintfx
git clone --depth 1 https://github.com/prod80/prod80-ReShade-Shaders prod80-shaders

# 3. Bouwen & starten
cd /srv/modlab
docker compose up -d --build
docker compose logs --tail 20
```

Optioneel: `MODLAB_GAME_REF=/pad/naar/game` (alleen lezen) als de game-map lokaal gemount is in plaats van via SMB.

## Lokaal draaien zonder Docker

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # ffmpeg moet geïnstalleerd zijn
MODLAB_DATA=./data .venv/bin/uvicorn app:app --port 8000
.venv/bin/python tests/smoke_test.py                                   # snelle zelftest
```

## Achter Nginx Proxy Manager + Authentik (geen eigen login)

ModLab heeft zelf geen login en heeft er ook geen nodig: Nginx Proxy Manager (NPM) met Authentik regelt de login
voor toegang van buitenaf. De container luistert op poort 8000 op alle netwerkkaarten, zodat NPM er vanaf een andere
CT of VM bij kan.

Proxy Host in NPM:

- Forward Hostname/IP: het IP-adres van de CT of machine waar ModLab draait, poort `8000`, schema `http`;
- SSL: Let's Encrypt-certificaat, Force SSL aan;
- Authentik koppel je zoals bij je andere diensten (forward auth via de outpost, tabblad Advanced);
- in datzelfde tabblad Advanced, voor lange bouw-jobs en het afspelen van audio:

```nginx
proxy_read_timeout 3600s;
proxy_buffering off;
```

Uploads tot 2 GB werken met de standaardinstelling van NPM (`client_max_body_size 2000m`). Zet poort 8000 niet
rechtstreeks open in je router: van buitenaf loopt alles via NPM en Authentik.

### Security-headers

ModLab stuurt zelf security-headers mee, zodat ook een losse installatie zonder NPM beschermd is:
`Content-Security-Policy` (scripts en stijlen alleen van ModLab zelf, `frame-ancestors 'self'`, `object-src 'none'`),
`X-Frame-Options: SAMEORIGIN`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`,
`Permissions-Policy` (geen camera, microfoon, locatie, betalen, USB) en `Cross-Origin-Opener-Policy: same-origin`.
Een header die de proxy al zette blijft staan. `MODLAB_CSP` vervangt de CSP; `MODLAB_SECURITY_HEADERS=0` zet ze
allemaal uit. TLS/HSTS hoort bij de proxy, niet bij ModLab.

## Bijwerken (data blijft staan)

Je data (banks, jobs, opnames, instellingen, `modlab.db`) staat in `./data` naast `compose.yaml`. Die map
staat niet in git en blijft bij bijwerken gewoon staan:

```bash
cd /srv/modlab
git fetch origin && git checkout main && git pull
MODLAB_VERSION=$(git describe --always --dirty) docker compose up -d --build
```

`MODLAB_VERSION` zet de versie/commit die rechtsboven op elke pagina staat (en in `/api/version`). Zonder die
variabele bouwt het ook, maar dan toont de UI "versie onbekend".

### Screenshots voor docs/GitHub

Open een pagina met `?mask=1` (bv. `/fh6-backup.html?mask=1`): IP-adressen, `smb://`- en `\\server\share`-paden en
domeinnamen worden op het scherm vervangen door voorbeeldwaarden, en opslaan/installeren is in die modus
uitgeschakeld. Er verandert niets aan de echte configuratie. `?mask=0` zet het weer uit (de keuze blijft per browser
bewaard).

## Ontwikkeling

UI-wijzigingen testen zonder rebuild:

```yaml
# in compose.yaml onder volumes:
volumes:
  - ./data:/data
  - ./ui:/app/ui:ro
```

Dan is `docker compose restart modlab` genoeg.

Nieuwe plugin toevoegen: maak `plugins/<naam>.py` met `ID`, `NAME`, `OPS` en een `register(app, C)` functie, voeg toe aan `app.py` in de import-lijst.

## Licentie

ModLab zelf: MIT. De onderliggende tools en shader-packs hebben hun eigen licenties (Freesound = CC0/CC-BY per sample, ReShade shaders = per repo).
