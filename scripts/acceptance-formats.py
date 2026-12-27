"""Exercise supported formats and rejection/recovery through real local APIs."""
import io
import json
import os
from pathlib import Path
import runpy
import secrets
import time
import uuid
import zipfile

import httpx
from PIL import Image, ImageDraw, ImageFont

builders = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'services/ingestion-service/tests/builders.py'))
client = httpx.Client(base_url=os.environ['KLS_ACCEPTANCE_BASE_URL'], timeout=600)
run_id = uuid.uuid4().hex[:12]
credentials = {'email': f'formats-{run_id}@example.com', 'password': 'Test9-' + secrets.token_hex(16)}
response = client.post('/api/v1/auth/register', json={**credentials, 'full_name': 'Format Acceptance'})
assert response.status_code == 201, response.text
response = client.post('/api/v1/auth/login', json=credentials)
response.raise_for_status()
client.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
created = []


def upload(name, content, expected=201):
    response = client.post('/api/v1/documents', files={'file': (name, content)})
    assert response.status_code == expected, (name, response.status_code, response.text)
    if expected == 201:
        document_id = response.json()['id']
        created.append(document_id)
        return document_id


def wait(document_id, status='ready'):
    started = time.monotonic()
    while time.monotonic() - started < 600:
        response = client.get(f'/api/v1/documents/{document_id}')
        response.raise_for_status()
        document = response.json()
        if document['status'] == status:
            return document
        if document['status'] == 'failed':
            raise AssertionError(document)
        time.sleep(1)
    raise AssertionError('Format ingestion timed out')


text = f'Course {run_id}: the campus laboratory review code is VIOLET 473. ' * 5
image = Image.new('RGB', (1600, 220), 'white')
ImageDraw.Draw(image).text((30, 50), 'Laboratory review code is VIOLET 473.', fill='black', font=ImageFont.load_default(size=40))
png, jpeg = io.BytesIO(), io.BytesIO()
image.save(png, 'PNG')
image.save(jpeg, 'JPEG')
formats = {'notes.txt': text.encode(), 'notes.pdf': builders['make_pdf']([text, 'Page two: ' + text]),
           'notes.docx': builders['make_docx']([text]), 'notes.pptx': builders['make_pptx']([[text]]),
           'notes.png': png.getvalue(), 'notes.jpg': jpeg.getvalue()}
for name, content in formats.items():
    started = time.monotonic()
    document_id = upload(name, content)
    document = wait(document_id)
    assert document['chunk_count'] > 0
    download = client.get(f'/api/v1/documents/{document_id}/download')
    assert download.status_code == 200 and download.content == content
    print(json.dumps({'passed': name + ' upload/index/download', 'seconds': round(time.monotonic() - started, 2)}), flush=True)

upload('empty.txt', b'', 422)
upload('fake.pdf', b'not a PDF', 415)
upload('large.txt', b'x' * (25 * 1024 * 1024 + 1), 413)
upload('large.png', b'x' * (10 * 1024 * 1024 + 1), 413)
print(json.dumps({'passed': 'empty, content-mismatch and configured document/image size limits'}), flush=True)

for name, content, detail in [
    ('broken.pdf', b'%PDF-1.4\ninvalid', 'readable PDF'),
    ('too-many-pages.pdf', builders['make_pdf']([''] * 501), 'limit is 500'),
]:
    document_id = upload(name, content)
    document = wait(document_id, 'failed')
    assert detail in (document.get('status_detail') or ''), document
    print(json.dumps({'passed': name + ' fails without retry'}), flush=True)

unsafe = io.BytesIO()
with zipfile.ZipFile(unsafe, 'w') as archive:
    archive.writestr('word/document.xml', '<!DOCTYPE document [<!ENTITY secret SYSTEM "file:///etc/passwd">]><document>&secret;</document>')
document = wait(upload('unsafe.docx', unsafe.getvalue()), 'failed')
assert 'Unsafe XML' in (document.get('status_detail') or ''), document
print(json.dumps({'passed': 'unsafe Office DTD/entity rejected by ingestion'}), flush=True)
# A valid upload after failed jobs proves the worker continues processing.
wait(upload('recovery.txt', (text + ' Recovery validation.').encode()))
print(json.dumps({'passed': 'ingestion worker recovers after permanent extraction failures'}), flush=True)
for document_id in created:
    response = client.delete(f'/api/v1/documents/{document_id}')
    assert response.status_code == 204, response.text
print(json.dumps({'passed': 'only this run\'s test documents deleted', 'count': len(created)}), flush=True)
