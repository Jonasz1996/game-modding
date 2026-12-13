"""Uitleg (NL/EN) bij de FH6-instellingen voor de GUI van fh6_settings.

Drie lagen:
  FILES     per bestand: onderwerp en wat het bestand regelt
  SETTINGS  per instelling: nette naam, uitleg, bereik voor een schuifje en of hij in de eenvoudige weergave hoort
  WORDS     woordenlijst om onbekende namen (CamelCase) toch leesbaar te maken

Opzoeken (describe) gaat van specifiek naar algemeen: '<bestand>:<naam>', dan '<naam>', dan een
automatische omschrijving. De betekenissen zijn afgeleid van de namen, de waarden in de game en wat
renderinstellingen in het algemeen doen; ze zijn niet door de ontwikkelaar gedocumenteerd.
"""
from __future__ import annotations

import re

TOPICS = [
    ("beeld", "Beeld en kleur", "Image and colour"),
    ("licht", "Licht en schaduw", "Lighting and shadows"),
    ("reflectie", "Reflecties", "Reflections"),
    ("lucht", "Lucht, weer en mist", "Sky, weather and fog"),
    ("detail", "Detail en afstand", "Detail and distance"),
    ("auto", "Auto's", "Cars"),
    ("water", "Water", "Water"),
    ("techniek", "Technisch (voorzichtig)", "Technical (careful)"),
]

# bestand (zonder map, kleine letters) -> (onderwerp, nl, en)
FILES = {
    "posteffects.xml": ("beeld", "Algemene nabewerking: FXAA, belichting (tonemap) en waterdruppels op de lens.",
                        "General post-processing: FXAA, exposure (tonemap) and water drops on the lens."),
    "filmgrain.xml": ("beeld", "Filmkorrel: een lichte ruis over het beeld zoals bij analoge film.",
                      "Film grain: light noise over the image, like analogue film."),
    "motionblur.xml": ("beeld", "Bewegingsonscherpte bij snelheid en draaien van de camera.",
                       "Motion blur when driving fast and when the camera turns."),
    "depthoffield.xml": ("beeld", "Scherptediepte: wazige achter- of voorgrond (vooral in cutscenes en fotomodus).",
                         "Depth of field: blurred background or foreground (mostly cutscenes and photo mode)."),
    "lenseffects.xml": ("beeld", "Lenseffecten: lens flares, strepen, bloom, chromatische aberratie en lensvervorming.",
                        "Lens effects: lens flares, streaks, bloom, chromatic aberration and lens distortion."),
    "lensflares.xml": ("beeld", "Vorm en kleur van de lens flares van zon en lampen.",
                       "Shape and colour of the lens flares from the sun and lights."),
    "timeofday.xml": ("beeld", "Kleur en licht van het beeld: bloom, contrast, helderheid, vignet, lichtstralen en "
                               "automatische belichting.",
                      "Image colour and light: bloom, contrast, brightness, vignette, light rays and auto exposure."),
    "photomodeeffectpresets.xml": ("beeld", "De filters en voorinstellingen van de fotomodus.",
                                   "The filters and presets of photo mode."),
    "highcontrastmode.xml": ("beeld", "Hoog-contrastmodus (toegankelijkheid).", "High contrast mode (accessibility)."),
    "imageprocessor.xml": ("beeld", "Beeldbewerking op de achtergrond.", "Background image processing."),
    "shadows.xml": ("licht", "Schaduwen van zon en maan: resolutie, afstand en zachtheid.",
                    "Sun and moon shadows: resolution, distance and softness."),
    "shadowmask.xml": ("licht", "Schaduwmasker: vooraf berekende schaduwen van de omgeving.",
                       "Shadow mask: precomputed shadows from the environment."),
    "closecontactshadows.xml": ("licht", "Kleine contactschaduwen (onder banden, tussen onderdelen).",
                                "Small contact shadows (under tyres, between parts)."),
    "indirectlight.xml": ("licht", "Indirect licht: licht dat terugkaatst van de omgeving.",
                          "Indirect light: light bouncing off the surroundings."),
    "gi.xml": ("licht", "Global illumination: hoe licht zich door de wereld verspreidt.",
               "Global illumination: how light spreads through the world."),
    "screenspaceindirectlight.xml": ("licht", "Indirect licht berekend op het scherm (SSGI).",
                                     "Indirect light computed on screen (SSGI)."),
    "lights.xml": ("licht", "Lampen: koplampen, straatverlichting en andere lichtbronnen.",
                   "Lights: headlights, street lights and other light sources."),
    "lightglow.xml": ("licht", "Gloed rond lampen.", "Glow around lights."),
    "forwardplus.xml": ("licht", "Hoeveel lampen tegelijk berekend worden (Forward+).",
                        "How many lights are calculated at once (Forward+)."),
    "fplusplus.xml": ("licht", "Uitbreiding van Forward+ voor lampen.", "Forward+ extension for lights."),
    "debuglighting.xml": ("techniek", "Debug-instellingen voor licht (ontwikkelaars).", "Lighting debug settings (developers)."),
    "ssr_fullscreen.xml": ("reflectie", "Schermreflecties (SSR) op natte wegen, lak en ramen.",
                           "Screen-space reflections (SSR) on wet roads, paint and windows."),
    "cubemap.xml": ("reflectie", "Cubemaps: de omgeving die in de lak en ramen weerspiegelt.",
                    "Cubemaps: the surroundings mirrored in paint and windows."),
    "realtimespecularprobe.xml": ("reflectie", "Reflectieprobes die tijdens het rijden worden bijgewerkt.",
                                  "Reflection probes updated while driving."),
    "groundreflection.xml": ("reflectie", "Reflecties op de grond (natte weg, plassen).",
                             "Reflections on the ground (wet road, puddles)."),
    "mirror.xml": ("reflectie", "Achteruitkijkspiegels.", "Rear-view mirrors."),
    "dxr_t10.xml": ("reflectie", "Ray tracing (DXR): reflecties en licht.", "Ray tracing (DXR): reflections and light."),
    "dxr_holland.xml": ("reflectie", "Ray tracing (DXR), extra instellingen.", "Ray tracing (DXR), extra settings."),
    "volumetricfog.xml": ("lucht", "Volumetrische mist en lichtbundels in de lucht.",
                          "Volumetric fog and light shafts in the air."),
    "presets.xml": ("lucht", "Weertypes op het vasteland en de kans dat het ene weer overgaat in het andere.",
                    "Weather types on the mainland and the chance one weather turns into another."),
    "presets_island.xml": ("lucht", "Weertypes op het eiland en de overgangskansen.",
                           "Weather types on the island and their transition chances."),
    "stormeffects.xml": ("lucht", "Stormeffecten (tropische storm, zandstorm) per seizoen en gebied.",
                         "Storm effects (tropical storm, dust storm) per season and area."),
    "skyzoneseffectsdefinitions.xml": ("lucht", "Weereffecten per luchtzone.", "Weather effects per sky zone."),
    "clouddefinitions.xml": ("lucht", "Wolkenlagen: snelheid, overgangen en schaduw.",
                             "Cloud layers: speed, transitions and shadow."),
    "sky.xml": ("lucht", "De lucht (koepel, zon, maan).", "The sky (dome, sun, moon)."),
    "smoothlod.xml": ("detail", "Overgang tussen detailniveaus (minder 'ploppen').",
                      "Transitions between detail levels (less pop-in)."),
    "distanttrees.xml": ("detail", "Bomen in de verte.", "Trees in the distance."),
    "megatexture.xml": ("detail", "Streaming van de grondtexturen.", "Streaming of the ground textures."),
    "occlusionculling.xml": ("detail", "Wat niet zichtbaar is niet tekenen (prestaties).",
                             "Not drawing what is hidden (performance)."),
    "crowd.xml": ("detail", "Publiek langs de weg.", "Crowds along the road."),
    "particles.xml": ("detail", "Deeltjes: stof, rook, vonken, spatten.", "Particles: dust, smoke, sparks, splashes."),
    "deformableterrain.xml": ("detail", "Vervormbare sneeuw en modder (sporen).", "Deformable snow and mud (tracks)."),
    "instancing.xml": ("techniek", "Veel dezelfde objecten tegelijk tekenen.", "Drawing many identical objects at once."),
    "generalscene.xml": ("detail", "Algemene scène-instellingen.", "General scene settings."),
    "characters.xml": ("detail", "Personages.", "Characters."),
    "hairscattering.xml": ("detail", "Haar van personages.", "Character hair."),
    "carrendering.xml": ("auto", "Hoe auto's getekend worden: lak, detail, vuil.", "How cars are drawn: paint, detail, dirt."),
    "carsharedresources.xml": ("auto", "Gedeelde bronnen voor auto's.", "Shared resources for cars."),
    "livery.xml": ("auto", "Liveries en lak.", "Liveries and paint."),
    "cockpit.xml": ("auto", "Cockpitweergave.", "Cockpit view."),
    "ocean.xml": ("water", "De zee.", "The sea."),
    "oceansettings.xml": ("water", "Golven en kleur van de zee.", "Waves and colour of the sea."),
    "puddledetector.xml": ("water", "Plassen op de weg.", "Puddles on the road."),
    "presentation.xml": ("detail", "Algemene beeldopbouw: regen en opspattend water, natte wegen, wind in bomen, "
                                   "texturgeheugen en dynamische resolutie.",
                         "General presentation: rain and water spray, wet roads, wind in trees, texture memory and "
                         "dynamic resolution."),
    "gamedriveneffects.xml": ("beeld", "Effecten die de game aanstuurt, zoals regen op het scherm en hoe snel die "
                                       "opdroogt.", "Game-driven effects such as rain on the screen and how fast it dries."),
    "sss.xml": ("licht", "Subsurface scattering: licht dat door huid en bladeren schijnt.",
                "Subsurface scattering: light shining through skin and leaves."),
    "materialidproperties.xml": ("techniek", "Eigenschappen per materiaal.", "Properties per material."),
    "materialsystemutil.xml": ("techniek", "Hulpinstellingen voor materialen.", "Material helper settings."),
    "renderingapi.xml": ("techniek", "Instellingen van de grafische API.", "Graphics API settings."),
    "renderdatabase.xml": ("techniek", "Renderdatabase.", "Render database."),
    "renderdatabasetools.xml": ("techniek", "Hulpmiddelen voor de renderdatabase (ontwikkelaars).",
                                "Render database tools (developers)."),
    "renderdatatest.xml": ("techniek", "Testinstellingen (ontwikkelaars).", "Test settings (developers)."),
    "earlydepthprocessor.xml": ("techniek", "Vroege dieptestap (prestaties).", "Early depth pass (performance)."),
    "assettypes.xml": ("techniek", "Soorten objecten.", "Asset types."),
    "decalmanager.xml": ("detail", "Stickers en sporen op de weg.", "Decals and marks on the road."),
    "globalrenderpaths.xml": ("techniek", "Renderpaden.", "Render paths."),
    "gameparticlesparameters.xml": ("detail", "Algemene deeltjesparameters.", "General particle parameters."),
    "optimisationzones.xml": ("techniek", "Zones met extra optimalisatie.", "Zones with extra optimisation."),
    "partitioning.xml": ("techniek", "Opdeling van de wereld (prestaties).", "World partitioning (performance)."),
    "frame.xml": ("techniek", "Volgorde van de renderstappen per beeld. Alleen aanpassen als je weet wat je doet.",
                  "Order of the render passes per frame. Only change if you know what you are doing."),
    "renderinit.xml": ("techniek", "Geheugenreservering van de GPU bij het starten.", "GPU memory allocation at start-up."),
    "settings.xml": ("techniek", "Lege instellingenlijst.", "Empty settings list."),
    "dynamicrendermodes.xml": ("techniek", "Rendermodi per situatie.", "Render modes per situation."),
    "shaderswitches.xml": ("techniek", "Shader-schakelaars.", "Shader switches."),
    "shaderoverrides.xml": ("techniek", "Shader-vervangingen.", "Shader overrides."),
    "texturedebug.xml": ("techniek", "Debug van texturen (ontwikkelaars).", "Texture debugging (developers)."),
    "userconfigselections": ("beeld", "Het grafische menu van de game plus verborgen waarden.",
                             "The game's graphics menu plus hidden values."),
}
DIR_TOPIC = {"weather": "lucht", "sky": "lucht", "timeofday": "beeld", "lensflare": "beeld", "water": "water",
             "tracks": "detail", "rendering": "techniek"}


