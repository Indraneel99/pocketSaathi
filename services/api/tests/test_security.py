import uuid

from app.security import decrypt, encrypt, read_oauth_state, read_session, sign_oauth_state, sign_session


def test_encrypt_roundtrip_and_not_plaintext():
    token = "1//refresh-token-value"
    blob = encrypt(token)
    assert token.encode() not in blob
    assert decrypt(blob) == token


def test_session_roundtrip_and_tamper():
    uid = uuid.uuid4()
    cookie = sign_session(uid)
    assert read_session(cookie) == uid
    assert read_session(cookie[:-2] + "xx") is None
    assert read_session(None) is None


def test_oauth_state_roundtrip():
    data = {"state": "abc", "verifier": "v"}
    assert read_oauth_state(sign_oauth_state(data)) == data
    assert read_oauth_state("garbage") is None
