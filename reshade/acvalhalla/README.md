# ACV Vivid Photoreal (ReShade-preset)

Een ReShade-preset voor **Assassin's Creed Valhalla** met een levendige, fotorealistische look.
Valhalla heeft standaard een vrij vaal, wazig en groenig beeld. Deze preset haalt die waas weg:
diepere zwarttinten, meer contrast, rijkere lucht, zee en herfstkleuren, minder groene zweem,
iets warmer zonlicht, contactschaduw en een flinke maar nette verscherping.

Bestand: [`ACV_VividPhotoreal.ini`](ACV_VividPhotoreal.ini)

Bewust klein gehouden: **5 effecten aan, 1 optioneel (DOF)**, uit maar 3 effectpakketten.
Dezelfde pakketten als de FH6-preset, dus geen honderden shaders die het spel laten crashen.

---

## Eerst even eerlijk: "extreme resolutie upscaling"

ReShade is een filter over het eindbeeld. Het kan **geen** extra pixels of detail maken; het
kan alleen verscherpen (CAS). Echte extra scherpte komt van de resolutie waarop het spel rendert.
Zo haal je het meeste detail uit Valhalla:

| Methode | Wat het doet | Advies |
|---|---|---|
| **In-game Resolution Scale** (Graphics → Resolution Scale) | Rendert intern hoger dan je schermresolutie en schaalt terug (supersampling). Echt meer detail, minder trapjes en flikkering. | **De beste optie.** Probeer 120–150%. 200% is extreem zwaar. |
| **Adaptive Quality** | Verlaagt automatisch de kwaliteit/resolutie als de fps zakt. | **Uit** zetten, anders wordt het beeld wisselend zacht. |
| **CAS (in deze preset)** | Verscherpt het eindbeeld zonder halo's. | Staat al aan (0.75). |
| **DSR / DLDSR (Nvidia) of VSR (AMD)** | Laat de driver een hogere resolutie aanbieden. | In een VM met gestreamd beeld vaak niet beschikbaar of lastig; gebruik dan de in-game Resolution Scale. |
| **FSR 3 / DLSS-mods** | Valhalla heeft geen officiële DLSS/FSR. Er bestaan mods (sommige betaald via Patreon). | Alleen nodig als je fps tekort komt. Het maakt het beeld niet scherper dan native; sla over voor maximale scherpte. |

**Streaming via Moonlight:** de stream comprimeert het beeld, en dat kost juist fijn detail.
Zet in Moonlight de bitrate zo hoog als je netwerk aankan (bijv. 80–150 Mbps bij 4K) en
streamresolutie gelijk aan de spelresolutie. Dat scheelt vaak meer dan een extra shader.

---

## Wat de preset doet

| Effect | Pakket | Waarom bij Valhalla |
|---|---|---|
| **MXAO** | qUINT | Contactschaduw onder gebouwen, bomen, schepen en in hutten; maakt het beeld minder plat. Heeft de dieptebuffer nodig. |
| **Bloom** | qUINT | Zachte gloed rond zon, vuur en fakkels. Oog-adaptatie staat **uit**: Valhalla heeft zelf al automatische belichting. |
| **Lightroom** | qUINT | De kern van de look: waas weg (zwartpunt omlaag), meer contrast, groen minder fel en richting gras/mos, rijkere lucht en zee, warmere oranje tinten. |
| **Vibrance** | SweetFX | Meer kleur in vale tinten zonder huidtinten te oververzadigen. |
| **CAS** | SweetFX | Scherpte, vooral nodig omdat Valhalla's TAA het beeld zacht maakt. |
| **ADOF** (optioneel, staat uit) | qUINT | Filmische scherptediepte met bokeh voor screenshots. Alleen aanzetten voor foto's. |

Geen extra mist: Valhalla heeft zelf al veel volumetrische mist en nevel.

---

## Online en anti-cheat (Ubisoft Connect)

Valhalla is singleplayer en heeft geen anti-cheat die op ReShade let; ReShade wordt er al
jaren veel gebruikt. Wel:
- Gebruik de standaard ReShade-versie (niet "with full add-on support"), dan blijft alles netjes.
- De Ubisoft Connect-overlay (Shift+F2) kan soms botsen met het ReShade-menu (Home). Lukt het menu niet, zet dan de overlay uit in Ubisoft Connect.
- ReShade schakelt dieptebuffer-effecten automatisch uit bij veel netwerkverkeer. In Valhalla speelt dat normaal niet.

---

## Installatie

