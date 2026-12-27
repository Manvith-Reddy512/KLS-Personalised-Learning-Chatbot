"""Create two isolated Cognito demo identities without sending invitations.

Writes temporary test credentials/tokens only under excluded artifacts/. Never
prints credentials, modifies app-client flows or touches existing identities.
"""
import json
from pathlib import Path
import secrets
import subprocess
import uuid

POOL = 'ap-south-2_EATr7dLho'
CLIENT = '706ucnhut11rrhadd9d4v3d9ma'


def aws(operation, body, expected_failure=False):
    result = subprocess.run(['aws', 'cognito-idp', operation, '--region', 'ap-south-2',
                             '--cli-input-json', json.dumps(body), '--output', 'json'],
                            capture_output=True, text=True)
    if expected_failure:
        assert result.returncode and 'NotAuthorizedException' in result.stderr
        return
    if result.returncode:
        raise RuntimeError(f'Cognito {operation} failed; credentials withheld')
    return json.loads(result.stdout) if result.stdout.strip() else {}


directory = Path(__file__).resolve().parents[1] / 'artifacts'
directory.mkdir(exist_ok=True)
path = directory / 'cloud-demo-test-auth.json'
previous = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
state = {}
for suffix in ('a', 'b'):
    email = previous[suffix]['email'] if suffix in previous else f'cloud-demo-{uuid.uuid4().hex[:12]}@example.com'
    password = previous[suffix]['password'] if suffix in previous else 'Demo9-' + secrets.token_hex(18)
    assert email.startswith('cloud-demo-') and email.endswith('@example.com')
    if suffix not in previous:
        aws('admin-create-user', {'UserPoolId': POOL, 'Username': email,
                            'MessageAction': 'SUPPRESS', 'UserAttributes': [
                                {'Name': 'email', 'Value': email},
                                {'Name': 'email_verified', 'Value': 'true'},
                                {'Name': 'name', 'Value': 'Cloud Demo Student'}]})
        aws('admin-set-user-password', {'UserPoolId': POOL, 'Username': email,
                                    'Password': password, 'Permanent': True})
    parameters = {'USERNAME': email, 'PREFERRED_CHALLENGE': 'PASSWORD', 'PASSWORD': password}
    tokens = aws('initiate-auth', {'ClientId': CLIENT, 'AuthFlow': 'USER_AUTH',
                                   'AuthParameters': parameters})['AuthenticationResult']
    refreshed = aws('initiate-auth', {'ClientId': CLIENT, 'AuthFlow': 'REFRESH_TOKEN_AUTH',
                                     'AuthParameters': {'REFRESH_TOKEN': tokens['RefreshToken']}})
    aws('initiate-auth', {'ClientId': CLIENT, 'AuthFlow': 'USER_AUTH',
                         'AuthParameters': {**parameters, 'PASSWORD': 'WrongPassword9!'}}, expected_failure=True)
    state[suffix] = {'email': email, 'password': password, 'access_token': tokens['AccessToken'],
                     'refreshed_access_token': refreshed['AuthenticationResult']['AccessToken']}
path.write_text(json.dumps(state), encoding='utf-8')
print('Two isolated Cognito identities: sign-in, refresh and wrong-password rejection passed. No invitations sent.')
