import pytest
from PIL import Image

from atlas import headings, kinds

TABLE = [("a.ttf", "design.fonts"), ("b.woff2", "design.fonts"), ("ubuntu.iso", "software.disk_images"),
         ("disk.vmdk", "software.disk_images"), ("x.torrent", "software.links"), ("site.url", "software.links"),
         ("m.srt", "media.companion"), ("p.m3u8", "media.companion"), ("w.gguf", "code.ai_models"),
         ("w.safetensors", "code.ai_models"), ("n.ipynb", "code.notebooks"), ("setup.exe", "software.apps"),
         ("app.apk", "software.apps"), ("d.sqlite", "code.databases"), ("dump.sql", "code.databases"),
         ("net.pkt", "code.engineering"), ("sim.slx", "code.engineering"), ("f.m", "code.engineering"),
         ("sk.ino", "code.engineering"), ("part.step", "code.engineering"), ("b.kicad_pcb", "code.circuits"),
         ("x.psd", "design.sources"), ("y.fig", "design.sources"), ("m.blend", "design.3d"), ("m.stl", "design.3d"),
         ("fix.patch", "code.scripts"), ("mail.eml", "communication.emails"), ("c.vcf", "communication.contacts"),
         ("cal.ics", "communication.contacts"), ("r.gpx", "code.datasets"), ("t.parquet", "code.datasets"),
         ("data.csv", "code.datasets"), ("crash.log", "software.logs"), ("s.yaml", "code.config"),
         ("tsconfig.json", "code.config"), ("main.py", "code.scripts"), ("run.ps1", "code.scripts"),
         ("pkmn.gba", "games.games"), ("r.0.0.mca", "games.saves")]


@pytest.mark.parametrize("name,expected", TABLE)
def test_rule_kind_table(name, expected):
    got = kinds.rule_kind({"name": name, "ext": "." + name.rsplit(".", 1)[-1], "category": "other", "path": name,
                           "size": 100, "kind": "file", "is_anchor": 0}, None)
    assert got and got[0] == expected


def base(**kw):
    d = {"name": "x.pdf", "ext": ".pdf", "category": "document", "path": "x.pdf", "size": 100, "kind": "file",
         "is_anchor": 0}
    d.update(kw)
    return d


def test_protected_wins():
    assert kinds.rule_kind(base(name="main.py", ext=".py"), "protected")[0] == headings.PROTECTED
    assert kinds.rule_kind(base(), "incomplete")[0] == headings.INCOMPLETE


def test_bundle_category():
    assert kinds.rule_kind(base(kind="bundle", category="code-project", ext=""), None)[0] == "code.projects"
    assert kinds.rule_kind(base(kind="bundle", category="game-mod", ext=""), None)[0] == "games.mods"
    assert kinds.rule_kind(base(kind="bundle", category="tool", ext=""), None)[0] == "software.apps"


def test_cif_anchor_is_syllabus():
    assert kinds.rule_kind(base(is_anchor=1), None)[0] == "study.syllabus"


def test_big_json_is_dataset():
    assert kinds.rule_kind(base(name="export.json", ext=".json", size=5_000_000), None)[0] == "code.datasets"


def test_tiny_png_is_icon(tmp_path):
    p = tmp_path / "i.png"
    Image.new("RGBA", (32, 32)).save(p)
    assert kinds.rule_kind(base(name="i.png", ext=".png", category="image", path=str(p)), None)[0] == "images.icons"


def test_plain_pdf_and_html_return_none():
    assert kinds.rule_kind(base(), None) is None
    assert kinds.rule_kind(base(name="page.html", ext=".html", category="code"), None) is None


def test_all_rule_ids_exist(con):
    ids = set(headings.by_id(con))
    assert set(kinds.EXT_KIND.values()) | set(kinds.BUNDLE_KIND.values()) <= ids