def S(nl, en, hnl, hen, lo=None, hi=None, simple=True):
    return {"nl": nl, "en": en, "help_nl": hnl, "help_en": hen, "min": lo, "max": hi, "simple": simple}


SETTINGS = {
    # ---------------------------------------------------------- algemene schakelaars
    "Enabled": S("Aan", "Enabled", "Zet dit effect aan (true) of uit (false).", "Turns this effect on (true) or off (false)."),
    "Supported": S("Ondersteund", "Supported", "Of het effect beschikbaar is. Op false zetten schakelt het volledig uit.",
                   "Whether the effect is available. Setting false disables it completely."),
    "Active": S("Actief", "Active", "Zet dit onderdeel aan of uit.", "Turns this part on or off."),
    # ---------------------------------------------------------- PostEffects
    "FXAAEnabled": S("FXAA", "FXAA", "Snelle anti-aliasing die randen gladder maakt maar het beeld iets wazig maakt. "
                     "Met DLSS/TAA meestal niet nodig.", "Fast anti-aliasing that smooths edges but softens the image. "
                     "Usually not needed with DLSS/TAA."),
    "DisplayWaterOnLens": S("Druppels op de lens", "Water drops on lens", "Regendruppels op het scherm in de "
                            "buitencamera's.", "Rain drops on screen in exterior cameras."),
    "IncludeTransparenciesInDOF": S("Doorzichtig in scherptediepte", "Transparencies in DoF",
                                    "Neemt doorzichtige objecten mee in de scherptediepte.",
                                    "Includes transparent objects in depth of field.", simple=False),
    "ExposureShiftScale": S("Belichtingsverschuiving", "Exposure shift", "Hoe sterk de game de belichting aanpast "
                            "tussen licht en donker. Lager = rustiger, minder 'pompen' van de helderheid.",
                            "How strongly the game shifts exposure between light and dark. Lower = calmer, less "
                            "brightness pumping.", 0, 2),
    "ResolutionScale": S("Resolutieschaal", "Resolution scale", "Interne resolutie van dit effect (1.0 = volledig).",
                         "Internal resolution of this effect (1.0 = full).", 0.25, 1),
    # ---------------------------------------------------------- FilmGrain
    "filmgrain.xml:Enabled": S("Filmkorrel aan", "Film grain on", "Zet de filmkorrel aan of uit. Uit = schoner beeld.",
                               "Turns film grain on or off. Off = cleaner image."),
    "Animated": S("Bewegend", "Animated", "De korrel verandert elk beeld (zoals echte film).",
                  "The grain changes every frame (like real film)."),
    "Strength": S("Sterkte", "Strength", "Hoe zichtbaar de korrel is. 0 = niets, 0.15 = subtiel, 0.5 = sterk.",
                  "How visible the grain is. 0 = none, 0.15 = subtle, 0.5 = strong.", 0, 1),
    "GrainSize": S("Korrelgrootte", "Grain size", "Grootte van de korrels in pixels.", "Size of the grains in pixels.", 1, 6),
    "Chromatic": S("Gekleurde korrel", "Coloured grain", "Korrel in kleur in plaats van grijs.",
                   "Coloured grain instead of grey."),
    "ChromaticVariance": S("Kleurvariatie", "Colour variance", "Hoeveel de kleur van de korrels verschilt.",
                           "How much the grain colour varies.", 0, 1, simple=False),
    "LumResponse": S("Reactie op helderheid", "Luminance response", "Hoeveel minder korrel in heldere delen.",
                     "How much less grain in bright areas.", 0, 1, simple=False),
    # ---------------------------------------------------------- MotionBlur
    "motionblur.xml:Supported": S("Motion blur beschikbaar", "Motion blur available",
                                  "false = motion blur helemaal uit, ongeacht het menu.",
                                  "false = motion blur fully off, regardless of the menu."),
    "Amount": S("Hoeveelheid", "Amount", "Sterkte van de bewegingsonscherpte. 0 = uit, 0.33 = kort, 1.0 = lang.",
                "Strength of the motion blur. 0 = off, 0.33 = short, 1.0 = long.", 0, 1.5),
    "Length": S("Lengte", "Length", "Hoe lang de vegen zijn bij snelheid.", "How long the streaks are at speed.", 0, 1),
    "Samples": S("Kwaliteit (samples)", "Quality (samples)", "Meer samples = gladdere blur, kost meer GPU.",
                 "More samples = smoother blur, costs more GPU.", 3, 32),
    "GammaPowerDay": S("Sterkte overdag", "Strength by day", "Hoe sterk de blur overdag oplicht.",
                       "How strongly the blur shows by day.", 1, 40, simple=False),
    "GammaPowerNight": S("Sterkte 's nachts", "Strength at night", "Hoe sterk de blur 's nachts oplicht.",
                         "How strongly the blur shows at night.", 1, 40, simple=False),
    # ---------------------------------------------------------- DepthOfField
    "depthoffield.xml:Enabled": S("Scherptediepte aan", "Depth of field on", "Wazige achter-/voorgrond aan of uit.",
                                  "Blurred background/foreground on or off."),
    "RingCount": S("Kwaliteit (ringen)", "Quality (rings)", "Meer ringen = mooiere bokeh, zwaarder.",
                   "More rings = nicer bokeh, heavier.", 1, 8),
    "BlendFactor": S("Overvloeien", "Blend factor", "Hoe zacht scherp en wazig in elkaar overlopen.",
                     "How softly sharp and blurred areas blend.", 0, 1, simple=False),
    # ---------------------------------------------------------- LensEffects
    "FlaresEnabled": S("Lens flares", "Lens flares", "Lichtvlekken als je in de zon of lampen kijkt.",
                       "Light spots when looking into the sun or lights."),
    "StreaksEnabled": S("Lichtstrepen", "Light streaks", "Strepen rond felle lichten (anamorfisch effect).",
                        "Streaks around bright lights (anamorphic effect)."),
    "BloomEnabled": S("Bloom", "Bloom", "Gloed rond heldere delen van het beeld.", "Glow around bright parts of the image."),
    "ChromaticAberrationEnabled": S("Chromatische aberratie", "Chromatic aberration", "Gekleurde randen aan de "
                                    "zijkanten van het beeld. Uit = scherper.", "Coloured fringes at the edges of the "
                                    "image. Off = sharper."),
    "LensDistortionEnabled": S("Lensvervorming", "Lens distortion", "Lichte bolling van het beeld zoals een echte lens.",
                               "Slight bulging of the image like a real lens."),
    "IntensityScale": S("Intensiteit", "Intensity", "Algemene sterkte van dit lenseffect.",
                        "Overall strength of this lens effect.", 0, 3),
    "Intensity": S("Intensiteit", "Intensity", "Sterkte van dit effect.", "Strength of this effect.", 0, 3),
    # ---------------------------------------------------------- TimeOfDay (posteffects)
    "bloom.bloomCutoff": S("Bloom-drempel", "Bloom threshold", "Vanaf welke helderheid iets gaat gloeien. Hoger = "
                           "minder bloom.", "Brightness at which things start to glow. Higher = less bloom.", 0, 3),
    "bloom.bloomScale": S("Bloom-sterkte", "Bloom strength", "Hoe fel de gloed is.", "How strong the glow is.", 0, 3),
    "bloom.bloomPersist": S("Bloom-naloop", "Bloom persistence", "Hoe lang de gloed blijft hangen.",
                            "How long the glow lingers.", 0, 0.1, simple=False),
    "motionBlur.motionBlurAmount": S("Motion blur", "Motion blur", "Extra bewegingsonscherpte.", "Extra motion blur.", 0, 1),
    "desat.desaturateAmount": S("Kleurverzadiging", "Saturation", "1 = volle kleur, lager = fletser/grijzer.",
                                "1 = full colour, lower = duller/greyer.", 0, 1.5),
    "tonemapDelay.val": S("Belichtingsvertraging", "Exposure delay", "Hoe snel de ogen 'wennen' bij tunnels en "
                          "schaduw. Hoger = trager.", "How fast the eyes adapt in tunnels and shade. Higher = slower.",
                          0, 0.5),
    "cameraExposureRange.minval": S("Minimale belichting", "Minimum exposure", "Hoe donker de automatische belichting "
                                    "mag gaan.", "How dark auto exposure may go.", -6, 2),
    "cameraExposureRange.maxval": S("Maximale belichting", "Maximum exposure", "Hoe licht de automatische belichting "
                                    "mag gaan.", "How bright auto exposure may go.", 0, 10),
    "filmicTone.white": S("Witpunt", "White point", "Helderheid die als puur wit wordt getoond.",
                          "Brightness shown as pure white.", 0.5, 2),
    "filmicTone.shoulderStrength": S("Hooglichten (schouder)", "Highlights (shoulder)", "Hoe zacht felle delen "
                                     "afgevlakt worden. Hoger = minder uitgebeten lucht.",
                                     "How softly highlights roll off. Higher = less blown-out sky.", 0, 1),
    "filmicTone.linearStrength": S("Middentonen", "Midtones", "Sterkte van de middentonen.", "Strength of the midtones.",
                                   0, 0.2, simple=False),
    "filmicTone.toeStrength": S("Schaduwen (teen)", "Shadows (toe)", "Hoe diep de schaduwen zijn. Hoger = meer contrast "
                                "in donkere delen.", "How deep shadows are. Higher = more contrast in dark areas.", 0, 1),
    "filmicTone.exposure": S("Belichting", "Exposure", "Algemene helderheid van het beeld.", "Overall image brightness.",
                             0, 1),
    "vignette.vignettePower": S("Vignet", "Vignette", "Donkere hoeken. Hoger = kleiner vignet (minder donker).",
                                "Dark corners. Higher = smaller vignette (less dark).", 0, 10),
    "lightrays.enabled": S("Lichtstralen", "Light rays", "Zonnestralen (god rays) aan (1) of uit (0).",
                           "Sun rays (god rays) on (1) or off (0)."),
    "lightrays.intensity": S("Lichtstralen-sterkte", "Light ray strength", "Hoe fel de zonnestralen zijn.",
                             "How bright the sun rays are.", 0, 2),
    "lightrays.lengthScale": S("Lichtstralen-lengte", "Light ray length", "Hoe lang de zonnestralen zijn.",
                               "How long the sun rays are.", 0, 2),
    "brightness.value": S("Helderheid", "Brightness", "0.5 = standaard. Hoger = lichter.", "0.5 = default. Higher = "
                          "brighter.", 0, 1),
    "contrast.value": S("Contrast", "Contrast", "0.5 = standaard. Hoger = meer contrast.", "0.5 = default. Higher = more "
                        "contrast.", 0, 1),
    # ---------------------------------------------------------- weer
    "AllowedTransition.chance": S("Kans op deze overgang", "Chance of this transition", "Relatieve kans dat het weer "
                                  "van het eerste naar het tweede type gaat. 0 = nooit, 1 = normaal, 2 = dubbel zo vaak.",
                                  "Relative chance the weather changes from the first to the second type. 0 = never, "
                                  "1 = normal, 2 = twice as often.", 0, 3),
    "RainDefinition.TorrentialRainThreshold": S("Drempel stortregen", "Torrential rain threshold", "Vanaf welke "
                                                "regensterkte het stortregen-effect start. Lager = vaker stortregen. "
                                                "Origineel 1.0.", "Rain strength at which the torrential effect starts. "
                                                "Lower = more torrential rain. Original 1.0.", 0, 1),
    "Preset.lighting": S("Licht bij dit weer", "Lighting for this weather", "Welke lichtinstelling bij dit weertype "
                         "hoort (bv. Clear, Threatening, Storm3).", "Which lighting set this weather uses "
                         "(e.g. Clear, Threatening, Storm3).", simple=False),
    "Preset.cloudScape": S("Wolken bij dit weer", "Clouds for this weather", "Welke wolkenset bij dit weertype hoort.",
                           "Which cloud set this weather uses.", simple=False),
    "Preset.severity": S("Zwaarte", "Severity", "Clear, Cloudy, Threatening of Storm.", "Clear, Cloudy, Threatening or "
                         "Storm.", simple=False),
    "CloudLayer.speed": S("Wolkensnelheid", "Cloud speed", "Hoe snel deze wolkenlaag beweegt.",
                          "How fast this cloud layer moves.", 0, 5),
    # ---------------------------------------------------------- volumetrische mist
    "volumetricfog.xml:Enabled": S("Volumetrische mist aan", "Volumetric fog on", "Mist en lichtbundels in de lucht.",
                                   "Fog and light shafts in the air."),
    "GlobalFogAlphaScale": S("Mistdichtheid", "Fog density", "Hoe dik de mist overal is. Lager = helderder zicht.",
                             "How thick the fog is everywhere. Lower = clearer view.", 0, 2),
    "InternalIntensityBoost": S("Mist-helderheid", "Fog brightness", "Hoe fel de mist door licht oplicht.",
                                "How brightly fog is lit.", 0, 4),
    "DistanceScale": S("Mistafstand", "Fog distance", "Hoe ver de mist reikt.", "How far the fog reaches.", 0, 4),
    "HalfRes": S("Halve resolutie", "Half resolution", "Mist op halve resolutie: sneller, iets minder scherp.",
                 "Fog at half resolution: faster, slightly less sharp."),
    "NumCellsX": S("Rasterbreedte", "Grid width", "Detail van de mist (breedte). Hoger = mooier, zwaarder.",
                   "Fog detail (width). Higher = nicer, heavier.", 32, 256, simple=False),
    "NumCellsY": S("Rasterhoogte", "Grid height", "Detail van de mist (hoogte).", "Fog detail (height).", 16, 256,
                   simple=False),
    "NumCellsZ": S("Rasterdiepte", "Grid depth", "Detail van de mist (diepte).", "Fog detail (depth).", 16, 256,
                   simple=False),
    # ---------------------------------------------------------- UserConfigSelections (verborgen waarden)
    "FollowLowFOV": S("FOV achtervolg laag", "Chase cam low FOV", "Kijkhoek van de lage achtervolgcamera in graden. "
                      "Hoger = breder beeld en gevoel van snelheid.", "Field of view of the low chase camera in degrees. "
                      "Higher = wider view and more sense of speed.", 30, 110),
    "FollowHighFOV": S("FOV achtervolg hoog", "Chase cam high FOV", "Kijkhoek van de hoge achtervolgcamera.",
                       "Field of view of the high chase camera.", 30, 110),
    "DriverFOV": S("FOV bestuurder (met stuur)", "Driver FOV (with wheel)", "Kijkhoek van de cockpitcamera met stuur "
                   "in beeld.", "Field of view of the cockpit camera with the wheel visible.", 30, 110),
    "DriverNoWheelFOV": S("FOV bestuurder (zonder stuur)", "Driver FOV (no wheel)", "Kijkhoek van de cockpitcamera "
                          "zonder stuur.", "Field of view of the cockpit camera without wheel.", 30, 110),
    "HoodFOV": S("FOV motorkap", "Hood FOV", "Kijkhoek van de motorkapcamera.", "Field of view of the hood camera.", 30, 110),
    "BumperHighFOV": S("FOV bumper", "Bumper FOV", "Kijkhoek van de bumpercamera.", "Field of view of the bumper camera.",
                       30, 110),
    "MirrorResolution": S("Spiegelresolutie", "Mirror resolution", "Scherpte van de achteruitkijkspiegel in pixels.",
                          "Sharpness of the rear-view mirror in pixels.", 128, 1024),
    "MirrorFarDistance": S("Spiegelafstand", "Mirror distance", "Hoe ver je in de spiegel ziet (meter).",
                           "How far you see in the mirror (metres).", 200, 5000),
    "MaxCarsInMirror": S("Auto's in spiegel", "Cars in mirror", "Maximaal aantal auto's in de spiegel.",
                         "Maximum number of cars in the mirror.", 0, 16),
    "WindshieldReflectionResolution": S("Voorruitreflectie", "Windshield reflection", "Resolutie van de reflectie in "
                                        "de voorruit.", "Resolution of the windshield reflection.", 128, 2048),
    "EnableWindshieldReflections": S("Voorruitreflecties", "Windshield reflections", "Reflecties in de voorruit aan of "
                                     "uit.", "Windshield reflections on or off."),
    "CubemapDrawDistanceScalar": S("Reflectie-afstand", "Reflection distance", "Hoe ver de omgeving in reflecties "
                                   "getekend wordt.", "How far the surroundings are drawn in reflections.", 0.5, 6),
    "GlobalSpecularCubemapResolution": S("Reflectieresolutie", "Reflection resolution", "Resolutie van de "
                                         "omgevingsreflecties.", "Resolution of environment reflections.", 128, 2048),
    "TAASharpness": S("TAA-scherpte", "TAA sharpness", "Verscherping bij TAA (0 tot 1).", "Sharpening with TAA (0 to 1).",
                      0, 1),
    "DLSSSharpness": S("DLSS-scherpte", "DLSS sharpness", "Verscherping bij DLSS (0 tot 1).",
                       "Sharpening with DLSS (0 to 1).", 0, 1),
    "DLAASharpness": S("DLAA-scherpte", "DLAA sharpness", "Verscherping bij DLAA.", "Sharpening with DLAA.", 0, 1),
    "CASSharpness": S("CAS-scherpte", "CAS sharpness", "AMD contrast-adaptieve verscherping.",
                      "AMD contrast adaptive sharpening.", 0, 1),
    "UIScale": S("Grootte menu/HUD", "UI/HUD scale", "Grootte van menu's en HUD.", "Size of menus and HUD.", 0.5, 1.5),
    "ResolutionWidth": S("Resolutie breedte", "Resolution width", "Breedte in pixels.", "Width in pixels."),
    "ResolutionHeight": S("Resolutie hoogte", "Resolution height", "Hoogte in pixels.", "Height in pixels."),
    "ParticleRateScale": S("Hoeveelheid deeltjes", "Particle amount", "Meer of minder rook, stof en spatten.",
                           "More or less smoke, dust and splashes.", 0, 2),
    "KeepCarsClean": S("Auto's schoon houden", "Keep cars clean", "1 = auto's worden niet vuil.",
                       "1 = cars do not get dirty."),
}

