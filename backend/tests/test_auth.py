from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User

from .conftest import API

VERIFY = "apps.accounts.services.id_token.verify_oauth2_token"


def claims(email="new@example.com", sub="g1", **kw):
    return {"aud": "test-client", "sub": sub, "email": email, "email_verified": True, "name": "New User", **kw}


def login(role=None, **kw):
    with patch(VERIFY, return_value=claims(**kw)):
        body = {"idToken": "x"} | ({"role": role} if role else {})
        return APIClient().post(f"{API}/auth/google", body)


@pytest.mark.django_db
class TestGoogle:
    def test_new_account_needs_a_role(self):
        r = login()
        assert r.status_code == 422 and r.json()["error"]["code"] == "ROLE_REQUIRED"
        assert User.objects.count() == 0

    def test_register_then_sign_in_keeps_the_role(self):
        first = login("DRIVER").json()
        assert first["created"] and first["user"]["role"] == "DRIVER"
        again = login("CLIENT").json()
        assert not again["created"] and again["user"]["role"] == "DRIVER"

    def test_nobody_can_ask_to_be_owner(self):
        assert login("OWNER").status_code == 400

    def test_owner_comes_from_server_settings(self):
        assert login("CLIENT", email="Owner@Example.com").json()["user"]["role"] == "OWNER"

    @pytest.mark.parametrize("bad", [{"aud": "someone-else"}, {"email_verified": False}])
    def test_wrong_claims_are_refused(self, bad):
        assert login("CLIENT", **bad).status_code == 401

    def test_invalid_signature_is_refused(self):
        with patch(VERIFY, side_effect=ValueError("bad")):
            r = APIClient().post(f"{API}/auth/google", {"idToken": "x", "role": "CLIENT"})
        assert r.status_code == 401

    def test_same_email_with_another_google_account_is_refused(self):
        login("CLIENT")
        assert login("CLIENT", sub="g2").status_code == 409

    def test_disabled_account(self):
        login("CLIENT")
        User.objects.update(is_active=False)
        assert login().status_code == 403


@pytest.mark.django_db
def test_tokens_work_rotate_and_can_be_revoked():
    session = login("CLIENT").json()
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {session['access']}")
    assert api.get(f"{API}/users/me").json()["email"] == "new@example.com"
    fresh = APIClient().post(f"{API}/auth/refresh", {"refresh": session["refresh"]})
    assert fresh.status_code == 200
    assert APIClient().post(f"{API}/auth/refresh", {"refresh": session["refresh"]}).status_code == 401
    APIClient().post(f"{API}/auth/logout", {"refresh": fresh.json()["refresh"]})
    assert APIClient().post(f"{API}/auth/refresh", {"refresh": fresh.json()["refresh"]}).status_code == 401


def test_owner_password_login(owner, make_client):
    url = f"{API}/auth/owner/login"
    assert APIClient().post(url, {"email": "owner@example.com", "password": "a-long-pass-phrase-9"}).status_code == 200
    assert APIClient().post(url, {"email": "owner@example.com", "password": "wrong"}).status_code == 401
    client = make_client().user
    client.set_password("a-long-pass-phrase-9")
    client.save()
    assert APIClient().post(url, {"email": client.email, "password": "a-long-pass-phrase-9"}).status_code == 401


def test_dev_login_is_off(make_client):
    make_client()
    assert APIClient().post(f"{API}/auth/dev", {"email": "client1@example.com"}).status_code == 404


def test_roles_only_reach_their_own_endpoints(make_client, make_driver, owner):
    client, driver = make_client(), make_driver()
    assert client.get(f"{API}/drivers/me").status_code == 403
    assert client.get(f"{API}/admin/users").status_code == 403
    assert driver.get(f"{API}/clients/me").status_code == 403
    assert driver.get(f"{API}/admin/dashboard").status_code == 403
    assert owner.get(f"{API}/bookings").status_code == 403
    assert APIClient().get(f"{API}/users/me").status_code == 401


def test_a_user_cannot_change_their_role_or_email(make_client):
    client = make_client()
    r = client.patch(f"{API}/users/me", {"role": "OWNER", "email": "x@example.com", "fullName": "New Name"})
    assert r.json()["role"] == "CLIENT" and r.json()["email"] == "client1@example.com"
    assert r.json()["fullName"] == "New Name"
