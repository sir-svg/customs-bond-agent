"""Password-protected, short-lived single-user online TEST upload sessions."""
from __future__ import annotations

import json
import os
import secrets
import time
import re
from http.cookies import SimpleCookie
from threading import RLock

from local_upload import ResultStore

COOKIE = '__Host-bond-test'
AGE = 20 * 60


DEFAULT_ORIGIN = 'https://customs-bond-agent.onrender.com'


def cloud_config():
    """Return a fixed trusted origin and a non-secret setup status.

    Render may forward an internal Host header. Never use the incoming Host to
    derive the trusted origin or silently hide the upload UI because of it.
    """
    password = os.environ.get('BOND_TEST_UPLOAD_PASSWORD','')
    if not password:
        return None,'password_missing'
    if len(password)<16:
        return None,'password_too_short'
    explicit = os.environ.get('BOND_TEST_UPLOAD_ORIGIN','').strip().rstrip('/')
    render_url = os.environ.get('RENDER_EXTERNAL_URL','').strip().rstrip('/')
    hostname = os.environ.get('RENDER_EXTERNAL_HOSTNAME','').strip()
    origin = explicit or render_url or ('https://'+hostname if hostname else DEFAULT_ORIGIN)
    if not re.fullmatch(r'https://[a-zA-Z0-9-]+\.onrender\.com',origin):
        return None,'origin_invalid'
    return origin,'ready'


def configured_origin(environ):
    return cloud_config()[0]


def valid_origin(environ, origin):
    return bool(origin and environ.get('HTTP_ORIGIN')==origin)


class TestAccess:
    def __init__(self):
        self.lock=RLock();self.results=ResultStore();self.session=None;self.created=0;self.result_token=None
        self.next_attempt=0

    def clear(self):
        with self.lock:
            self.session=None;self.result_token=None;self.created=0;self.results.clear()

    def login(self, environ):
        with self.lock:
            if time.monotonic()<self.next_attempt:
                return None,'登录尝试过快，请稍后重试。'
            try:
                length=int(environ.get('CONTENT_LENGTH','0'))
                if not 0<length<=1024 or not environ.get('CONTENT_TYPE','').startswith('application/json'):
                    raise ValueError()
                data=json.loads(environ['wsgi.input'].read(length))
                candidate=data.get('password')
                if not isinstance(candidate,str) or len(candidate)>300:
                    raise ValueError()
            except (ValueError,TypeError,AttributeError):
                return None,'请输入访问密码。'
            if not secrets.compare_digest(candidate.encode(),os.environ.get('BOND_TEST_UPLOAD_PASSWORD','').encode()):
                self.next_attempt=time.monotonic()+3
                return None,'访问密码不正确。'
            self.clear()
            self.session=secrets.token_urlsafe(32);self.created=time.monotonic();self.next_attempt=0
            return self.session,None

    def authorized(self,environ):
        with self.lock:
            if not self.session or time.monotonic()-self.created>AGE:
                self.clear();return None
            try:
                cookies=SimpleCookie();cookies.load(environ.get('HTTP_COOKIE',''))
                token=cookies[COOKIE].value
            except Exception:
                return None
            return token if secrets.compare_digest(token.encode(),self.session.encode()) else None

    def put(self,session,files):
        with self.lock:
            if self.session != session or time.monotonic()-self.created>AGE:
                return False
            self.result_token=self.results.put(files);return True

    def get(self,session,name):
        with self.lock:
            if self.session!=session or not self.result_token:
                return None
            return self.results.get(self.result_token,name)

    def delete_results(self,session):
        with self.lock:
            if self.session==session:
                self.result_token=None;self.results.clear()


def session_cookie(token):
    return (f'{COOKIE}={token}; Path=/; Max-Age={AGE if token else 0}; '
            'HttpOnly; Secure; SameSite=Strict')


ACCESS=TestAccess()
