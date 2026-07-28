def test_login_returns_both_tokens(client):
    client.post("/api/auth/register", json={"username": "refuser1", "email": "r1@test.com", "password": "pass1234"})
    resp = client.post("/api/auth/login", json={"username": "refuser1", "password": "pass1234"})
    body = resp.json()
    assert "access_token" in body
    assert "refresh_token" in body
    assert body["access_token"] != body["refresh_token"]


def test_refresh_issues_new_access_token(client):
    reg = client.post("/api/auth/register", json={"username": "refuser2", "email": "r2@test.com", "password": "pass1234"}).json()
    resp = client.post("/api/auth/refresh", json={"refresh_token": reg["refresh_token"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["access_token"] != reg["access_token"]
    # new access token actually works
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200


def test_refresh_rotates_the_token(client):
    """A successful refresh must issue a genuinely new refresh token, not
    reissue the same one. (Reuse detection -- rejecting the OLD token on a
    second presentation -- is covered separately in
    test_reuse_of_revoked_token_kills_entire_family, since checking that in
    this same test would itself trigger the family-wide revocation.)"""
    reg = client.post("/api/auth/register", json={"username": "refuser3", "email": "r3@test.com", "password": "pass1234"}).json()
    old_refresh = reg["refresh_token"]

    first = client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
    assert first.status_code == 200
    new_refresh = first.json()["refresh_token"]
    assert new_refresh != old_refresh

    # the newly-issued token must itself be usable
    second = client.post("/api/auth/refresh", json={"refresh_token": new_refresh})
    assert second.status_code == 200


def test_reuse_of_revoked_token_kills_entire_family(client):
    """Presenting an already-rotated-away token is treated as a possible theft
    signal: the whole session chain gets revoked, not just that one token."""
    reg = client.post("/api/auth/register", json={"username": "refuser4", "email": "r4@test.com", "password": "pass1234"}).json()
    old_refresh = reg["refresh_token"]

    # rotate once legitimately
    rotated = client.post("/api/auth/refresh", json={"refresh_token": old_refresh}).json()
    new_refresh = rotated["refresh_token"]

    # now replay the OLD (already-used) token -- simulates a stolen-and-replayed token
    replay = client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
    assert replay.status_code == 401

    # the legitimately-rotated token must ALSO now be dead, since the whole family was killed
    still_valid = client.post("/api/auth/refresh", json={"refresh_token": new_refresh})
    assert still_valid.status_code == 401


def test_invalid_refresh_token_rejected(client):
    resp = client.post("/api/auth/refresh", json={"refresh_token": "not-a-real-token"})
    assert resp.status_code == 401


def test_logout_revokes_refresh_token(client):
    reg = client.post("/api/auth/register", json={"username": "refuser5", "email": "r5@test.com", "password": "pass1234"}).json()
    refresh_token = reg["refresh_token"]

    logout = client.post("/api/auth/logout", json={"refresh_token": refresh_token})
    assert logout.status_code == 200

    resp = client.post("/api/auth/refresh", json={"refresh_token": refresh_token})
    assert resp.status_code == 401


def test_logout_does_not_require_valid_access_token(client):
    """You should be able to log out even with an expired/garbage access token,
    as long as you have the refresh token -- logout only needs the refresh token."""
    reg = client.post("/api/auth/register", json={"username": "refuser6", "email": "r6@test.com", "password": "pass1234"}).json()
    resp = client.post("/api/auth/logout", json={"refresh_token": reg["refresh_token"]})
    assert resp.status_code == 200


def test_logout_only_revokes_that_sessions_family(client):
    """Logging out on one 'device' (one login session) must not affect a
    different login session for the same user."""
    client.post("/api/auth/register", json={"username": "refuser7", "email": "r7@test.com", "password": "pass1234"})
    session_a = client.post("/api/auth/login", json={"username": "refuser7", "password": "pass1234"}).json()
    session_b = client.post("/api/auth/login", json={"username": "refuser7", "password": "pass1234"}).json()

    client.post("/api/auth/logout", json={"refresh_token": session_a["refresh_token"]})

    # session A's refresh token is dead
    assert client.post("/api/auth/refresh", json={"refresh_token": session_a["refresh_token"]}).status_code == 401
    # session B is untouched
    assert client.post("/api/auth/refresh", json={"refresh_token": session_b["refresh_token"]}).status_code == 200


def test_password_reset_revokes_all_refresh_tokens(client):
    """A stolen session shouldn't survive its owner resetting their password."""
    client.post("/api/auth/register", json={"username": "refuser8", "email": "r8@test.com", "password": "pass1234"})
    session = client.post("/api/auth/login", json={"username": "refuser8", "password": "pass1234"}).json()

    reset_token = client.post("/api/auth/forgot-password", json={"email": "r8@test.com"}).json()["reset_token"]
    client.post("/api/auth/reset-password", json={"token": reset_token, "new_password": "newpass456"})

    resp = client.post("/api/auth/refresh", json={"refresh_token": session["refresh_token"]})
    assert resp.status_code == 401


def test_access_token_alone_cannot_be_used_to_refresh(client):
    """/refresh takes a refresh_token specifically -- an access token in that
    field should not work, they're different credential types."""
    reg = client.post("/api/auth/register", json={"username": "refuser9", "email": "r9@test.com", "password": "pass1234"}).json()
    resp = client.post("/api/auth/refresh", json={"refresh_token": reg["access_token"]})
    assert resp.status_code == 401
