# fh6synth: eigen motorgeluid voor Forza Horizon 6

`fh6synth` maakt van je eigen opnames een volledig motorgeluid voor FH6 (één "EngineSynth-kanaal": zip + xml), in hetzelfde formaat als de Revolusound-mods:

1. Het leest een **vol-gas-sweep** (Acc), een **gas-los-sweep** (Dec) en een **stationair**-opname.
2. Het zoekt in elke opname de motorcycli (2 omwentelingen) en zo het toerental op elk moment.
3. Het knipt naadloze **loops** op vaste toerentallen.
4. Het schrijft de `.dat` (cyclusgrenzen) en `.txt` (index) die de game verwacht.
5. Het codeert alles naar **MS-ADPCM** (48 kHz mono, blockAlign 70, eigen encoder) en pakt het in een **zip**, met een kanaal-**xml** erbij.
6. Optioneel past het een **kopie** van een auto-xml aan, zodat die auto je nieuwe motor gebruikt.

Het formaat zelf staat in `../FORMAT.md`.
**Veiligheid:** de tool schrijft nooit in de game-map of op een netwerkshare. Paden met "Forza Horizon", `\\server\…`, `//server/…` of een gvfs/SMB-mount worden geweigerd. Alles komt in een lokale `out/`-map en kopiëren doe je zelf. Een netwerkschijf met een stationsletter (bv. `Z:`) kan de tool niet herkennen, dus gebruik daarvoor zelf een lokale map.

---

## Installatie

Nodig: **Python 3.10 of nieuwer** plus twee pakketten, `numpy` en `scipy` (zie `requirements.txt`).
Getest met Python 3.14, numpy 2.5 en scipy 1.18.
**ffmpeg is optioneel.** WAV (8/16/24/32-bit, float, mono of stereo, elke samplerate) werkt zonder ffmpeg. Voor flac/mp3/m4a/ogg heb je ffmpeg nodig, of je zet die bestanden eerst zelf om naar WAV.

Zet de map `fh6-audio` (met daarin `fh6synth/`) ergens neer, bv. `~/fh6-audio` of `C:\Users\<jij>\fh6-audio`. Alle commando's hieronder voer je uit **vanuit die map**.

### Debian / Ubuntu / PikaOS
```bash
sudo apt install python3 python3-venv          # eenmalig
sudo apt install ffmpeg                        # optioneel (alleen voor niet-WAV)
cd ~/fh6-audio
python3 -m venv .venv
.venv/bin/pip install -r fh6synth/requirements.txt
.venv/bin/python fh6synth/fh6synth.py --help
```
Heb je geen sudo maar wel `uv`? Dan werkt `uv venv .venv && uv pip install --python .venv/bin/python -r fh6synth/requirements.txt` ook. Zo werkt het ook op een machine zonder sudo.

### Windows 10/11
1. Installeer Python 3.11 of nieuwer, op een van twee manieren:
   - van https://www.python.org/downloads/: zet in het installatiescherm het vinkje **"Add python.exe to PATH"** aan;
   - of in PowerShell: `winget install Python.Python.3.12`.
2. Optioneel ffmpeg: `winget install Gyan.FFmpeg` (open daarna een nieuw venster).
3. In PowerShell of cmd:
```powershell
cd C:\Users\<jij>\fh6-audio
py -m venv .venv
.venv\Scripts\pip install -r fh6synth\requirements.txt
.venv\Scripts\python fh6synth\fh6synth.py --help
```
Je hoeft de venv niet te "activeren". Roep altijd `.venv\Scripts\python` aan, zoals hierboven.
Gebruik je toch `.venv\Scripts\Activate.ps1`, dan moet PowerShell scripts toestaan: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. Zonder Activate is dat niet nodig.

