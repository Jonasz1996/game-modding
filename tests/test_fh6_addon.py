"""Test voor plugins/fh6_addon.py en plugins/fh6_addon_build.py (FH6 Addon: eigen pauzetab en pauzepagina's).

    python tests/test_fh6_addon.py

De fixtures zijn zelfgeschreven mini-versies met dezelfde ankerpunten als de Season Changer-bestanden
(geen gamebestanden in de repo)."""
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import fh6_addon_build as B  # noqa: E402

PAUSE = """<stategroup id="pause">
  <state id="photo_mode_online_exit">
    <node state="seasons.should_exit_weather_script">
      <exit id="yes" target="release_cars" />
      <exit id="no" target="_should_manipulate_photomode_weather" />
    </node>
    <node id="release_cars" state="global.module_method_call" module_id="PhotoModeModule" method="ReleaseOwnershipOfCars">
      <exit target=".exit" />
    </node>
    <node id="_should_manipulate_photomode_weather" state="should_manipulate_photomode_weather">
      <exit id="yes" target="_clear_sky_preset" />
      <exit id="no" target="release_cars" />
    </node>
    <node id="_clear_sky_preset" state="global.clear_sky_preset" />
    <node id="resume_weather_script" state="global.module_method_call" module_id="WeatherModule" method="ResumeWeatherScript">
      <exit target="release_cars" />
    </node>
  </state>
  <private_state id="pause_menu_flow">
    <node id="pause_menu" state="ui_screens.show_pause_menu">
      <entry id="enterback" />
      <exit id="back" target="unpause_and_exit_to_hud" />
      <exit id="labyrinth" target="dm_seasons" />
    </node>
    <node id="unpause_and_exit_to_hud" state="global.dummy_state" />
    <node id="stats" state="ui_screens.stats">
      <exit id="back" target="pause_menu.enterback" />
    </node>
    <node id="dm_seasons" state="dm_seasons_page" />
  </private_state>
</stategroup>
"""

MENU = """<Page>
  <Grid>
    <FZTabButtonsSelector>
      <FZButton
          Content="STORE"
          x:Name="PART_GROUP_Store" />
      <FZButton
          Content="SEASONS"
          Style="{StaticResource H_Style_TabButton}"
          x:Name="PART_GROUP_Seasons" />
    </FZTabButtonsSelector>
    <Grid
        Grid.Row="1"
        x:Name="PART_MenuContent">
      <Grid.RowDefinitions>
        <RowDefinition Height="Auto"/>
      </Grid.RowDefinitions>
      <!-- SEASONS tab from the mod -->
      <Grid
          Style="{StaticResource H_Style_Grid_5TileMenu}"
          x:Name="PART_SCOPE_Seasons">
        <Grid.ColumnDefinitions>
          <ColumnDefinition Width="*" />
        </Grid.ColumnDefinitions>
        <FZButton x:Name="PART_Button_Seasons_SeasonSelector" Command="{Binding LabyrinthCommand}" />
      </Grid>
      <Grid x:Name="PART_SCOPE_Store">
        <FZButton x:Name="PART_Button_Store_X" />
      </Grid>
    </Grid>
  </Grid>
</Page>
"""

PAGE = """<Page>
  <Page.Resources>
    <local:MappingConverter x:Key="SS_ItemVis" Default="Visible">
      <local:MappingConverterEntry Key="BACK" Value="Collapsed" />
    </local:MappingConverter>
    <local:MappingConverter x:Key="SS_Sub" Default="">
      <local:MappingConverterEntry Key="SPRING" Value="Wet" />
    </local:MappingConverter>
    <Style x:Key="SS_ListBoxItem">
      <Grid>
        <Grid Width="320" Visibility="{Binding Text, Converter={StaticResource SS_Season}}" />
        <!-- ================= live season card (380 x 520) ================= -->
        <Grid Width="380" />
      </Grid>
    </Style>
  </Page.Resources>
  <Grid>
    <TextBlock Text="SEASON SELECTOR"/>
    <Grid HorizontalAlignment="Left" VerticalAlignment="Top" Margin="96,262,0,0" Width="1322" Height="44">
      <TextBlock Text="CHOOSE A SEASON"/>
    </Grid>
    <Grid HorizontalAlignment="Left" VerticalAlignment="Top" Margin="1458,262,0,0" Width="380" Height="44">
      <TextBlock Text="RESTORE LIVE SEASON"/>
    </Grid>
  </Grid>
</Page>
"""

