"""Read a single scan in the existing, isolated OCR environment, offline."""
from io import BytesIO
from pathlib import Path
import sys

from PIL import Image
import tesserocr


def main():
    tessdata = Path(__file__).resolve().parents[1] / 'models/ocr/tessdata'
    with Image.open(BytesIO(sys.stdin.buffer.read())) as page:
        if page.width * page.height > 20_000_000 or min(page.size) < 180:
            return
        page.thumbnail((2400, 3200))
        with tesserocr.PyTessBaseAPI(path=str(tessdata), lang='vie+eng', psm=tesserocr.PSM.AUTO) as engine:
            engine.SetImage(page.convert('L'))
            text = engine.GetUTF8Text()
            if engine.MeanTextConf() >= 50 and sum(ch.isalnum() for ch in text) >= 12:
                sys.stdout.buffer.write(text.encode('utf-8'))


if __name__ == '__main__':
    main()
