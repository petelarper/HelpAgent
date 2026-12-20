"""Console sign-in: TOTP codes (RFC 6238), login sessions and a sign-in lockout. Standard library only."""
import base64
import hashlib
import hmac
import secrets
import struct
import threading
import time
from urllib.parse import quote


def _key(secret_b32):
    """Decode a base32 secret, with or without spaces, case or padding."""
    s = secret_b32.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def totp_now(secret_b32, t=None, step=30, digits=6):
    """The 6-digit (or `digits`) code for time t, seconds since the epoch, default now."""
    if t is None:
        t = time.time()
    mac = hmac.new(_key(secret_b32), struct.pack(">Q", int(t // step)), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def totp_ok(secret_b32, code, t=None, step=30):
    """True if code matches the current step or one step either side (clock drift)."""
    if t is None:
        t = time.time()
    code = "".join(str(code or "").split())
    if len(code) != 6 or not code.isdigit():
        return False
    return any(hmac.compare_digest(totp_now(secret_b32, t + d * step, step), code) for d in (-1, 0, 1))


def new_secret():
    """A new random 20-byte secret, base32 text for an authenticator app."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def otpauth_uri(secret_b32, label="Help Agent"):
    """The otpauth:// address an authenticator app reads (or shows as a QR code)."""
    name = quote(label)
    return f"otpauth://totp/{name}?secret={secret_b32}&issuer={name}"


def _hash(token):
    """Sessions are stored as a hash, so a copy of memory does not hold usable tokens."""
    return hashlib.sha256(token.encode()).hexdigest()


class Sessions:
    """Login sessions in memory. Each lasts 12 hours and slides forward on use."""

    def __init__(self, ttl=12 * 3600, clock=time.time):
        self.ttl, self.clock = ttl, clock
        self.lock = threading.Lock()
        self.items = {}

    def create(self):
        """Start a session and return its token. Only the token's hash is kept."""
        token = secrets.token_urlsafe(32)
        now = self.clock()
        with self.lock:
            self.items = {h: until for h, until in self.items.items() if until > now}
            self.items[_hash(token)] = now + self.ttl
        return token

    def check(self, token):
        """True if the token is a live session; using it extends the expiry."""
        h = _hash(token or "")
        now = self.clock()
        with self.lock:
            until = self.items.get(h)
            if until is None:
                return False
            if until <= now:
                del self.items[h]
                return False
            self.items[h] = now + self.ttl
            return True

    def drop(self, token):
        """Sign out: forget this token."""
        with self.lock:
            self.items.pop(_hash(token or ""), None)


class Lockout:
    """After 5 failed sign-ins within 15 minutes, an address is blocked for 15 minutes."""
    LIMIT, WINDOW, BLOCK = 5, 15 * 60, 15 * 60

    def __init__(self, clock=time.time):
        self.clock = clock
        self.lock = threading.Lock()
        self.fails = {}
        self.until = {}

    def blocked(self, ip):
        """True while this address is locked out."""
        with self.lock:
            if self.until.get(ip, 0) > self.clock():
                return True
            self.until.pop(ip, None)
            return False

    def failed(self, ip):
        """Record a wrong password or code from this address."""
        now = self.clock()
        with self.lock:
            recent = [t for t in self.fails.get(ip, []) if now - t < self.WINDOW]
            recent.append(now)
            if len(recent) >= self.LIMIT:
                self.until[ip] = now + self.BLOCK
                recent = []
            self.fails[ip] = recent

    def succeeded(self, ip):
        """A good sign-in clears the record for this address."""
        with self.lock:
            self.fails.pop(ip, None)
            self.until.pop(ip, None)
