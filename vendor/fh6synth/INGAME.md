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
| klankhelling Acc / Dec / Idle (dB/oct, 100 Hz-8 kHz) | -2,7 / -5,3 / -6,9 | -2,0 / -1,1 / -4,4 | -2,3 / -3,0 / -5,5 |

\* Int: geen leesbare RST-referentie, waarden tussen Exh en Eng gekozen.

Verder (alle kanalen):
- hoogdoorlaat op 0,55 x vuurfrequentie van het laagste toerental in de groep (25-90 Hz); RST heeft mediaan 0,3 % energie onder 80 Hz;
- helling-correctie maximaal 4 dB/oct, sterkte 0,8;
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
| MinRPM | idle-toerental |
| MasterVolume | per cilinders: 4/5 -> 1, 6 -> 1,3, 8 -> 1,69, 10/12 -> 1,35 (een `master_volume` in de config wint) |

## Uitzetten of bijstellen

- `"ingame": false` per kanaal in config.json: oude bouw (6 herhaalde granules per loop, piek-normalisatie op -3 dBFS).
- `"xml_ingame": false` (globaal of per kanaal): EngineSynth-xml niet aanpassen; `fh6synth ingame --keep-xml` idem.
- Idle: `"rel_db"` bij Idle overschrijft de doelwaarde; `"gain"` werkt relatief (x2 = standaard); `fh6synth ingame --idle-db`.
- `"ingame_opts"` per kanaal, standaardwaarden:
  `{"target_lufs": -15, "sweep_step": 0.0025, "loop_tol": 0.02, "cycle_even": 0.7, "tilt_strength": 0.8,
  "tilt_max": 4.0, "hp_factor": 0.55, "q_min": 0.5}` (`tilt_strength: 0` = geen klankcorrectie).
- ModLab-werkbank: `"ingame": false` in de build/rebuild-aanvraag.

De build-log meldt loops waar de opname te dun is ("weinig verschillende cycli") of buiten het opgenomen
bereik ligt; daar helpt alleen een betere opname. Nameten: `refcompare.py --ref <RST-zips> --test <eigen zips>`.