1. Download ReShade (6.x, nieuwste) van [reshade.me](https://reshade.me).
2. Start de installer en kies `ACValhalla.exe`.
   - **Ubisoft Connect:** meestal `C:\Program Files (x86)\Ubisoft\Ubisoft Game Launcher\games\Assassin's Creed Valhalla\`.
   - **Steam:** `Steam\steamapps\common\Assassin's Creed Valhalla\`.
3. Kies als rendering-API **DirectX 10/11/12**.
4. Vink **alleen** deze effectpakketten aan:
   - **Standard effects** (voor DisplayDepth)
   - **SweetFX by CeeJay.dk** (Vibrance, CAS)
   - **qUINT by Marty McFly** (MXAO, Bloom, Lightroom, DOF)
5. Klik door. In het laatste scherm mag je per pakket de shaders uitvinken die je niet nodig hebt (minder compileren, sneller opstarten).
6. Kopieer `ACV_VividPhotoreal.ini` naar dezelfde map als `ACValhalla.exe`.
7. Start het spel, druk op **Home**, sla de tutorial over en kies bovenaan `ACV_VividPhotoreal.ini`.

Effecten aan/uit: stel in **Settings** een "Effect toggle key" in om voor/na te vergelijken.
Na het afstellen **Performance mode** aanzetten.

---

## Spelinstellingen die erbij passen

- **Fullscreen** (niet borderless): na een update verloor ReShade in borderless de dieptebuffer, fullscreen loste het op ([reshade.me-forum](https://www.reshade.me/forum/troubleshooting/7859-solved-ac-valhalla-after-update-no-more-3d-no-more-depth-buffer)).
- **Resolution Scale** 120–150%, **Adaptive Quality** uit (zie boven).
- **Motion blur** uit, in-game **Depth of Field** aan laten (dat is mooi in cutscenes).
- HDR **uit** (de preset is voor SDR). Helderheid in het spel op standaard laten.
- Anti-aliasing op Hoog: dat is de TAA, en CAS compenseert de zachtheid.

---

## Controleer de dieptebuffer (voor MXAO en DOF)

1. Zet in het Home-menu tijdelijk **DisplayDepth** aan.
2. Goed: dichtbij is **zwart**, ver weg is **wit**, en het beeld staat rechtop.
3. Andersom (dichtbij wit)? Zet bij *Global preprocessor definitions* `RESHADE_DEPTH_INPUT_IS_REVERSED` op `0`.
4. Op z'n kop? Zet `RESHADE_DEPTH_INPUT_IS_UPSIDE_DOWN` op `1`.
5. Alles zwart? Eerst fullscreen proberen, daarna **Add-ons → Generic Depth** een andere buffer kiezen. Lukt het niet, zet MXAO dan uit; de rest van de look blijft werken.
6. Zet DisplayDepth weer uit.

> Ik heb de preset niet zelf in Valhalla kunnen testen. De diepte-instelling (reversed = 1)
> is een onderbouwde gok voor een DX12-spel van Ubisoft; controleer hem met de stappen hierboven.

---

## Foto-modus

Valhalla heeft een eigen Photo Mode. Voor extra mooie screenshots: zet daar **ADOF** aan.
Autofocus staat op het midden van het beeld. Wil je meer of minder vervaging, verander
`Far Plane Blur Curve` (lager = meer achtergrondvervaging) en `Bokeh Shape Radius`.
Zet ADOF uit tijdens gewoon spelen: het kost veel prestaties en vervaagt de omgeving.

---

## Afstellen

| Wat wil je | Effect → instelling |
|---|---|
| Minder/meer scherp | CAS → `Sharpening` (0.5 – 1.0) |
| Minder/meer kleur | Vibrance → `Vibrance`, of Lightroom → `Global Vibrance` |
| Nog minder waas | Lightroom → `Global Black Level` omhoog (10–14) |
| Meer contrast | Lightroom → `Global Contrast` |
| Minder groen | Lightroom → `Green Saturation` / `Green Exposure` omlaag |
| Warmer/kouder | Lightroom → `Global Temperature` |
| Minder gloed | qUINT Bloom → `Bloom Intensity` omlaag |
| Schaduw donkerder | MXAO → `Ambient Occlusion Amount` |
| Meer fps | MXAO → `Sample Quality` naar Low of uit; Resolution Scale omlaag |

## Prestaties

Ruwe volgorde van zwaarte: Resolution Scale (in het spel) >> ADOF > MXAO > Bloom > de rest
(bijna gratis). Valhalla is CPU- en GPU-zwaar; begin met Resolution Scale 100%, zet de preset aan,
en verhoog dan de schaal zolang de fps stabiel blijft.

## Gebruikte shaders

- MXAO, Bloom, Lightroom, ADOF: [qUINT](https://github.com/martymcmodding/qUINT) (Marty McFly)
- Vibrance, CAS: [SweetFX](https://github.com/CeeJayDK/SweetFX) (CeeJay.dk, CAS naar AMD FidelityFX)
- DisplayDepth: [reshade-shaders](https://github.com/crosire/reshade-shaders) (crosire)
