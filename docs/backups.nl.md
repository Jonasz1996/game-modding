# Back-ups

*[English](backups.md) · Nederlands*

**Maak een back-up van je mods en saves voor je begint.** Veel plugins zijn nog *Experimenteel*.

- **Automatische back-ups**: elke ModLab-tool maakt een back-up op de game-pc voordat hij een gamebestand schrijft, en
  weigert te schrijven zolang de game draait. Elke tool kan zijn eigen wijzigingen terugzetten.
- **Back-up alles** (Forza Horizon 6 → *FH6 Back-up alles*): een volledige kopie van het motorgeluid (EngineSynth,
  ModularCars) en `zipmanifest`, met een sha256-manifest, op de game-pc naast de gamemap in `ModLab-backups/`. **Herstellen** maakt eerst een back-up van
  de huidige staat en zet daarna alleen de gewijzigde bestanden terug.
- **Crashlog**: toont crashes van de game met foutcode en module, gekoppeld aan wat ModLab vlak ervoor veranderde, en
  zet alles sinds een gekozen tijdstip in één keer terug (eerst een proefrun).
- **Saves**: ModLab raakt je saves niet aan, maar kopieer je save-map zelf voor je experimentele plugins probeert.
- **ModLab's eigen data** staat in de map `data` naast `compose.yaml`. Maak er samen met `.env` een back-up van (daarin
  staat de sleutel voor opgeslagen API-sleutels).
