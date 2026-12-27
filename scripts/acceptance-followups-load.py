"""Small demo acceptance sample: follow-ups, chat scope, warm latency and concurrency=2."""
import concurrent.futures
import json
import math
import os
import secrets
import statistics
import time
import uuid

import httpx

base = os.environ['KLS_ACCEPTANCE_BASE_URL']
client = httpx.Client(base_url=base, timeout=900)
credentials = {'email': f'load-{uuid.uuid4().hex[:12]}@example.com', 'password': 'Test9-' + secrets.token_hex(16)}
response = client.post('/api/v1/auth/register', json={**credentials, 'full_name': 'Demo Performance'})
assert response.status_code == 201, response.text
response = client.post('/api/v1/auth/login', json=credentials)
response.raise_for_status()
token = response.json()['access_token']
client.headers['Authorization'] = 'Bearer ' + token
response = client.patch('/api/v1/users/me/preferences', json={'answer_length': 'short', 'explanation_style': 'concise'})
response.raise_for_status()


def chat(body):
    started = time.monotonic()
    with httpx.Client(base_url=base, timeout=900, headers={'Authorization': 'Bearer ' + token}) as connection:
        response = connection.post('/api/v1/chat/messages', json=body)
        response.raise_for_status()
        answer = response.json()
    assert answer['message']['content'].strip()
    return answer, time.monotonic() - started


text = ('The Lumen laboratory project approval code is ORANGE826. '
        'Its document review period is exactly twenty-three days (23 days). ' * 6).encode()
response = client.post('/api/v1/documents', files={'file': ('lumen.txt', text, 'text/plain')})
assert response.status_code == 201, response.text
document_id = response.json()['id']
deadline = time.monotonic() + 600
while time.monotonic() < deadline:
    response = client.get(f'/api/v1/documents/{document_id}')
    response.raise_for_status()
    document = response.json()
    if document['status'] == 'ready':
        break
    assert document['status'] != 'failed', document
    time.sleep(2)
else:
    raise AssertionError('Load test document ingestion timed out')
first, first_seconds = chat({'message': 'According to the uploaded Lumen document, what is the project approval code?', 'document_ids': [document_id]})
assert first['message']['grounded'] and 'ORANGE826' in first['message']['content']
followup, followup_seconds = chat({'message': 'How long does its document review take? Cite the source.', 'conversation_id': first['conversation_id']})
assert followup['message']['grounded'] and followup['message']['citations']
assert '23' in followup['message']['content'] or 'twenty-three' in followup['message']['content'].lower()
assert all(source['document_id'] == document_id for source in followup['message']['sources'])
print(json.dumps({'passed': 'document follow-up with saved scope and citations', 'first_seconds': round(first_seconds, 2),
                  'followup_seconds': round(followup_seconds, 2)}), flush=True)
isolated, _ = chat({'message': 'According to the uploaded Lumen document, what is the project approval code?'})
assert not isolated['message']['grounded'] and not isolated['message']['sources']
assert 'ORANGE826' not in isolated['message']['content']
print(json.dumps({'passed': 'new chat does not inherit another chat\'s document scope'}), flush=True)
durations = []
for index in range(5):
    result, seconds = chat({'message': f'What is {index + 1} plus one? Answer briefly.'})
    assert result['message']['response_mode'] == 'direct'
    durations.append(seconds)
    print(json.dumps({'warm_request': index + 1, 'seconds': round(seconds, 2)}), flush=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
    concurrent = list(executor.map(chat, [{'message': 'What is 5 plus 1? Answer briefly.'},
                                         {'message': 'What is 6 plus 1? Answer briefly.'}]))
assert len({result[0]['conversation_id'] for result in concurrent}) == 2
print(json.dumps({'passed': 'two concurrent requests complete with distinct conversations',
                  'seconds': [round(result[1], 2) for result in concurrent]}), flush=True)
print(json.dumps({'warm_samples': len(durations), 'mean_seconds': round(statistics.mean(durations), 2),
                  'sample_p95_seconds': round(sorted(durations)[math.ceil(len(durations) * .95) - 1], 2),
                  'scope': 'five warm requests and concurrency two; not a production soak/load benchmark'}), flush=True)
