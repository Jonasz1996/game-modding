# In-game afwerking (`ingame.py`)

`build` en `fh6synth ingame <zip> --cyl N` werken ruw motorgeluid af tot loops en sweeps die zich in de game
gedragen als de RST-motoren. De doelwaarden hieronder zijn medianen uit `refcompare.py` op 25 leesbare
RST-zips (20 Exh, 5 Eng, Revolusound pack 2.0). Er zitten geen RST-bestanden of audio in de repo; alleen deze getallen.

## Doelwaarden per kanaal

| | Exh | Eng | Int* |
|---|---|---|---|
| niveau-helling Acc (dB per 1000 rpm, geklemd) | +0,4 .. +1,8 (RST-mediaan +1,2) | +1,0 .. +3,2 (+2,5) | +0,7 .. +2,5 |
| luidste Acc-loop | -15 LUFS (RST -15,5) | -15 LUFS (RST -13,6) | -15 LUFS |
| Dec t.o.v. Acc | -3,3 dB | -7,3 dB | -5,0 dB |
| idle t.o.v. laagste Acc-loop | -10,7 dB | -12,1 dB | -11,0 dB |
| klankhelling Acc / Dec / Idle (dB/oct, 100 Hz-8 kHz), mediaan | -2,7 / -5,3 / -6,9 | -2,0 / -1,1 / -4,4 | -2,3 / -3,0 / -5,5 |
| klankhelling: bereik waarbinnen niets gecorrigeerd wordt (RST p10-p90) | Acc -4,6..-0,8, Dec -7,2..-2,4, Idle -8,9..-4,9 | Acc -3,0..-1,0, Dec -3,0..-0,5, Idle -6,4..-2,4 | Exh en Eng samen |

\* Int: geen leesbare RST-referentie, waarden tussen Exh en Eng gekozen.

Verder (alle kanalen):
- hoogdoorlaat (4e orde, 24 dB/oct) op 0,55 x vuurfrequentie van het laagste toerental in de groep (25-90 Hz);
  RST heeft mediaan 0,3 % energie onder 80 Hz;
- klankhelling wordt na de hoogdoorlaat gemeten en alleen bijgestuurd als ze buiten het RST-bereik valt, naar de
  dichtstbijzijnde grens, maximaal 2,5 dB/oct en alleen tussen 100 Hz en 8 kHz. Zo blijft het karakter van de opname
  en wordt ruis/codec-rommel van YouTube-bronnen niet opgeblazen. Blijft het daarna nog ver buiten het bereik, dan
  meldt de build-log dat een betere opname meer helpt dan EQ;
- sweep: strikt oplopend, 0,25 % rpm per granule (RST: 85-98 % oplopend, jitter 0,1-0,4 %);
- loops: zoveel mogelijk verschillende cycli binnen ±2 % (verbreed tot 8 %), geordend als vloeiende keten;
  granules met een andere echte periode (NCC, ±6 %) of zonder gelijkenis met hun buren vallen af
  (RST: herhaling 'extra' 0,005-0,02, pitchfout ~1 cent);
- niveau per cyclus voor 70 % gladgestreken.

## EngineSynth-xml (`xml_ingame`)

| instelling | waarde (zoals RST) |
|---|---|
| LoopRPMRate / GranularRPMRate / MaxXFadeRPMRange | 600 / 800 / 2000 |
| VolumeCurve NormEngineRPM | 0 -> 1,35, 0,05 -> 1, 1 -> 1 |
| GranularBalanceMinCurve | 0 tot (begin Dec-sweep - 1), daarna 1 (boven dat toerental speelt vooral de sweep) |
| MinRPM | idle-toerental (staat `min_rpm: null` in de config, zoals bij de ModLab-werkbank, dan blijft die van de template) |
| MasterVolume | alleen uitlaat (Exh), per cilinders: 4/5 -> 1, 6 -> 1,3, 8 -> 1,69, 10/12 -> 1,35 (een `master_volume` in de config wint); Eng/Int houden de waarde van de template |

## Uitzetten of bijstellen

- `"ingame": false` per kanaal in config.json: oude bouw (6 herhaalde granules per loop, piek-normalisatie op -3 dBFS).
- `"xml_ingame": false` (globaal of per kanaal): EngineSynth-xml niet aanpassen; `fh6synth ingame --keep-xml` idem.
- Idle: `"rel_db"` bij Idle overschrijft de doelwaarde; `"gain"` werkt daarbovenop als factor (x2 = standaard,
  x4 = 6 dB luider), net als in de oude bouw; `fh6synth ingame --idle-db`.
- `peak_db` in de config: in de in-game afwerking een niveauverschuiving t.o.v. de standaard -3
  (bv. -1,5 = alles 1,5 dB luider), want er wordt niet meer op piek genormaliseerd.
- `"ingame_opts"` per kanaal, standaardwaarden:
  `{"target_lufs": -15, "sweep_step": 0.0025, "loop_tol": 0.02, "cycle_even": 0.7, "tilt_target": "range",
  "tilt_strength": 1.0, "tilt_max": 2.5, "hp_factor": 0.55, "hp_order": 4, "q_min": 0.5}`
  (`tilt_strength: 0` = geen klankcorrectie, `tilt_target: "median"` = altijd naar de RST-mediaan).
- ModLab-werkbank: vinkje "In-game afwerking" bij stap 06 en een keuze bij "Herbouwen" (of `"ingame": false` in de aanvraag).

De build-log meldt loops waar de opname te dun is ("weinig verschillende cycli") of buiten het opgenomen
bereik ligt, en een verdacht smal toerentalbereik (meestal een verkeerd aantal cilinders); daar helpt alleen een
betere opname of de juiste instelling. Bronmateriaal dat de drempel niet haalt (bv. een Dec-sweep met knallen) krijgt
per opname zijn beste helft, zodat een goede Acc-sweep een slechte Dec-sweep niet verbergt. Nameten: `refcompare.py --ref <RST-zips> --test <eigen zips>`.