NS = ('xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" '
      'xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml" xmlns:local="clr-namespace:ForzaUI"')


def xaml_ok(t):
    ET.fromstring(t.replace("<Page>", f"<Page {NS}>", 1))


def err(fn, *a):
    try:
        fn(*a)
    except B.BuildError as e:
        return str(e)
    raise AssertionError("BuildError verwacht")


def test_build():
    for lang in ("nl", "en"):
        cfg = B.default_config(lang)
        out = B.build_all({B.PAUSE: PAUSE, B.MENU: MENU, B.PAGE: PAGE}, cfg)
        p, m, g = out[B.PAUSE], out[B.MENU], out[B.PAGE]
        ET.fromstring(p)
        xaml_ok(m)
        xaml_ok(g)
        # pauze-flow: labyrinth -> eigen pagina, weer offline laten staan, seizoenen, pagina's
        assert '<exit id="labyrinth" target="ml_page_main" />' in p
        assert '<exit id="yes" target="ml_keep_weather_check" />' in p and 'id="ml_keep_weather_check"' in p
        assert 'forced="Winter"' in p and "transition_to_timetabled_season" in p and 'id="ml_ss_live_wx_a"' in p
        root = ET.fromstring(p)
        ids = {n.get("id") for n in root.iter("node") if n.get("id")}
        for n in root.iter("exit"):
            t = n.get("target") or ""
            if t.startswith("ml_"):
                assert t.split(".")[0] in ids, f"doel {t} bestaat niet"
        states = {s.get("id") for s in root if s.get("id")}
        for n in root.iter("node"):
            if (n.get("state") or "").startswith("ml_"):
                assert n.get("state") in states, n.get("state")
        sel = next(s for s in root if s.get("id") == "ml_page_seasons_selector")
        tr = [t.get("id") for t in sel.find("behavior").findall("transition")]
        assert tr == list("abcdef"), tr
        # back van een subpagina gaat naar de ouder, van de hoofdpagina naar het pauzemenu
        nodes = {n.get("id"): n for n in root.iter("node")}
        back = lambda pid: next(e.get("target") for e in nodes[pid].findall("exit") if e.get("id") == "Back")  # noqa
        assert back("ml_page_main") == "pause_menu.enterback" and back("ml_page_seasons") == "ml_page_main"
        # node na stats: niets valt per ongeluk door in ons blok
        assert p.index('id="stats"') < p.index(B.MARK + " begin") < p.index('id="dm_seasons"')
        # tab
        assert m.count('x:Name="PART_GROUP_Seasons"') == 1 and 'Content="ADDON"' in m
        assert m.count('x:Name="PART_SCOPE_Seasons"') == 1 and "SEASONS tab from the mod" not in m
        assert "LabyrinthCommand" in m and "PhotoModeCommand" in m and "SettingsCommand" in m
        assert 'x:Name="PART_SCOPE_Store"' in m and m.count("<Grid") - m.count("<Grid.") == MENU.count("<Grid") - MENU.count("<Grid.")
        # pagina
        assert 'x:Key="ML_Generic"' in g and 'Text="FH6 ADDON"' in g and "RESTORE LIVE SEASON" not in g
        assert 'Width="1742"' in g and g.index("algemene kaart") < g.index("live season card")
        lent = "LENTE" if lang == "nl" else "SPRING"
        assert f'Key="{lent}" Value="Visible"' in g
        assert B.detect({B.PAUSE: p, B.MENU: m, B.PAGE: g})["addon_installed"]
        # opnieuw bouwen op het resultaat wordt geweigerd (altijd vanuit de basis)
        assert "basis" in err(B.build_pause, p, B.validate(cfg))

    # zonder Season Changer-tab: knop en raster worden toegevoegd
    bare = MENU.replace('      <FZButton\n          Content="SEASONS"\n          Style="{StaticResource H_Style_TabButton}"\n'
                        '          x:Name="PART_GROUP_Seasons" />\n', "")
    i = bare.index("      <!-- SEASONS tab")
    j = bare.index("      <Grid x:Name=\"PART_SCOPE_Store\">")
    bare = bare[:i] + bare[j:]
    assert "PART_GROUP_Seasons" not in bare
    m = B.build_menu(bare, B.validate(B.default_config()))
    xaml_ok(m)
    assert m.count("PART_GROUP_Seasons") == 1 and m.count("PART_SCOPE_Seasons") == 1

    # standaard fotomodus-weer en 10 tegels in twee rijen
    cfg = B.default_config()
    cfg["photo_weather"] = "stock"
    cfg["live_resets_weather"] = False
    cfg["tiles"] = [{"action": a, "heading": a, "desc": "x & y", "icon": "winter"} for a in B.TILE_ACTIONS] + \
                   [{"action": "drone", "heading": "D2", "desc": "", "icon": "none"}] * 2
    out = B.build_all({B.PAUSE: PAUSE, B.MENU: MENU, B.PAGE: PAGE}, cfg)
    assert '<exit id="yes" target="_clear_sky_preset" />' in out[B.PAUSE] and "ml_keep_weather" not in out[B.PAUSE]
    assert "ml_ss_live_wx_a" not in out[B.PAUSE]
    assert 'Grid.Row="4"' in out[B.MENU] and 'Grid.RowSpan="4"' in out[B.MENU] and "x &amp; y" in out[B.MENU]
    xaml_ok(out[B.MENU])

    # controles
    def bad(mut):
        c = B.default_config()
        mut(c)
        return err(B.validate, c)
    assert "BACK" in bad(lambda c: c["pages"][0]["items"][0].update(label="back"))
    assert "twee keer" in bad(lambda c: c["pages"][0]["items"][1].update(label="SEIZOENEN"))
    assert "maximaal" in bad(lambda c: c["pages"][0]["items"].append(dict(c["pages"][0]["items"][1], label="X")))
    assert "geen enkele kaart" in bad(lambda c: c["pages"].append({"id": "los", "items": c["pages"][1]["items"]}))
    assert "elders" in bad(lambda c: c["pages"][1]["items"][0].update(label="DRONE"))
    assert "onbekende actie" in bad(lambda c: c["tiles"][0].update(action="online_freeroam"))
    assert "main" in bad(lambda c: c["pages"].reverse())
    assert "<" in bad(lambda c: c["tiles"][0].update(desc="a<b"))
    assert "{" in bad(lambda c: c["tiles"][0].update(desc="{Binding X}"))
    assert "Season Changer" in err(B.build_pause, PAUSE.replace("labyrinth", "x"), B.validate(B.default_config()))
    print("OK   opbouw pause.xml, A_PauseMenu.xaml, A_Placeholder.xaml en controles")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_addon_"))
    game = tmp / "game"
    for d in ("media/Audio", "mediapc/Stateflow", "mediapc/UI/Scenes/Anthem"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    crlf = lambda t: t.replace("\n", "\r\n").encode()  # noqa: E731
    orig = {B.PAUSE: crlf(PAUSE), B.MENU: crlf(MENU), B.PAGE: b"\xef\xbb\xbf" + PAGE.encode()}
    for f, b in orig.items():
        (game / f).write_bytes(b)
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    st = c.get("/api/addon/status").json()
    assert st["error"] is None and st["detect"]["season_changer"] and not st["installed"] and not st["basis"], st
    cfg = c.get("/api/addon/config").json()
    assert cfg["config"]["tab_title"] == "ADDON" and "addon_page" in cfg["actions"]["tile"]
    assert c.get("/api/addon/defaults", params={"lang": "en"}).json()["pages"][1]["items"][0]["label"] == "SPRING"

    pv = c.post("/api/addon/preview", json={"config": cfg["config"]}).json()
    assert "+      <exit id=\"labyrinth\" target=\"ml_page_main\" />" in pv["diffs"][B.PAUSE]
    assert (game / B.PAUSE).read_bytes() == orig[B.PAUSE], "voorbeeld schrijft niets"
    assert c.post("/api/addon/config", json={"config": {"tiles": []}}).status_code == 400

    r = c.post("/api/addon/install", json={"config": cfg["config"]})
    assert r.status_code == 200, r.text
    p = (game / B.PAUSE).read_bytes()
    assert b"ml_page_main" in p and b"\r\n" in p and b"\n" not in p.replace(b"\r\n", b"")
    assert (game / B.PAGE).read_bytes().startswith(b"\xef\xbb\xbf")
    st = c.get("/api/addon/status").json()
    assert st["installed"] and st["basis"] and not st["changed_elsewhere"], st

    # opnieuw installeren met andere naam: vanuit de basis, dus niets dubbel
    cfg2 = dict(cfg["config"], tab_title="MIJN TAB")
    r = c.post("/api/addon/install", json={"config": cfg2})
    assert r.status_code == 200, r.text
    m = (game / B.MENU).read_text()
    assert 'Content="MIJN TAB"' in m and m.count("PART_SCOPE_Seasons") == 1
    assert (game / B.PAUSE).read_text().count(B.MARK + " begin") == 1
    again = c.post("/api/addon/install", json={"config": cfg2}).json()
    assert again["written"] == [], "zelfde instellingen = niets te schrijven"

    # iets anders verandert een bestand -> weigeren, behalve met rebase (maar niet als er al een addon in zit)
    (game / B.PAUSE).write_bytes(orig[B.PAUSE].replace(b"dm_seasons_page", b"dm_seasons_page2"))
    assert c.get("/api/addon/status").json()["changed_elsewhere"] == [B.PAUSE]
    assert c.post("/api/addon/install", json={}).status_code == 409
    (game / B.PAUSE).write_bytes(orig[B.PAUSE])  # terug zoals de basis

    # verwijderen = basis terug
    r = c.post("/api/addon/uninstall")
    assert r.status_code == 200, r.text
    for f, b in orig.items():
        assert (game / f).read_bytes() == b, f
    assert not c.get("/api/addon/status").json()["installed"]

    # back-ups en herstel
    bl = c.get("/api/addon/backups").json()
    assert len(bl) >= 3 and all(b["auto"] for b in bl)
    inst2 = next(b for b in bl if b["label"] == "addon: vóór verwijderen")
    r = c.post("/api/addon/restore", json={"id": inst2["id"]})
    assert r.status_code == 200, r.text
    assert b"MIJN TAB" in (game / B.MENU).read_bytes()
    assert c.post("/api/addon/restore", json={"id": "../x"}).status_code == 400

    # ontbrekend bestand
    (game / B.PAGE).unlink()
    r = c.post("/api/addon/preview", json={})
    assert r.status_code == 404 and "Season Changer" in r.json()["detail"]
    saved = json.loads((tmp / "data/fh6_addon.json").read_text())
    assert saved["tab_title"] == "MIJN TAB"
    print("OK   app: status, voorbeeld, installeren via de bron, opnieuw, verwijderen, back-ups")


if __name__ == "__main__":
    test_build()
    test_app()
    print("alles OK")
