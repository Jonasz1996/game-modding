"""Controle: bestaat elke motor waarnaar een auto-xml verwijst? (zip + xml, en bij nieuwe zips ook een manifestregel)

Gebruik: verify_refs.py <game-map> [prefix ...] [--extra-dir <map met EngineSynth/ModularCars die nog geïnstalleerd wordt>]
Exitcode 1 als er iets ontbreekt.
"""
import os
import re
import sys

args = sys.argv[1:]
game = args.pop(0)
extra = None
if '--extra-dir' in args:
    i = args.index('--extra-dir'); extra = args[i + 1]; del args[i:i + 2]
prefixes = tuple(args) or ('MER_', 'AUD_')
lst = {}
for tree in ('media', 'mediapc'):
    d = os.path.join(game, tree, 'Audio', 'EngineSynth')
    lst[tree] = {f.lower() for f in os.listdir(d)}
if extra:
    lst['mediapc'] |= {f.lower() for f in os.listdir(os.path.join(extra, 'EngineSynth'))}
man = open(os.path.join(game, 'zipmanifest.user.xml'), encoding='utf-8', errors='replace').read().lower()
mc_dirs = [os.path.join(game, 'mediapc', 'Audio', 'ModularCars')]
if extra:
    mc_dirs.insert(0, os.path.join(extra, 'ModularCars'))
seen, problems, checked = set(), [], 0
for d in mc_dirs:
    for f in sorted(os.listdir(d)):
        if not f.endswith('-Engine.xml') or not f.startswith(prefixes) or f in seen:
            continue
        seen.add(f); checked += 1
        t = open(os.path.join(d, f), encoding='utf-8-sig', errors='replace').read()
        for ch, attrs in re.findall(r'<Channel Name="(Engine|Exhaust|Intake)"([^>]*)/>', t):
            for lv, eng in re.findall(r'(Stock|Street|Sport|Race)="([^"]*)"', attrs):
                z, x = eng.lower() + '.zip', eng.lower() + '.xml'
                in_media = z in lst['media'] and x in lst['media']
                in_pc = z in lst['mediapc'] and x in lst['mediapc']
                if not (in_media or in_pc):
                    problems.append(f'{f}: {ch}/{lv} -> {eng} ontbreekt (zip of xml)')
                elif in_pc and not in_media and f'enginesynth\\{z}"' not in man and not extra:
                    problems.append(f'{f}: {ch}/{lv} -> {eng} niet in zipmanifest.user.xml (wordt niet geladen)')
for p in sorted(set(problems)):
    print('FOUT', p)
print(f'{checked} auto-xml gecontroleerd, {len(set(problems))} problemen')
sys.exit(1 if problems else 0)
