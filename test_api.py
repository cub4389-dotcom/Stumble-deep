import os
os.environ['SQLITE_PATH'] = '/tmp/stumbleprime-test-suite.db'
os.environ['DEFAULT_NICK'] = 'player-deep#<sup>1234'
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_health():
    assert client.get('/health').status_code == 200

def test_nickname_persists():
    h = {'x-user-id': 'pytest-player'}
    assert client.post('/v1/user/login', headers=h, json={}).json()['nickname'] == 'player-deep#<sup>1234'
    assert client.post('/v1/user/setnick', headers=h, json={'nickname': 'NomeSalvo'}).json()['nickname'] == 'NomeSalvo'
    assert client.get('/v1/user/profile', headers=h).json()['nickname'] == 'NomeSalvo'
