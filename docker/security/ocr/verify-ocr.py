"""Exercise the exact runtime's supported OCR image formats, without networking."""
import io
import json
from PIL import Image, ImageDraw, ImageFont
import pytesseract

image = Image.new('RGB', (1500, 220), 'white')
ImageDraw.Draw(image).text((30, 50), 'KLS cloud OCR code is GREEN 842.',
                          fill='black', font=ImageFont.load_default(size=38))
for format_name in ('PNG', 'JPEG'):
    content = io.BytesIO()
    image.save(content, format=format_name)
    with Image.open(io.BytesIO(content.getvalue())) as decoded:
        text = pytesseract.image_to_string(decoded, lang='eng')
    assert 'GREEN' in text and '842' in text, (format_name, text)
    print(json.dumps({'format': format_name, 'ocr': 'passed'}), flush=True)
