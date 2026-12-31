import base64, io, pathlib, sys
from PIL import Image
for f in sorted(pathlib.Path(sys.argv[1]).glob("*.png")):
    im = Image.open(f).convert("RGB"); im.thumbnail((900, 900)); b = io.BytesIO(); im.save(b, "JPEG", quality=60)
    t = base64.b64encode(b.getvalue()).decode()
    for i in range(0, len(t), 4000): print(f"PIC {f.stem} {t[i:i+4000]}")