WORDS = {
    "shadow": ("schaduw", "shadow"), "shadows": ("schaduwen", "shadows"), "resolution": ("resolutie", "resolution"),
    "distance": ("afstand", "distance"), "dist": ("afstand", "distance"), "scale": ("schaal", "scale"),
    "intensity": ("intensiteit", "intensity"), "enabled": ("aan", "enabled"), "enable": ("aanzetten", "enable"),
    "max": ("max", "max"), "min": ("min", "min"), "quality": ("kwaliteit", "quality"), "samples": ("samples", "samples"),
    "blur": ("vervaging", "blur"), "fog": ("mist", "fog"), "light": ("licht", "light"), "lights": ("lampen", "lights"),
    "reflection": ("reflectie", "reflection"), "reflections": ("reflecties", "reflections"), "car": ("auto", "car"),
    "cars": ("auto's", "cars"), "mirror": ("spiegel", "mirror"), "count": ("aantal", "count"), "size": ("grootte", "size"),
    "radius": ("straal", "radius"), "strength": ("sterkte", "strength"), "color": ("kleur", "colour"),
    "colour": ("kleur", "colour"), "speed": ("snelheid", "speed"), "start": ("begin", "start"), "end": ("einde", "end"),
    "fade": ("vervagen", "fade"), "update": ("bijwerken", "update"), "rate": ("tempo", "rate"), "noise": ("ruis", "noise"),
    "sun": ("zon", "sun"), "sky": ("lucht", "sky"), "cloud": ("wolk", "cloud"), "water": ("water", "water"),
    "rain": ("regen", "rain"), "snow": ("sneeuw", "snow"), "night": ("nacht", "night"), "day": ("dag", "day"),
    "near": ("dichtbij", "near"), "far": ("ver", "far"), "detail": ("detail", "detail"), "texture": ("textuur", "texture"),
    "height": ("hoogte", "height"), "width": ("breedte", "width"), "depth": ("diepte", "depth"), "bias": ("bias", "bias"),
    "threshold": ("drempel", "threshold"), "jitter": ("jitter", "jitter"), "cascade": ("cascade", "cascade"),
    "soft": ("zacht", "soft"), "half": ("half", "half"), "res": ("resolutie", "resolution"), "tree": ("boom", "tree"),
    "trees": ("bomen", "trees"), "brightness": ("helderheid", "brightness"), "contrast": ("contrast", "contrast"),
    "exposure": ("belichting", "exposure"), "vignette": ("vignet", "vignette"), "bloom": ("bloom", "bloom"),
    "chance": ("kans", "chance"), "amount": ("hoeveelheid", "amount"), "power": ("kracht", "power"),
}

