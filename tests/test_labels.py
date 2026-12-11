from PIL import Image, PngImagePlugin

from atlas import labels


def png(tmp_path, name, mode="RGB", size=(40, 30), text=None):
    p = tmp_path / name
    im = Image.new(mode, size, (10, 20, 30, 0) if mode == "RGBA" else (10, 20, 30))
    info = None
    if text:
        info = PngImagePlugin.PngInfo()
        for k, v in text.items():
            info.add_text(k, v)
    im.save(p, pnginfo=info)
    return str(p)


def item(path, name, **kw):
    d = {"id": 1, "name": name, "path": path, "ext": "." + name.rsplit(".", 1)[-1].lower(), "category": "image",
         "needs_ocr": 0, "sha1": "s"}
    d.update(kw)
    return d


def test_chatgpt_name_is_ai_generated(tmp_path):
    p = png(tmp_path, "ChatGPT Image Jul 22, 2026, 01_07_59 AM.png")
    assert ("origin", "ai-generated") in labels.compute(item(p, "ChatGPT Image Jul 22, 2026, 01_07_59 AM.png"), p)


def test_png_parameters_chunk_is_ai_generated(tmp_path):
    p = png(tmp_path, "art.png", text={"parameters": "a cat, Steps: 20, Sampler: Euler, Model: Stable Diffusion XL"})
    assert ("origin", "ai-generated") in labels.compute(item(p, "art.png"), p)


def test_plain_photo_not_ai_generated(tmp_path):
    p = png(tmp_path, "holiday.png")
    got = labels.compute(item(p, "holiday.png"), p)
    assert ("origin", "ai-generated") not in got and ("format", "png") in got


def test_exif_camera(tmp_path):
    p = tmp_path / "IMG_1.jpg"
    im = Image.new("RGB", (20, 20))
    ex = Image.Exif()
    ex[0x010F] = "Canon"
    ex[0x0110] = "EOS 200D"
    im.save(p, exif=ex)
    assert ("origin", "camera") in labels.compute(item(str(p), "IMG_1.jpg"), str(p))


def test_whatsapp_name(tmp_path):
    p = png(tmp_path, "w.png")
    assert ("origin", "whatsapp") in labels.compute(item(p, "WhatsApp Image 2026-02-18 at 23.16.15.jpeg"), p)


def test_screenshot_name(tmp_path):
    p = png(tmp_path, "s.png")
    assert ("origin", "screenshot") in labels.compute(item(p, "Screenshot 2026-03-01 101010.png"), p)


def test_transparent_png(tmp_path):
    p = png(tmp_path, "logo.png", mode="RGBA")
    assert ("characteristic", "transparent") in labels.compute(item(p, "logo.png"), p)


def test_scanned_and_editable(tmp_path):
    assert ("origin", "scanned") in labels.compute(item("x", "a.pdf", category="document", needs_ocr=1), "x")
    assert ("characteristic", "editable-source") in labels.compute(item("x", "a.psd"), "x")


def test_corrupt_image_adds_only_format(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(b"not a png")
    assert labels.compute(item(str(p), "bad.png"), str(p)) == [("format", "png")]


def test_manual_labels_survive_store(con, add_item):
    i = add_item(con, name="a.png")
    con.execute("INSERT INTO labels VALUES(?, 'status', 'manually-placed', 'manual')", (i,))
    labels.store(con, i, [("format", "png")])
    labels.store(con, i, [("format", "jpg")])
    got = {(r[0], r[1]) for r in con.execute("SELECT dim, value FROM labels WHERE item_id=?", (i,))}
    assert got == {("status", "manually-placed"), ("format", "jpg")}
