import base64
import hashlib
import os
import re
import secrets
import ssl
from urllib.parse import urlencode

import httpx
import jwt
from ldap3 import Connection, Server, Tls
from ldap3.utils.dn import escape_rdn


def ldap_login(name, password):
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,100}", name) or not password:
        return False
    if os.environ["LDAP_BIND"].count("{user}") != 1:
        return False
    tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=os.getenv("LDAP_CA"))
    srv = Server(
        os.environ["LDAP_HOST"],
        port=int(os.getenv("LDAP_PORT", "636")),
        use_ssl=True,
        tls=tls,
        connect_timeout=6,
    )
    conn = Connection(
        srv,
        user=os.environ["LDAP_BIND"].replace("{user}", escape_rdn(name)),
        password=password,
        receive_timeout=8,
        auto_referrals=False,
    )
    try:
        return conn.bind()
    finally:
        conn.unbind()


def metadata(provider):
    prefix = provider.upper() + "_"
    issuer = os.environ[prefix + "ISSUER"].rstrip("/")
    if not issuer.startswith("https://"):
        raise ValueError()
    doc = httpx.get(issuer + "/.well-known/openid-configuration", timeout=8).raise_for_status().json()
    if doc["issuer"] != issuer or any(
        not doc[k].startswith("https://")
        for k in ["authorization_endpoint", "token_endpoint", "jwks_uri"]
    ):
        raise ValueError()
    return (
        doc,
        os.environ[prefix + "CLIENT"],
        os.environ[prefix + "SECRET"],
        os.environ["PUBLIC_URL"].rstrip("/") + "/api/iam/callback",
    )


def start(provider, state):
    doc, client, _, callback = metadata(provider)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    nonce = secrets.token_urlsafe(32)
    return (
        doc["authorization_endpoint"]
        + "?"
        + urlencode(
            dict(
                client_id=client,
                redirect_uri=callback,
                response_type="code",
                scope="openid profile",
                state=state,
                nonce=nonce,
                code_challenge=challenge,
                code_challenge_method="S256",
            )
        ),
        nonce,
        verifier,
    )


def finish(provider, code, nonce, verifier):
    doc, client, secret, callback = metadata(provider)
    data = dict(
        grant_type="authorization_code",
        code=code,
        redirect_uri=callback,
        client_id=client,
        client_secret=secret,
        code_verifier=verifier,
    )
    token = (
        httpx.post(doc["token_endpoint"], data=data, timeout=10).raise_for_status().json()["id_token"]
    )
    key = jwt.PyJWKClient(doc["jwks_uri"], timeout=8).get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        key.key,
        algorithms=["RS256"],
        audience=client,
        issuer=doc["issuer"],
        options={"require": ["exp", "iat", "sub", "nonce"]},
    )
    if claims["nonce"] != nonce or claims.get("azp", client) != client:
        raise ValueError()
    return provider + ":" + claims["sub"]