def _split(name):
    name = name.split(".")[-1]
    return [w for w in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|[A-Z]+|\d+", name) if w]


def humanize(name):
    """('mooie NL-naam', 'nice EN name') voor een onbekende instelling."""
    words = _split(name)
    nl = " ".join(WORDS.get(w.lower(), (w.lower(), w.lower()))[0] for w in words) or name
    en = " ".join(WORDS.get(w.lower(), (w.lower(), w.lower()))[1] for w in words) or name
    return nl[:1].upper() + nl[1:], en[:1].upper() + en[1:]


def setting_name(field):
    """Naam waaronder een veld in SETTINGS staat: 'Amount' voor <property id="QualitySettings.Amount" value=..>,
    'bloom.bloomScale' voor <bloom bloomScale=..>, 'HoodFOV' voor <HoodFOV value=..> in UserConfigSelections."""
    last = field["path"][-1]
    if "[" in last and field["attr"] == "value":
        inner = last[last.index("[") + 1:-1]
        return inner.split(".")[-1]
    tag = last.split("[")[0]
    if field["attr"] == "value" and len(field["path"]) >= 2 and field["path"][-2] == "settings":
        return tag
    return f"{tag}.{field['attr']}"


def file_info(rel):
    name = rel.rsplit("/", 1)[-1].lower()
    if name in FILES:
        t, nl, en = FILES[name]
        return {"topic": t, "nl": nl, "en": en, "known": True}
    d = rel.split("/")[0].lower() if "/" in rel else ""
    nl, en = humanize(name.rsplit(".", 1)[0])
    return {"topic": DIR_TOPIC.get(d, "techniek"), "nl": nl, "en": en, "known": False}


def describe(rel, field):
    """Uitleg voor één veld: {nl, en, help_nl, help_en, min, max, simple, known}."""
    fname = rel.rsplit("/", 1)[-1].lower()
    name = setting_name(field)
    info = SETTINGS.get(f"{fname}:{name}") or SETTINGS.get(name)
    if info:
        return {**info, "name": name, "known": True}
    m = re.match(r"DLC\d+(.+)", name)
    if m and SETTINGS.get(m.group(1)):
        i = SETTINGS[m.group(1)]
        return {**i, "nl": i["nl"] + " (uitbreiding)", "en": i["en"] + " (expansion)",
                "help_nl": i["help_nl"] + " Geldt voor de uitbreiding (DLC).",
                "help_en": i["help_en"] + " Applies to the expansion (DLC).", "name": name, "known": True}
    nl, en = humanize(name)
    return {"nl": nl, "en": en, "help_nl": "", "help_en": "", "min": None, "max": None, "simple": False,
            "known": False, "name": name}


def mod_notes(text):
    """Commentaarregels van modmakers ('made by …', 'tweak: …')."""
    out = []
    for m in re.finditer(r"<!--(.*?)-->", text, re.S):
        c = " ".join(m.group(1).split())
        if re.search(r"made by|tweak|base:|mod\b", c, re.I) and len(c) < 300:
            out.append(c)
    return out[:5]


# =====================================================================================================
# Aanvulling 13-12: de overige Rendering-bestanden uit mediapc (talya1412-mod en eigen tweaks)
# =====================================================================================================
SETTINGS.update({
    # ---------------------------------------------------------- CarRendering
    "carrendering.xml:DriverCullDistance": S("Bestuurder zichtbaar tot", "Driver visible up to", "Tot hoeveel meter je de "
        "bestuurder in andere auto's ziet.", "Distance in metres at which drivers in other cars are drawn.", 0, 200),
    "carrendering.xml:GlossScaleAmount": S("Glans van de lak", "Paint gloss", "Hoe glanzend de lak is. Lager = "
        "matter.", "How glossy the paint is. Lower = more matte.", 0, 1),
    "carrendering.xml:DisableCarDamage": S("Schade uit", "Disable damage", "true = auto's krijgen geen zichtbare "
        "schade.", "true = cars show no visual damage."),
    "carrendering.xml:DisableWindshieldRain": S("Geen regen op voorruit", "No rain on windshield",
        "true = geen regendruppels op de voorruit in de cockpit.", "true = no rain drops on the windshield in cockpit."),
    "carrendering.xml:DisableWindshieldReflection": S("Geen voorruitreflectie", "No windshield reflection",
        "true = geen spiegeling van het dashboard in de voorruit.", "true = no dashboard reflection in the windshield."),
    "carrendering.xml:ForcePristineCar": S("Altijd schone auto", "Always pristine car", "true = je auto wordt nooit "
        "vuil of beschadigd.", "true = your car never gets dirty or damaged."),
    "carrendering.xml:WindshieldRefractionEnabled": S("Voorruit-breking", "Windshield refraction", "Lichte vervorming "
        "door het glas van de voorruit. De mod zet dit uit voor een helder cockpitbeeld.", "Slight distortion through "
        "the windshield glass. The mod turns it off for a clear cockpit view."),
    "carrendering.xml:HeadlightRefractionEnabled": S("Koplamp-breking", "Headlight refraction", "Lichtbreking in het "
        "glas van de koplampen.", "Light refraction in the headlight glass.", simple=False),
    "carrendering.xml:AllowShadowCastingForNonPlayerCarLights": S("Schaduw van andermans koplampen",
        "Shadows from other cars' lights", "Koplampen van andere auto's werpen ook schaduw. Mooier, iets zwaarder.",
        "Other cars' headlights also cast shadows. Nicer, slightly heavier."),
    "MaxDustThicknessPercentageFront": S("Max. stof voorkant", "Max dust front", "Hoe vuil de voorkant maximaal wordt "
        "(0 tot 1).", "How dirty the front can get (0 to 1).", 0, 1),
    "MaxDustThicknessPercentageBottom": S("Max. stof onderkant", "Max dust bottom", "Hoe vuil de onderkant maximaal "
        "wordt (0 tot 1).", "How dirty the bottom can get (0 to 1).", 0, 1),
    # ---------------------------------------------------------- GI
    "FoliageIndirectScale": S("Indirect licht op bladeren", "Indirect light on foliage", "Hoe sterk bomen en struiken "
        "terugkaatsend licht krijgen.", "How much bounced light trees and bushes receive.", 0, 2),
    "FoliageGIScale": S("Belichting bladeren", "Foliage lighting", "Algemene lichtsterkte op begroeiing.",
                        "Overall light level on vegetation.", 0, 2),
    "CarSpecAOIntensity": S("Schaduw in de lak", "Shadowing in paint", "Hoe donker de reflecties in hoeken en "
        "naden van de auto zijn. Lager = zachter.", "How dark reflections are in the car's corners and seams. "
        "Lower = softer.", 0, 1.5),
    "SnowReflection": S("Reflectie van sneeuw", "Snow reflection", "Hoeveel licht sneeuw terugkaatst.",
                        "How much light snow reflects.", 0, 1),
    "FoamReflection": S("Reflectie van schuim", "Foam reflection", "Hoeveel licht schuim op water terugkaatst.",
                        "How much light foam on water reflects.", 0, 1),
    "SkyContributionScale": S("Licht uit de lucht", "Sky light", "Hoeveel de lucht de wereld verlicht.",
                              "How much the sky lights the world.", 0, 2),
    "SkidLumScale": S("Helderheid remsporen", "Skid mark brightness", "Hoe licht of donker remsporen zijn.",
                      "How light or dark skid marks are.", 0, 3),
    "SkidAlphaScale": S("Zichtbaarheid remsporen", "Skid mark visibility", "Hoe duidelijk remsporen zijn.",
                        "How visible skid marks are.", 0, 1.5),
    # ---------------------------------------------------------- GroundReflection / Ocean / PuddleDetector
    "groundreflection.xml:Resolution": S("Resolutie grondreflectie", "Ground reflection resolution", "Deler van de "
        "resolutie: lager getal = scherpere reflectie op natte weg, zwaarder.", "Resolution divisor: lower number = "
        "sharper reflection on wet road, heavier.", 1, 16),
    "EnableBlur": S("Vervagen", "Blur", "Reflectie licht vervagen (natuurlijker).", "Slightly blur the reflection "
                    "(more natural)."),
    "MirrorReflectionScale": S("Sterkte waterreflectie", "Water reflection strength", "Hoe sterk de omgeving in het "
        "water spiegelt.", "How strongly the surroundings mirror in the water.", 0, 3),
    "WaterPrePassOpaqueAlpha": S("Doorzichtigheid water", "Water transparency", "Lager = helderder, doorzichtiger "
        "water.", "Lower = clearer, more transparent water.", 0, 1),
    "PuddleSlopeMultiply": S("Plassen op hellingen", "Puddles on slopes", "Hoe makkelijk plassen ontstaan op "
        "schuine stukken.", "How easily puddles form on slopes.", 0, 1),
    "RainMaskInfluence": S("Invloed regen op plassen", "Rain influence on puddles", "Hoe sterk regen de plassen "
        "bepaalt.", "How strongly rain drives puddles.", 0, 1),
    "puddledetector.xml:Height": S("Plashoogte", "Puddle height", "Hoe hoog plassen komen. Hoger = meer en grotere "
        "plassen.", "How high puddles fill. Higher = more and bigger puddles.", 0, 1),
    # ---------------------------------------------------------- Presentation
    "StreamingPoolSizeMB": S("Texturgeheugen (MB)", "Texture memory (MB)", "Geheugen voor het streamen van texturen. "
        "Hoger = minder wazige texturen, meer VRAM.", "Memory for texture streaming. Higher = fewer blurry textures, "
        "more VRAM.", 512, 8192),
    "RainEmissionScale_ExteriorDay": S("Regen overdag (buiten)", "Rain by day (outside)", "Hoeveel regendruppels "
        "overdag in de buitencamera's.", "Amount of rain drops by day in outside cameras.", 0, 5),
    "RainEmissionScale_ExteriorNight": S("Regen 's nachts (buiten)", "Rain at night (outside)", "Hoeveel "
        "regendruppels 's nachts in de buitencamera's.", "Amount of rain drops at night in outside cameras.", 0, 5),
    "RainEmissionScale_InteriorDay": S("Regen overdag (cockpit)", "Rain by day (cockpit)", "Hoeveel regen overdag in "
        "de cockpit.", "Amount of rain by day in cockpit.", 0, 5),
    "RainEmissionScale_InteriorNight": S("Regen 's nachts (cockpit)", "Rain at night (cockpit)", "Hoeveel regen 's "
        "nachts in de cockpit.", "Amount of rain at night in cockpit.", 0, 5),
    "WaterSplashEmissionScale_ExteriorDay": S("Opspattend water", "Water spray", "Hoeveel water opspat achter "
        "banden.", "How much water sprays behind tyres.", 0, 8),
    "WindIntensityScale_Trees": S("Wind in bomen", "Wind in trees", "Hoe sterk bomen bewegen in de wind.",
                                  "How strongly trees move in the wind.", 0, 3),
    "SimpleWetifyPBR_GlossScale": S("Glans natte weg", "Wet road gloss", "Hoe glanzend wegen worden als ze nat "
        "zijn.", "How glossy roads get when wet.", 0, 10),
    "DisableSkidMarks": S("Geen remsporen", "No skid marks", "true = geen remsporen op de weg.",
                          "true = no skid marks on the road."),
    "DisableWaterOnLensEffects": S("Geen water op lens", "No water on lens", "true = geen druppels op het scherm.",
                                   "true = no drops on the screen."),
    "AllowDynamicResolution": S("Dynamische resolutie", "Dynamic resolution", "De game mag de resolutie verlagen als "
        "het zwaar wordt.", "The game may lower the resolution when it gets heavy."),
    # ---------------------------------------------------------- Shadows
    "EnableShadows": S("Schaduwen", "Shadows", "Alle schaduwen aan of uit.", "All shadows on or off."),
    "EnableGameplayNightShadows": S("Schaduwen 's nachts", "Night shadows", "Schaduwen van koplampen en lampen 's "
        "nachts.", "Shadows from headlights and lamps at night."),
    "shadows.xml:NumLevels": S("Schaduwlagen (cascades)", "Shadow cascades", "Aantal schaduwlagen. Meer = scherpe "
        "schaduwen verder weg.", "Number of shadow layers. More = sharp shadows further away.", 1, 6),
    "shadows.xml:Radius": S("Schaduwbereik", "Shadow range", "Hoe ver de scherpe schaduwen reiken (meter).",
                            "How far sharp shadows reach (metres).", 10, 200),
    "shadows.xml:Resolution": S("Schaduwresolutie", "Shadow resolution", "Scherpte van de schaduwen (bv. "
        "RESOLUTION_1536, RESOLUTION_2048).", "Shadow sharpness (e.g. RESOLUTION_1536, RESOLUTION_2048)."),
    "shadows.xml:Mode": S("Schaduwfilter", "Shadow filter", "Hoe randen van schaduwen verzacht worden (bv. "
        "PCF_16Tap).", "How shadow edges are softened (e.g. PCF_16Tap).", simple=False),
    "MaxShadowedLights": S("Lampen met schaduw", "Lights with shadows", "Hoeveel lampen tegelijk schaduw werpen.",
                           "How many lights cast shadows at once.", 0, 32),
    "MaxShadowedLightDistance": S("Afstand lampschaduw", "Light shadow distance", "Tot hoe ver lampen schaduw werpen "
        "(meter).", "How far lights cast shadows (metres).", 0, 500),
    "EnableWind": S("Wind in schaduwen", "Wind in shadows", "Schaduwen van bomen bewegen mee met de wind.",
                    "Tree shadows move with the wind."),
    # ---------------------------------------------------------- SSS / Hair
    "NoofSamples": S("Kwaliteit huid/bladeren", "Skin/foliage quality", "Aantal samples voor licht dat door huid en "
        "bladeren schijnt.", "Samples for light shining through skin and leaves.", 5, 50),
    "sss.xml:Width": S("Breedte doorschijnen", "Scattering width", "Hoe ver licht door huid en bladeren schijnt.",
                       "How far light scatters through skin and leaves.", 0, 0.1),
    # ---------------------------------------------------------- CloseContactShadows
    "closecontactshadows.xml:NumSteps": S("Kwaliteit contactschaduw", "Contact shadow quality", "Meer stappen = "
        "nauwkeuriger kleine schaduwen.", "More steps = more accurate small shadows.", 4, 32),
    "MaxTraceDistance": S("Lengte contactschaduw", "Contact shadow length", "Hoe lang de kleine schaduwen zijn.",
                          "How long the small shadows are.", 0, 0.1),
    # ---------------------------------------------------------- Cubemap
    "cubemap.xml:CarsEnabled": S("Auto's in reflecties", "Cars in reflections", "Andere auto's zichtbaar in je lak en "
        "ramen. Mooier, zwaarder.", "Other cars visible in your paint and windows. Nicer, heavier."),
    "cubemap.xml:CrowdEnabled": S("Publiek in reflecties", "Crowds in reflections", "Publiek zichtbaar in "
        "reflecties.", "Crowds visible in reflections."),
    "cubemap.xml:ParticlesEnabled": S("Rook in reflecties", "Particles in reflections", "Rook en stof zichtbaar in "
        "reflecties.", "Smoke and dust visible in reflections."),
    "cubemap.xml:HighQualityProceduralsEnabled": S("Bomen in reflecties (HQ)", "Vegetation in reflections (HQ)",
        "Begroeiing in hoge kwaliteit in reflecties.", "High-quality vegetation in reflections."),
    "cubemap.xml:CarInteriorEnabled": S("Interieur in reflecties", "Interior in reflections", "Het interieur van de "
        "auto in de reflecties.", "The car interior in reflections."),
    "GlobalEmissiveScale": S("Lichtgevende delen in reflecties", "Emissive in reflections", "Hoe fel lampen en "
        "verlichte borden in reflecties zijn.", "How bright lights and lit signs are in reflections.", 0, 2),
    "LODDistanceScale": S("Detailafstand", "Detail distance", "Hoe ver objecten met veel detail getekend worden. "
        "Hoger = mooier, zwaarder.", "How far objects are drawn in high detail. Higher = nicer, heavier.", 0.25, 4),
    # ---------------------------------------------------------- DistantTrees
    "distanttrees.xml:MaxDistance": S("Bomen tot (m)", "Trees up to (m)", "Tot hoe ver bomen in de verte getekend "
        "worden.", "How far distant trees are drawn.", 5000, 50000),
    "distanttrees.xml:MidDistance": S("Bomen middenafstand (m)", "Trees mid distance (m)", "Vanaf waar de "
        "bomendichtheid daalt.", "Where tree density starts dropping.", 1000, 20000),
    "DensityAtMaxDistance": S("Dichtheid ver weg", "Density far away", "Hoeveel bomen er ver weg nog staan (0 tot 1).",
                              "How many trees remain far away (0 to 1).", 0, 1),
    "DensityAtMidDistance": S("Dichtheid middenafstand", "Density mid distance", "Hoeveel bomen op middenafstand "
        "(0 tot 1).", "How many trees at mid distance (0 to 1).", 0, 1),
    # ---------------------------------------------------------- DXR
    "dxr_t10.xml:CarCullDistance": S("Ray tracing auto's tot (m)", "RT cars up to (m)", "Tot hoe ver auto's in "
        "ray-traced reflecties zitten.", "How far cars appear in ray-traced reflections.", 0, 500),
    "MaxRayLength": S("Max. straallengte", "Max ray length", "Hoe ver ray-traced reflecties kijken (meter).",
                      "How far ray-traced reflections look (metres).", 0, 1000),
    "dxr_t10.xml:QualityLevel": S("Ray tracing-kwaliteit", "Ray tracing quality", "Algemene kwaliteit van de "
        "ray-traced reflecties.", "Overall quality of ray-traced reflections.", 0, 5),
    "RTGIEnabled": S("Ray-traced indirect licht", "Ray-traced GI", "Ray tracing voor indirect licht (zwaar).",
                     "Ray tracing for indirect light (heavy)."),
    "PathTracerEnabled": S("Path tracing", "Path tracing", "Volledige path tracing (experimenteel, zeer zwaar).",
                           "Full path tracing (experimental, very heavy)."),
    # ---------------------------------------------------------- Lights / LightGlow
    "LightGlowsEnabled": S("Gloed rond lampen", "Light glows", "Gloed rond koplampen en straatlantaarns.",
                           "Glow around headlights and street lights."),
    "DrawFlares": S("Flares van lampen", "Light flares", "Lens flares van lampen.", "Lens flares from lights."),
    "DrawStreaks": S("Strepen van lampen", "Light streaks", "Lichtstrepen rond lampen.", "Light streaks around lights."),
    "WaterReflectionGlowIntensity": S("Gloed in waterreflectie", "Glow in water reflection", "Hoe fel lampgloed in "
        "water spiegelt.", "How bright light glow is in water reflections.", 0, 10),
    "MaxGlows": S("Max. aantal gloeiende lampen", "Max light glows", "Hoeveel lampgloeden tegelijk.",
                  "How many light glows at once.", 1000, 100000, simple=False),
    # ---------------------------------------------------------- IndirectLight / SSIL
    "BounceScale": S("Sterkte teruggekaatst licht", "Bounce light strength", "Hoe sterk licht terugkaatst van de "
        "omgeving.", "How strongly light bounces off the surroundings.", 0, 3),
    "indirectlight.xml:AOScale": S("Omgevingsschaduw", "Ambient occlusion", "Hoe donker hoeken en spleten zijn.",
                                   "How dark corners and crevices are.", 0, 2),
    "indirectlight.xml:EmissiveScale": S("Licht van lichtgevende delen", "Emissive light", "Hoeveel licht verlichte "
        "borden en lampen op de omgeving geven.", "How much light lit signs and lamps cast on the surroundings.", 0, 30),
    "screenspaceindirectlight.xml:Radius": S("SSGI-bereik", "SSGI radius", "Hoe ver indirect licht op het scherm "
        "reikt.", "How far screen-space indirect light reaches.", 0, 16),
    "screenspaceindirectlight.xml:NumSteps": S("SSGI-kwaliteit", "SSGI quality", "Meer stappen = nauwkeuriger, "
        "zwaarder.", "More steps = more accurate, heavier.", 1, 16),
    # ---------------------------------------------------------- Mirror / Particles
    "mirror.xml:RenderCrowds": S("Publiek in spiegel", "Crowds in mirror", "Publiek zichtbaar in de spiegels.",
                                 "Crowds visible in the mirrors."),
    "mirror.xml:RenderLightGlows": S("Lampgloed in spiegel", "Light glows in mirror", "Gloed van lampen in de "
        "spiegels.", "Light glows in the mirrors."),
    "mirror.xml:MinLOD": S("Detail in spiegel", "Mirror detail", "Laagste detailniveau in de spiegel. Lager getal = "
        "meer detail.", "Lowest detail level in the mirror. Lower number = more detail.", 0, 5),
    "EmissionRate": S("Hoeveelheid deeltjes", "Particle amount", "Meer of minder rook, stof en spatten "
        "(1 = normaal).", "More or less smoke, dust and splashes (1 = normal).", 0, 3),
    "particles.xml:QualityLevel": S("Deeltjeskwaliteit", "Particle quality", "Low, Medium of High.",
                                    "Low, Medium or High."),
    "MaxBillboards": S("Max. deeltjes", "Max particles", "Maximum aantal deeltjes tegelijk.",
                       "Maximum number of particles at once.", 10000, 200000, simple=False),
    # ---------------------------------------------------------- SSR
    "ssr_fullscreen.xml:MaxIterations": S("SSR-kwaliteit", "SSR quality", "Stappen per reflectiestraal. Meer = "
        "nauwkeuriger, zwaarder.", "Steps per reflection ray. More = more accurate, heavier.", 16, 256),
    "ssr_fullscreen.xml:Checkerboard": S("Dambordpatroon", "Checkerboard", "Reflecties op halve dichtheid berekenen: "
        "sneller, iets minder scherp.", "Compute reflections at half density: faster, slightly less sharp."),
    "ssr_fullscreen.xml:EndFade": S("SSR-afstand", "SSR distance", "Tot hoe ver schermreflecties zichtbaar zijn.",
                                    "How far screen-space reflections stay visible.", 50, 2000),
    # ---------------------------------------------------------- Livery / Megatexture / SmoothLOD / Crowd / terrain
    "PlayerCarLiveryResolution": S("Livery-resolutie eigen auto", "Own car livery resolution", "Scherpte van je eigen "
        "lak en stickers.", "Sharpness of your own paint and decals.", 1024, 8192),
    "OpponentCarLiveryResolution": S("Livery-resolutie tegenstanders", "Opponent livery resolution", "Scherpte van "
        "lak en stickers van anderen.", "Sharpness of others' paint and decals.", 512, 8192),
    "LiveryHighResolutionDecals": S("Stickers hoge resolutie", "High-res decals", "Stickers in hoge resolutie.",
                                    "Decals in high resolution."),
    "BudgetScale": S("Streamingbudget grond", "Ground streaming budget", "Hoeveel grondtextuur per beeld wordt "
        "geladen. Hoger = minder wazige grond bij snelheid.", "How much ground texture is loaded per frame. Higher = "
        "less blurry ground at speed.", 0.5, 4),
    "GrassBudget": S("Budget gras", "Grass budget", "Rekenbudget voor gras.", "Compute budget for grass.", 0, 2),
    "DriveSharpnessWithCameraSpeed": S("Overgang volgt snelheid", "Transition follows speed", "Detailovergangen "
        "worden scherper of zachter afhankelijk van je snelheid.", "Detail transitions get sharper or softer "
        "depending on speed."),
    "MaxFadeInRange": S("Inblendafstand", "Fade-in range", "Over hoeveel meter objecten invloeien (minder ploppen).",
                        "Distance over which objects fade in (less pop-in).", 0, 2000),
    "EnableImpostors": S("Platte figuren in de verte", "Impostors", "Publiek in de verte als platte afbeelding "
        "(sneller).", "Distant crowds as flat images (faster)."),
    "DeformableRoadsActive": S("Vervormbare wegen", "Deformable roads", "Sporen in zand en sneeuw op wegen.",
                               "Tracks in sand and snow on roads."),
    "SnowDepth": S("Sneeuwdiepte", "Snow depth", "Hoe diep sporen in de sneeuw zijn.", "How deep tracks in snow are.",
                   0, 1),
    "TessellationLOD0Dist": S("Detail sporen dichtbij", "Track detail near", "Tot hoe ver sporen in sneeuw/zand fijn "
        "uitgewerkt zijn (meter).", "How far tracks in snow/sand are finely detailed (metres).", 0, 50),
    "SelfClearingSpeed": S("Snelheid opdrogen scherm", "Screen drying speed", "Hoe snel druppels op het scherm "
        "verdwijnen.", "How fast drops on the screen disappear.", 0, 1),
    "HistogramHighThresholdPercent": S("Belichting: hooglichten", "Exposure: highlights", "Welk deel van de felste "
        "pixels de belichting bepaalt. Lager = donkerder beeld bij felle lucht.", "Share of brightest pixels used for "
        "exposure. Lower = darker image under bright sky.", 50, 100),
    "HistogramLowThresholdPercent": S("Belichting: schaduwen", "Exposure: shadows", "Welk deel van de donkerste pixels "
        "de belichting bepaalt.", "Share of darkest pixels used for exposure.", 0, 90),
    "WindscreenRenderActive": S("Voorruit tekenen", "Draw windscreen", "Het glas van de voorruit in de cockpit.",
                                "The windscreen glass in the cockpit."),
    "occlusionculling.xml:MaxItemDistance": S("Verbergen tot (m)", "Occlusion up to (m)", "Tot hoe ver de game "
        "verborgen objecten overslaat (prestaties).", "How far the game skips hidden objects (performance).", 0, 1000,
        simple=False),
})
for _k, _v in {
    "lod": ("detailniveau", "LOD"), "ao": ("omgevingsschaduw", "AO"), "ssao": ("omgevingsschaduw", "SSAO"),
    "cubemap": ("cubemap", "cubemap"), "penumbra": ("halfschaduw", "penumbra"), "cockpit": ("cockpit", "cockpit"),
    "glow": ("gloed", "glow"), "glows": ("gloed", "glows"), "flare": ("flare", "flare"), "streak": ("streep", "streak"),
    "density": ("dichtheid", "density"), "budget": ("budget", "budget"), "emission": ("uitstoot", "emission"),
    "splash": ("spat", "splash"), "wind": ("wind", "wind"), "puddle": ("plas", "puddle"), "range": ("bereik", "range"),
    "driver": ("bestuurder", "driver"), "headlight": ("koplamp", "headlight"), "dust": ("stof", "dust"),
    "foliage": ("bladeren", "foliage"), "grass": ("gras", "grass"), "terrain": ("terrein", "terrain"),
    "track": ("baan", "track"), "road": ("weg", "road"), "wet": ("nat", "wet"), "gloss": ("glans", "gloss"),
    "specular": ("spiegelglans", "specular"), "transparent": ("doorzichtig", "transparent"), "crowd": ("publiek", "crowd"),
    "particles": ("deeltjes", "particles"), "particle": ("deeltje", "particle"), "steps": ("stappen", "steps"),
    "iterations": ("stappen", "iterations"), "bounce": ("terugkaatsing", "bounce"), "indirect": ("indirect", "indirect"),
    "sharpness": ("scherpte", "sharpness"), "enabled": ("aan", "enabled"), "disable": ("uitzetten", "disable"),
    "force": ("forceer", "force"), "use": ("gebruik", "use"), "allow": ("toestaan", "allow"), "render": ("tekenen", "render"),
    "per": ("per", "per"), "frame": ("beeld", "frame"), "mirror": ("spiegel", "mirror"), "scale": ("schaal", "scale"),
}.items():
    WORDS.setdefault(_k, _v)