> In de voorbeelden hieronder staat `PY` voor `.venv/bin/python` (Linux) of `.venv\Scripts\python` (Windows), en `/` mag op Windows `\` zijn.

---

## Snel testen (offline, zonder eigen opnames)
```bash
PY fh6synth/fh6synth.py synth-test testmotor --cyl 8 --template samples/zips/G_V8RST_FOR_Coyote_Race_1_Exh.xml
cd testmotor
PY ../fh6synth/fh6synth.py build config.json --dry-run      # toont wat er zou gebeuren
PY ../fh6synth/fh6synth.py build config.json --wav-preview  # bouwt echt (~1 min)
```
Dit maakt een kunstmatige V8 (sweeps + idle) en bouwt er een motor van in `testmotor/out/`. Er is geen internet of game voor nodig.
Heb je de map `samples/` niet (alleen op de ontwikkelmachine), laat `--template` dan weg. Dan maakt de tool geen kanaal-xml en geeft hij daar een melding over.

---

## Wat je opneemt
Per kanaal (meestal de uitlaat `Exh`, eventueel motorruimte `Eng` en inlaat `Int`):
| opname | hoe | duur |
|---|---|---|
| Acc-sweep | vol gas van laag naar hoog toerental, zonder te schakelen (dyno, of 2e/3e versnelling) | 5–15 s |
| Dec-sweep | gas los van hoog naar laag | 5–15 s |
| Stationair | motor in z'n vrij | 5–10 s |
| (optioneel) constante opnames | vast toerental, bv. 3000 rpm | 3–5 s per stuk |

Tips: houd rijwind, muziek en praten weg. Een vaste microfoonpositie (achter de uitlaat, op ±1 m) werkt het best. Noteer ongeveer bij welk toerental elke sweep begint en eindigt; ±15% nauwkeurig is genoeg.

---

## Commando's
| commando | wat het doet | voorbeeld |
|---|---|---|
| `build <config> [--dry-run] [--wav-preview] [--out MAP]` | bouwt zip(s), xml en optioneel een auto-xml | `PY fh6synth/fh6synth.py build mijnv8/config.json --dry-run` |
| `analyze <audio> --cyl N --rpm-start R [--rpm-end R] [--start s] [--end s]` | toont het gedetecteerde toerental door de opname heen. Gebruik dit eerst om je opname te controleren | `PY fh6synth/fh6synth.py analyze mijnv8/acc.wav --cyl 8 --rpm-start 1500 --rpm-end 7000` |
| `inspect <zip>` | toont de inhoud van een motorzip (bestanden, .txt, rpm-bereik) | `PY fh6synth/fh6synth.py inspect mijnv8/out/mediapc/Audio/EngineSynth/G_V8NM_Jonas_Race_1_Exh.zip` |
| `extract <zip> <map>` | pakt een (Deflate-)motorzip uit en zet de wav's om naar gewone PCM om te beluisteren | `PY fh6synth/fh6synth.py extract samples/zips/G_V8RST_FOR_Coyote_Race_1_Exh.zip coyote_wavs` |
| `synth-test <map> [--cyl N] [--template xml]` | maakt een synthetische testmotor + config | zie hierboven |
| `roundtrip <zip> --cyl N [--out MAP]` | herbouwt een bestaande motor uit zijn eigen sweeps en vergelijkt (zelftest) | `PY fh6synth/fh6synth.py roundtrip samples/zips/G_V8RST_FOR_Coyote_Race_1_Exh.zip --cyl 8` |
| `ingame <zip>... --cyl N [--out MAP] [--keep-xml] [--idle-db dB]` | maakt een bestaande eigen mod-zip in-game klaar (zie hieronder); de xml met dezelfde naam ernaast gaat mee | `PY fh6synth/fh6synth.py ingame G_V8TTM_BMW_M8_20_Mod_2_Exh.zip --cyl 8` |

`extract` en `roundtrip` werken alleen op Deflate-zips, zoals die van mods. De originele game-zips gebruiken een eigen Forza-compressie.

---

## config.json
Begin met een kopie van `config_voorbeeld.json`, in een eigen map naast je opnames. Velden die met `_` beginnen zijn commentaar. Paden zijn relatief ten opzichte van de config.

```json
{
  "name": "G_V8NM_Jonas_Race_1",
  "cylinders": 8,
  "peak_db": -3.0,
  "template_xml": "../samples/zips/G_V8RST_FOR_Coyote_Race_1_Exh.xml",
  "channels": {
    "Exh": {
      "Acc":  { "sweep": "acc.wav", "rpm_start": 1500, "rpm_end": 7000, "num_loops": 13 },
      "Dec":  { "sweep": "dec.wav", "rpm_start": 7000, "rpm_end": 1300, "num_loops": 13 },
      "Idle": { "file": "idle.wav", "rpm": 850, "cycles": 32 }
    }
  },
  "car": { "engine_xml": "NIS_370Z_10-Engine.xml", "levels": ["Stock","Street","Sport","Race"] }
}
```

Algemeen:
| veld | betekenis |
|---|---|
| `name` | motornaam zonder kanaal. De gewoonte is `G_<cil><aanzuiging><tijdperk>_<regio>_<klasse>_<nr>`: G=benzine/D=diesel, N=atmosferisch, T=turbo, TT=biturbo, SC=compressor, M/C/V=modern/klassiek/vintage. Kies een naam die nog niet bestaat |
| `cylinders` | aantal cilinders. Helpt de cyclus te onderscheiden van de ontstekingsfrequentie |
| `peak_db` | normalisatie: alle bestanden krijgen dezelfde gain, zodat de piek op −3 dBFS ligt (zoals RST). `null` = niet normaliseren |
| `template_xml` | bestaande motor-xml als basis voor de kanaal-xml (volume- en mixcurves). `MinRPM` wordt het stationair toerental. Kan ook per kanaal |
| `car.engine_xml` | optioneel: kopie van `media/Audio/ModularCars/<AUTO>-Engine.xml`. De tool zet daarin Engine/Exhaust/Intake op je nieuwe kanalen, op de niveaus in `levels`. `rpm_scalar` overschrijft de RPMScalar |

Per kanaal (`Exh`, `Eng`, `Int`), in `Acc` en `Dec`:
| veld | betekenis |
|---|---|
| `sweep` | de opname |
| `rpm_start`, `rpm_end` | toerental bij begin en eind van de opname, ongeveer |
| `start_s`, `end_s` | knip de opname (seconden), bv. om schakelen of stilte weg te halen |
| `num_loops` / `loops` | aantal loops (standaard 13, gelijk verdeeld) of een exacte lijst, bv. `[2000, 2500, 3000]` |
| `cycles` | `{ "3000": 44 }`: cycli per loop. Standaard 32 (laagste) tot 64 (hoogste), zoals RST |
| `grains_per_loop` | `auto` (standaard): zoveel mogelijk verschillende motorcycli rond het toerental (minstens 6, tot het aantal cycli van de loop), heen-en-terug gerijgd zodat de naad niet springt. Een getal (bv. `6`) = oud gedrag: die paar cycli worden herhaald, wat als een vast patroon kan klinken |
| `grain_span` | bij `auto`: hoe ver het toerental van een gebruikte cyclus van het loop-toerental mag liggen (standaard `0.04` = ±4 %). Elke cyclus wordt op de juiste lengte gezet |
| `loops_from` | `{ "3000": "constant_3000.wav" }`: maak die loop uit een aparte constante opname. Klinkt levendiger |
| `segment` | hoe de motorcycli in de sweep geknipt worden: `auto` (standaard) probeert de toerentalcurve van `rpmtrack.curve2` (of `guide`) en de oude methode, en houdt de beste (begin/eind binnen 25 % van `rpm_start`/`rpm_end`, dan de hoogste NCC); `curve` alleen langs de curve; `old` alleen de oude methode (die volgt maar ~0,6 per seconde en weigert stukken korter dan 1,1 s) |
| `guide` | `{"t": [...], "r": [...]}`: toerentalcurve voor dit stuk (tijden vanaf het begin van de sweep), zoals de webinterface die toonde. Zit ze een factor 2/3/4 naast `rpm_start`/`rpm_end`, dan wordt ze daarmee gecorrigeerd |
| `extra_sweeps` | `[{"sweep": "acc2.wav", "rpm_start": 1800, "rpm_end": 6200}, ...]` (ook `start_s`, `end_s`, `guide`): andere stukken met hetzelfde soort verloop. Alleen bij de in-game afwerking: hun cycli vullen de pool voor de loops en de nieuwe sweep aan (meer verschillende cycli = minder hoorbare herhaling); het bereik van de sweep blijft dat van `sweep` |
| `dec_order` | `granules` (standaard), `audio` of `keep`: hoe een dalende Dec-sweep oplopend wordt opgeslagen |
| `master_volume` | (op kanaalniveau) overschrijft MasterVolume in de xml |
| `eq` | (op kanaalniveau) klankkleur, bv. `{"lowpass": 1800, "gain_db": -4}` voor motorruimte (Eng) of `{"highpass": 250, "lowpass": 7000, "gain_db": -8}` voor inlaat (Int). Zo kun je Eng en Int uit dezelfde opname maken, en heeft de auto een volledig eigen motor: geen gedeelde standaardmotor meer, dus geen andere auto die meeverandert |

En `Idle`: `file`, `rpm` (wordt ook `MinRPM`), `cycles` (standaard 32), en het niveau:

| veld | betekenis |
|---|---|
| `match` | standaard `true`: de idle wordt eerst even luid (RMS) gemaakt als de laagste Acc-loops, nooit zachter. Zo hangt de idle niet af van hoe zacht je idle-opname toevallig was |
| `gain` | standaard `2.0`: factor erbovenop (2 = dubbel zo luid, +6 dB). Acc/Dec blijven exact gelijk aan wat de gedeelde normalisatie geeft. Een zachte limiter (plafond −1 dBFS, rond het looppunt doorlopend) voorkomt hard afkappen; staat er in het build-log `! limiter drukt >6 dB weg`, neem de idle dan luider op of verlaag `gain` |

## Onderdelen herkennen (`identify`)
`python3 fh6synth.py identify <zip|kanaal-xml|auto-xml>...` zegt welk onderdeel het is en wat erin zit. Codes (= zip-suffix = txt-prefix):

| code | onderdeel | auto-xml kanaal | bouwen |
|---|---|---|---|
| `Exh` / `Eng` / `Int` | uitlaat / motorruimte / inlaat | Exhaust / Engine / Intake (Stock..Race) | ja |
| `Tbo` | turbo (`TurboRPM`, alleen Acc-loops + 1 Dec-loop) | Turbo (`Profile=`) | nog niet |
| `DSC` / `CSC` | compressor (alleen Acc-loops) | SuperDSC / SuperCSC (`Profile=`) | nog niet |
| `Trn` | transmissie (`TransmissionRPM`, ook `EngineLoop_Acc_<rpm>` en idle) | Transmission (`Profile=`) | nog niet |

De definities staan in `channels.py` (`CHANNEL_TYPES`), met per type wat uit de voorbeeldbestanden is afgeleid en wat niet geverifieerd is (CSC is aangenomen gelijk aan DSC; hoe een `Profile=` naar een zip wijst is onbekend). Kanaal-xml's van Eng/Exh/Int zijn onderling niet te onderscheiden en komen als `EngineFamily`.

---

## Installeren in de game (doe je zelf)
De tool schrijft naar `<config-map>/out/mediapc/Audio/…`. Zo zet je het in de game:

1. **Back-up** van wat je gaat overschrijven, bv. in PowerShell op de gaming-pc:
```powershell
$g = "C:\Games\Forza Horizon 6\mediapc\Audio"
$b = "C:\Games\FH6_backup_$(Get-Date -Format yyyyMMdd_HHmmss)"
New-Item -ItemType Directory $b | Out-Null
Copy-Item "$g\EngineSynth" "$b\EngineSynth" -Recurse
Copy-Item "$g\ModularCars" "$b\ModularCars" -Recurse
```
2. **Kopiëren**: `out\mediapc\Audio\EngineSynth\*.zip` en `*.xml` naar `C:\Games\Forza Horizon 6\mediapc\Audio\EngineSynth\`. Kopieer ook de aangepaste auto-xml naar `…\mediapc\Audio\ModularCars\`. Let op: die map heet `ModularCars`, met een s.
```powershell
Copy-Item "C:\Users\<jij>\fh6-audio\mijnv8\out\mediapc\*" "C:\Games\Forza Horizon 6\mediapc\" -Recurse
```
   Vanaf Linux kan dat via de gemounte share met `cp -r`. Doe dat met de hand, de tool doet het niet.
3. Start de game. Nieuwe motornamen worden door de ZipLoader (`wevtapi.dll`) ingeladen. Controleer `fh6_ziploader.log` op een `APPENDED`-regel met je motornaam.
4. **Terugdraaien**: zet de mappen uit de back-up terug, of verwijder je eigen zip, xml en auto-xml.

Gebruik je Vortex: dat beheert `mediapc` ook (hardlinks). Zet je eigen bestanden er liever als eigen Vortex-mod in, anders kan Vortex ze bij een "purge" weghalen of overschrijven.

---

## Delen
Deel alleen audio die van **jezelf** is of die een vrije licentie heeft (**CC0** of een licentie die herverdelen toestaat). Vermeld de licentie in je mod. Geluid uit games, video's of betaalde sample packs mag je niet zomaar doorgeven. Dat geldt ook voor de zips van andere mods (bv. Revolusound): gebruik die alleen lokaal als voorbeeld of template.

## Bekende beperkingen
- Loops die uit een sweep gemaakt worden, zijn een paar herhaalde cycli. Ze klinken iets statischer dan constante opnames (`loops_from`).
- Onder het laagste of boven het hoogste toerental van de sweep wordt gepitcht. Boven 5% krijg je een waarschuwing.
- Bij veel bijgeluid kan de detectie het spoor kwijtraken. Controleer met `analyze` en geef `rpm_start`/`rpm_end` op.
- Een volledige build duurt ongeveer een minuut per kanaal, door de encoder in pure Python.
- Nog niet in de game getest; zie de open punten in `../FORMAT.md`.

## Eigen kopie van een origineel onderdeel (klonen)
In de GUI (stap 01, bij een auto): naam invullen + **Kloon naar eigen kopie**. De leesbare zip (mediapc) wordt onder de nieuwe naam
gekopieerd (`core.clone_part`: herkent Exh/Eng/Int/Trn/Tbo/DSC/CSC, hernoemt alle bestanden en verwijzingen erin), de auto-xml wordt
omgezet (`core.retarget_car_xml`: alleen Stock/Street/Sport/Race-verwijzingen naar het oude onderdeel) en het resultaat staat als
installeerbare kopie in stap 06. De originele bestanden worden niet aangeraakt.

Bij **Installeer in game** wordt `zipmanifest.user.xml` (game-root) bijgewerkt met de nieuwe/gewijzigde zips (`zipmanifest.apply_bytes`):
alleen toevoegen/vervangen van de eigen regels, BOM en CRLF blijven behouden, het bestand zit in de back-up en wordt door
**Terugzetten** hersteld. Uitzetten kan met het vinkje "zipmanifest.user.xml bijwerken" (API: `manifest: false`).

## Bouwen per onderdeel (Exh / Eng / Int)
De GUI (stap 06) kiest het onderdeel dat je bouwt (standaard afgeleid van de zipnaam van de basisbank): `Exh` uitlaat, `Eng` motor, `Int` inlaat.
Naam, bestanden (`<naam>_<code>.zip/.xml`) en de verwijzing in de auto-xml (Exhaust/Engine/Intake) volgen daaruit; Trn/Tbo/DSC/CSC worden herkend
maar geweigerd met een duidelijke melding. Via de config kunnen meerdere onderdelen in één build: `"channels": {"Eng": {...}, "Int": {...}}`.

---

## In-game afwerking (standaard aan)

`build` en het commando `ingame` werken een ruwe opname af tot iets dat zich in de game gedraagt als de RST-motoren.
De maatstaf komt uit `refcompare.py` op 25 leesbare RST-zips (20 Exh, 5 Eng). Wat er gebeurt (`ingame.py`):

| probleem in ruwe/oude builds | RST (mediaan) | wat de afwerking doet |
|---|---|---|
| loop = 6 granules steeds herhaald, hoorbaar 'ratelend' (herhaling 0,37-0,83) | 0,005-0,02 | zoveel mogelijk verschillende cycli rond het loop-toerental, geordend als vloeiende keten; te weinig eigen materiaal: aanvullen uit de andere groep (Acc/Dec) of heen-en-terug, nooit een vast kort patroon |
| granules die geen hele cyclus zijn (pitchfout 10-90 cent) | ~1 cent | echte periode per granule gemeten (NCC met de volgende cyclus) en granules die nergens op lijken weggelaten |
| sweep = ruwe opname (M8: 101 s, 35 % oplopend) | 85-98 % oplopend, jitter 0,1-0,4 % | nieuwe sweep: granules gesorteerd op toerental, elke granule exact op zijn doel-rpm, crossfades, 0,25 % rpm per granule |
| niveau daalt met toerental en springt op en neer | Exh +1,2, Eng +2,5 dB per 1000 rpm | één vloeiende doelcurve voor loops en sweep (helling van de bron als die binnen het RST-bereik ligt, anders de mediaan); luidste Acc-loop -15 LUFS |
| Dec luider dan Acc, idle 7-12 dB boven Acc | Dec -3 (Exh) / -7 (Eng) dB, idle -11 dB | vaste verhoudingen per kanaal (`rel_db` bij Idle overschrijft) |
| veel energie onder 80 Hz (15-57 %), te dof (-6 tot -9,6 dB/oct) | vaste bodem rond 45-50 Hz, grondtoon erboven blijft; Exh Acc -4,6..-0,8 dB/oct | hoogdoorlaat 24 dB/oct op 0,45 x vuurfrequentie, max. 50 Hz; klankhelling alleen bijgestuurd als ze buiten het RST-bereik valt (max. 2,5 dB/oct) |
| xml: GranularBalanceMin altijd 0, NormEngineRPM-boost tot 25 %, trage blend | 0 -> 1 vanaf begin Dec-sweep, boost alleen < 5 % | `xml_ingame`: blend 600/800/2000, NormEngineRPM 1,35 -> 1 bij 5 %, balans-stap op Dec-sweep, MinRPM = idle, MasterVolume per motortype (Exh en Eng, zoals RST) |

Uitzetten: `"ingame": false` per kanaal in de config (oude bouw), `"xml_ingame": false` om de xml niet aan te raken.
Bijstellen: `"ingame_opts": {"target_lufs": -14, "tilt_max": 1.5, "cycle_even": 0.5, "loop_tol": 0.03}`; `peak_db`
werkt hier als niveauverschuiving t.o.v. -3. Alle opties en doelwaarden: [INGAME.md](INGAME.md). In ModLab: vinkje
"In-game afwerking" bij stap 06 en een keuze bij "Herbouwen".
De build-log noemt loops waar de opname te dun is ("weinig verschillende cycli") of buiten het opgenomen bereik ligt:
daar helpt alleen een betere/langere opname. Meet na met `refcompare.py --ref <RST-zips> --test <jouw zips>`.

## Stap 7: simulator + vergelijken met de opname (`sim.py`)

Speelt een gebouwde EngineSynth-bank offline af over een toerental/gas-verloop (benadering van de game-engine op
basis van FORMAT.md en de kanaal-xml), vergelijkt per toerentalvak niveau, klank (1/3-octaaf) en harmonischen
(motorordes) met de echte opname, en zoekt bouwinstellingen die dichter bij de opname komen (klankhelling Acc/Dec,
Dec-/idle-niveau, niveau-helling; grenzen blijven in het RST-bereik). Vertaling naar de herbouw: `gain_db`, idle,
`ingame_opts.tilt_extra` / `slope_extra` (nieuw in `ingame.py`). In ModLab: plugin `fh6_audiosim`
(pagina Audiomod-simulator, vinkje "7." op Automatische audiomod). Test: `python tests/test_fh6_audiosim.py`.
Aannames die een ijkrit in de game kan verfijnen: RPMSmoothing (tijdconstante in ms), de Throttle-volumecurve
(Dec klinkt daardoor in-game zachter), overgang idle-loop/granules.
