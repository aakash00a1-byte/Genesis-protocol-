"""Input-validation tests for web/app.py auth endpoints.

A JSON body that is not an object (array, string, number) must be rejected
with 400, never crash the handler with an AttributeError (HTTP 500).
"""

import pytest

from web.app import app


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


NON_OBJECT_BODIES = [[1, 2], "text", 42, None]


@pytest.mark.parametrize("endpoint", ["/api/auth/login", "/api/auth/register"])
@pytest.mark.parametrize("body", NON_OBJECT_BODIES)
def test_mobile_auth_rejects_non_object_json(client, endpoint, body):
    r = client.post(endpoint, json=body)
    assert r.status_code == 400
    assert 'error' in r.get_json()


@pytest.mark.parametrize("endpoint", ["/login", "/register"])
@pytest.mark.parametrize("body", NON_OBJECT_BODIES)
def test_form_auth_rejects_non_object_json(client, endpoint, body):
    r = client.post(endpoint, json=body)
    assert r.status_code == 400
    assert 'error' in r.get_json()


def test_login_still_works_for_valid_json(client):
    r = client.post('/api/auth/login', json={'username': 'nobody', 'password': 'wrong'})
    assert r.status_code == 401


def test_form_login_still_accepts_form_encoded_body(client):
    r = client.post('/login', data={'username': '', 'password': ''})
    assert r.status_code == 400


def test_register_rejects_short_password(client):
    r = client.post('/api/auth/register', json={
        'username': 'u1', 'email': 'u1@example.com', 'password': 'short',
    })
    assert r.status_code == 400


WRONG_TYPE_FIELDS = [
    {'username': 123, 'password': 'longenough1'},
    {'username': ['a'], 'password': 'longenough1'},
    {'username': {'a': 1}, 'password': 'longenough1'},
    {'username': 'u1', 'password': 12345},
    {'username': 'u1', 'password': ['x']},
    {'username': 'u1', 'password': None},
]


@pytest.mark.parametrize("endpoint", ["/api/auth/login", "/login"])
@pytest.mark.parametrize("body", WRONG_TYPE_FIELDS)
def test_auth_rejects_non_string_fields(client, endpoint, body):
    r = client.post(endpoint, json=body)
    assert r.status_code == 400
    assert 'error' in r.get_json()


@pytest.mark.parametrize("endpoint", ["/api/auth/register", "/register"])
@pytest.mark.parametrize("body", WRONG_TYPE_FIELDS)
def test_register_rejects_non_string_fields(client, endpoint, body):
    payload = {'email': 'u1@example.com'}
    payload.update(body)
    r = client.post(endpoint, json=payload)
    assert r.status_code == 400
    assert 'error' in r.get_json()


@pytest.mark.parametrize("endpoint", ["/api/auth/login", "/api/auth/register"])
def test_auth_rejects_overlong_username(client, endpoint):
    r = client.post(endpoint, json={
        'username': 'u' * 300, 'email': 'u1@example.com', 'password': 'longenough1',
    })
    assert r.status_code == 400
    assert 'error' in r.get_json()


# -- chat history limit is bounded ------------------------------------------


def _logged_in(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1


@pytest.mark.parametrize("limit", ["0", "-1", "100000", "abc", ""])
def test_chat_history_rejects_unbounded_limit(client, limit):
    _logged_in(client)
    r = client.get(f'/api/chat/history?limit={limit}')
    assert r.status_code == 400
    assert 'error' in r.get_json()


# -- memory endpoints reject a non-object body / non-string content ----------


@pytest.fixture
def memory_client(client, tmp_path, monkeypatch):
    monkeypatch.setenv("GLUTEN_MEMORY_DB", str(tmp_path / "mem.db"))
    _logged_in(client)
    return client


@pytest.mark.parametrize("body", NON_OBJECT_BODIES)
def test_memory_add_rejects_non_object_json(memory_client, body):
    r = memory_client.post('/api/memory', json=body)
    assert r.status_code == 400
    assert 'error' in r.get_json()


@pytest.mark.parametrize("content", [["a"], {"a": 1}, 123, None, "x" * 4001])
def test_memory_add_rejects_non_string_content(memory_client, content):
    r = memory_client.post('/api/memory', json={'content': content, 'approved': True})
    assert r.status_code == 400
    assert 'error' in r.get_json()


@pytest.mark.parametrize("body", NON_OBJECT_BODIES)
def test_memory_correct_rejects_non_object_json(memory_client, body):
    r = memory_client.patch('/api/memory/mem-1', json=body)
    assert r.status_code == 400
    assert 'error' in r.get_json()


@pytest.mark.parametrize("content", [["a"], {"a": 1}, 123, None, "x" * 4001])
def test_memory_correct_rejects_non_string_content(memory_client, content):
    r = memory_client.patch('/api/memory/mem-1', json={'content': content})
    assert r.status_code == 400
    assert 'error' in r.get_json()
