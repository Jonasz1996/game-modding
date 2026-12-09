# FH6 Vivid Photoreal (ReShade-preset)

Een ReShade-preset voor **Forza Horizon 6** met een levendige, fotorealistische look:
scherp beeld, rijke maar natuurlijke kleuren, diepere schaduwen, lichte nevel in de verte,
gloed rond zon en koplampen, en **oog-adaptatie**: na een donkere tunnel is de uitgang
even fel overbelicht, waarna het beeld zich aanpast.

Gemaakt voor: **4K, Ultra, 30 fps, SDR (geen HDR)**.

Bestand: [`FH6_VividPhotoreal.ini`](FH6_VividPhotoreal.ini)

---

## Eerst even eerlijk: wat ReShade wel en niet kan

ReShade is een filter over het eindbeeld. Het ziet alleen pixels (en soms de dieptebuffer),
geen auto's, wegen of weer.

| Wens | Wat deze preset doet |
|---|---|
| Scherp beeld | AMD CAS verscherpt zonder halo's, ook na DLSS/TAA. |
| Levendige kleuren | Lightroom + Vibrance: meer kleur in vale tinten, rijkere lucht en groen, iets warmere zon. |
| Schaduw | MXAO voegt contactschaduw toe (onder auto's, vangrails, bruggen). Heeft de dieptebuffer nodig. |
| Mist | AdaptiveFog geeft subtiele luchtperspectief-nevel in de verte. Heeft de dieptebuffer nodig. |
| Zon / verblinding | Bloom geeft gloed rond felle lichtbronnen. |
| Tunnel-verblinding | Oog-adaptatie in qUINT Bloom: donkere scènes worden opgehelderd, en bij het uitrijden is het beeld kort overbelicht. |
| **Regen / nat wegdek** | **Kan ReShade niet maken.** Regen, plassen en natte reflecties komen van het spel zelf (weer en seizoenen). De preset maakt die wel mooier: hogere highlights en contrast laten natte reflecties en spray meer opvallen. |

---

## Waarschuwing: online en anti-cheat

Forza Horizon 6 heeft een eigen anti-cheat die spelers blokkeert of verbant als
"known cheating software or other prohibited software" wordt gedetecteerd
([forza.net, anti-cheat update](https://forza.net/news/forza-horizon-6-anti-cheat-update)).
Playground zegt niet expliciet of ReShade daaronder valt. ReShade verandert geen speldata
en wordt veel gebruikt in Forza, maar **het risico is niet nul**.

Advies:
- Gebruik de standaard ReShade-versie, **niet** de versie "with full add-on support".
- Gebruik het vooral in singleplayer / offline. Bij twijfel ReShade uitzetten (of `dxgi.dll` hernoemen) voor ranked/Rivals/leaderboards.
- Let op: de standaard ReShade schakelt dieptebuffer-effecten (MXAO, AdaptiveFog) automatisch uit als er veel netwerkverkeer is (online sessies). Dat is een bewuste beveiliging van ReShade. Kleur, bloom, tunnel-adaptatie en verscherping blijven werken.

---

## Installatie

1. Download ReShade (6.8.0 of nieuwer) van [reshade.me](https://reshade.me).
2. Start de installer en kies `forzahorizon6.exe`.
   - **Steam:** `Steam\steamapps\common\Forza Horizon 6\`.
   - **Xbox app / Game Pass:** de spelmap staat vaak in een beschermde map (`WindowsApps`/`XboxGames`); zoek `forzahorizon6.exe` via de knop *Bladeren* in de Xbox app (Beheren → Bestanden). De Steam-versie is het makkelijkst.
3. Kies als rendering-API **DirectX 10/11/12**.
4. Vink deze effectpakketten aan:
   - **Standard effects** (voor DisplayDepth om de diepte te controleren)
   - **SweetFX by CeeJay.dk** (Vibrance, CAS)
   - **qUINT by Marty McFly** (MXAO, Bloom, Lightroom)
   - **OtisFX by Otis_Inf** (AdaptiveFog)
5. Klik door tot het einde (je mag in het laatste scherm alles laten aangevinkt).
6. Kopieer `FH6_VividPhotoreal.ini` naar dezelfde map als `forzahorizon6.exe`.
7. Start het spel, druk op **Home**, sla de tutorial over en kies bovenaan de preset `FH6_VividPhotoreal.ini`.

Effecten aan/uit: stel in het tabblad **Settings** een "Effect toggle key" in, handig om voor/na te vergelijken.
Na het afstellen in Settings **Performance mode** aanzetten: dat scheelt wat GPU-tijd.

---

## Spelinstellingen die erbij passen

- HDR **uit** in Windows én in het spel (de preset is voor SDR).
- **Motion blur** uit of laag, en het **in-game sharpening** op 0 of laag (CAS doet dat al).
- **Film grain** en **chromatic aberration** uit als het spel die heeft.
- 30 fps cap in het spel, VSync aan, zodat de framepacing stabiel blijft.
- Voor regen en natte wegen: speel in een regenachtig seizoen of kies regen bij een eigen event/Photo Mode, als het spel dat aanbiedt.

---

## Controleer de dieptebuffer (belangrijk voor schaduw en mist)

MXAO en AdaptiveFog werken alleen goed als ReShade de diepte goed leest.

1. Zet in het Home-menu tijdelijk **DisplayDepth** aan.
2. Goed: dichtbij is **zwart**, ver weg is **wit**, en het beeld staat rechtop.
3. Is het andersom (dichtbij wit)? Zet onderaan bij *Global preprocessor definitions* `RESHADE_DEPTH_INPUT_IS_REVERSED` op `0`.
4. Staat het op z'n kop? Zet `RESHADE_DEPTH_INPUT_IS_UPSIDE_DOWN` op `1`.
5. Is alles zwart? Kijk in het tabblad **Add-ons → Generic Depth** en kies een andere dieptebuffer (meestal de grootste met de meeste draw calls). Lukt het niet, of speel je online, zet MXAO en AdaptiveFog dan uit.
6. Zet DisplayDepth weer uit.

> Ik heb de preset niet zelf in FH6 kunnen testen. De diepte-instelling (reversed = 1) is een
> onderbouwde gok voor een modern DX12-spel; controleer hem met de stappen hierboven.

---

## Afstellen

| Wat wil je | Effect → instelling |
|---|---|
| Minder/meer scherp | CAS → `Sharpening` (0.4 – 0.9) |
| Minder/meer kleur | Vibrance → `Vibrance`, of Lightroom → `Global Vibrance` |
| Meer contrast | Lightroom → `Global Contrast` |
| Beeld te donker/licht | qUINT Bloom → `Bloom Scene Exposure Bias` (±0.2 per stap) |
| Tunnel-verblinding sterker | qUINT Bloom → `Adaptation Sensitivity` omhoog (0.5–0.6) |
| Tunnel-overgang sneller | qUINT Bloom → `Adaptation Speed` omhoog (1.5–2.5) |
| Minder gloed | qUINT Bloom → `Bloom Intensity` omlaag |
| Meer/minder mist | AdaptiveFog → `MaxFogFactor` (0.1 – 0.4) en `FogStart` |
| Schaduw donkerder | MXAO → `Ambient Occlusion Amount` |
| Meer fps | MXAO → `Sample Quality` naar Low, of MXAO helemaal uit |

## Prestaties (4K, 30 fps)

Ruwe volgorde van zwaarte: MXAO > qUINT Bloom > AdaptiveFog > de rest (bijna gratis).
MXAO staat op Medium bij 75% resolutie. Haal je geen stabiele 30 fps, zet MXAO dan eerst
op *Low* en daarna uit; de rest van de look blijft dan gewoon staan.

## Gebruikte shaders

- MXAO, Bloom, Lightroom: [qUINT](https://github.com/martymcmodding/qUINT) (Marty McFly)
- Vibrance, CAS: [SweetFX](https://github.com/CeeJayDK/SweetFX) (CeeJay.dk, CAS naar AMD FidelityFX)
- AdaptiveFog: [OtisFX](https://github.com/FransBouma/OtisFX) (Otis_Inf)
- DisplayDepth: [reshade-shaders](https://github.com/crosire/reshade-shaders) (crosire)

---

## Jonas' opgeschoonde preset (`FH6_Jonas_Clean.ini`)

Basis: Jonas' beste eigen `reshade.ini`, opgeschoond tegen crashes bij het opstarten.

- `Techniques` en `TechniqueSorting` bevatten alleen de 17 actieve effecten, zonder dubbele. Er worden dus geen honderden shaders meer meegeladen.
- `ReShade.ini` hierbij zet `SkipLoadingDisabledEffects=1`, zodat ReShade alleen de shaders uit de preset compileert. F10 = herladen, F9 = effecten aan/uit, Home = menu.
- Verscherpen (op verzoek van Jonas met drie scherpers, alle drie mild): CAS 0.45, AdaptiveSharpen met Jonas' eigen zachte waarden (curve_height 0.3), en NVIDIA ImageSharpening 0.20. Halo's of flikkerende randen? Zet eerst ImageSharpening uit, daarna AdaptiveSharpen, en zet CAS dan terug naar 0.70.
- Colourfulness 0.15 staat na Vibrance bij de kleur.
- CMAA_2 staat vóór de scherpers: eerst randen gladmaken, dan pas verscherpen.
- LevelsPlus eruit (deed bijna niets) en PD80 Filmic Adaptation eruit (botst met de tunneladaptatie van Bloom).
- Erbij: MXAO (schaduw), AdaptiveFog (nevel), qUINT Bloom met oog-adaptatie (zon en tunnelverblinding).
- Nat wegdek: Lightroom-highlights -0.16 → -0.08, zodat natte reflecties en spray minder worden afgevlakt.
- Kleurstapel blijft voorlopig: Lightroom, pColors, Vibrance, Colourfulness, DPX en Curves doen deels hetzelfde. Wordt het te fel of te contrastrijk, zet dan eerst DPX en daarna Curves uit.

### Installeren en extra tips

1. Kopieer `FH6_Jonas_Clean.ini` naar de map van `forzahorizon6.exe`.
2. Zet in je eigen `ReShade.ini` onder `[GENERAL]` `SkipLoadingDisabledEffects=1` (in het menu: Settings → **Load only enabled effects**). Gebruik de meegeleverde `ReShade.ini` alleen als voorbeeld: hij overschrijft anders je eigen toetsen en paden. Zet na het afstellen ook **Performance Mode** aan.
3. Dubbele namen in de oude ini (zoals `MXAO@MXAO.fx` naast `MXAO@qUINT_mxao.fx`) wijzen erop dat er meerdere shaderpakketten door elkaar in `reshade-shaders` staan. Haal pakketten die je niet gebruikt weg; nodig zijn: Standard, SweetFX, qUINT, prod80, OtisFX, het pakket met ImageSharpening en de pakketten met pColors, Clarity2 en CMAA_2.
4. Controleer de diepte met DisplayDepth (zie hierboven), anders doen MXAO en AdaptiveFog niets of iets raars.

Overlap om in de gaten te houden: verzadiging komt nu uit pColors (0.14), Vibrance (0.14), Lightroom (vibrance 0.09) en DPX; contrast uit Curves (0.20), Lightroom en DPX. DPX staat op sterkte 0.05 en doet dus weinig: de eerste kandidaat om uit te zetten. Clarity2 verscherpt ook een beetje, bovenop de drie scherpers.

Verder te proberen: zachte zon/koplampgloed via Bloom `BLOOM_INTENSITY` (nu 0.9), en tunnelverblinding sterker met `BLOOM_ADAPT_STRENGTH` 0.5–0.6. qUINT SSR (natte reflecties) is bij 4K/30 te zwaar en geeft artefacten.
