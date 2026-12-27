"""Prepare/verify local restart persistence from the unchanged ingestion pod.

Pipe into `kubectl exec -i deployment/ingestion-service -- python - prepare`
then restart user/document/chat deployments and DynamoDB/Qdrant/Redis/Silo
StatefulSets, wait for readiness, and run again with `verify`.
Test credentials stay in a mode-0600 temporary file inside this pod only.
"""
import json
import os
from pathlib import Path
import secrets
import sys
import time
import uuid

import httpx

state_path = Path('/tmp/kls-local-persistence.json')
client = httpx.Client(base_url=os.environ.get('KLS_ACCEPTANCE_BASE_URL', 'http://frontend'), timeout=600)
cloud_auth = None
if os.environ.get('KLS_CLOUD_TEST_AUTH_FILE'):
    with open(os.environ['KLS_CLOUD_TEST_AUTH_FILE']) as stream:
        cloud_auth = json.load(stream)['a']


def call(method, path, token=None, expected=200, **kwargs):
    response = client.request(method, path, headers={'Authorization': f'Bearer {token}'} if token else {}, **kwargs)
    if response.status_code != expected:
        raise RuntimeError(f'{method} {path}: HTTP {response.status_code}')
    return response.json() if response.content else None


if sys.argv[1] == 'prepare':
    if state_path.exists():
        raise RuntimeError('Unverified persistence state already exists; verify it first')
    credentials = {'email': f'persistence-{uuid.uuid4().hex[:12]}@example.com',
                   'password': 'Test9-' + secrets.token_hex(16)}
    if cloud_auth:
        credentials = None
        token = cloud_auth['access_token']
    else:
        call('POST', '/api/v1/auth/register', expected=201, json={**credentials, 'full_name': 'Persistence Student'})
        token = call('POST', '/api/v1/auth/login', json=credentials)['access_token']
    call('PATCH', '/api/v1/users/me', token, json={'institution': 'Persistence University'})
    text = 'The persistence laboratory identification code is SILVER 263. ' * 8
    doc = call('POST', '/api/v1/documents', token, expected=201,
               files={'file': ('persistence.txt', text.encode(), 'text/plain')})
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        doc = call('GET', f'/api/v1/documents/{doc["id"]}', token)
        if doc['status'] == 'ready':
            break
        if doc['status'] == 'failed':
            raise RuntimeError('Persistence document ingestion failed')
        time.sleep(2)
    else:
        raise RuntimeError('Persistence document ingestion timed out')
    chat = call('POST', '/api/v1/chat/messages', token, json={'message': 'What is 1 plus 1? Answer in two words.'})
    state = {'credentials': credentials, 'doc_id': doc['id'], 'conversation_id': chat['conversation_id'], 'text': text}
    descriptor = os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(state, stream)
    print('Persistence checkpoint prepared; restart selected components now.', flush=True)
elif sys.argv[1] == 'verify':
    state = json.loads(state_path.read_text())
    token = cloud_auth['refreshed_access_token'] if cloud_auth else call('POST', '/api/v1/auth/login', json=state['credentials'])['access_token']
    assert call('GET', '/api/v1/users/me', token)['profile']['institution'] == 'Persistence University'
    assert call('GET', f'/api/v1/documents/{state["doc_id"]}', token)['status'] == 'ready'
    downloaded = client.get(f'/api/v1/documents/{state["doc_id"]}/download', headers={'Authorization': f'Bearer {token}'})
    assert downloaded.status_code == 200 and downloaded.text == state['text']
    assert len(call('GET', f'/api/v1/conversations/{state["conversation_id"]}', token)['messages']) == 2
    # RAG exercises persisted Qdrant vectors as well as metadata and object storage.
    answer = call('POST', '/api/v1/chat/messages', token,
                  json={'message': 'According to the uploaded document, what is the laboratory identification code?',
                        'document_ids': [state['doc_id']]})
    assert answer['message']['grounded'] and '263' in answer['message']['content']
    state_path.unlink()
    print('Restart persistence passed: login, profile, document metadata, stored file, conversation messages and vector-backed RAG.', flush=True)
else:
    raise SystemExit('Expected prepare or verify')

