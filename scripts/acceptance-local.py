"""Local API acceptance via NGINX. Run inside ingestion-service with python -.

Creates unique test accounts and documents; never touches pre-existing data.
Leaves test records available for inspection. Does not claim browser/cloud acceptance.
"""
import io
import json
import os
import secrets
import time
import uuid

import httpx
from PIL import Image, ImageDraw, ImageFont

client = httpx.Client(base_url=os.environ.get('KLS_ACCEPTANCE_BASE_URL', 'http://frontend'), timeout=900)
run_id = uuid.uuid4().hex[:12]
results = []
cloud_auth = None
if os.environ.get('KLS_CLOUD_TEST_AUTH_FILE'):
    with open(os.environ['KLS_CLOUD_TEST_AUTH_FILE']) as stream:
        cloud_auth = json.load(stream)


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    results.append(name)
    print(json.dumps({'passed': name}), flush=True)


def request(method, path, token=None, status=200, **kwargs):
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    response = client.request(method, path, headers=headers, **kwargs)
    if response.status_code != status:
        raise AssertionError(f'{method} {path}: expected {status}, got {response.status_code}: {response.text[:300]}')
    return response.json() if response.content and status != 204 else None


def account(suffix):
    if cloud_auth:
        identity = cloud_auth[suffix]
        return None, identity['access_token']
    credentials = {'email': f'acceptance-{run_id}-{suffix}@example.com',
                   'password': 'Test9-' + secrets.token_hex(16)}
    request('POST', '/api/v1/auth/register', status=201,
            json={**credentials, 'full_name': 'Acceptance Student'})
    token = request('POST', '/api/v1/auth/login', json=credentials)['access_token']
    return credentials, token


def ready(document_id, token):
    started = time.monotonic()
    while time.monotonic() - started < 600:
        document = request('GET', f'/api/v1/documents/{document_id}', token)
        if document['status'] == 'ready':
            print(json.dumps({'ingestion_seconds': round(time.monotonic() - started, 2),
                              'chunks': document['chunk_count']}), flush=True)
            return document
        if document['status'] == 'failed':
            raise AssertionError(f'Ingestion failed: {document.get("status_detail")}')
        time.sleep(2)
    raise AssertionError('Ingestion timed out')


credentials, token = account('a')
_, other = account('b')
check('two isolated Cognito test identities' if cloud_auth else 'registration and login for two isolated accounts', True)
if not cloud_auth:
    request('POST', '/api/v1/auth/login', status=401,
            json={**credentials, 'password': 'WrongPassword123'})
request('GET', '/api/v1/users/me', status=401)
request('GET', '/api/v1/users/me', 'invalid-token', status=401)
check('missing token and invalid token rejected' if cloud_auth else 'invalid login, missing token and invalid token rejected', True)
profile = request('PATCH', '/api/v1/users/me', token, json={'institution': 'Acceptance University'})
check('profile update', profile['profile']['institution'] == 'Acceptance University')
preferences = request('PATCH', '/api/v1/users/me/preferences', token,
                      json={'answer_length': 'short', 'explanation_style': 'concise', 'difficulty_level': 'beginner'})
check('learning preference update', preferences['answer_length'] == 'short')
text = (f'Project Aster {run_id} is a university learning system. '
        'The Aster project launch code is COBALT-731. '
        'Its document review period is exactly seventeen days. ' * 5).encode()
document = request('POST', '/api/v1/documents', token, status=201,
                   files={'file': (f'aster-{run_id}.txt', text, 'text/plain')})
document_id = document['id']
ready(document_id, token)
check('text upload, storage and asynchronous indexing', True)
request('GET', f'/api/v1/documents/{document_id}', other, status=404)
request('GET', f'/api/v1/documents/{document_id}/download', other, status=404)
request('DELETE', f'/api/v1/documents/{document_id}', other, status=404)
check('cross-user document read, download and deletion rejected', True)
request('POST', '/api/v1/documents', token, status=409,
        files={'file': ('duplicate.txt', text, 'text/plain')})
request('POST', '/api/v1/documents', token, status=415,
        files={'file': ('bad.exe', b'not executable', 'application/octet-stream')})
check('duplicate and unsupported uploads rejected', True)
started = time.monotonic()
direct = request('POST', '/api/v1/chat/messages', token,
                 json={'message': 'What is 2 plus 2? Answer in one short sentence.'})
check('ordinary chat generation', bool(direct['message']['content']) and direct['message']['response_mode'] == 'direct')
print(json.dumps({'direct_chat_seconds': round(time.monotonic() - started, 2)}), flush=True)
started = time.monotonic()
answer = request('POST', '/api/v1/chat/messages', token,
                 json={'message': 'According to the uploaded Aster document, what is the project launch code? Cite the source.',
                       'document_ids': [document_id]})
message = answer['message']
check('RAG answer contains the document fact and citations',
      message['grounded'] and 'COBALT-731' in message['content'] and bool(message['citations'])
      and all(source['document_id'] == document_id for source in message['sources']))
print(json.dumps({'rag_seconds': round(time.monotonic() - started, 2)}), flush=True)
conversation_id = answer['conversation_id']
history = request('GET', f'/api/v1/conversations/{conversation_id}', token)
check('history stores both messages', len(history['messages']) == 2)
request('GET', f'/api/v1/conversations/{conversation_id}', other, status=404)
request('DELETE', f'/api/v1/conversations/{conversation_id}', other, status=404)
request('POST', '/api/v1/chat/messages', other, status=404,
        json={'message': 'Summarize the document', 'document_ids': [document_id]})
check('cross-user chat history, deletion and document scope rejected', True)
request('POST', '/api/v1/chat/messages', token, status=409,
        json={'message': 'Use a different scope', 'conversation_id': conversation_id, 'document_ids': []})
check('chat scope cannot change through a message', True)
fresh_token = cloud_auth['a']['refreshed_access_token'] if cloud_auth else request('POST', '/api/v1/auth/login', json=credentials)['access_token']
check('relogin retains profile and history',
      request('GET', '/api/v1/users/me', fresh_token)['profile']['institution'] == 'Acceptance University'
      and len(request('GET', f'/api/v1/conversations/{conversation_id}', fresh_token)['messages']) == 2)
image = Image.new('RGB', (1500, 220), 'white')
ImageDraw.Draw(image).text((30, 50), 'Aster laboratory safety code is GREEN 842.',
                          fill='black', font=ImageFont.load_default(size=38))
buffer = io.BytesIO()
image.save(buffer, format='PDF')
scan = request('POST', '/api/v1/documents', token, status=201,
               files={'file': (f'scanned-{run_id}.pdf', buffer.getvalue(), 'application/pdf')})
ready(scan['id'], token)
check('scanned PDF extraction and OCR indexing', True)
request('DELETE', f'/api/v1/documents/{scan["id"]}', token, status=204)
request('GET', f'/api/v1/documents/{scan["id"]}', token, status=404)
request('DELETE', f'/api/v1/conversations/{direct["conversation_id"]}', token, status=204)
request('GET', f'/api/v1/conversations/{direct["conversation_id"]}', token, status=404)
check('test document and conversation deletion', True)
print(json.dumps({'run_id': run_id, 'passed_checks': len(results),
                  'retained_document_id': document_id, 'retained_conversation_id': conversation_id,
                  'environment': 'cloud Cognito' if cloud_auth else 'local',
                  'limits': 'API checks only; browser, restart persistence, load and security scans remain separate'}), flush=True)
