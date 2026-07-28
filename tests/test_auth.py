def test_register_and_login(client):
    resp = client.post("/api/auth/register", json={
        "username": "newuser", "email": "newuser@test.com", "password": "pass1234",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"]["username"] == "newuser"
    assert body["user"]["role"] == "admin"  # first user in a fresh DB becomes admin

    resp = client.post("/api/auth/login", json={"username": "newuser", "password": "pass1234"})
    assert resp.status_code == 200
    assert "access_token" in resp.json()


def test_second_user_is_not_admin(client):
    client.post("/api/auth/register", json={"username": "first", "email": "first@test.com", "password": "pass1234"})
    resp = client.post("/api/auth/register", json={"username": "second", "email": "second@test.com", "password": "pass1234"})
    assert resp.json()["user"]["role"] == "user"


def test_duplicate_username_rejected(client):
    client.post("/api/auth/register", json={"username": "dupe", "email": "a@test.com", "password": "pass1234"})
    resp = client.post("/api/auth/register", json={"username": "dupe", "email": "b@test.com", "password": "pass1234"})
    assert resp.status_code == 400


def test_duplicate_email_rejected(client):
    client.post("/api/auth/register", json={"username": "userone", "email": "same@test.com", "password": "pass1234"})
    resp = client.post("/api/auth/register", json={"username": "usertwo", "email": "same@test.com", "password": "pass1234"})
    assert resp.status_code == 400


def test_login_wrong_password_returns_401_with_real_message(client):
    client.post("/api/auth/register", json={"username": "loginuser", "email": "l@test.com", "password": "pass1234"})
    resp = client.post("/api/auth/login", json={"username": "loginuser", "password": "wrongpass"})
    assert resp.status_code == 401
    # regression check: this must NOT be swallowed into a generic "session expired"
    assert "password" in resp.json()["detail"].lower()


def test_login_unknown_user_returns_401(client):
    resp = client.post("/api/auth/login", json={"username": "nobody", "password": "whatever1"})
    assert resp.status_code == 401


def test_me_requires_auth(client):
    resp = client.get("/api/auth/me")
    assert resp.status_code == 401


def test_me_returns_current_user(client, auth_headers):
    headers, user = auth_headers
    resp = client.get("/api/auth/me", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["id"] == user["id"]


def test_forgot_password_unknown_email_does_not_leak(client):
    resp = client.post("/api/auth/forgot-password", json={"email": "ghost@nowhere.com"})
    assert resp.status_code == 200
    # must not reveal whether the email exists
    assert resp.json().get("reset_token") is None


def test_forgot_and_reset_password_full_flow(client):
    client.post("/api/auth/register", json={"username": "resetme", "email": "reset@test.com", "password": "oldpass123"})

    forgot = client.post("/api/auth/forgot-password", json={"email": "reset@test.com"})
    assert forgot.status_code == 200
    token = forgot.json()["reset_token"]
    assert token

    reset = client.post("/api/auth/reset-password", json={"token": token, "new_password": "newpass456"})
    assert reset.status_code == 200

    # old password no longer works
    old_login = client.post("/api/auth/login", json={"username": "resetme", "password": "oldpass123"})
    assert old_login.status_code == 401

    # new password works
    new_login = client.post("/api/auth/login", json={"username": "resetme", "password": "newpass456"})
    assert new_login.status_code == 200


def test_reset_token_cannot_be_reused(client):
    client.post("/api/auth/register", json={"username": "onetime", "email": "onetime@test.com", "password": "pass1234"})
    token = client.post("/api/auth/forgot-password", json={"email": "onetime@test.com"}).json()["reset_token"]

    first = client.post("/api/auth/reset-password", json={"token": token, "new_password": "brandnew1"})
    assert first.status_code == 200

    second = client.post("/api/auth/reset-password", json={"token": token, "new_password": "another123"})
    assert second.status_code == 400


def test_reset_with_invalid_token_rejected(client):
    resp = client.post("/api/auth/reset-password", json={"token": "not-a-real-token", "new_password": "whatever12"})
    assert resp.status_code == 400
