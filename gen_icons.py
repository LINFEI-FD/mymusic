from PIL import Image, ImageDraw, ImageFont
import os
out = r"D:\DSH\HV\mymusic\www"
for S in (192, 512):
    img = Image.new("RGBA", (S, S), (16, 20, 24, 255))
    d = ImageDraw.Draw(img)
    r = int(S * 0.16)
    # rounded background
    d.rounded_rectangle([0, 0, S - 1, S - 1], radius=r, fill=(18, 42, 34, 255))
    # accent ring
    w = max(4, S // 46)
    d.rounded_rectangle([w, w, S - w - 1, S - w - 1], radius=r, outline=(75, 190, 135, 255), width=w)
    # glyph
    font = None
    for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\segoeui.ttf"):
        try:
            font = ImageFont.truetype(fp, int(S * 0.52))
            break
        except Exception:
            continue
    txt = "台"
    bbox = d.textbbox((0, 0), txt, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((S - tw) / 2 - bbox[0], (S - th) / 2 - bbox[1]), txt, font=font, fill=(232, 238, 244, 255))
    img.save(os.path.join(out, "icon-%d.png" % S))
    print("saved", S)
