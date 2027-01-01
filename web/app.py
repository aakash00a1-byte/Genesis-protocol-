"""
Genesis Protocol - Web Application Backend

Flask-based web server with authentication and AI chat API.
Channel isolation: Web users ONLY receive web responses.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import pathlib
import re
import secrets
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from functools import wraps
from typing import Any, Dict, Optional

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sqlite3

from flask import Flask, Response, jsonify, redirect, render_template, request, session, url_for

from genesis_protocol.integrations import voice_commands
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

# Import channel isolation
from genesis_protocol import __version__
from genesis_protocol.core.channel import Channel, get_channel_isolation

# ============================================================================
# VERSION & METRICS
# ============================================================================
# One number, taken from the package. A hand-typed copy here drifted: the README
# advertised 1.0.0, /api/version said 1.1.0 and the package said 1.2.0, so a
# merged change never moved the version anywhere.
VERSION = __version__


def _build_date() -> str:
    """The date this image was built, stamped by the Dockerfile.

    A hardcoded date was wrong within a week of being written.
    """
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for candidate in ("/app/BUILD_DATE", os.path.join(repo_root, "BUILD_DATE")):
        try:
            with open(candidate, encoding="utf-8") as fh:
                stamped = fh.read().strip()
        except OSError:
            continue
        if stamped:
            return stamped
    return os.environ.get("GENESIS_BUILD_DATE", "unknown")


BUILD_DATE = _build_date()
START_TIME = time.time()

# Metrics (thread-safe counters)
_metrics_lock = threading.Lock()
_metrics = {
    'request_count': 0,
    'error_count': 0,
    'total_latency_ms': 0,
    'provider_latency': {},  # {'groq': [latencies]}
}

def increment_metric(name: str, value: int = 1):
    """Thread-safe metric increment."""
    with _metrics_lock:
        _metrics[name] = _metrics.get(name, 0) + value

def record_latency(provider: str, latency_ms: float):
    """Record provider latency."""
    with _metrics_lock:
        _metrics['total_latency_ms'] += latency_ms
        if provider not in _metrics['provider_latency']:
            _metrics['provider_latency'][provider] = []
        _metrics['provider_latency'][provider].append(latency_ms)
        # Keep last 100 latencies per provider
        if len(_metrics['provider_latency'][provider]) > 100:
            _metrics['provider_latency'][provider] = _metrics['provider_latency'][provider][-100:]

def get_metrics() -> Dict[str, Any]:
    """Get current metrics snapshot."""
    with _metrics_lock:
        m = _metrics.copy()
        m['uptime_seconds'] = time.time() - START_TIME
        
        # Calculate average latencies
        if m['provider_latency']:
            avg_latencies = {
                p: sum(vals) / len(vals) if vals else 0 
                for p, vals in m['provider_latency'].items()
            }
            m['avg_provider_latency'] = avg_latencies
        else:
            m['avg_provider_latency'] = {}
        
        if m['request_count'] > 0:
            m['avg_latency_ms'] = m['total_latency_ms'] / m['request_count']
        else:
            m['avg_latency_ms'] = 0
            
        return m

# Initialize Flask app
app = Flask(__name__, 
            template_folder='templates',
            static_folder='static')


def _asset_version():
    """Fingerprint for static assets, so a deploy is never served stale.

    Flask revalidates static files, but a browser can still reuse a
    same-session copy of a stylesheet it already has, which shows an old layout
    after a redesign. A version query makes each deploy a new URL.
    """
    newest = 0
    for root, _dirs, files in os.walk(app.static_folder):
        for name in files:
            try:
                newest = max(newest, int(os.path.getmtime(os.path.join(root, name))))
            except OSError:
                continue
    return str(newest)


@app.context_processor
def _inject_asset_version():
    return {'asset_version': _asset_version()}

# A known secret key makes session cookies and mobile bearer tokens forgeable by
# anyone. Production must supply a strong SECRET_KEY; a missing or public value
# aborts startup instead of silently signing with a guessable key.
_DEFAULT_SECRET_KEY = 'genesis-secret-key-change-in-production'
_PRODUCTION_ENV_MARKERS = (
    'SPACE_ID',              # Hugging Face Spaces (the only live host)
)
_INSECURE_SECRET_KEYS = {
    _DEFAULT_SECRET_KEY,
    'change-this-to-a-secure-random-string',
    'change-me',
    'changeme',
    'secret',
    'test',
    'dev',
    'development',
    'genesis',
}


def _looks_like_production() -> bool:
    """True when a hosting marker is present, or the operator opts in."""
    if any(os.environ.get(name) for name in _PRODUCTION_ENV_MARKERS):
        return True
    return os.environ.get('GENESIS_ENV', '').strip().lower() in {'production', 'prod'}


def _resolve_secret_key() -> str:
    """Return a safe secret key, or refuse to start.

    Production (a hosting marker or ``GENESIS_ENV=production``) must supply a
    strong SECRET_KEY; a missing or known-insecure value aborts startup rather
    than falling back to a public default. Local development without
    SECRET_KEY gets a fresh random per-process key, so sessions are never
    signed with a public value and no secret is ever printed.
    """
    configured = os.environ.get('SECRET_KEY', '').strip()
    if configured and configured not in _INSECURE_SECRET_KEYS and len(configured) >= 16:
        return configured

    if not configured:
        reason = 'SECRET_KEY is not set'
    elif configured in _INSECURE_SECRET_KEYS:
        reason = 'SECRET_KEY is a known insecure default'
    else:
        reason = 'SECRET_KEY is too short (needs at least 16 characters)'

    if _looks_like_production():
        raise RuntimeError(
            f"{reason}; refusing to start in production. Set a strong SECRET_KEY "
            "(32+ random bytes). Generate one with: python -c "
            "\"import secrets; print(secrets.token_urlsafe(48))\". "
            "The value is never logged."
        )

    logging.getLogger(__name__).warning(
        "%s; using a random per-process key for local development only. "
        "Sessions will not survive a restart or span multiple workers. "
        "Set SECRET_KEY to a strong value for any real deployment.", reason
    )
    return secrets.token_urlsafe(48)


app.secret_key = _resolve_secret_key()
app.permanent_session_lifetime = timedelta(days=7)

# Behind the reverse proxy (HF Spaces) the socket peer is the proxy,
# so request.remote_addr rotates per request and every IP-keyed control — the
# rate limiter above all — keys on a value that never repeats. Trust one hop of
# X-Forwarded-For so the limiter sees the real client. The proxy appends the
# real address, so a client-supplied X-Forwarded-For cannot spoof the key.
app.wsgi_app = ProxyFix(
    app.wsgi_app,
    x_for=int(os.environ.get("TRUSTED_PROXY_HOPS", "1")),
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Provider name -> env var holding its API key. Diagnostics reports each as a
# boolean; the key itself is never read into a response.
# Fallback only: a provider that is registered in the chain reports for itself.
# The map named one env var per provider, so deepseek was reported
# "not configured" while the chain was serving from it - the deployment secret
# is DEEPSEEKAI_API_KEY and that provider accepts both names.
PROVIDER_ENV_VARS = {
    'groq': 'GROQ_API_KEY',
    'openai': 'OPENAI_API_KEY',
    'gemini': 'GEMINI_API_KEY',
    'claude': 'ANTHROPIC_API_KEY',
    'deepseek': 'DEEPSEEK_API_KEY',
    'mistral': 'MISTRAL_API_KEY',
}

PROVIDER_ENV_ALIASES = {
    'deepseek': ('DEEPSEEK_API_KEY', 'DEEPSEEKAI_API_KEY'),
    'gemini': ('GEMINI_API_KEY', 'GOOGLE_API_KEY'),
}


def _provider_configured_report():
    """Ask the provider chain first, so the two endpoints cannot disagree.

    /api/identity and /api/capabilities read the chain; this endpoint read a
    static map. A key set under a second accepted name (DEEPSEEKAI_API_KEY) was
    therefore invisible here, which reads as "no key" instead of "working".
    """
    report = {}
    try:
        from genesis_protocol.ai.provider_chain import get_provider_chain

        chain = get_provider_chain()
        registered = list((chain._providers or {}).items())
        available = set(chain.get_available_providers())
        for name, provider in registered:
            configured = name in available
            if not configured and provider is not None:
                try:
                    configured = bool(provider.is_configured())
                except Exception:
                    configured = False
            report[f'{name}_configured'] = bool(configured)
    except Exception:
        pass

    for provider_name, env_var in PROVIDER_ENV_VARS.items():
        key = f'{provider_name}_configured'
        if key in report:
            continue
        names = PROVIDER_ENV_ALIASES.get(provider_name, (env_var,))
        report[key] = any(bool(os.environ.get(n, '')) for n in names)
    return report


def _optional_dependency_status(module_name, label):
    """Report an optional backend honestly instead of assuming it is present."""
    try:
        __import__(module_name)
        return f'{label} (available)'
    except ImportError:
        return f'{label} (not installed)'


def _cache_backend_status():
    """Report the cache backend actually in use."""
    try:
        import redis  # noqa: F401
    except ImportError:
        return 'in-memory (redis not installed)'
    return 'redis (client installed; connection verified at first use)'


# Rate limiting. flask-limiter is optional; when it cannot be imported we fall
# back to a small in-process limiter rather than a no-op. A no-op fallback hid
# a broken limiter in production once already: every auth route answered
# normally, with no error, so the guard was silently absent.
class _MemoryRateLimiter:
    """Fixed-window limiter used only when flask-limiter is unavailable.

    The auth routes are served by a single process, so an in-process counter
    is enough to blunt brute force. It is deliberately simple: one window per
    (endpoint, client), reset when the window elapses.
    """

    def __init__(self):
        self._hits: Dict[Any, Any] = {}
        self._lock = threading.Lock()

    def limit(self, rate: str, **_kwargs):
        count_str, _, window = rate.partition(" per ")
        try:
            count = int(count_str)
        except ValueError:
            count = 10
        seconds = 60 if window.strip().startswith("minute") else 1

        def decorator(func):
            @wraps(func)
            def wrapper(*args, **kwargs):
                if _rate_limit_exempt():
                    return func(*args, **kwargs)
                key = (func.__name__, request.remote_addr or "unknown")
                now = time.time()
                with self._lock:
                    start, hits = self._hits.get(key, (now, 0))
                    if now - start >= seconds:
                        start, hits = now, 0
                    hits += 1
                    self._hits[key] = (start, hits)
                if hits > count:
                    return jsonify({'error': 'Too many requests, slow down'}), 429
                return func(*args, **kwargs)

            return wrapper

        return decorator


try:
    from flask_limiter import Limiter
    from flask_limiter.util import get_remote_address

    limiter = Limiter(
        key_func=get_remote_address,
        app=app,
        default_limits=[],
        storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
    )
    RATE_LIMITER_BACKEND = "flask-limiter"
except Exception as _limiter_error:  # pragma: no cover - optional dependency
    logging.getLogger(__name__).warning(
        "flask-limiter unavailable (%s); using in-process rate limiter",
        _limiter_error,
    )
    limiter = _MemoryRateLimiter()
    RATE_LIMITER_BACKEND = "in-process"

# Database setup
DATABASE = 'genesis.db'


def get_db():
    """Get database connection."""
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def json_body() -> Dict[str, Any]:
    """Parse the request body as a JSON object.

    A malformed, missing or non-object body (e.g. a JSON array or string)
    yields an empty dict instead of raising, so callers can validate fields
    and return a 400 rather than crashing with a 500.
    """
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


MAX_FIELD_LENGTH = 254
MAX_MEMORY_CONTENT = 4000
MAX_PAGE_SIZE = 100


def _is_browser_form_post() -> bool:
    """True when the request came from an HTML <form> submit.

    A browser form sends ``application/x-www-form-urlencoded`` (or multipart).
    JSON clients send ``application/json``. Anything else is treated as an API
    caller so it still receives a machine-readable error body.
    """
    return request.mimetype in (
        'application/x-www-form-urlencoded',
        'multipart/form-data',
    )


def string_field(data: dict, key: str,
                 max_length: int = MAX_FIELD_LENGTH):
    """Return a non-empty string field, or None.

    A JSON body can carry a number, list or object where a string is
    expected. Rejecting it here keeps the bad type away from ``len()`` and
    the database driver, which would otherwise answer with a 500 instead of
    a 400.
    """
    value = data.get(key)
    if not isinstance(value, str) or not value or len(value) > max_length:
        return None
    return value


USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
def _valid_email(value: str) -> bool:
    """Linear email shape check.

    Deliberately not a regex: ``^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$`` backtracks
    polynomially on a long string with many dots. This is a shape check, not a
    deliverability check - the address is still unverified.
    """
    if not value or len(value) > MAX_FIELD_LENGTH:
        return False
    if value.count("@") != 1 or any(ch.isspace() for ch in value):
        return False
    local, _, domain = value.partition("@")
    if not local or not domain or "." not in domain:
        return False
    return not (domain.startswith(".") or domain.endswith("."))
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 1024


def validate_registration(username: str, email: str, password: str) -> Optional[str]:
    """Return an error message for bad signup input, or None when it is valid.

    Registration is open to the public, so the shape of the input is checked
    here rather than stored as-is: a username becomes a path/URL component and
    a display name, and an unvalidated email is useless for account recovery.
    """
    if not USERNAME_PATTERN.match(username or ""):
        return "Username must be 3-32 characters (letters, digits, dot, dash, underscore)"
    if not _valid_email(email or ""):
        return "Enter a valid email address"
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Password must be at most {MAX_PASSWORD_LENGTH} characters"
    return None


def _rate_limit_exempt() -> bool:
    """Skip rate limits under test so the suite stays deterministic."""
    return bool(app.config.get("TESTING"))


AUTH_RATE_LIMIT = "10 per minute"

# One definition for the table: init_db() and the startup self-check both need
# it, and a second copy drifts the moment either is edited.
CHAT_HISTORY_DDL = '''
    CREATE TABLE IF NOT EXISTS chat_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        message TEXT NOT NULL,
        response TEXT,
        model_used TEXT,
        provider TEXT,
        quality_score REAL,
        mode TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users (id)
    )
'''


def init_db():
    """Initialize database tables."""
    conn = get_db()
    cursor = conn.cursor()
    
    # Users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT DEFAULT 'user',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_login TIMESTAMP,
            is_active INTEGER DEFAULT 1,
            usage_count INTEGER DEFAULT 0
        )
    ''')
    
    # Chat history table
    cursor.execute(CHAT_HISTORY_DDL)
    
    # Request logs table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS request_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            provider TEXT,
            model TEXT,
            intent TEXT,
            status TEXT,
            latency_ms INTEGER,
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    # Admin provisioning. ADMIN_PASSWORD is the source of truth: when it is set
    # the admin account is created with it, and an existing admin is brought in
    # line with it. Only seeding on first run meant a rotated ADMIN_PASSWORD
    # never took effect - the login kept failing against the old hash, and the
    # documented default ('genesis-admin-2024') failed too because the Space set
    # ADMIN_PASSWORD at creation. Never log the password itself.
    admin_password = os.environ.get('ADMIN_PASSWORD')
    cursor.execute('SELECT id, password_hash FROM users WHERE username = "admin"')
    admin_row = cursor.fetchone()
    if admin_row is None:
        password = admin_password or 'genesis-admin-2024'
        if not admin_password:
            logger.warning(
                "Default admin password in use; set ADMIN_PASSWORD in production")
        cursor.execute('''
            INSERT INTO users (username, email, password_hash, role)
            VALUES (?, ?, ?, ?)
        ''', ('admin', 'admin@genesis.ai', generate_password_hash(password), 'admin'))
        logger.info("Administrator account provisioned")
    elif admin_password and not check_password_hash(
            admin_row['password_hash'], admin_password):
        cursor.execute('UPDATE users SET password_hash = ? WHERE id = ?',
                       (generate_password_hash(admin_password), admin_row['id']))
        logger.info("Administrator password reconciled with ADMIN_PASSWORD")
    
    conn.commit()
    conn.close()
    logger.info("Database initialized")


# Authentication decorators
def _mobile_token_secret():
    """Key for mobile bearer-token signatures, distinct from the session key."""
    return os.environ.get('MOBILE_TOKEN_SECRET') or app.secret_key


def _issue_mobile_token(user_id, issued_at=None):
    """Return a signed mobile token: genesis_mobile_<id>_<issued_at>_<sig>.

    The signature is what makes the token unforgeable. Without it the id and
    timestamp were plain text, so anyone could mint a token for any user id.
    """
    issued_at = int(time.time()) if issued_at is None else int(issued_at)
    payload = f"{int(user_id)}.{issued_at}"
    sig = hmac.new(
        str(_mobile_token_secret()).encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return f"genesis_mobile_{int(user_id)}_{issued_at}_{sig}"


def _verify_mobile_token(token, max_age_seconds=30 * 24 * 3600):
    """Return the user id for a valid, unexpired token, else None."""
    parts = str(token).split('_')
    # genesis_mobile_<id>_<issued_at>_<sig>
    if len(parts) != 5 or parts[0] != 'genesis' or parts[1] != 'mobile':
        return None
    try:
        user_id = int(parts[2])
        issued_at = int(parts[3])
    except ValueError:
        return None
    if issued_at <= 0 or (time.time() - issued_at) > max_age_seconds:
        return None
    expected = _issue_mobile_token(user_id, issued_at)
    return user_id if hmac.compare_digest(str(token), expected) else None


def _restore_session_from_token(user_id):
    """Populate the session from the users row behind a mobile token.

    The token carries only the user id, so a Bearer request used to arrive with
    no username and no role. `admin_required` then answered 403 to the real
    admin, and `/api/chat` applied the non-admin rate limit to them. Unknown or
    deactivated users are refused so a token for a deleted account fails closed.
    """
    conn = get_db()
    try:
        row = conn.execute(
            'SELECT id, username, role, is_active FROM users WHERE id = ?',
            (int(user_id),),
        ).fetchone()
    finally:
        conn.close()
    if row is None or not row['is_active']:
        return False
    session['user_id'] = row['id']
    session['username'] = row['username']
    session['role'] = row['role']
    return True


def _authenticate_from_token():
    """Adopt a Bearer token into the session; True when the caller is identified.

    Both decorators need this: `admin_required` previously read only the
    session, so a mobile client could never reach an admin route at all - the
    real admin got 401, not because of the role but because the token was never
    exchanged for a session.

    A present Bearer header always decides. A bad token is never rescued by a
    valid cookie, which would let an expired token ride an active session.
    """
    auth_header = request.headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        user_id = _verify_mobile_token(auth_header[7:])
        return user_id is not None and _restore_session_from_token(user_id)
    return 'user_id' in session


def login_required(f):
    """Decorator to require login - supports both session and Bearer token auth."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Check for Bearer token in Authorization header
        auth_header = request.headers.get('Authorization', '')
        if auth_header.startswith('Bearer '):
            if _authenticate_from_token():
                return f(*args, **kwargs)
            # A malformed or forged token must never fall through to an
            # anonymous session: fail closed here instead.
            return jsonify({'error': 'Unauthorized', 'login_required': True}), 401

        # Fall back to session check
        if 'user_id' not in session:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'error': 'Unauthorized', 'login_required': True}), 401
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    """Decorator to require admin role."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # An /api/ caller gets JSON, never an HTML redirect: a 302 to /login or
        # /chat is unreadable to an API client and looks like success to a
        # redirect-following one. Mirrors login_required.
        wants_json = request.is_json or request.path.startswith('/api/')
        if not _authenticate_from_token():
            if wants_json:
                return jsonify({'error': 'Unauthorized', 'login_required': True}), 401
            return redirect(url_for('login'))
        if session.get('role') != 'admin':
            if wants_json:
                return jsonify({'error': 'Admin access required'}), 403
            return redirect(url_for('chat'))
        return f(*args, **kwargs)
    return decorated_function


# ============================================================================
# API AUTH ROUTES (for mobile app)
# ============================================================================

@app.route('/api/auth/login', methods=['POST'])
@limiter.limit(AUTH_RATE_LIMIT, exempt_when=_rate_limit_exempt)
def api_auth_login():
    """Mobile API login endpoint."""
    data = json_body()
    username = string_field(data, 'username')
    password = string_field(data, 'password', max_length=1024)
    
    if not username or not password:
        return jsonify({'error': 'Username and password required'}), 400
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, username, email, password_hash, role, is_active 
        FROM users WHERE username = ?
    ''', (username,))
    user = cursor.fetchone()
    conn.close()
    
    if not user:
        return jsonify({'error': 'Invalid credentials'}), 401
    
    if not check_password_hash(user['password_hash'], password):
        return jsonify({'error': 'Invalid credentials'}), 401
    
    if not user['is_active']:
        return jsonify({'error': 'Account disabled'}), 403
    
    # Create session
    session.permanent = True
    session['user_id'] = user['id']
    session['username'] = user['username']
    session['role'] = user['role']
    
    # Generate token for mobile auth
    token = _issue_mobile_token(user['id'])
    
    return jsonify({
        'success': True,
        'token': token,
        'user': {
            'id': user['id'],
            'username': user['username'],
            'email': user['email'],
            'role': user['role']
        }
    })


@app.route('/api/auth/register', methods=['POST'])
@limiter.limit(AUTH_RATE_LIMIT, exempt_when=_rate_limit_exempt)
def api_auth_register():
    """Mobile API registration endpoint."""
    data = json_body()
    username = string_field(data, 'username')
    email = string_field(data, 'email')
    password = string_field(data, 'password', max_length=MAX_PASSWORD_LENGTH)

    if not username or not email or not password:
        return jsonify({'error': 'All fields required'}), 400

    error = validate_registration(username, email, password)
    if error:
        return jsonify({'error': error}), 400
    
    try:
        conn = get_db()
        cursor = conn.cursor()
        password_hash = generate_password_hash(password)
        cursor.execute('''
            INSERT INTO users (username, email, password_hash, role)
            VALUES (?, ?, ?, ?)
        ''', (username, email, password_hash, 'user'))
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        # Auto-login
        session.permanent = True
        session['user_id'] = user_id
        session['username'] = username
        session['role'] = 'user'
        
        token = _issue_mobile_token(user_id)
        
        return jsonify({
            'success': True,
            'token': token,
            'user': {
                'id': user_id,
                'username': username,
                'email': email,
                'role': 'user'
            }
        })
    except sqlite3.IntegrityError:
        return jsonify({'error': 'Username or email already exists'}), 409


@app.route('/api/auth/logout', methods=['POST'])
def api_auth_logout():
    """Mobile API logout endpoint."""
    session.clear()
    return jsonify({'success': True})


@app.route('/api/auth/me', methods=['GET'])
def api_auth_me():
    """Get current user info.

    Accepts a Bearer token as well as a session cookie: a mobile client has no
    cookie, so without token adoption every profile read returned 401 even
    though the same token worked on every other route.
    """
    if not _authenticate_from_token():
        return jsonify({'error': 'Unauthorized', 'login_required': True}), 401
    
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, username, email, role, created_at
        FROM users WHERE id = ?
    ''', (session['user_id'],))
    user = cursor.fetchone()
    conn.close()
    
    if not user:
        return jsonify({'error': 'User not found'}), 404
    
    # is_owner answers "does GLUTEN know it is me?" without exposing the owner
    # ids: a boolean, computed the same way the spoken command layer decides.
    return jsonify({
        'user': {
            'id': user['id'],
            'username': user['username'],
            'email': user['email'],
            'role': user['role'],
            'created_at': user['created_at'],
            'is_owner': _owner_name(session['user_id']) is not None
        }
    })


@app.route('/api/user', methods=['GET'])
@login_required
def api_user():
    """Get current user info (alias for /api/auth/me)."""
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, username, email, role, created_at, usage_count
        FROM users WHERE id = ?
    ''', (session['user_id'],))
    user = cursor.fetchone()
    conn.close()
    
    if not user:
        return jsonify({'error': 'User not found'}), 404
    
    return jsonify({
        'id': user['id'],
        'username': user['username'],
        'email': user['email'],
        'role': user['role'],
        'created_at': user['created_at'],
        'usage_count': user['usage_count']
    })


@app.route('/api/chat/conversations', methods=['GET'])
@login_required
def api_chat_conversations():
    """Get user's chat conversations."""
    user_id = session['user_id']
    limit = request.args.get('limit', 50, type=int)
    
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    # Get conversations from chat_history
    cursor.execute('''
        SELECT 
            MIN(id) as id,
            SUBSTR(message, 1, 50) as title,
            message,
            response,
            model_used,
            provider,
            created_at
        FROM chat_history 
        WHERE user_id = ?
        GROUP BY DATE(created_at), SUBSTR(message, 1, 30)
        ORDER BY created_at DESC
        LIMIT ?
    ''', (user_id, limit))
    
    conversations = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    return jsonify({'conversations': conversations})


@app.route('/api/chat/history/<int:chat_id>', methods=['GET'])
@login_required
def api_chat_history_by_id(chat_id):
    """Get a specific chat conversation by ID."""
    user_id = session['user_id']
    
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT * FROM chat_history 
        WHERE id = ? AND user_id = ?
    ''', (chat_id, user_id))
    
    chat = cursor.fetchone()
    
    if not chat:
        conn.close()
        return jsonify({'error': 'Chat not found'}), 404
    
    conn.close()
    
    # Return as array of messages for compatibility
    return jsonify({
        'messages': [
            {'role': 'user', 'content': chat['message'], 'created_at': chat['created_at']},
            {'role': 'assistant', 'content': chat['response'], 'created_at': chat['created_at']}
        ]
    })


# Authentication routes
@app.route('/login', methods=['GET', 'POST'])
@limiter.limit(AUTH_RATE_LIMIT, exempt_when=_rate_limit_exempt)
def login():
    """User login."""
    if request.method == 'POST':
        data = json_body() if request.is_json else request.form
        username = string_field(data, 'username')
        password = string_field(data, 'password', max_length=1024)
        
        if not username or not password:
            if _is_browser_form_post():
                return render_template('login.html', error='Username and password required'), 400
            return jsonify({'error': 'Username and password required'}), 400
        
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, username, password_hash, role, is_active 
            FROM users WHERE username = ?
        ''', (username,))
        user = cursor.fetchone()
        conn.close()
        
        if user and check_password_hash(user['password_hash'], password):
            if not user['is_active']:
                return jsonify({'error': 'Account disabled'}), 403
            
            session.permanent = True
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']
            
            # Update last login
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute('UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE id = ?', (user['id'],))
            conn.commit()
            conn.close()
            
            logger.info(f"User {username} logged in")
            
            if request.is_json:
                return jsonify({'success': True, 'redirect': '/chat', 'role': user['role']})
            return redirect(url_for('chat'))
        
        if request.is_json:
            return jsonify({'error': 'Invalid credentials'}), 401
        return render_template('login.html', error='Invalid credentials')
    
    if 'user_id' in session:
        return redirect(url_for('chat'))
    
    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
@limiter.limit(AUTH_RATE_LIMIT, exempt_when=_rate_limit_exempt)
def register():
    """User registration."""
    if request.method == 'POST':
        data = json_body() if request.is_json else request.form
        username = string_field(data, 'username')
        email = string_field(data, 'email')
        password = string_field(data, 'password', max_length=MAX_PASSWORD_LENGTH)

        if not username or not email or not password:
            if _is_browser_form_post():
                return render_template('register.html', error='All fields required'), 400
            return jsonify({'error': 'All fields required'}), 400

        error = validate_registration(username, email, password)
        if error:
            if _is_browser_form_post():
                return render_template('register.html', error=error), 400
            return jsonify({'error': error}), 400
        
        try:
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO users (username, email, password_hash, role)
                VALUES (?, ?, ?, ?)
            ''', (username, email, generate_password_hash(password), 'user'))
            conn.commit()
            conn.close()
            
            logger.info(f"User {username} registered")
            
            if request.is_json:
                return jsonify({'success': True, 'redirect': '/login'})
            return redirect(url_for('login'))
            
        except sqlite3.IntegrityError:
            if _is_browser_form_post():
                return render_template('register.html', error='Username or email already exists'), 400
            return jsonify({'error': 'Username or email already exists'}), 400
    
    return render_template('register.html')


@app.route('/logout')
def logout():
    """User logout."""
    username = session.get('username')
    session.clear()
    logger.info(f"User {username} logged out")
    return redirect(url_for('login'))


# Main routes
@app.route('/')
def index():
    """Homepage: a landing page for visitors, the chat for signed-in users."""
    if 'user_id' in session:
        # The Control Room is the overview. Sending signed-in users to /chat made
        # the "Overview" nav entry and "Console" the same page.
        return redirect(url_for('dashboard'))
    return render_template('index_v4.html')


@app.route('/chat')
@login_required
def chat():
    """Chat interface."""
    return render_template('chat.html', 
                          username=session.get('username'),
                          role=session.get('role'))


@app.route('/gemini')
@login_required
def gemini():
    """Legacy Gemini-style chat URL, kept working via redirect.

    The chat UIs drifted apart and disagreed about the same API. There is one
    chat page now; old bookmarks still land somewhere useful.
    """
    return redirect(url_for('chat'))


@app.route('/ultra')
@login_required
def ultra():
    """Legacy 'ultra' chat URL, kept working via redirect. See ``gemini``."""
    return redirect(url_for('chat'))


@app.route('/agent')
@login_required
def agent_workspace():
    """AI Agent Workspace - Full autonomous agent experience."""
    return render_template('agent_workspace.html',
                          username=session.get('username'),
                          role=session.get('role'))


@app.route('/settings')
@login_required
def settings():
    """Settings page."""
    from genesis_protocol.config import get_config

    config = get_config()
    
    # Get provider status
    providers = {
        'groq': config.groq.is_configured(),
        'openai': config.openai.is_configured(),
        'gemini': config.gemini.is_configured(),
        'claude': config.claude.is_configured(),
        'deepseek': config.deepseek.is_configured(),
        'mistral': config.mistral.is_configured(),
        'huggingface': config.huggingface.is_configured(),
    }
    
    return render_template('settings.html',
                          username=session.get('username'),
                          providers=providers,
                          version=VERSION)


@app.route('/admin')
@admin_required
def admin():
    """Admin dashboard."""
    return render_template('admin.html',
                          username=session.get('username'))


def _web_command_reply(message, user_id):
    """/do, /cancel and /tasks on the web channel, or None to reach the agent.

    Telegram parses these before the model. The web chat sent "/do Hello" to the
    model, which refused it as a coding task instead of parking the order. The
    same holds for plain language: "ye bug fix karo" is the same order, so both
    channels read the same interpreter.
    """
    from genesis_protocol.agentic.policy import AgentPolicy
    from genesis_protocol.updates import (
        interpret_owner_message,
        is_tasks_command,
        parse_work_order,
    )

    text = (message or '').strip()
    work = parse_work_order(text)
    tasks = is_tasks_command(text)
    if work is None and not tasks:
        intent = interpret_owner_message(text) if not text.startswith('/') else None
        if intent is None:
            return None
        if intent.verb == 'tasks':
            tasks = True
        elif intent.verb in {'do', 'cancel'}:
            work = (intent.verb, intent.arg)
        else:
            # Approving is the merge gate. It stays an explicit act, and the
            # web channel has no harness reply path, so say what to do instead
            # of guessing.
            if not AgentPolicy().is_owner(user_id):
                return None
            target = f" {intent.arg}" if intent.arg else ""
            return (
                f"Approve/reject ke liye PR number ke saath bhejo: "
                f"approve {intent.arg or '<number>'} — ya Telegram par "
                f"'{intent.verb}{target}' likh do."
            )
    if not AgentPolicy().is_owner(user_id):
        return "🚫 Ye command sirf owner ke liye hai."
    if work is not None:
        return _work_order_reply(work[0], work[1])[0]
    return _tasks_reply()


# API Routes
@app.route('/api/chat', methods=['POST'])
@login_required
def api_chat():
    """Chat API endpoint - WEB CHANNEL ONLY."""
    increment_metric('request_count')
    start_time = time.time()
    
    # Support both JSON and FormData
    if request.is_json:
        data = request.get_json()
        message = data.get('message', '')
        provider = data.get('provider', 'auto')
        model = data.get('model', '')
    else:
        message = request.form.get('message', '')
        provider = request.form.get('provider', 'auto')
        model = request.form.get('model', '')
    
    if not message:
        return jsonify({'error': 'Message required'}), 400
    
    user_id = session['user_id']
    
    command_reply = _web_command_reply(message, user_id)
    if command_reply is not None:
        conn = get_db()
        try:
            conn.execute(
                'INSERT INTO chat_history (user_id, message, response, model_used, '
                'provider, quality_score, mode) VALUES (?, ?, ?, ?, ?, ?, ?)',
                (user_id, message, command_reply, 'command', 'command', 1.0, 'normal'),
            )
            conn.commit()
        finally:
            conn.close()
        return jsonify({
            'success': True,
            'response': command_reply,
            'model': 'command',
            'provider': 'command',
            'quality': 1.0,
            'mode': 'normal',
            'planning': False,
            'tools_used': [],
            'role': None,
            'role_ran': False,
            'tokens': len(message) // 4 + len(command_reply) // 4,
        })

    # Set channel isolation - WEB ONLY
    channel_isolation = get_channel_isolation()
    channel_isolation.set_channel(Channel.WEB)
    channel_isolation.log_channel_activity(Channel.WEB, "chat_request", f"User {user_id} using {provider}/{model}")
    
    # Check rate limit (100 messages per day for non-admin)
    if session.get('role') != 'admin':
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT COUNT(*) FROM chat_history 
            WHERE user_id = ? AND created_at > datetime('now', '-1 day')
        ''', (user_id,))
        count = cursor.fetchone()[0]
        conn.close()
        
        if count >= 100:
            return jsonify({'error': 'Rate limit exceeded. Try again tomorrow.'}), 429
    
    try:
        # Import and use GLUTEN Agent
        import asyncio

        from genesis_protocol.ai.agent import get_genesis_agent
        
        # The user's own recent turns, scoped by user_id in SQL. Without this
        # every message reached the model as a first message, so a follow-up
        # like "uska formula kya hai" had nothing to refer to.
        from genesis_protocol.ai.conversation import load_db_turns

        conn_history = get_db()
        try:
            history = load_db_turns(conn_history, user_id, limit=6)
        finally:
            conn_history.close()

        async def get_response():
            agent = get_genesis_agent()
            result = await agent.process(
                message,
                chat_id=user_id,
                user_id=user_id,
                history=history,
            )
            return result
        
        # FIX: Reuse existing event loop if available
        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        
        result = loop.run_until_complete(get_response())
        
        # Record latency
        latency_ms = (time.time() - start_time) * 1000
        record_latency(result.provider_used or 'unknown', latency_ms)
        
        # Store in database
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO chat_history (user_id, message, response, model_used, provider, quality_score, mode)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (user_id, message, result.response, result.model_used, result.provider_used, 
              result.quality_score, result.mode))
        
        # Increment usage count
        cursor.execute('UPDATE users SET usage_count = usage_count + 1 WHERE id = ?', (user_id,))
        conn.commit()
        conn.close()
        
        # Estimate tokens (rough estimate: ~4 chars per token)
        response_text = result.response if result.response else ""
        tokens_estimate = len(message) // 4 + len(response_text) // 4
        
        return jsonify({
            'success': True,
            'response': result.response if result.response else "AI response unavailable",
            'model': result.model_used,
            'provider': result.provider_used,
            'quality': result.quality_score,
            'mode': result.mode,
            'planning': result.planning_active,
            'tools_used': result.tools_used,
            'role': getattr(result, 'role_id', None),
            'role_ran': bool(getattr(result, 'role_ran', False)),
            'tokens': tokens_estimate
        })
        
    except Exception as e:
        increment_metric('error_count')
        logger.error(f"Chat error: {e}")
        return jsonify({'error': str(e)}), 500




# ============================================================================
# VOICE CONSOLE
# ----------------------------------------------------------------------------
# Chrome, Edge and Android transcribe in the browser (Web Speech API) and never
# touch these routes. They exist for the browsers with no recognition at all
# (Safari, Firefox): the page records audio and posts it here. TTS stays
# browser-side; see genesis_protocol/integrations/voice.py for why.

def _sse(payload):
    """One server-sent event frame."""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _chat_quota_exhausted(user_id):
    """True when this user has spent the daily chat allowance."""
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM chat_history "
            "WHERE user_id = ? AND created_at > datetime('now', '-1 day')",
            (user_id,),
        ).fetchone()
    finally:
        conn.close()
    return (row[0] if row else 0) >= 100


@app.route('/api/voice/status', methods=['GET'])
@login_required
def api_voice_status():
    """Report what voice can actually do here, so the page never guesses."""
    from genesis_protocol.integrations import voice

    return jsonify(voice.status())


@app.route('/api/voice/transcribe', methods=['POST'])
@login_required
def api_voice_transcribe():
    """Transcribe one uploaded clip. Fails closed with a stated reason."""
    from genesis_protocol.integrations import voice

    upload = request.files.get('audio')
    if upload is None:
        return jsonify({'error': 'audio file required', 'field': 'audio'}), 400

    data = upload.read(voice.MAX_AUDIO_BYTES + 1)
    if not data:
        return jsonify({'error': 'empty audio'}), 400
    if len(data) > voice.MAX_AUDIO_BYTES:
        limit_mb = voice.MAX_AUDIO_BYTES // (1024 * 1024)
        return jsonify({'error': f'audio too large (max {limit_mb} MB)'}), 413

    content_type = (upload.content_type or voice.DEFAULT_TYPE).split(';')[0].strip()
    if not voice.type_allowed(content_type):
        return jsonify({'error': f'unsupported audio type: {content_type}'}), 415

    try:
        result = voice.transcribe(
            data,
            filename=upload.filename or 'clip.webm',
            content_type=content_type,
            language=(request.form.get('language') or '').strip() or None,
        )
    except voice.VoiceUnavailable as exc:
        # The exception text can carry a provider's response body, so it goes to
        # the log and the caller gets the vetted sentence instead.
        logger.warning(f"Voice transcription unavailable: {exc}")
        return jsonify({'error': exc.public, 'unavailable': True}), 503
    except ValueError as exc:
        logger.warning(f"Voice transcription rejected the clip: {exc}")
        return jsonify({'error': 'The audio clip was rejected: empty, too large, or an unsupported type.'}), 400

    return jsonify({'success': True, **result})


# Neural speech costs a round trip to a free service, so it is rate limited
# per user rather than left open. A conversation is a handful of clips a
# minute; this is generous for that and cheap for an abuser.
_TTS_HITS: dict = {}
_TTS_WINDOW_SECONDS = 300
_TTS_MAX_PER_WINDOW = 90
_TTS_LOCK = threading.Lock()


def _tts_allowed(user_id):
    import time as _time
    now = _time.time()
    with _TTS_LOCK:
        hits = [t for t in _TTS_HITS.get(user_id, []) if now - t < _TTS_WINDOW_SECONDS]
        if len(hits) >= _TTS_MAX_PER_WINDOW:
            _TTS_HITS[user_id] = hits
            return False
        hits.append(now)
        _TTS_HITS[user_id] = hits
    return True


@app.route('/api/voice/voices', methods=['GET'])
@login_required
def api_voice_voices():
    """Which voice engines this deployment can actually offer."""
    from genesis_protocol.integrations import neural_voice

    payload = neural_voice.status()
    payload['device'] = {'available': True, 'label': 'Device voice (offline)'}
    return jsonify(payload)


@app.route('/api/voice/tts', methods=['POST'])
@login_required
def api_voice_tts():
    """One spoken sentence as Gemini WAV or Edge MP3.

    The page falls back to the device voice when server synthesis fails, so a
    503 costs a nicer voice, never the answer.
    """
    from genesis_protocol.integrations import neural_voice

    payload = request.get_json(silent=True) or {}
    text = (payload.get('text') or '').strip()
    if not text:
        return jsonify({'error': 'text required'}), 400
    if len(text) > neural_voice.MAX_CHARS:
        return jsonify({'error': f'text too long (max {neural_voice.MAX_CHARS} characters)'}), 413

    voice = payload.get('voice') or neural_voice.preferred_voice()
    if not neural_voice.supports_voice(voice):
        return jsonify({'error': 'unknown or unavailable voice'}), 400

    if not _tts_allowed(session['user_id']):
        return jsonify({'error': 'too many voice requests, try again shortly'}), 429

    try:
        # The provider that answered may not be the one requested: a slow voice
        # falls back to the other engine, so the mime type and the voice come
        # from the result, never from the request.
        audio, mime, spoken_by = neural_voice.synthesize_audio(
            text, voice=voice, rate=payload.get('rate', 1.0))
    except neural_voice.NeuralVoiceUnavailable:
        return jsonify({'error': 'neural voice unavailable', 'fallback': 'device'}), 503

    return Response(
        audio,
        mimetype=mime,
        headers={'Cache-Control': 'private, max-age=600', 'X-Voice-Used': spoken_by},
    )


# ---------------------------------------------------------------------------
# Spoken commands. A voice command is a transport, not a permission: a work
# order is parked on the same queue the Telegram /do uses, and an approval is
# parked on the same queue the owner's /approve uses. The merge gate (CI green
# plus a verified patch) still decides whether anything lands.
#
# Speech recognition mishears, so nothing irreversible happens on one
# utterance: a work order or an approval is read back and needs an explicit
# "haan" within three minutes.
# ---------------------------------------------------------------------------
_VOICE_PENDING: dict = {}
_VOICE_PENDING_TTL = 180
_VOICE_PENDING_LOCK = threading.Lock()


def _owner_name(user_id):
    """The owner's own name, or None when this caller is not the owner.

    The admin account counts: it is seeded from ADMIN_PASSWORD, so whoever holds
    that password is the person who runs this deployment - the same person the
    merge gate expects to approve a change. GLUTEN_OWNER_IDS still wins when it
    names someone else. Fails closed: neither means no owner block, never a guess.
    """
    is_owner = False
    try:
        is_owner = bool(_is_owner(user_id))
    except Exception:
        is_owner = False
    if not is_owner:
        try:
            is_owner = session.get('role') == 'admin'
        except Exception:
            is_owner = False
    if not is_owner:
        return None
    return os.environ.get('GLUTEN_OWNER_NAME', 'Aakash').strip() or 'Aakash'


def _voice_pending_get(user_id):
    with _VOICE_PENDING_LOCK:
        entry = _VOICE_PENDING.get(user_id)
        if not entry:
            return None
        if time.time() - entry['at'] > _VOICE_PENDING_TTL:
            _VOICE_PENDING.pop(user_id, None)
            return None
        return entry


def _voice_pending_set(user_id, intent):
    with _VOICE_PENDING_LOCK:
        _VOICE_PENDING[user_id] = {'intent': intent, 'at': time.time()}


def _voice_pending_clear(user_id):
    with _VOICE_PENDING_LOCK:
        _VOICE_PENDING.pop(user_id, None)


def _voice_execute(intent, is_owner=False):
    """Carry out a confirmed command and say what actually happened."""
    from genesis_protocol.updates import WorkOrder

    if intent.kind == voice_commands.WORK_ORDER:
        order_id = f"{int(time.time() * 1000) % 100000000}"
        order = WorkOrder(
            id=order_id,
            instruction=intent.arg[:2000],
            state='queued',
            note='web voice',
            created=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        )
        try:
            _append_task(order.to_dict())
        except Exception as exc:
            logger.warning(f"Voice work order store failed: {exc}")
            return "Order save nahi hua. Thodi der baad phir bolo."
        # Use the same queue -> Actions -> OpenHands -> PR -> queue path as
        # Telegram /do. Directly dispatching a separate OpenHands conversation
        # here returned only a task id and left this order permanently "queued",
        # so GLUTEN could never report its eventual PR/result.
        return (
            f"Order {order_id} queue me park ho gaya. GitHub Actions worker ise "
            f"OpenHands ko bhejega, patch verify karke PR banayega aur status + PR "
            f"link isi queue me wapas likhega. Aap /tasks ya 'my work orders' se "
            f"result dekh sakte hain. Merge sirf aapke /approve ke baad hoga."
        )

    verb = 'approve' if intent.kind == voice_commands.APPROVE else 'reject'
    _append_command('web-owner', f"/{verb} {intent.arg}")
    if verb == 'approve':
        return (
            f"Approve bhej diya PR {intent.arg} ka. CI green hone par merge aur deploy "
            f"ho jaayega. Result Telegram pe aa jaayega."
        )
    return f"Reject bhej diya PR {intent.arg} ka. Merge nahi hoga."


def _voice_orders_reply():
    from genesis_protocol.updates import WorkOrder, render_work_orders

    orders = []
    for row in _read_task_queue():
        if not isinstance(row, dict):
            continue
        orders.append(WorkOrder(**{k: row.get(k, '') for k in
                                   ('id', 'instruction', 'state', 'pr', 'note', 'created')}))
    return render_work_orders(orders[-8:])


@app.route('/api/voice/command', methods=['POST'])
@login_required
def api_voice_command():
    """Understand one spoken turn as a command, and act only after a "haan"."""
    payload = request.get_json(silent=True) or {}
    text = (payload.get('text') or '').strip()
    if not text:
        return jsonify({'handled': False})

    user_id = session['user_id']
    is_owner = bool(_owner_name(user_id))

    def answer(reply, kind, needs_confirmation=False):
        return jsonify({
            'handled': True, 'reply': reply, 'kind': kind,
            'needs_confirmation': needs_confirmation,
        })

    pending = _voice_pending_get(user_id)
    if pending is not None:
        intent = pending['intent']
        if voice_commands.is_no(text):
            _voice_pending_clear(user_id)
            return answer("Theek hai, cancel. Kuch nahi bheja.", 'cancelled')
        if voice_commands.is_yes(text):
            if voice_commands.needs_number(intent):
                return answer(voice_commands.number_prompt(intent), intent.kind, True)
            _voice_pending_clear(user_id)
            return answer(_voice_execute(intent, is_owner), intent.kind)
        # A bare number answers "PR number bolo".
        if voice_commands.needs_number(intent):
            number = voice_commands._number(text)
            if number is not None:
                filled = voice_commands.Intent(intent.kind, str(number), True)
                _voice_pending_set(user_id, filled)
                return answer(voice_commands.readback(filled), filled.kind, True)
        # Anything else is a new thought: drop the pending action rather than
        # applying it to a sentence it was not meant for.
        _voice_pending_clear(user_id)

    intent = voice_commands.parse(text)
    if intent.kind == voice_commands.NONE:
        return jsonify({'handled': False})
    if intent.owner_only and not is_owner:
        return answer(voice_commands.NOT_OWNER_TEXT, intent.kind)
    if intent.kind == voice_commands.HELP:
        return answer(voice_commands.HELP_TEXT, intent.kind)
    if intent.kind == voice_commands.LIST_ORDERS:
        return answer(_voice_orders_reply(), intent.kind)
    if intent.kind == voice_commands.SING:
        # The song itself is fetched by the page, so a long synthesis does not
        # hold this turn open.
        return jsonify({
            'handled': True, 'kind': intent.kind, 'needs_confirmation': False,
            'topic': intent.arg, 'reply': "Theek hai, ek chhota gaana banata hoon.",
        })
    if voice_commands.needs_number(intent):
        _voice_pending_set(user_id, intent)
        return answer(voice_commands.number_prompt(intent), intent.kind, True)
    if intent.needs_confirmation:
        _voice_pending_set(user_id, intent)
        return answer(voice_commands.readback(intent), intent.kind, True)
    return answer(_voice_execute(intent, is_owner), intent.kind)


_SONG_CACHE = {}


@app.route('/api/voice/sing', methods=['POST'])
@login_required
def api_voice_sing():
    """Write two lines and sing them.

    The words are the model's, the melody is Gemini's TTS asked to sing. That is
    a small, simple song, not a produced track, and the reply says so instead of
    implying more.
    """
    from genesis_protocol.integrations import singing

    payload = request.get_json(silent=True) or {}
    topic = (payload.get('topic') or '').strip()[:200]

    # Keyed by topic, not by lyrics: the model writes fresh words each time, so
    # a lyrics key would miss on every repeat. Synthesis is slow (10-60s), so a
    # repeated request is served from memory instead of being sung again.
    key = topic.lower().strip()
    cached = _SONG_CACHE.get(key)
    if cached:
        lyrics, wav = cached
    else:
        lyrics = _sing_lyrics(topic)
        try:
            wav = singing.sing(lyrics)
        except singing.SingingUnavailable:
            # The constant, never str(exc): an exception message can carry a
            # stack trace or a provider path, and this text goes to a browser.
            return jsonify({'ok': False, 'lyrics': lyrics, 'error': singing.UNAVAILABLE}), 503
        if len(_SONG_CACHE) >= 8:
            _SONG_CACHE.pop(next(iter(_SONG_CACHE)))
        _SONG_CACHE[key] = (lyrics, wav)

    return jsonify({
        'ok': True,
        'lyrics': lyrics,
        'mime': 'audio/wav',
        'audio': base64.b64encode(wav).decode('ascii'),
        'note': 'Chhota sa gaana - music model se, Suno jaisa produced track nahi.',
    })


def _response_text(result):
    """The text of a provider response, whatever the provider calls the field."""
    response = getattr(result, "response", None)
    if response is None:
        return ""
    for field in ("content", "text"):
        value = getattr(response, field, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


_LYRIC_LEAD_RE = re.compile(r"^[^\w]+")
_LYRIC_STRAY_LETTER_RE = re.compile(r"^[A-Za-z][\s.:\-]+(?=[A-Za-z\u0900-\u097F])")
_LYRIC_LABEL_RE = re.compile(r"^(?:lyrics?|song|title)\s*[:\-]\s*", re.IGNORECASE)


def _clean_lyrics(text):
    """The two lines, without the model's decorative scraps.

    A live run answered "M Mummy ka pyaar" - a stray single letter before the
    first word. Bullets, quotes and a "Lyrics:" label are the same kind of
    noise, and they would be sung out loud.
    """
    lines = []
    for raw in (text or "").splitlines():
        line = _LYRIC_LEAD_RE.sub("", raw.strip())
        line = _LYRIC_LABEL_RE.sub("", line)
        line = _LYRIC_STRAY_LETTER_RE.sub("", line)
        line = line.replace("*", "").replace("_", "").strip(" ,;:-\"'\u2018\u2019\u201c\u201d")
        if line:
            lines.append(line)
    return "\n".join(lines[:2])


def _sing_lyrics(topic):
    """Two short lines to sing. Never invents a claim; falls back to a couplet."""
    import asyncio

    from genesis_protocol.ai.provider_chain import get_provider_chain

    ask = (
        "Write exactly two short lines of a cheerful Hindi/Hinglish song"
        + (f" about: {topic}." if topic else " about being a helpful friend named Gluten.")
        + " No title, no explanation, no quotes, no emoji. Two lines only."
    )
    messages = [
        {"role": "system", "content": "You write very short song lyrics. Answer with the two lines only."},
        {"role": "user", "content": ask},
    ]
    try:
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(get_provider_chain().call(messages, max_tokens=80))
        finally:
            loop.close()
        text = _clean_lyrics(_response_text(result))
        if result.success and text:
            return text[:300]
    except Exception as exc:  # noqa: BLE001 - a missing song is not a crash
        logger.warning(f"Singing lyrics failed: {exc}")
    return "Gluten ka gaana, suno sabhi, main tumhara dost hoon. Chhoti si baat, bada sa pyaar."


@app.route('/api/voice/chat', methods=['POST'])
@login_required
def api_voice_chat():
    """Answer one spoken turn as a server-sent event stream.

    A voice turn is spoken, so it is generated for the ear (short, Hinglish, no
    markup) and streamed a sentence at a time: the speaker starts on the first
    sentence while the model is still writing the rest. Waiting for the whole
    reply before saying anything added the entire generation time to the pause.

    The turn is still stored like any other chat, so follow-ups have context and
    `/history` sees the conversation.
    """
    from genesis_protocol.integrations import voice

    payload = request.get_json(silent=True) or {}
    message = (payload.get('message') or '').strip()
    if not message:
        return jsonify({'error': 'message required'}), 400
    if len(message) > 4000:
        return jsonify({'error': 'message too long (max 4000 characters)'}), 413

    user_id = session['user_id']
    if session.get('role') != 'admin' and _chat_quota_exhausted(user_id):
        return jsonify({'error': 'Rate limit exceeded. Try again tomorrow.'}), 429

    from genesis_protocol.ai.conversation import load_db_turns

    conn_history = get_db()
    try:
        history = load_db_turns(conn_history, user_id, limit=4)
    finally:
        conn_history.close()

    owner_name = _owner_name(user_id)

    def events():
        collected = []
        provider = model = None
        failed = None
        try:
            for kind, value in voice.stream_reply(message, history=history, owner_name=owner_name):
                if kind == 'delta':
                    collected.append(value)
                    yield _sse({'delta': value})
                elif kind == 'meta':
                    provider = value.get('provider')
                    model = value.get('model')
                elif kind == 'error':
                    failed = value
                    yield _sse({'error': value})
        except Exception as exc:  # noqa: BLE001 - the detail is logged, never sent
            logger.warning(f"Voice reply failed: {exc}")
            failed = voice.DEFAULT_UNAVAILABLE
            yield _sse({'error': voice.DEFAULT_UNAVAILABLE})

        reply = ''.join(collected).strip()
        if reply:
            try:
                conn = get_db()
                conn.execute(
                    '''INSERT INTO chat_history
                       (user_id, message, response, model_used, provider, quality_score, mode)
                       VALUES (?, ?, ?, ?, ?, ?, ?)''',
                    (user_id, message, reply, model or 'unknown', provider or 'unknown', 0, 'voice'),
                )
                conn.execute('UPDATE users SET usage_count = usage_count + 1 WHERE id = ?', (user_id,))
                conn.commit()
                conn.close()
            except Exception as exc:  # noqa: BLE001 - a lost row must not kill the audio
                logger.warning(f"Voice turn was not stored: {exc}")

        yield _sse({'done': True, 'provider': provider, 'model': model,
                    'chars': len(reply), 'error': failed})

    response = Response(events(), mimetype='text/event-stream')
    # A proxy that buffers would hold the whole stream and undo the point of it.
    response.headers['Cache-Control'] = 'no-cache'
    response.headers['X-Accel-Buffering'] = 'no'
    return response



# ============================================================================
# GLUTEN AGENTIC CAPABILITIES
# ----------------------------------------------------------------------------
# Runtime identity, durable user memory (opt-in), bounded task execution and
# owner-gated privileged operations. These routes never reveal secret values,
# never grant permissions to the agent, and never perform deploy/merge/secret
# changes.
# ============================================================================

def _is_owner(user_id):
    from genesis_protocol.agentic.policy import get_agent_policy

    return get_agent_policy().is_owner(user_id)


# Provider status and deployment internals are not public: they name which
# credentials exist and carry provider error text. Owner session or the shared
# diagnostics secret, and fail closed when neither is available.
DIAGNOSTICS_SECRET_ENV = 'DIAGNOSTICS_SECRET'
DIAGNOSTICS_SECRET_HEADER = 'X-Genesis-Secret'


def _diagnostics_allowed():
    """True for an owner session or a caller holding DIAGNOSTICS_SECRET."""
    user_id = session.get('user_id')
    if user_id:
        try:
            if _is_owner(user_id):
                return True
        except Exception:
            pass
    expected = os.environ.get(DIAGNOSTICS_SECRET_ENV, '')
    if not expected:
        return False
    supplied = request.headers.get(DIAGNOSTICS_SECRET_HEADER, '')
    return bool(supplied) and hmac.compare_digest(supplied, expected)


def _running_commit():
    """The commit this process is actually running.

    Read from the deploy environment or the marker the deploy script writes.
    The previous value was a hardcoded literal, so it reported a commit that
    had nothing to do with the running code.
    """
    for var in ('GENESIS_COMMIT_SHA', 'GIT_COMMIT_SHA', 'SOURCE_COMMIT_SHA'):
        value = os.environ.get(var, '').strip()
        if value:
            return value
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for rel in ('deploy/sha.txt', '.deploy_sha'):
        try:
            value = (root / rel).read_text(encoding='utf-8').strip()
        except OSError:
            continue
        if value:
            return value
    return 'unknown'


def _self_preservation():
    from genesis_protocol.gluten_os import get_self_preservation

    return get_self_preservation()


@app.route('/api/identity', methods=['GET'])
def api_identity():
    """Report the real provider/model and available capabilities.

    Public and secret-free on purpose: a caller should be able to see what the
    system actually is, instead of trusting a hardcoded self-description.
    """
    from genesis_protocol.agentic.identity import describe_runtime

    return jsonify(describe_runtime())


def _load_skills_with_tools(registry_factory, tools_for_skill, detailed=False):
    """Load skills and their runnable tools, or report why they could not load.

    A skill registry that cannot import (a missing optional dependency, a broken
    plugin) used to raise out of the view and return a 500 HTML page, so the
    Skills screen showed nothing and said nothing. The honest answer is an empty
    list plus the reason, which the page can render.
    """
    try:
        registry = registry_factory()
        skills = []
        for skill in registry.list_all_skills():
            declared = list(skill.tools or [])
            runnable = tools_for_skill(skill.name)
            entry = {
                'name': skill.name,
                'category': skill.category.value,
                'runnable_tools': runnable,
                'unavailable_tools': [t for t in declared if t not in runnable],
            }
            if detailed:
                entry['description'] = skill.description
                entry['declared_tools'] = declared
            skills.append(entry)
        return skills, None
    except ImportError:
        app.logger.exception('skill registry failed to load: missing module')
        return [], 'skill registry failed to load: a required module is not installed'
    except Exception:  # noqa: BLE001 - the payload states the outcome, not internals
        app.logger.exception('skill registry failed to load')
        return [], 'skill registry failed to load; the reason is in the server log'


@app.route('/api/capabilities/registry', methods=['GET'])
def api_capability_registry():
    """The whole capability list, paged and filterable.

    Read-only and secret-free: it names what exists and whether it can run
    here. It never runs anything and never returns a credential.
    """
    from genesis_protocol.capabilities import build_registry

    registry = build_registry()
    try:
        offset = int(request.args.get('offset', 0))
        limit = int(request.args.get('limit', 25))
    except ValueError:
        return jsonify({'error': 'offset and limit must be integers'}), 400

    payload = registry.page(
        query=request.args.get('q', ''),
        kind=request.args.get('kind', ''),
        status=request.args.get('status', ''),
        category=request.args.get('category', ''),
        offset=offset,
        limit=limit,
    )
    payload['facets'] = registry.facets()
    payload['duplicates'] = registry.duplicates
    return jsonify(payload)


def _resource_snapshot():
    """Memory and disk as the governor reads them. No paths, no process ids.

    ``memory.percent`` is the working set (reclaimable page cache excluded);
    ``current_percent`` is the raw cgroup counter. Both are published because
    "memory is at 93%" is only actionable when the reader can see whether that
    is us or the kernel's cache.
    """
    try:
        from genesis_protocol.survival.resource_monitor import get_resource_monitor

        monitor = get_resource_monitor()
        memory = monitor.get_memory_usage()
        disk = monitor.get_disk_usage()
    except Exception as e:
        logger.warning('resource snapshot unavailable: %s', type(e).__name__)
        return {'available': False}
    return {
        'available': True,
        'memory': {k: (round(v, 1) if isinstance(v, float) else v) for k, v in memory.items()},
        'disk': {k: (round(v, 2) if isinstance(v, float) else v) for k, v in disk.items()},
    }


@app.route('/api/capabilities', methods=['GET'])
def api_capabilities():
    """List the agent's real capabilities and its limits."""
    from genesis_protocol.agentic.identity import describe_runtime

    runtime = describe_runtime()
    from genesis_protocol.skills import get_skill_registry
    from genesis_protocol.tools.skill_tools import tools_for_skill

    skills, skill_error = _load_skills_with_tools(get_skill_registry, tools_for_skill)
    return jsonify({
        'persistent_memory': True,
        'bounded_code_execution': True,
        'durable_task_state': True,
        'skill_execution': skill_error is None,
        'skill_error': skill_error,
        'background_autonomy': _background_autonomy_state()['running'],
        'background': _background_autonomy_state(),
        'notes': [
            'background_autonomy is True only while the runner thread is alive. '
            'It initiates read-only work (diagnostics, guardian monitor, gate '
            'status, recovery status) on an interval, and every tick passes the '
            'bounded gate; merging, deploying and secret changes stay owner-only.',
            'An allowed tick may also dispatch ONE bounded work order to the agent '
            '(GLUTEN_BACKGROUND_DISPATCH), which opens a PR for owner approval; it '
            'never merges, and it is skipped while an order is pending or the '
            'cooldown/daily cap applies.',
            'Code generation and code execution are separate steps.',
            'Skills run through the tools they declare; each tool call is '
            'policy-checked, and restricted tools require the owner.',
        ],
        'tools': runtime['tools'],
        'skills': skills,
        'providers_available': runtime['providers_available'],
        'providers_unavailable': runtime['providers_unavailable'],
        'limits': runtime['limits'],
        'resources': _resource_snapshot(),
    })


@app.route('/api/github', methods=['GET'])
def api_github():
    """Read-only GitHub connection status and open PRs.

    Same source as the Telegram ``/github`` and ``/prs`` commands, so both
    surfaces agree. Read-only on purpose: it never merges, pushes or deploys.
    The token value is never included.
    """
    from genesis_protocol.integrations.github_status import status

    return jsonify(status())


@app.route('/api/memory', methods=['GET'])
@login_required
def api_agent_memory_list():
    """Inspect this user's durable memories."""
    from genesis_protocol.agentic.memory import get_agent_memory

    user_id = session['user_id']
    memories = get_agent_memory().list_memories(user_id)
    return jsonify({'count': len(memories), 'memories': memories})


@app.route('/api/memory', methods=['POST'])
@login_required
def api_agent_memory_add():
    """Store an approved fact. Credential-shaped content is refused."""
    from genesis_protocol.agentic.memory import MemoryRejected, get_agent_memory

    data = json_body() if request.is_json else request.form
    raw_content = string_field(data, 'content', max_length=MAX_MEMORY_CONTENT)
    content = raw_content.strip() if raw_content else ''
    kind = string_field(data, 'kind', max_length=32) or 'fact'
    approved = str(data.get('approved', '')).lower() in ('1', 'true', 'yes', 'on')
    if not content:
        return jsonify({'error': 'content required'}), 400
    if not approved:
        return jsonify({'error': 'memory is opt-in; pass approved=true'}), 400
    try:
        memory_id = get_agent_memory().remember(
            session['user_id'], content, kind=kind, approved=True
        )
    except MemoryRejected as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'success': True, 'id': memory_id})


@app.route('/api/memory/<memory_id>', methods=['PATCH'])
@login_required
def api_agent_memory_correct(memory_id):
    """Correct one of this user's memories."""
    from genesis_protocol.agentic.memory import MemoryRejected, get_agent_memory

    data = json_body()
    raw_content = string_field(data, 'content', max_length=MAX_MEMORY_CONTENT)
    content = raw_content.strip() if raw_content else ''
    if not content:
        return jsonify({'error': 'content required'}), 400
    try:
        ok = get_agent_memory().correct(session['user_id'], memory_id, content)
    except MemoryRejected as exc:
        return jsonify({'error': str(exc)}), 400
    if not ok:
        return jsonify({'error': 'not found'}), 404
    return jsonify({'success': True})


@app.route('/api/memory/<memory_id>', methods=['DELETE'])
@login_required
def api_agent_memory_delete(memory_id):
    """Delete one of this user's memories (revocation; the row is kept for audit)."""
    from genesis_protocol.agentic.memory import get_agent_memory

    if not get_agent_memory().forget(session['user_id'], memory_id):
        return jsonify({'error': 'not found'}), 404
    return jsonify({'success': True})


@app.route('/api/memory/search', methods=['GET'])
@login_required
def api_agent_memory_search():
    """Owner-scoped semantic-ish search over this user's memory.

    Returns ranked items with provenance, verification, confidence and freshness,
    plus any detected conflicts. Revoked items are excluded.
    """
    from genesis_protocol.agentic.memory import get_agent_memory
    from genesis_protocol.agentic.retrieval import MemoryRetriever

    user_id = session['user_id']
    query = request.args.get('q', '')
    limit = request.args.get('limit', 10, type=int)
    retriever = MemoryRetriever(memory=get_agent_memory())
    ranked = retriever.search(user_id, query, limit=limit)
    return jsonify({
        'count': len(ranked),
        'results': [s.to_dict() for s in ranked],
        'conflicts': [c.to_dict() for c in retriever.conflicts(user_id)],
        'stale': [m['id'] for m in retriever.stale(user_id)],
    })


@app.route('/api/memory/conflicts', methods=['GET'])
@login_required
def api_agent_memory_conflicts():
    """Report memories that disagree about the same key. Never auto-resolved."""
    from genesis_protocol.agentic.memory import get_agent_memory
    from genesis_protocol.agentic.retrieval import MemoryRetriever

    retriever = MemoryRetriever(memory=get_agent_memory())
    conflicts = retriever.conflicts(session['user_id'])
    return jsonify({'count': len(conflicts), 'conflicts': [c.to_dict() for c in conflicts]})


@app.route('/api/memory/<memory_id>/verify', methods=['POST'])
@login_required
def api_agent_memory_verify(memory_id):
    """Owner-only: promote one of the owner's memories to verified.

    This is the only path to a verified memory. A non-owner is refused even for
    their own memory, so an assumption cannot be self-certified as fact.
    """
    from genesis_protocol.agentic.memory import MemoryRejected, get_agent_memory

    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    data = request.get_json(silent=True) or {}
    try:
        ok = get_agent_memory().verify(
            user_id, memory_id, owner_approved=True,
            confidence=data.get('confidence', 1.0), note=data.get('note', ''),
        )
    except MemoryRejected as exc:
        return jsonify({'error': str(exc)}), 400
    if not ok:
        return jsonify({'error': 'not found'}), 404
    return jsonify({'success': True})


@app.route('/api/agent/tasks', methods=['GET'])
@login_required
def api_agent_tasks_list():
    """List this user's tasks and their execution history."""
    from genesis_protocol.agentic.tasks import get_task_store

    tasks = get_task_store().list_tasks(session['user_id'])
    return jsonify({'count': len(tasks), 'tasks': [t.to_dict() for t in tasks]})


@app.route('/api/agent/tasks/<task_id>', methods=['GET'])
@login_required
def api_agent_task_get(task_id):
    """Fetch one task with its step history (owner of the task only)."""
    from genesis_protocol.agentic.tasks import get_task_store

    record = get_task_store().get(session['user_id'], task_id)
    if record is None:
        return jsonify({'error': 'not found'}), 404
    return jsonify(record.to_dict())


@app.route('/api/agent/run', methods=['POST'])
@login_required
def api_agent_run():
    """Run a bounded task.

    Non-owners may run only steps that touch no restricted tool and no code
    execution. Code execution and restricted tools require the owner.
    """
    from genesis_protocol.agentic.agent_loop import AgentLoop

    data = request.get_json(silent=True) or {}
    goal = (data.get('goal') or '').strip()
    steps = data.get('steps') or []
    task_id = data.get('task_id')
    agent_id = data.get('agent_id')
    if not goal:
        return jsonify({'error': 'goal required'}), 400

    user_id = session['user_id']
    owner = _is_owner(user_id)

    # An optional agent identity must verify before the run. The loop fails the
    # whole run closed if it does not, so a forged agent_id cannot act.
    if agent_id:
        from genesis_protocol.agentic.identity_registry import get_identity_registry

        verification = get_identity_registry().verify(agent_id)
        if not verification.ok:
            return jsonify({'error': f'identity not verified: {verification.reason}'}), 403

    # A request-body flag is not authority: the owner decision is made here
    # from the verified session identity. Code and command execution are not
    # covered by this flag at all - they need a server-side consent record
    # (see AgentLoop._run_execute_code_step and the requires_consent tools).
    owner_approved = owner

    # Least privilege: refuse code execution for non-owners up front.
    for step in steps:
        if step.get('type') == 'execute_code' and not owner:
            return jsonify({'error': 'code execution requires owner authorization'}), 403
        if step.get('type') == 'tool' and not owner:
            # A non-owner may still use safe tools; the loop enforces per-tool
            # permission, so we let it through and let policy decide.
            continue

    try:
        result = AgentLoop().run(
            user_id=user_id,
            goal=goal,
            steps=steps,
            task_id=task_id,
            owner_approved=owner_approved,
            agent_id=agent_id,
        )
    except (ValueError, KeyError) as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify(result)


@app.route('/api/agent/plan', methods=['POST'])
@login_required
def api_agent_plan():
    """Reason about a goal and return candidate plans - without executing anything.

    This is the P4 planning surface: it decomposes the goal, separates facts from
    assumptions/hypotheses/unknowns, compares candidate plans on feasibility, cost,
    time and risk, and recommends one with a reason. It never runs a step; the
    bounded ``/api/agent/run`` loop remains the only executor, and it still applies
    the canonical fail-closed policy per step.
    """
    from genesis_protocol.agentic.decision import DecisionEngine

    data = request.get_json(silent=True) or {}
    goal = (data.get('goal') or '').strip()
    if not goal:
        return jsonify({'error': 'goal required'}), 400

    user_id = session['user_id']
    risk_tolerance = data.get('risk_tolerance', 'moderate')
    decision = DecisionEngine().decide(
        goal,
        user_id,
        owner_approved=_is_owner(user_id),
        risk_tolerance=risk_tolerance,
    )
    # A decision record is evidence, not an action: no step has run.
    return jsonify({'decision': decision.to_dict(), 'executed': False})


@app.route('/api/skills', methods=['GET'])
@login_required
def api_skills_list():
    """List skills with the tools each declares and which of them can run."""
    from genesis_protocol.skills import get_skill_registry
    from genesis_protocol.tools.skill_tools import tools_for_skill

    out, error = _load_skills_with_tools(get_skill_registry, tools_for_skill, detailed=True)
    from genesis_protocol.skills.agent_skill_packs import get_skill_pack_registry

    packs = get_skill_pack_registry().list_packs()
    for pack in packs:
        pack['description'] = pack.get('description') or 'Repository instruction pack; runtime execution adapter not connected.'
    combined = out + packs
    payload = {
        'count': len(combined),
        'skills': combined,
        'runtime_skill_count': len(out),
        'instruction_pack_count': len(packs),
    }
    if error:
        payload['error'] = error
    return jsonify(payload)


@app.route('/api/skills/<skill_name>', methods=['GET'])
@login_required
def api_skill_get(skill_name):
    """Inspect one skill: declared tools vs runnable tools."""
    from genesis_protocol.agentic.skills import SkillRunner

    info = SkillRunner().resolve(skill_name)
    if info.get('found'):
        info['status'] = 'tool_backed'
        info['execution_ready'] = bool(info.get('runnable_tools'))
        return jsonify(info)
    from genesis_protocol.skills.agent_skill_packs import get_skill_pack_registry

    pack = get_skill_pack_registry().inspect(skill_name)
    if pack is not None:
        return jsonify(pack)
    return jsonify({'error': f"unknown skill '{skill_name}'"}), 404


@app.route('/api/roles', methods=['GET'])
@login_required
def api_roles_list():
    """The specialist roles: what each composes, may use, and never does.

    Read-only. Registration is an owner action (``scripts/seed_roles.py``), so
    this reports ``registered`` rather than creating anything.
    """
    from genesis_protocol.roles import get_role_catalog

    catalog = get_role_catalog()
    payload = {
        'count': len(catalog.roles()),
        'roles': catalog.roles(),
        'tree': catalog.tree(),
    }
    task = (request.args.get('task') or '').strip()
    if task:
        payload['routing'] = catalog.route(task[:500])
    return jsonify(payload)


@app.route('/api/roles/pulse', methods=['GET'])
@login_required
def api_roles_pulse():
    """Run each role's duty once and report what it measured.

    Read-only and on demand: nothing here runs on a timer, and a duty with
    nothing to measure reports ``missing`` rather than a made-up number.
    """
    from genesis_protocol.roles.duties import pulse

    role_id = (request.args.get('role') or '').strip()
    results = pulse(role_id or None)
    if role_id and not results:
        return jsonify({'error': f"unknown role '{role_id}'"}), 404
    return jsonify({'count': len(results), 'pulse': results})


@app.route('/api/agent/skill', methods=['POST'])
@login_required
def api_agent_skill():
    """Run a skill through the tools it declares.

    A skill's tools are executed only for the parameters the caller supplies;
    each call passes the fail-closed policy check. Restricted tools need the
    owner; a non-owner gets a denial recorded, not a silent skip.
    """
    from genesis_protocol.agentic.skills import SkillRunner

    data = request.get_json(silent=True) or {}
    skill_name = (data.get('skill') or '').strip()
    tool_params = data.get('tool_params') or {}
    if not skill_name:
        return jsonify({'error': 'skill required'}), 400
    if not isinstance(tool_params, dict):
        return jsonify({'error': 'tool_params must be an object'}), 400

    from genesis_protocol.skills.agent_skill_packs import get_skill_pack_registry

    if get_skill_pack_registry().inspect(skill_name) is not None:
        return jsonify({
            'skill': skill_name,
            'success': False,
            'executed': False,
            'error': 'instruction-only skill pack; execution adapter is not connected',
        }), 409

    user_id = session['user_id']
    # Server-side identity, not a client flag.
    result = SkillRunner().run(
        user_id=user_id,
        skill_name=skill_name,
        tool_params=tool_params,
        owner_approved=_is_owner(user_id),
    )
    if not result.get('steps') and result.get('error'):
        return jsonify(result), 404
    return jsonify(result)


@app.route('/api/audit/tail', methods=['GET'])
@login_required
def api_audit_tail():
    """Owner-only view of recent allowed/denied tool requests."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.agentic.audit import get_audit_log

    limit = request.args.get('limit', 50, type=int)
    return jsonify({'entries': get_audit_log().tail(limit)})


@app.route('/api/guardian/status', methods=['GET'])
@login_required
def api_guardian_status():
    """Owner-only: read-only guardian status (chain integrity, event counts).

    The guardian never takes a defensive action, so this reports state only.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.guardian import Guardian

    return jsonify(Guardian().status())


@app.route('/api/guardian/scan', methods=['POST'])
@login_required
def api_guardian_scan():
    """Owner-only: run one read-only monitoring pass.

    Detects, classifies, records and recommends. It does not act: the response
    always reports ``read_only: true`` and an empty ``actions_taken``. Optional
    ``observations`` is a caller-supplied event stream (auth/webhook/api/secret).
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.guardian import Guardian

    data = request.get_json(silent=True) or {}
    observations = data.get('observations') or []
    if not isinstance(observations, list):
        return jsonify({'error': 'observations must be a list'}), 400
    report = Guardian().monitor(observations=observations)
    return jsonify(report.to_dict())


@app.route('/api/guardian/forensics', methods=['GET'])
@login_required
def api_guardian_forensics():
    """Owner-only: tamper-evident security event timeline with chain integrity."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.guardian import Guardian

    actor = request.args.get('actor')
    return jsonify(Guardian().incident_timeline(actor=actor))


@app.route('/api/guardian/killswitch', methods=['GET'])
@login_required
def api_guardian_killswitch_status():
    """Owner-only: current emergency kill-switch state."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.guardian import get_kill_switch

    return jsonify(get_kill_switch().status())


@app.route('/api/guardian/killswitch', methods=['POST'])
@login_required
def api_guardian_killswitch_set():
    """Owner-only: engage or disengage the emergency kill switch.

    Engaging stops all automatic defence. Disengaging resumes it and is an owner
    action, so it is gated here and never automatic.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.guardian import get_kill_switch

    data = request.get_json(silent=True) or {}
    engage = bool(data.get('engage', True))
    switch = get_kill_switch()
    if engage:
        return jsonify(switch.engage(reason=data.get('reason') or 'owner request', actor=str(user_id)))
    try:
        return jsonify(switch.disengage(owner_approved=True, actor=str(user_id),
                                        reason=data.get('reason') or 'owner resumed'))
    except PermissionError:
        return jsonify({'error': 'owner approval required'}), 403


@app.route('/api/guardian/defend', methods=['POST'])
@login_required
def api_guardian_defend():
    """Owner-only: run one bounded defence pass over supplied findings.

    Performs only low-risk, reversible, allow-listed actions inside budget, when
    the kill switch is off. Everything else is returned as a proposal. It never
    deletes data, rotates a credential, deploys or changes policy.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.guardian import DefenceEngine, LocalActionSink

    data = request.get_json(silent=True) or {}
    findings = data.get('findings') or []
    if not isinstance(findings, list):
        return jsonify({'error': 'findings must be a list'}), 400
    engine = DefenceEngine(action_sink=LocalActionSink())
    return jsonify(engine.defend(findings).to_dict())


@app.route('/api/guardian/actions', methods=['GET'])
@login_required
def api_guardian_actions():
    """Owner-only: the allow-list of permitted defensive actions."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.guardian import NEVER_ACTIONS, ActionCatalog

    return jsonify({'allowed': ActionCatalog().all_specs(), 'never': sorted(NEVER_ACTIONS)})


@app.route('/api/coordination/status', methods=['GET'])
@login_required
def api_coordination_status():
    """Owner-only: coordination status (agents, tasks, messages, providers)."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.coordination import get_coordination_manager

    return jsonify(get_coordination_manager().status())


@app.route('/api/coordination/manifests', methods=['GET'])
@login_required
def api_coordination_manifests():
    """Owner-only: capability manifests for every registered agent."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.coordination import get_coordination_manager

    return jsonify({'manifests': get_coordination_manager().manifests()})


@app.route('/api/coordination/authorize', methods=['POST'])
@login_required
def api_coordination_authorize():
    """Owner-only: dry-run an authorization decision for an interface/principal.

    Read-only: it answers whether a tool call would be allowed, without performing
    it, so the same decision can be checked before wiring a new interface.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.coordination import get_coordination_manager

    data = request.get_json(silent=True) or {}
    interface = data.get('interface') or 'web'
    tool = data.get('tool')
    if not tool:
        return jsonify({'error': 'tool is required'}), 400
    manager = get_coordination_manager()
    return jsonify(manager.authorize(interface, data.get('principal', user_id), tool,
                                     agent_id=data.get('agent_id'),
                                     owner_approved=bool(data.get('owner_approved'))))


@app.route('/api/autonomy/status', methods=['GET'])
@login_required
def api_autonomy_status():
    """Owner-only: bounded-autonomy status (mode, budgets, rate, failover)."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.bounded import get_bounded_autonomy

    return jsonify(get_bounded_autonomy().status())


@app.route('/api/autonomy/authorize', methods=['POST'])
@login_required
def api_autonomy_authorize():
    """Owner-only: dry-run the bounded-autonomy gate for a proposed action.

    Read-only: it answers whether the action would be permitted, without
    performing it, so limits can be checked before a task is started.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.bounded import get_bounded_autonomy

    data = request.get_json(silent=True) or {}
    scope = data.get('scope') or f'user:{user_id}'
    action = data.get('action') or 'chat'
    manager = get_bounded_autonomy()
    decision = manager.authorize(
        scope, action,
        work=data.get('work', 'standard'),
        cost_usd=float(data.get('cost_usd', 0.0) or 0.0),
        tokens=int(data.get('tokens', 0) or 0),
        tool_calls=int(data.get('tool_calls', 0) or 0),
    )
    return jsonify(decision.to_dict())
@app.route('/api/recovery/status', methods=['GET'])
@login_required
def api_recovery_status():
    """Owner-only: disaster-recovery readiness (backups, retention, audit)."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.recovery import RecoveryManager

    return jsonify(RecoveryManager().status())


@app.route('/api/pq/status', methods=['GET'])
def api_pq_status():
    """Public: whether this deployment can do post-quantum wrapping.

    Reports capability and library sizes only - never a key.
    """
    from genesis_protocol.security import pq_kem

    return jsonify(pq_kem.describe())


@app.route('/holo/lattice', methods=['GET'])
@login_required
def holo_lattice():
    """Teaching page: why the closest-vector problem is hard in high dimensions."""
    return render_template('holo_lattice.html', username=session.get('username'))


@app.route('/api/recovery/escrow', methods=['GET', 'POST'])
@login_required
def api_recovery_escrow():
    """Owner-only: post-quantum escrow for the backup key.

    GET reports the state (no key is ever returned). POST enrols the key that
    is already configured in ``GENESIS_BACKUP_KEY``, sealed to the owner's
    hybrid public key (``public_b64``); the backup key itself is never accepted
    in the request body, so it cannot end up in a request log.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    import os as _os

    from genesis_protocol.recovery.escrow import (
        EscrowError,
        KeyEscrow,
        default_escrow_dir,
    )
    from genesis_protocol.security.pq_kem import PQUnavailableError

    escrow = KeyEscrow(default_escrow_dir(_os.environ.get("GENESIS_VAULT_DIR")))
    if request.method == 'GET':
        return jsonify(escrow.status())

    body = request.get_json(silent=True) or {}
    key = _os.environ.get("GENESIS_BACKUP_KEY")
    if not key:
        return jsonify({'error': 'GENESIS_BACKUP_KEY is not configured'}), 400
    try:
        public = base64.b64decode(body.get('public_b64') or '', validate=True)
    except (ValueError, TypeError):
        return jsonify({'error': 'public_b64 (base64 hybrid public key) is required'}), 400
    try:
        return jsonify(escrow.enrol(key, public, rotate=bool(body.get('rotate'))))
    except PQUnavailableError:
        app.logger.warning("escrow: post-quantum backend unavailable")
        return jsonify({'error': 'post-quantum backend unavailable', 'available': False}), 503
    except (EscrowError, ValueError) as exc:
        # The detail goes to the log, not to the caller: exception text can
        # carry paths and internals.
        app.logger.warning("escrow enrolment failed: %s", exc)
        return jsonify({'error': 'escrow could not be created'}), 409


@app.route('/api/recovery/backups', methods=['GET'])
@login_required
def api_recovery_backups():
    """Owner-only: list recorded backups (metadata only, never payload)."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.recovery import RecoveryManager

    return jsonify({'backups': RecoveryManager().vault.list_backups()})


@app.route('/api/recovery/audit', methods=['GET'])
@login_required
def api_recovery_audit():
    """Owner-only: the recovery audit trail, with the chain verified."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.recovery import RecoveryManager

    manager = RecoveryManager()
    return jsonify({'trail': manager.audit_trail(), 'audit': manager.audit_ok()})


@app.route('/api/recovery/drill', methods=['POST'])
@login_required
def api_recovery_drill():
    """Owner-only: run a restoration test on the newest backup.

    This restores into a scratch directory and removes it; it never touches
    production data. It is the only way to prove a backup is restorable.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.recovery import RecoveryManager

    return jsonify(RecoveryManager().run_drill())


@app.route('/api/agents', methods=['GET'])
@login_required
def api_agents_list():
    """Owner-only view of registered agent identities and their trust level.

    Read-only. Identities carry no credential material; trust is reported with
    the evidence behind it.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.agentic.identity_registry import get_identity_registry
    from genesis_protocol.agentic.trust import get_trust_evaluator

    registry = get_identity_registry()
    evaluator = get_trust_evaluator()
    agents = []
    for identity in registry.list_agents():
        record = identity.to_dict()
        record['trust'] = evaluator.evaluate(identity).to_dict()
        agents.append(record)
    return jsonify({'count': len(agents), 'agents': agents})


@app.route('/api/agents/<agent_id>', methods=['GET'])
@login_required
def api_agent_get(agent_id):
    """Owner-only view of one agent identity, its trust and its credentials."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.agentic.credentials import get_credential_store
    from genesis_protocol.agentic.identity_registry import get_identity_registry
    from genesis_protocol.agentic.trust import get_trust_evaluator

    identity = get_identity_registry().get(agent_id)
    if identity is None:
        return jsonify({'error': 'not found'}), 404
    record = identity.to_dict()
    record['trust'] = get_trust_evaluator().evaluate(identity).to_dict()
    record['credentials'] = get_credential_store().list_for_agent(agent_id)
    return jsonify(record)


@app.route('/api/agents/<agent_id>/verify', methods=['POST'])
@login_required
def api_agent_verify(agent_id):
    """Owner-only identity verification probe. Never returns a secret."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.agentic.identity_registry import get_identity_registry

    data = request.get_json(silent=True) or {}
    credential = data.get('credential')  # optional; never logged or echoed
    result = get_identity_registry().verify(agent_id, credential=credential)
    return jsonify(result.to_dict())


@app.route('/api/admin/stats', methods=['GET'])
@admin_required
def api_admin_stats():
    """Get system statistics for admin."""
    conn = get_db()
    cursor = conn.cursor()
    
    # User stats
    cursor.execute('SELECT COUNT(*) as total, SUM(usage_count) as usage FROM users')
    user_stats = dict(cursor.fetchone())
    
    # Request logs
    cursor.execute('''
        SELECT provider, model, COUNT(*) as count, AVG(latency_ms) as avg_latency
        FROM request_logs 
        WHERE created_at > datetime('now', '-24 hours')
        GROUP BY provider, model
    ''')
    model_usage = [dict(row) for row in cursor.fetchall()]
    
    # Recent errors
    cursor.execute('''
        SELECT error, COUNT(*) as count 
        FROM request_logs 
        WHERE status = 'failed' AND created_at > datetime('now', '-24 hours')
        GROUP BY error
        ORDER BY count DESC
        LIMIT 10
    ''')
    recent_errors = [dict(row) for row in cursor.fetchall()]
    
    conn.close()
    
    return jsonify({
        'users': user_stats,
        'model_usage': model_usage,
        'recent_errors': recent_errors
    })


@app.route('/api/admin/users', methods=['GET'])
@admin_required
def api_admin_users():
    """Get all users for admin."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, username, email, role, created_at, last_login, usage_count, is_active
        FROM users ORDER BY created_at DESC
    ''')
    users = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify({'users': users})


@app.route('/api/admin/users/<int:user_id>/toggle', methods=['POST'])
@admin_required
def api_admin_toggle_user(user_id):
    """Toggle user active status."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET is_active = NOT is_active WHERE id = ?', (user_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/api/admin/logs', methods=['GET'])
@admin_required
def api_admin_logs():
    """Get request logs for admin."""
    limit = request.args.get('limit', 100, type=int)
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT r.*, u.username 
        FROM request_logs r 
        LEFT JOIN users u ON r.user_id = u.id
        ORDER BY r.created_at DESC 
        LIMIT ?
    ''', (limit,))
    logs = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    return jsonify({'logs': logs})


# Dashboard Route
@app.route('/dashboard')
@login_required
def dashboard():
    """User dashboard with chat history and stats."""
    conn = get_db()
    cursor = conn.cursor()
    
    # Get user info
    cursor.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],))
    user = dict(cursor.fetchone())
    
    # Get chat stats
    cursor.execute('''
        SELECT COUNT(*) as total_chats,
               COUNT(DISTINCT provider) as providers_used,
               AVG(quality_score) as avg_quality,
               MIN(created_at) as first_chat,
               MAX(created_at) as last_chat
        FROM chat_history WHERE user_id = ?
    ''', (session['user_id'],))
    stats = dict(cursor.fetchone())
    
    # Get recent chats
    cursor.execute('''
        SELECT * FROM chat_history 
        WHERE user_id = ? 
        ORDER BY created_at DESC 
        LIMIT 20
    ''', (session['user_id'],))
    recent_chats = [dict(row) for row in cursor.fetchall()]
    
    # Get provider usage
    cursor.execute('''
        SELECT provider, COUNT(*) as count 
        FROM chat_history 
        WHERE user_id = ? 
        GROUP BY provider
        ORDER BY count DESC
    ''', (session['user_id'],))
    provider_usage = [dict(row) for row in cursor.fetchall()]
    
    conn.close()
    
    return render_template('control_room_home.html', 
                         user=user, 
                         stats=stats, 
                         recent_chats=recent_chats,
                         provider_usage=provider_usage)


@app.route('/api/chat/history')
@login_required
def get_chat_history():
    """Get user's chat history (JSON API), paginated and bounded."""
    # 'limit' is accepted as an alias so older clients keep working; both are
    # validated, because an unbounded page size dumps the whole table.
    try:
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', request.args.get('limit', 20)))
    except (TypeError, ValueError):
        return jsonify({'error': 'page and per_page must be integers'}), 400
    if not 1 <= per_page <= MAX_PAGE_SIZE:
        return jsonify({'error': f'per_page must be between 1 and {MAX_PAGE_SIZE}'}), 400
    if page < 1:
        return jsonify({'error': 'page must be at least 1'}), 400
    offset = (page - 1) * per_page

    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT * FROM chat_history 
        WHERE user_id = ? 
        ORDER BY created_at DESC 
        LIMIT ? OFFSET ?
    ''', (session['user_id'], per_page, offset))
    chats = [dict(row) for row in cursor.fetchall()]
    
    cursor.execute('SELECT COUNT(*) FROM chat_history WHERE user_id = ?', (session['user_id'],))
    total = cursor.fetchone()[0]
    
    conn.close()
    
    return jsonify({
        # One key, and it is the one the clients read. A duplicate route used to
        # shadow this handler, and the survivor answered 'chats', so the app's
        # conversation list rendered empty against a working backend.
        'history': chats,
        'page': page,
        'per_page': per_page,
        'total': total,
        'pages': (total + per_page - 1) // per_page
    })


@app.route('/api/chat/<int:chat_id>')
@login_required
def get_chat(chat_id):
    """Get a specific chat."""
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT * FROM chat_history 
        WHERE id = ? AND user_id = ?
    ''', (chat_id, session['user_id']))
    chat = cursor.fetchone()
    
    conn.close()
    
    if not chat:
        return jsonify({'error': 'Chat not found'}), 404
    
    return jsonify(dict(chat))


@app.route('/api/stats')
@login_required
def get_user_stats():
    """Get user statistics (JSON API)."""
    conn = get_db()
    cursor = conn.cursor()
    
    # Get stats
    cursor.execute('''
        SELECT 
            COUNT(*) as total_chats,
            COUNT(DISTINCT provider) as providers_used,
            AVG(quality_score) as avg_quality,
            SUM(LENGTH(message) + LENGTH(response)) as total_chars
        FROM chat_history WHERE user_id = ?
    ''', (session['user_id'],))
    stats = dict(cursor.fetchone())
    
    # Get daily stats (last 7 days)
    cursor.execute('''
        SELECT DATE(created_at) as date, COUNT(*) as count
        FROM chat_history 
        WHERE user_id = ? AND created_at >= DATE('now', '-7 days')
        GROUP BY DATE(created_at)
        ORDER BY date
    ''', (session['user_id'],))
    daily_stats = [dict(row) for row in cursor.fetchall()]
    
    conn.close()
    
    return jsonify({**stats, 'daily': daily_stats})


# Error handlers
@app.errorhandler(404)
def not_found(e):
    if request.is_json:
        return jsonify({'error': 'Not found'}), 404
    return render_template('error.html', error='Page not found'), 404


@app.errorhandler(500)
def server_error(e):
    if request.is_json:
        return jsonify({'error': 'Server error'}), 500
    return render_template('error.html', error='Server error'), 500


# Initialize database on startup
# A Space container has no durable disk, so a fresh one starts with nothing.
# The state is restored from the backup dataset *before* init_db() creates an
# empty database, otherwise the empty file would look like newer local state
# and the restore would be skipped.
_boot_sync = None


def _restore_state_on_boot():
    global _boot_sync
    try:
        from genesis_protocol.persistence import from_env

        sync = from_env()
        if sync.enabled():
            sync.pull()
            _boot_sync = sync
    except Exception as exc:  # never block startup on a backup problem
        print(f"state restore skipped: {type(exc).__name__}: {exc}")
    return _boot_sync


_restore_state_on_boot()

init_db()


def _seed_roles_on_boot():
    try:
        from genesis_protocol.roles.bootstrap import maybe_seed_roles

        return maybe_seed_roles()
    except Exception as exc:  # never block startup on a role problem
        print(f"roles seeding skipped: {type(exc).__name__}: {exc}")
        return {'enabled': False, 'seeded': False}


_roles_boot = _seed_roles_on_boot()


# The state files the durable mirror already carries. A backup of these is the
# only copy that survives a rebuild, because a container lives on the disk.
_BACKUP_STATE_FILES = (
    "genesis.db",
    "data/gluten_memory.db",
    "data/gluten_tasks.json",
    "data/gluten_audit.jsonl",
    "data/gluten_agents.json",
    "data/gluten_agent_credentials.json",
)


def _hours_since(stamp):
    """Hours since an ISO timestamp, or None when it cannot be read."""
    from datetime import datetime, timezone

    if not stamp:
        return None
    try:
        then = datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))
    except ValueError:
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - then).total_seconds() / 3600


def _backup_due(interval_hours):
    """True when the newest backup is older than the scheduler interval."""
    try:
        from genesis_protocol.recovery.manager import RecoveryManager

        latest = (RecoveryManager().status().get('latest') or {})
    except Exception:  # noqa: BLE001 - an unreadable vault is a reason to try
        return True
    hours = _hours_since(latest.get('created_at'))
    return hours is None or hours >= interval_hours


_BACKUP_THREAD = None
_BACKUP_STOP = None


def _start_backup_scheduler():
    """Write a backup on a timer, so freshness does not depend on restarts.

    Backups used to be written only at boot, so a Space that ran for a week had
    a week-old backup. The tick only reads the index; the expensive part (derive
    the key, capture, verify) happens when a backup is actually due.
    """
    import os as _os
    import threading

    global _BACKUP_THREAD, _BACKUP_STOP
    if _BACKUP_THREAD is not None and _BACKUP_THREAD.is_alive():
        return True
    if str(_os.environ.get('GENESIS_BACKUP_SCHEDULER', '1')).lower() in {'0', 'false', 'no', 'off'}:
        return False
    if not _os.environ.get('GENESIS_BACKUP_KEY'):
        return False
    interval_h = float(_os.environ.get('GENESIS_BACKUP_INTERVAL_HOURS', '24') or '24')
    tick = max(30.0, float(_os.environ.get('GENESIS_BACKUP_TICK_SECONDS', '900') or '900'))
    _BACKUP_STOP = threading.Event()

    def loop():
        while not _BACKUP_STOP.wait(tick):
            try:
                if not _backup_due(interval_h):
                    continue
                print(f'backup scheduler: {_write_backup_if_due(min_interval_hours=0)}')
            except Exception as exc:  # noqa: BLE001 - the timer must outlive one failure
                print(f'backup scheduler: {type(exc).__name__}: {exc}')

    _BACKUP_THREAD = threading.Thread(target=loop, name='genesis-backup', daemon=True)
    _BACKUP_THREAD.start()
    return True


def _stop_backup_scheduler():
    global _BACKUP_THREAD
    if _BACKUP_STOP is not None:
        _BACKUP_STOP.set()
    _BACKUP_THREAD = None


def _quarantine_unreadable(manager, keep_id):
    """Move containers the current key cannot open out of the vault.

    Only called once a container is known to open, so a wrong key can never be
    the reason the last readable backup disappears. The bytes are kept as
    `<id>.gbk.unreadable`, so rolling the key back still recovers them.
    """
    for sibling in manager.vault.list_backups():
        sid = sibling.get('backup_id')
        if not sid or sid == keep_id:
            continue
        try:
            if not bool(getattr(manager.vault.verify(sid), 'ok', False)):
                if manager.vault.quarantine(sid):
                    print(f"boot backup: quarantined unreadable container {sid}")
        except Exception:  # noqa: BLE001
            continue


def _write_backup_if_due(min_interval_hours=None):
    """Write one verified backup per boot, at most once per interval.

    A backup is only useful if it is recent and provably restorable, so this
    writes one, verifies it against its manifest, and prunes to the retention
    policy. It is skipped when no key is configured (a container nobody can
    decrypt is worse than none) and when the newest backup is still young.
    """
    import os as _os

    if not _os.environ.get("GENESIS_BACKUP_KEY"):
        return {'skipped': 'no GENESIS_BACKUP_KEY'}
    try:
        from genesis_protocol.recovery.manager import RecoveryManager

        manager = RecoveryManager()
        # The scheduler already decided it is due, so it passes 0: a boot keeps
        # the coarser default so a deploy does not write a backup every time.
        max_age_hours = float(_os.environ.get("GENESIS_BACKUP_MIN_INTERVAL_HOURS", "12")) \
            if min_interval_hours is None else float(min_interval_hours)
        latest = (manager.status().get('latest') or {})
        if latest.get('backup_id'):
            # Never let an unreadable container suppress a fresh backup: after a
            # key rotation the old one cannot be opened, so it is not "recent".
            try:
                if not bool(getattr(manager.verify(latest['backup_id']), 'ok', False)):
                    print(f"boot backup: newest {latest['backup_id']} does not open with "
                          f"the current key; writing a fresh one")
                    latest = {}
            except Exception as exc:  # noqa: BLE001
                print(f"boot backup: could not verify {latest['backup_id']}: {type(exc).__name__}")
                latest = {}
        created = latest.get('created_at')
        if created:
            age_h = _hours_since(created)
            if age_h is None:
                age_h = max_age_hours
            if age_h < max_age_hours:
                # The newest opens, so the vault is usable: any other container
                # that does not open is dead weight here. Retention is a policy,
                # not a side effect of writing, so it applies on this path too.
                _quarantine_unreadable(manager, latest.get('backup_id'))
                manager.apply_retention()
                return {'skipped': f'newest backup is {age_h:.1f}h old', 'backup_id': latest.get('backup_id')}

        databases = {}
        files = {}
        for rel in _BACKUP_STATE_FILES:
            path = pathlib.Path(rel)
            if not path.is_file():
                continue
            (databases if rel.endswith('.db') else files)[rel] = rel
        if not files and not databases:
            return {'skipped': 'no state to back up'}

        record = manager.backup_sources(files=files, databases=databases, note='boot backup')
        result = manager.verify(record['backup_id'])
        manager.apply_retention()
        ok = bool(getattr(result, 'ok', False))
        print(f"boot backup {record['backup_id']} verified={ok}")
        if ok:
            _quarantine_unreadable(manager, record['backup_id'])
        return {'backup_id': record['backup_id'], 'verified': ok,
                'files': len(files) + len(databases)}
    except Exception as exc:  # a backup problem must not stop the app booting
        print(f"boot backup skipped: {type(exc).__name__}: {exc}")
        return {'skipped': f'{type(exc).__name__}: {exc}'}


_backup_boot = _write_backup_if_due()


@app.route('/api/debug', methods=['GET'])
def api_debug():
    """Debug endpoint to check AI providers and deployment info.

    Owner-only (or the shared diagnostics secret), same reason as
    /api/diagnostics.
    """
    if not _diagnostics_allowed():
        return jsonify({'error': 'owner or diagnostics secret required'}), 403
    try:
        from genesis_protocol.ai.provider_chain import get_provider_chain
        
        chain = get_provider_chain()
        available = chain.get_available_providers()
        status = chain.get_status()
        
        return jsonify({
            'status': 'ok',
            'entrypoint': 'web/app.py',
            'commit': _running_commit(),
            'available_providers': available,
            'provider_status': status,
            'groq_configured': status.get('groq', {}).get('configured', False)
        })
    except Exception as e:
        import traceback
        return jsonify({
            'status': 'error',
            'entrypoint': 'web/app.py',
            'error': str(e),
            'traceback': traceback.format_exc()
        })


@app.route('/api/test-417a557', methods=['GET'])
def api_test():
    """Liveness marker. Owner-only, and it reports no deployment detail."""
    if not _diagnostics_allowed():
        return jsonify({'error': 'owner or diagnostics secret required'}), 403
    return jsonify({
        'status': 'ok',
        'entrypoint': 'web/app.py',
        'unique': True,
        'timestamp': str(datetime.now())
    })


# ============================================================================
# MONITORING ENDPOINTS
# ============================================================================

@app.route('/api/version', methods=['GET'])
def api_version():
    """Get version info."""
    return jsonify({
        'version': VERSION,
        'build_date': BUILD_DATE,
        'entrypoint': 'web/app.py'
    })


@app.route('/api/health', methods=['GET'])
def api_health():
    """Basic health check - is the server responding?"""
    return jsonify({
        'status': 'healthy',
        'entrypoint': 'web/app.py',
        'rate_limiter': RATE_LIMITER_BACKEND,
    })


@app.route('/api/bits', methods=['GET'])
def api_bits():
    """Which capabilities are on right now, and what would turn the rest on.

    Public like /api/health: it reports counts and reasons, never ids or
    secrets. "The server answers" and "the server can do anything" are
    different claims, and this is the second one.
    """
    from genesis_protocol.agentic.bits import compute_bits, summary

    try:
        bits = compute_bits()
    except Exception:
        app.logger.exception('bits could not be computed')
        return jsonify({'error': 'bits could not be computed; the reason is in the server log'}), 500
    return jsonify({'bits': [bit.to_dict() for bit in bits], 'summary': summary(bits)})


@app.route('/manifest.webmanifest', methods=['GET'])
def pwa_manifest():
    """Web app manifest, so the app installs to a phone home screen without a store.

    Public on purpose: a browser fetches it before login, and it carries no
    per-user data.
    """
    from flask import send_from_directory
    resp = send_from_directory(app.static_folder, 'manifest.webmanifest')
    resp.headers['Content-Type'] = 'application/manifest+json'
    return resp


@app.route('/sw.js', methods=['GET'])
def pwa_service_worker():
    """Service worker, served from the root so its scope covers the whole app.

    `Cache-Control: no-cache` keeps a browser from pinning an old worker.
    """
    from flask import send_from_directory
    resp = send_from_directory(app.static_folder, 'sw.js')
    resp.headers['Content-Type'] = 'application/javascript'
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp


@app.route('/api/debug/telegram', methods=['GET'])
def api_debug_telegram():
    """Debug endpoint: check if Telegram bot is running and what env vars are set.

    Reports only whether configuration is present (booleans), never the admin
    id itself, and still requires the shared secret as the reply queue. No
    relay or workflow reads it.
    """
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    import subprocess
    env_status = {
        'TELEGRAM_BOT_TOKEN': bool(os.environ.get('TELEGRAM_BOT_TOKEN')),
        'TELEGRAM_ADMIN_IDS': bool(_telegram_admin_ids()),
        'GROQ_API_KEY': bool(os.environ.get('GROQ_API_KEY')),
    }
    # Check if telegram process is running
    try:
        result = subprocess.run(['pgrep', '-af', 'start_all_telegram'], capture_output=True, text=True, timeout=5)
        tg_procs = result.stdout.strip().split('\n') if result.stdout.strip() else []
    except Exception as e:
        # Report the failure instead of claiming "no telegram processes", which
        # would read as a real finding in a diagnostics endpoint.
        tg_procs = []
        env_status['telegram_process_probe'] = f'{type(e).__name__}: {e}'
    # Read telegram error logs if they exist
    logs = {}
    for logfile in ['/tmp/telegram.err.log', '/tmp/telegram.out.log']:
        try:
            with open(logfile) as f:
                logs[logfile] = f.read()[-3000:]
        except Exception as e:
            logs[logfile] = f'Cannot read: {e}'
    
    # Network egress test: can we reach telegram.org?
    net_test = {}
    import requests as req
    for url, name in [('https://api.telegram.org/', 'telegram.org'), ('https://api.groq.com/', 'groq.com'), ('https://huggingface.co/', 'huggingface.co')]:
        try:
            r = req.get(url, timeout=15)
            net_test[name] = f'OK (HTTP {r.status_code}, {r.elapsed.total_seconds()}s)'
        except Exception as e:
            net_test[name] = f'FAILED: {str(e)[:100]}'
    
    return jsonify({
        'env': env_status,
        'telegram_processes': tg_procs,
        'logs': logs,
        'network_egress_test': net_test,
    })


def _queue_dir() -> str:
    """Directory for the three Telegram queues.

    Defaults to /tmp, which is what the Space has always used, so behaviour is
    unchanged unless an operator points TELEGRAM_QUEUE_DIR at a mounted volume.
    The HF Space has no persistent disk on the free tier, so a restart still
    discards the queues; this only lets a deployment that *does* provide durable
    storage opt in without a code change. Created if missing so a bad path fails
    loudly here rather than silently dropping a queued reply later.
    """
    path = os.environ.get('TELEGRAM_QUEUE_DIR', '/tmp').strip() or '/tmp'
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as e:
        print(f"queue dir {path} unusable ({e}); falling back to /tmp")
        return '/tmp'
    return path


_QUEUE_DIR = _queue_dir()

TELEGRAM_REPLY_QUEUE = os.path.join(_QUEUE_DIR, 'telegram_reply_queue.json')
TELEGRAM_QUEUE_MAX = 200  # bound so the file cannot grow without limit
# Owner commands (/approve, /reject, /updates) are parked here, separate from
# the reply queue: the relay sends replies, but only the self-improvement
# harness acts on commands, so a command must not be rendered as a reply.
TELEGRAM_COMMAND_QUEUE = os.path.join(_QUEUE_DIR, 'telegram_command_queue.json')

# Owner work orders (/do <instruction>) are parked here. The self-improvement
# harness drains it, runs the agent, and opens a PR — then asks for /approve.
TELEGRAM_TASK_QUEUE = os.path.join(_QUEUE_DIR, 'telegram_task_queue.json')

# Flask serves the webhook on threads, and two concurrent appends would both
# read the same queue and the second write would drop the first entry. The
# lock covers read-modify-write on one process; the atomic replace keeps a
# reader from ever seeing a half-written file.
_QUEUE_LOCK = threading.RLock()


def _read_queue(path):
    """Load a queue file, treating a missing file as an empty queue.

    A corrupt or unreadable file is not silently treated as empty: that would
    look like "no messages" and hide a dropped reply, so it is logged with the
    file name and reason. Callers still get [] so one bad file cannot take the
    webhook down.
    """
    try:
        with open(path) as f:
            queue = json.load(f)
    except FileNotFoundError:
        return []
    except Exception as e:
        logger.warning("queue read failed (%s): %s: %s", path, type(e).__name__, e)
        return []
    if not isinstance(queue, list):
        logger.warning(
            "queue read failed (%s): expected a list, got %s", path, type(queue).__name__
        )
        return []
    return queue


def _write_queue(path, queue):
    """Replace a queue file atomically.

    A plain open()+json.dump truncates the file first, so a crash or a full disk
    mid-write leaves invalid JSON and the whole queue is then discarded by
    _read_queue. Writing a sibling temp file and os.replace()-ing it means a
    reader always sees either the old queue or the new one, never a half file.
    """
    directory = os.path.dirname(path) or '.'
    fd, tmp = tempfile.mkstemp(dir=directory, prefix='.queue-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(queue, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _append_queue(path, chat_id, text):
    """Append one bounded entry, tagged with an id so the relay can dedup."""
    with _QUEUE_LOCK:
        queue = _read_queue(path)
        queue.append({
            'id': f'{chat_id}:{int(time.time() * 1000)}:{len(queue)}',
            'chat_id': chat_id,
            'text': str(text)[:4000],
        })
        _write_queue(path, queue[-TELEGRAM_QUEUE_MAX:])


def _clear_queue(path):
    with _QUEUE_LOCK:
        _write_queue(path, [])


def _read_command_queue():
    return _read_queue(TELEGRAM_COMMAND_QUEUE)


def _append_command(chat_id, text):
    _append_queue(TELEGRAM_COMMAND_QUEUE, chat_id, text)


def _read_task_queue():
    return _read_queue(TELEGRAM_TASK_QUEUE)


def _append_task(order):
    with _QUEUE_LOCK:
        queue = _read_task_queue()
        queue.append(order)
        _write_queue(TELEGRAM_TASK_QUEUE, queue[-TELEGRAM_QUEUE_MAX:])


def _update_task(order_id, **changes):
    """Patch one work order in place; returns the updated order or None."""
    with _QUEUE_LOCK:
        queue = _read_task_queue()
        updated = None
        for order in queue:
            if isinstance(order, dict) and str(order.get('id')) == str(order_id):
                order.update({k: v for k, v in changes.items() if v is not None})
                updated = order
                break
        if updated is not None:
            _write_queue(TELEGRAM_TASK_QUEUE, queue[-TELEGRAM_QUEUE_MAX:])
        return updated


def _work_order_reply(verb, arg):
    """Reply text and order id for a /do or /cancel command, shared by every channel.

    The web chat returns the text as the assistant turn, so it must not depend on
    the Telegram reply queue. The id is None for /cancel.
    """
    from genesis_protocol.updates import WorkOrder, resolve_order

    if verb == 'do':
        if not arg:
            return "Kya karwana hai? Seedha bata do.", None
        order_id = f"{int(time.time() * 1000) % 100000000}"
        order = WorkOrder(
            id=order_id,
            instruction=arg[:2000],
            state='queued',
            created=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        )
        try:
            _append_task(order.to_dict())
        except Exception as e:
            print(f"Task queue store error: {e}")
            return "Task queue me likhne me error aaya. Dobara bhejo.", None
        return (
            f"🛠️ Work order #{order_id} mil gaya. GLUTEN agent ispe kaam karega "
            f"aur ek PR kholega — merge tumhari /approve ke baad hi hoga.\n\n"
            f"Instruction: {arg[:300]}"
        ), order_id

    orders = [WorkOrder(**{k: o.get(k, '') for k in ('id', 'instruction', 'state', 'pr', 'note', 'created')})
              for o in _read_task_queue() if isinstance(o, dict)]
    target = resolve_order(orders, arg)
    if target is None:
        return f"Work order '{arg}' nahi mila. 'kitne kaam pending hain' puchh lo.", None
    _update_task(target.id, state='cancelled')
    return f"🚫 Work order #{target.id} cancel kar diya.", None


def _tasks_reply():
    """Read-only list of parked work orders, in the same words on every channel."""
    from genesis_protocol.updates import render_work_orders, work_orders_from_payload

    return render_work_orders(work_orders_from_payload(_read_task_queue()))


def _handle_work_order(chat_id, verb, arg):
    """Park a /do order, or cancel one with /cancel.

    The self-improvement harness owns the task queue: it runs the agent and
    opens a PR, then reports back. Nothing here runs the agent or merges.
    """
    reply, order_id = _work_order_reply(verb, arg)
    _append_reply(chat_id, reply)
    if verb == 'do':
        return jsonify({'ok': True, 'queued': 'work-order' if arg else 'do-help', 'id': order_id})
    return jsonify({'ok': True, 'queued': 'cancel'})


def _handle_tasks_list(chat_id):
    _append_reply(chat_id, _tasks_reply())
    return jsonify({'ok': True, 'queued': 'tasks'})


# /council [best|vote|synth] <question> — ask several models, reconcile.
_COUNCIL_STRATEGIES = {
    'best': 'best',
    'vote': 'vote',
    'synth': 'synthesis',
    'synthesis': 'synthesis',
}


def _handle_council(chat_id, arg):
    """Run a multi-LLM deliberation and queue the reconciled answer.

    The first word may select the strategy; anything else is the question.
    Runs the async council on a fresh loop, the same way the normal AI path
    does, because the webhook is synchronous.
    """
    if not arg:
        _append_reply(
            chat_id,
            "Council mode: several models answer at once and the best answer is picked.\n\n"
            "Use: /council <question>\n"
            "/council vote <question> — majority jawab\n"
            "/council synth <question> — sab jawab ek me merge",
        )
        return jsonify({'ok': True, 'queued': 'council-help'})

    strategy_name = 'best'
    question = arg
    first, _, rest = arg.partition(' ')
    if first.lower() in _COUNCIL_STRATEGIES and rest.strip():
        strategy_name = _COUNCIL_STRATEGIES[first.lower()]
        question = rest.strip()

    try:
        import asyncio

        from genesis_protocol.ai.council import CouncilStrategy, get_council

        strategy = CouncilStrategy(strategy_name)
        council = get_council()
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        result = loop.run_until_complete(
            council.deliberate(
                messages=[
                    {"role": "system", "content": "You are GLUTEN, a helpful autonomous AI. Keep responses concise and helpful."},
                    {"role": "user", "content": question},
                ],
                user_input=question,
                strategy=strategy,
            )
        )
        loop.close()
    except Exception as e:
        _append_reply(chat_id, f"❌ Council error: {str(e)[:500]}")
        return jsonify({'ok': True, 'queued': 'council-error'})

    if not result.success:
        _append_reply(chat_id, f"❌ Council failed: {(result.error or 'unknown')[:500]}")
        return jsonify({'ok': True, 'queued': 'council-failed'})

    # Every convened member is listed: a member that failed is a degraded
    # deliberation, so it must not be dropped from the report.
    members = ", ".join(f"{m.provider}{'✓' if m.ok else '✗'}" for m in result.members)
    header = f"Council ({result.strategy.value}) — {result.answered_by}"
    if result.strategy is CouncilStrategy.SYNTHESIS:
        # A fallback to the chair's own answer is not a merged answer, so the
        # reply must not present it as one.
        header += " | merged" if result.merged else " | merge failed — best member's answer"
    if result.consensus:
        header += f" | agreement {int(result.consensus * 100)}%"
    body = f"{header}\n_({members})_\n\n{result.answer[:3800]}"
    _append_reply(chat_id, body)
    return jsonify({'ok': True, 'queued': 'council'})


def _handle_callback_query(callback):
    """Turn an inline-button tap into the command it represents.

    Button payloads are ``"<verb>:<arg>"`` (e.g. ``approve:17``, ``list``).
    Only verbs the update pipeline understands are accepted, so a forged
    callback cannot inject an arbitrary command. The command is parked on the
    same queue as a typed one; the harness replies after it acts.
    """
    data = str(callback.get('data', '')).strip()
    verb, _, arg = data.partition(':')
    allowed = {'approve', 'reject', 'list', 'updates', 'pending', 'status', 'help'}
    if verb not in allowed:
        return jsonify({'ok': True})
    message = callback.get('message') or {}
    chat = message.get('chat') or {}
    chat_id = chat.get('id') if isinstance(chat, dict) else None
    if not isinstance(chat_id, (int, str)) or not str(chat_id).strip():
        return jsonify({'ok': True})
    # A button tap is a privileged approval: only a configured owner may use it.
    if not _telegram_is_admin(callback.get('from')):
        return jsonify({'ok': True, 'denied': 'not-owner'})
    command = f'/{verb}' + (f' {arg}' if arg else '')
    try:
        _append_command(chat_id, command)
    except Exception as e:
        print(f"Callback command store error: {e}")
    return jsonify({'ok': True, 'queued': 'callback', 'command': command})


def _telegram_secret_ok():
    """Shared-secret check for the Telegram webhook and the reply queue.

    Set TELEGRAM_WEBHOOK_SECRET in the Space env and register it with Telegram
    (setWebhook secret_token). Missing configuration fails closed: with no
    secret set we reject, because an open webhook lets anyone forge an update
    and park owner commands (/approve, /do). The caller must configure the
    secret to use the webhook at all.
    """
    expected = os.environ.get('TELEGRAM_WEBHOOK_SECRET', '')
    if not expected:
        logger.warning(
            "TELEGRAM_WEBHOOK_SECRET is unset; rejecting Telegram webhook and "
            "queue requests (fail closed). Set it in the Space env and register "
            "it with Telegram to enable the webhook."
        )
        return False
    supplied = request.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
    import hmac
    return hmac.compare_digest(str(supplied), str(expected))


def _telegram_admin_ids():
    """Chat/user ids allowed to issue owner commands.

    ``TELEGRAM_ADMIN_IDS`` (comma- or space-separated) is the list;
    ``TELEGRAM_ADMIN_ID`` is accepted as a single-value alias because the
    relay and self-improvement workflows use that name.
    """
    raw = f"{os.environ.get('TELEGRAM_ADMIN_IDS', '')},{os.environ.get('TELEGRAM_ADMIN_ID', '')}"
    # Semicolons are accepted too: TELEGRAM_ADMIN_IDS is hand-edited in the
    # Space env, where a ';' separator is an easy typo to make.
    normalised = raw.replace(';', ',').replace(' ', ',')
    return {part.strip() for part in normalised.split(',') if part.strip()}


def _telegram_is_admin(sender):
    """True when ``sender`` (a Telegram user dict) may issue owner commands.

    The shared secret proves an update came from Telegram, not that it came
    from the owner: anyone who can message the bot produces a valid update.
    The commands this endpoint parks (/approve, /reject, /do) merge and deploy
    code, so the sender is checked here. Missing configuration fails closed:
    with no admin ids configured we deny, because defaulting to "allow" would
    let any Telegram user merge and deploy.
    """
    allowed = _telegram_admin_ids()
    if not allowed:
        logger.warning(
            "No TELEGRAM_ADMIN_IDS/TELEGRAM_ADMIN_ID configured; denying owner "
            "commands (fail closed). Set one to enable them."
        )
        return False
    if not isinstance(sender, dict):
        return False
    for key in ('id', 'user_id'):
        value = sender.get(key)
        if value is not None and str(value).strip() in allowed:
            return True
    return False

# Verbs the self-improvement harness must act on, so they are parked on the
# command queue instead of answered here. Bare /status and /help are NOT
# parked: they are answered by this app, and only '/status <id>' (an update
# lookup) is parked, so a user never loses the bot-status reply.
_OWNER_QUEUE_COMMANDS = frozenset({'approve', 'reject', 'list', 'updates', 'pending'})


def _read_reply_queue():
    return _read_queue(TELEGRAM_REPLY_QUEUE)


def _append_reply(chat_id, text):
    """Append one validated reply, bounded, tagged with an id for dedup."""
    _append_queue(TELEGRAM_REPLY_QUEUE, chat_id, text)


@app.route('/api/telegram/webhook', methods=['POST'])
def telegram_webhook():
    """Receive Telegram updates via webhook (inbound - works on HF Spaces).
    Stores replies in a queue file since HF can't reach telegram.org outbound.
    GitHub Actions sends queued replies to Telegram."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401

    update = request.get_json(force=True, silent=True) or {}

    # Inline-button taps arrive as callback_query, not message. The button
    # carries its own command (e.g. "approve:17"), so we translate it into the
    # equivalent /command and park it for the self-improvement harness. A tap
    # therefore never depends on the owner retyping a number.
    callback = update.get('callback_query')
    if isinstance(callback, dict):
        return _handle_callback_query(callback)

    if 'message' not in update:
        return jsonify({'ok': True})

    msg = update['message']
    if not isinstance(msg, dict):
        return jsonify({'ok': True})
    chat = msg.get('chat') or {}
    chat_id = chat.get('id') if isinstance(chat, dict) else None
    # Only ever reply to a real chat id; drop anything else.
    if not isinstance(chat_id, (int, str)) or not str(chat_id).strip():
        return jsonify({'ok': True})
    text = msg.get('text', '')
    if not isinstance(text, str):
        return jsonify({'ok': True})
    text = text[:4000]
    user = msg.get('from', {})
    is_admin = _telegram_is_admin(user)
    
    # Owner work orders (/do, /cancel, /tasks) are handled here: the order is
    # parked on the task queue for the harness, and the owner gets an immediate
    # acknowledgement. These are not approval commands. They are privileged, so
    # only a configured owner id may reach them.
    try:
        from genesis_protocol.updates import is_tasks_command, parse_work_order
        work = parse_work_order(text)
        if work is not None:
            if not is_admin:
                _append_reply(chat_id, "🚫 Ye command sirf owner ke liye hai.")
                return jsonify({'ok': True, 'denied': 'not-owner'})
            return _handle_work_order(chat_id, work[0], work[1])
        if is_tasks_command(text):
            if not is_admin:
                _append_reply(chat_id, "🚫 Ye command sirf owner ke liye hai.")
                return jsonify({'ok': True, 'denied': 'not-owner'})
            return _handle_tasks_list(chat_id)
    except Exception as e:
        print(f"Work-order routing error: {e}")

    # The owner talks; a slash is not required. "ye bug fix karo" is the same
    # order as "/do ye bug fix karo". Only the owner is interpreted, and only
    # when the message is not already a command: a stranger's "isko merge karo"
    # is chat, and the merge gate stays an explicit act.
    if is_admin and not text.startswith('/'):
        intent = None
        try:
            from genesis_protocol.updates import interpret_owner_message

            intent = interpret_owner_message(text)
        except Exception as e:
            print(f"Natural-language routing error: {e}")
        if intent is not None:
            if intent.verb == 'tasks':
                return _handle_tasks_list(chat_id)
            if intent.verb in {'do', 'cancel'}:
                return _handle_work_order(chat_id, intent.verb, intent.arg)
            if intent.verb in {'approve', 'reject'}:
                # Parked for the harness, exactly as the slash command would be:
                # this path reads an order, it never merges by itself.
                try:
                    _append_command(chat_id, intent.as_command())
                except Exception as e:
                    print(f"Command queue store error: {e}")
                target = f" #{intent.arg}" if intent.arg else ""
                _append_reply(
                    chat_id,
                    f"📨 Samajh gaya — {intent.verb}{target}. Harness ise apply karega "
                    "aur result bhejega.",
                )
                return jsonify({'ok': True, 'queued': 'command', 'via': 'natural-language'})

    # Runtime, secret-free commands answered from the same source as
    # /api/identity and /api/capabilities, so Telegram and web agree. Placed
    # before the update-command parking below: a bare "/status" is GLUTEN's
    # runtime status, not an update lookup ("/status <id>" still goes there).
    # Read-only commands are open; /task and /task_status are owner-gated.
    try:
        from genesis_protocol.integrations.telegram_commands import (
            handle_extra_command,
            is_extra_command,
        )
        if is_extra_command(text):
            answer = handle_extra_command(text, user_id=user.get('id', 0), is_owner=is_admin)
            if answer:
                _append_reply(chat_id, answer)
                return jsonify({'ok': True, 'command': text.split()[0].lower()})
            # None means "not mine" (e.g. "/status 3"): fall through.
    except Exception as e:
        print(f"Extra command error: {e}")

    # Owner update commands are parked for the self-improvement harness, which
    # is the only thing that may act on them. They get no immediate reply; the
    # harness replies after it merges or rejects. Only the harness-owned verbs
    # are parked: bare /status and /help are answered below, so they are never
    # silently swallowed. A non-owner is refused outright.
    try:
        from genesis_protocol.updates import parse_command
        parsed = parse_command(text)
    except Exception as e:
        # A broken import here silently downgrades /approve and /do to plain
        # chat, so the owner's command is never parked. Leave a trace.
        logger.warning("update command parsing unavailable: %s: %s", type(e).__name__, e)
        parsed = None
    if parsed is not None:
        verb, arg = parsed
        if verb in _OWNER_QUEUE_COMMANDS or (verb == 'status' and arg):
            if not is_admin:
                _append_reply(chat_id, "🚫 Ye command sirf owner ke liye hai.")
                return jsonify({'ok': True, 'denied': 'not-owner'})
            try:
                _append_command(chat_id, text)
            except Exception as e:
                print(f"Command queue store error: {e}")
            return jsonify({'ok': True, 'queued': 'command'})

    # Multi-LLM council: /council <question> asks several models at once and
    # reconciles their answers, so a hard question does not depend on one model
    # being right. /council vote and /council synth pick the reconciliation.
    if text.startswith('/council'):
        return _handle_council(chat_id, text[len('/council'):].strip())

    # Build reply text
    if text == '/start':
        reply = ("Genesis Protocol online. Send me any question and I will "
                 "answer it, or use a command:\n"
                 "/start - welcome\n/status - runtime status\n"
                 "/capabilities - tools and permissions\n/github - GitHub state\n"
                 "/prs - open pull requests\n/ask <question> - ask GLUTEN\n"
                 "/council <question> - ask several models at once\n"
                 "/help - all commands")
    elif text == '/status':
        # Runtime facts, not a hardcoded blurb: the old text claimed
        # "Groq-powered" even when Gemini answered, which is a false claim.
        try:
            from genesis_protocol.integrations.telegram_commands import format_status
            reply = format_status()
        except Exception as e:
            reply = f"Status: UNKNOWN ({str(e)[:100]})"
    elif text == '/help':
        from genesis_protocol.updates import HELP_TEXT
        reply = HELP_TEXT
    elif text.startswith('/ask '):
        question = text[5:].strip()
        reply = None
    elif text.startswith('/'):
        reply = "Unknown command. Send /start for help."
    else:
        question = text
        reply = None
    
    # If no immediate reply, process with AI
    if reply is None:
        if not question:
            return jsonify({'ok': True})
        try:
            import asyncio

            from genesis_protocol.ai.agent import get_genesis_agent

            agent = get_genesis_agent()
            from genesis_protocol.ai.conversation import TurnStore

            # Telegram has no history table, so its turns live in the durable
            # turn store, keyed by chat id.
            turn_store = TurnStore()
            history = turn_store.recent(f"tg:{chat_id}", limit=6)
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                result = loop.run_until_complete(
                    agent.process(
                        question,
                        chat_id=chat_id,
                        user_id=user.get('id', 0),
                        history=history,
                    )
                )
            finally:
                loop.close()
            # Only a successful turn is remembered: a failed call must not
            # become context that a later answer leans on.
            if result.success and result.response:
                turn_store.append(f"tg:{chat_id}", "user", question)
                turn_store.append(f"tg:{chat_id}", "assistant", str(result.response))
            if result.success and result.response:
                reply = str(result.response)[:4000]
            else:
                err = str(result.error or "no answer")[:300]
                reply = f"Error: {err}"
        except Exception as e:
            reply = f"❌ Error: {str(e)[:500]}"
    
    # Store reply in queue (GitHub Actions will send it)
    if reply:
        try:
            _append_reply(chat_id, reply)
        except Exception as e:
            print(f"Queue store error: {e}")

    return jsonify({'ok': True})


@app.route('/api/telegram/queue', methods=['GET'])
def telegram_queue_get():
    """Return pending replies (called by GitHub Actions relay)."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    queue = _read_reply_queue()
    return jsonify({'replies': queue, 'count': len(queue)})


@app.route('/api/telegram/queue', methods=['DELETE'])
def telegram_queue_clear():
    """Clear the reply queue (called by GitHub Actions after sending)."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    try:
        _clear_queue(TELEGRAM_REPLY_QUEUE)
        return jsonify({'ok': True, 'cleared': True})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/telegram/commands', methods=['GET'])
def telegram_commands_get():
    """Return pending owner commands (called by the self-improvement harness)."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    queue = _read_command_queue()
    return jsonify({'commands': queue, 'count': len(queue)})


@app.route('/api/telegram/commands', methods=['DELETE'])
def telegram_commands_clear():
    """Clear the command queue (called after the harness acts on them)."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    try:
        _clear_queue(TELEGRAM_COMMAND_QUEUE)
        return jsonify({'ok': True, 'cleared': True})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/agent/propose-patch', methods=['POST'])
def agent_propose_patch():
    """Ask the Space's own providers for a patch (called by the harness).

    The loop runs in GitHub Actions with no LLM keys: its only provider is
    OpenHands Cloud, whose quota is per account. The Space already holds the
    provider keys, so when that quota is gone the harness asks here instead.
    The answer is a diff and nothing else — the harness verifies it, opens the
    PR, and the owner still approves. This endpoint writes no file.
    """
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    body = request.get_json(force=True, silent=True) or {}
    instruction = str(body.get('instruction') or '').strip()
    if not instruction:
        return jsonify({'ok': False, 'error': 'instruction required'}), 400
    try:
        from genesis_protocol.local_agent import (
            LocalAgentUnavailable,
            propose_patch,
        )

        draft = propose_patch(instruction, repo_root=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    except LocalAgentUnavailable as exc:
        # Reason names a fixed condition, never the exception text: the response
        # leaves the building and provider errors carry payloads and paths.
        app.logger.warning('propose-patch unavailable: %s', str(exc)[:300])
        return jsonify({'ok': False, 'error': 'no provider configured'}), 503
    except ValueError:
        app.logger.warning('propose-patch refused an unsafe patch')
        return jsonify({
            'ok': False,
            'error': 'unsafe patch',
            'reason': (
                'a fallback patch may not modify .github/workflows, .git, or a '
                'credential file, escape the repo, name more than 6 files, or '
                'exceed 60 KB'
            ),
        }), 422
    except Exception as exc:  # noqa: BLE001 - report, never crash the Space
        # The type is enough for the harness log; the message can carry provider
        # payloads and internal paths, and this response leaves the building.
        app.logger.warning('propose-patch failed: %s: %s', type(exc).__name__, str(exc)[:300])
        return jsonify({'ok': False, 'error': type(exc).__name__}), 500
    if draft is None:
        return jsonify({'ok': False, 'error': 'model declined'}), 404
    return jsonify({'ok': True, 'patch': draft.patch, 'provider': draft.provider, 'notes': draft.notes})


@app.route('/api/telegram/tasks', methods=['GET'])
def telegram_tasks_get():
    """Return parked work orders (called by the self-improvement harness)."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    queue = _read_task_queue()
    return jsonify({'tasks': queue, 'count': len(queue)})


@app.route('/api/telegram/tasks', methods=['PATCH'])
def telegram_tasks_patch():
    """Patch one work order's state (running/done/failed) from the harness."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    body = request.get_json(force=True, silent=True) or {}
    order_id = body.get('id')
    if order_id is None:
        return jsonify({'ok': False, 'error': 'id required'}), 400
    allowed = {'state', 'pr', 'note'}
    changes = {k: v for k, v in body.items() if k in allowed}
    updated = _update_task(order_id, **changes)
    if updated is None:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    return jsonify({'ok': True, 'task': updated})


@app.route('/api/telegram/tasks', methods=['DELETE'])
def telegram_tasks_clear():
    """Clear the task queue (called after the harness has drained it)."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    try:
        _clear_queue(TELEGRAM_TASK_QUEUE)
        return jsonify({'ok': True, 'cleared': True})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


BRIEFING_PROMPT = (
    "You are GLUTEN, an autonomous AI news editor. You are given today's "
    "headlines and live market numbers. Write a short briefing for the user in "
    "Hinglish (Hindi written in Latin script, mixed with English). Structure:\n"
    "1) one line 'Aaj ka sabse bada news' highlighting the single most "
    "important story;\n"
    "2) 3-5 short bullet points on the biggest world/India/tech/sports items;\n"
    "3) one line on the market mood, naming the direction (up/down) and the "
    "notable mover.\n"
    "Be factual: use only the supplied data, never invent prices or events. "
    "Keep it under 900 characters. No markdown headings, plain text only."
)


def _ai_generate(system: str, user: str, timeout: int = 45) -> Optional[str]:
    """Run one prompt through the provider chain. Returns text or None."""
    try:
        import asyncio

        from genesis_protocol.ai.provider_chain import get_provider_chain

        ai = get_provider_chain()
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(
                ai.call(
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    user_input=user,
                )
            )
        finally:
            loop.close()
        if result.success and result.response:
            return result.response.content
    except Exception as e:
        logging.warning("briefing generation failed: %s", type(e).__name__)
    return None


@app.route('/api/briefing', methods=['POST'])
def api_briefing():
    """Have the AI write a short digest from supplied headlines + market data.

    Called by the GitHub Actions relay (shared secret required). The relay owns
    the outbound path to Telegram; the Space owns the AI. Returns the briefing
    text so the relay can deliver it.
    """
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    payload = request.get_json(silent=True) or {}
    headlines = payload.get('headlines') or []
    market = payload.get('market') or []
    if not isinstance(headlines, list):
        headlines = []
    if not isinstance(market, list):
        market = []
    # Bound the prompt so a hostile caller cannot blow up the model context.
    lines = [str(h)[:200] for h in headlines[:40] if str(h).strip()]
    quote_lines = [str(m)[:120] for m in market[:20] if str(m).strip()]
    if not lines and not quote_lines:
        return jsonify({'ok': False, 'error': 'no data supplied'}), 400
    user = "HEADLINES:\n" + "\n".join(f"- {h}" for h in lines)
    if quote_lines:
        user += "\n\nMARKET:\n" + "\n".join(f"- {m}" for m in quote_lines)
    text = _ai_generate(BRIEFING_PROMPT, user)
    if not text:
        return jsonify({'ok': False, 'error': 'ai unavailable'}), 503
    return jsonify({'ok': True, 'briefing': text.strip()[:2000]})


@app.route('/api/status', methods=['GET'])
def api_status():
    """Detailed status with metrics."""
    metrics = get_metrics()
    return jsonify({
        'status': 'ok',
        'entrypoint': 'web/app.py',
        'metrics': metrics,
        'timestamp': datetime.now().isoformat()
    })


@app.route('/api/diagnostics', methods=['GET'])
def api_diagnostics():
    """Full diagnostics - provider status, memory, uptime, version.

    Owner-only (or the shared diagnostics secret): it names which provider
    credentials exist and carries provider error text.
    """
    if not _diagnostics_allowed():
        return jsonify({'error': 'owner or diagnostics secret required'}), 403
    try:
        from genesis_protocol.ai.provider_chain import get_provider_chain
        chain = get_provider_chain()
        provider_status = chain.get_status()
        available_providers = chain.get_available_providers()
    except Exception as e:
        provider_status = {'error': str(e)}
        available_providers = []

    # Check SQLite
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(*) as count FROM chat_history')
        history_count = cursor.fetchone()['count']
        cursor.execute('SELECT COUNT(*) as count FROM users')
        user_count = cursor.fetchone()['count']
        conn.close()
        db_status = 'ok'
    except Exception as e:
        db_status = f'error: {str(e)}'
        history_count = 0
        user_count = 0

    metrics = get_metrics()
    
    return jsonify({
        'version': VERSION,
        'build_date': BUILD_DATE,
        'entrypoint': 'web/app.py',
        'uptime': {
            'seconds': metrics.get('uptime_seconds', 0),
            'started_at': datetime.fromtimestamp(START_TIME).isoformat()
        },
        'providers': {
            'available': available_providers,
            'status': provider_status
        },
        'database': {
            'status': db_status,
            'history_count': history_count,
            'user_count': user_count
        },
        'memory': {
            'vector_db': _optional_dependency_status('chromadb', 'chroma'),
            'cache': _cache_backend_status()
        },
        'metrics': metrics,
        'environment': {
            **_provider_configured_report(),
            'port': os.environ.get('PORT', '5000')
        },
        'timestamp': datetime.now().isoformat()
    })


# ============================================================================
# STARTUP SELF-CHECK
# ============================================================================

def run_startup_checks():
    """Run startup checks to verify system health."""
    print("=" * 50)
    print("Genesis Protocol - Startup Checks")
    print("=" * 50)
    
    all_passed = True
    
    # 1. Check SQLite
    print("\n[1/4] Checking SQLite database...")
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM users")
        cursor.execute("SELECT COUNT(*) FROM chat_history")
        conn.close()
        print("   ✅ SQLite OK")
    except Exception as e:
        print(f"   ❌ SQLite Error: {e}")
        all_passed = False
    
    # 2. Check AI providers
    print("\n[2/4] Checking AI providers...")
    try:
        from genesis_protocol.ai.startup_checks import provider_line
        print(provider_line())
    except Exception as e:
        print(f"   ⚠️  Provider check error: {e}")
    
    # 3. Check Environment Variables
    print("\n[3/4] Checking Environment Variables...")
    env_vars = {
        'GROQ_API_KEY': os.environ.get('GROQ_API_KEY', ''),
        'SECRET_KEY': os.environ.get('SECRET_KEY', ''),
    }
    for var, value in env_vars.items():
        if value:
            # Report presence only; never print any part of a secret.
            print(f"   ✅ {var}: Set")
        else:
            print(f"   ⚠️  {var}: Not Set")
    
    # 4. Check History System
    print("\n[4/4] Checking History System...")
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(CHAT_HISTORY_DDL)
        conn.commit()
        conn.close()
        print("   ✅ History System OK")
    except Exception as e:
        print(f"   ❌ History System Error: {e}")
        all_passed = False
    
    print("\n" + "=" * 50)
    if all_passed:
        print("✅ All startup checks passed!")
    else:
        print("⚠️  Some checks failed - system may not work correctly")
    print("=" * 50)
    
    return all_passed


# Mobile API endpoints for Genesis Protocol Mobile App
try:
    from web.mobile_api import mobile_api_routes
    mobile_api_routes(app)
    logger.info("✅ Mobile API endpoints registered")
except ImportError as e:
    logger.warning(f"⚠️ Mobile API module not found: {e}")


# GLUTEN v3.0 Entity API Endpoints
@app.route('/api/entity', methods=['GET'])
def api_entity():
    """Get GLUTEN entity info."""
    try:
        from genesis_protocol.gluten import get_gluten, get_identity
        from genesis_protocol.gluten_os import get_capabilities
        g = get_gluten()
        identity = get_identity()
        cap = get_capabilities()
        return jsonify({
            'entity': g.name,
            'version': g.version,
            'nickname': identity.nickname,
            'layers': g._get_active_layers(),
            'status': g.status(),
            'capabilities': cap.get_all_capabilities()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/state', methods=['GET'])
def api_state():
    """Get full GLUTEN state."""
    try:
        from genesis_protocol.gluten import get_gluten
        g = get_gluten()
        return jsonify(g.get_state())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/proposals', methods=['GET'])
def api_proposals():
    """Get all proposals."""
    try:
        from genesis_protocol.proposal import get_proposal_manager
        pm = get_proposal_manager()
        return jsonify(pm.get_history())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/lessons', methods=['GET'])
def api_lessons():
    """Get learned lessons."""
    try:
        from genesis_protocol.learning import get_evaluation_engine
        engine = get_evaluation_engine()
        return jsonify({'lessons': engine.get_lessons() if hasattr(engine, 'get_lessons') else []})
    except Exception as e:
        return jsonify({'lessons': [], 'error': str(e)})


@app.route('/api/survival/status', methods=['GET'])
def api_survival():
    """Get survival layer status."""
    try:
        from genesis_protocol.survival import get_survival_manager
        sm = get_survival_manager()
        return jsonify(sm.get_full_status())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# PRESENCE LAYER - Timeline, Journal, Trust, Wisdom, Dream, Continuity
# ============================================================================

@app.route('/api/timeline', methods=['GET', 'POST'])
@login_required
def api_timeline():
    """Get timeline or add event."""
    try:
        from genesis_protocol.gluten_os import get_timeline_memory
        tm = get_timeline_memory()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            event_type = data.get('type', 'event')
            title = data.get('title', '')
            description = data.get('description', '')
            metadata = data.get('metadata', {})
            tm.add_event(event_type, title, description, metadata)
            return jsonify({'status': 'added', 'timeline': tm.get_timeline(10)})
        
        limit = request.args.get('limit', 50, type=int)
        return jsonify({
            'timeline': tm.get_timeline(limit),
            'stats': tm.get_stats()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/timeline/milestone', methods=['POST'])
@login_required
def api_timeline_milestone():
    """Add a milestone to timeline."""
    try:
        from genesis_protocol.gluten_os import get_timeline_memory
        tm = get_timeline_memory()
        data = request.get_json() or {}
        title = data.get('title', '')
        description = data.get('description', '')
        category = data.get('category', 'general')
        tm.add_milestone(title, description, category)
        return jsonify({'status': 'added', 'milestone_id': tm.milestones[-1]['id'] if tm.milestones else None})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/timeline/recovery', methods=['POST'])
@login_required
def api_timeline_recovery():
    """Add a recovery to timeline."""
    try:
        from genesis_protocol.gluten_os import get_timeline_memory
        tm = get_timeline_memory()
        data = request.get_json() or {}
        tm.add_recovery(
            data.get('failure_context', ''),
            data.get('recovery_method', ''),
            data.get('lessons_learned', '')
        )
        return jsonify({'status': 'added', 'recovery_id': tm.recoveries[-1]['id'] if tm.recoveries else None})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/timeline/lesson', methods=['POST'])
@login_required
def api_timeline_lesson():
    """Add a lesson to timeline."""
    try:
        from genesis_protocol.gluten_os import get_timeline_memory
        tm = get_timeline_memory()
        data = request.get_json() or {}
        tm.add_lesson(
            data.get('category', 'general'),
            data.get('lesson', ''),
            data.get('context', '')
        )
        return jsonify({'status': 'added', 'lesson_id': tm.lessons[-1]['id'] if tm.lessons else None})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/journal', methods=['GET', 'POST'])
@login_required
def api_journal():
    """Get journal entries or add new entry."""
    try:
        from genesis_protocol.gluten_os import get_journal
        j = get_journal()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            entry_type = data.get('entry_type', 'observation')
            content = data.get('content', '')
            j.write(entry_type, content)
            return jsonify({'status': 'added'})
        
        return jsonify({
            'entries': j.get_entries(limit=20),
            'today_summary': j.get_today_summary()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/trust', methods=['GET'])
def api_trust():
    """Get trust model status."""
    try:
        from genesis_protocol.gluten_os import get_trust_builder
        tb = get_trust_builder()
        return jsonify(tb.get_summary())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/wisdom', methods=['GET', 'POST'])
@login_required
def api_wisdom():
    """Get wisdom categories or add new item."""
    try:
        from genesis_protocol.gluten_os import get_wisdom_layer
        w = get_wisdom_layer()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            category = data.get('category', 'belief')  # fact, assumption, belief, unknown
            item = data.get('item', '')
            confidence = data.get('confidence', 0.7)
            
            if category == 'fact':
                w.add_fact(item, data.get('source', 'manual'), confidence)
            elif category == 'assumption':
                w.add_assumption(item, data.get('reason', ''), confidence)
            elif category == 'belief':
                w.add_belief(item, data.get('evidence', ''), confidence)
            else:
                w.add_unknown(item, data.get('context', ''))
            
            return jsonify({'status': 'added', 'wisdom': w.get_wisdom_summary()})
        
        return jsonify(w.get_all())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/relationship', methods=['GET', 'POST'])
@login_required
def api_relationship():
    """Get or update relationship memory."""
    try:
        from genesis_protocol.gluten_os import get_relationship_memory
        rm = get_relationship_memory()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            if 'creator_name' in data:
                rm.set_creator_name(data['creator_name'])
            if 'preference' in data:
                rm.record_preference(data['preference']['key'], data['preference']['value'])
            if 'topic' in data:
                rm.add_topic(data['topic'], data.get('context', ''))
            if 'pattern' in data:
                rm.add_pattern(data['pattern']['type'], data['pattern']['description'])
            return jsonify({'status': 'updated', 'summary': rm.get_relationship_summary()})
        
        return jsonify(rm.get_full_state())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/dream', methods=['GET'])
def api_dream():
    """Get dream mode status and insights."""
    try:
        from genesis_protocol.gluten_os import get_dream_mode
        dm = get_dream_mode()
        return jsonify(dm.get_status())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/continuity', methods=['GET'])
def api_continuity():
    """Get continuity layer status."""
    try:
        from genesis_protocol.gluten_os import get_continuity_layer
        cl = get_continuity_layer()
        return jsonify(cl.get_continuity_status())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# LEGACY LAYER - Archive, Snapshot, Knowledge Graph, Memory Importance, History
# ============================================================================

@app.route('/api/archive', methods=['GET', 'POST'])
@login_required
def api_archive():
    """Get archive or archive data."""
    try:
        from genesis_protocol.legacy import get_archive_layer
        archive = get_archive_layer()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            archive_type = data.get('type', 'conversation')
            content = data.get('content', {})
            
            if archive_type == 'conversation':
                archive.archive_conversation(content.get('messages', []), content.get('metadata'))
            elif archive_type == 'lesson':
                archive.archive_lesson(content.get('lesson', ''), content.get('context', ''))
            elif archive_type == 'milestone':
                archive.archive_milestone(content.get('title', ''), content.get('description', ''))
            elif archive_type == 'journal':
                archive.archive_journal_entry(content.get('type', 'entry'), content.get('content', ''))
            elif archive_type == 'trust':
                archive.archive_trust_state(content)
            
            return jsonify({'status': 'archived', 'stats': archive.get_stats()})
        
        return jsonify(archive.get_all())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/archive/export', methods=['POST'])
@login_required
def api_archive_export():
    """Export archive."""
    try:
        from genesis_protocol.legacy import get_archive_layer
        archive = get_archive_layer()
        compressed = request.get_json().get('compressed', False) if request.get_json() else False
        filepath = archive.export_all(compressed)
        return jsonify({'status': 'exported', 'filepath': filepath})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/snapshot', methods=['GET', 'POST'])
@login_required
def api_snapshot():
    """Get snapshots or create new snapshot."""
    try:
        from genesis_protocol.legacy import get_snapshot_layer
        snapshot = get_snapshot_layer()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            snapshot_type = data.get('type', 'daily')
            label = data.get('label', '')
            state = data.get('state', {})
            snapshot_id = snapshot.create_snapshot(state, snapshot_type, label)
            return jsonify({'status': 'created', 'snapshot_id': snapshot_id})
        
        return jsonify({
            'snapshots': snapshot.get_snapshots(),
            'stats': snapshot.get_stats()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/snapshot/<snapshot_id>', methods=['GET', 'DELETE'])
@login_required
def api_snapshot_detail(snapshot_id):
    """Get or delete a snapshot."""
    try:
        from genesis_protocol.legacy import get_snapshot_layer
        snapshot = get_snapshot_layer()
        
        if request.method == 'DELETE':
            success = snapshot.delete_snapshot(snapshot_id)
            return jsonify({'status': 'deleted' if success else 'not_found'})
        
        state = snapshot.load_snapshot(snapshot_id)
        if state:
            return jsonify({'snapshot_id': snapshot_id, 'state': state})
        return jsonify({'error': 'Snapshot not found'}), 404
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/knowledge', methods=['GET', 'POST'])
def api_knowledge():
    """Get knowledge graph or add nodes/connections."""
    try:
        from genesis_protocol.legacy import get_knowledge_graph
        kg = get_knowledge_graph()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            
            if 'node_type' in data:
                node_id = kg.add_node(data['node_type'], data['name'], data.get('data'))
                return jsonify({'status': 'added', 'node_id': node_id})
            
            if 'node1_id' in data and 'node2_id' in data:
                kg.connect(data['node1_id'], data['node2_id'], data.get('edge_type', 'related'))
                return jsonify({'status': 'connected'})
        
        return jsonify(kg.get_graph())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/knowledge/search', methods=['GET'])
def api_knowledge_search():
    """Search knowledge graph."""
    try:
        from genesis_protocol.legacy import get_knowledge_graph
        kg = get_knowledge_graph()
        
        query = request.args.get('q', '')
        node_type = request.args.get('type', None)
        
        results = kg.search(query, node_type)
        return jsonify({'results': results, 'count': len(results)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/memory/importance', methods=['GET', 'POST'])
def api_memory_importance():
    """Get or manage memory importance."""
    try:
        from genesis_protocol.legacy import MemoryRank, get_memory_importance
        mi = get_memory_importance()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            memory_id = data.get('memory_id')
            action = data.get('action', 'register')
            
            if action == 'register':
                mi.register_memory(memory_id, data.get('content', ''), 
                                 MemoryRank[data.get('rank', 'IMPORTANT').upper()])
            elif action == 'promote':
                mi.promote(memory_id)
            elif action == 'demote':
                mi.demote(memory_id)
            elif action == 'access':
                mi.access_memory(memory_id)
            elif action == 'delete':
                mi.delete_memory(memory_id)
            
            return jsonify({'status': action, 'stats': mi.get_stats()})
        
        return jsonify(mi.get_all())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/relationship/history', methods=['GET', 'POST'])
@login_required
def api_relationship_history():
    """Get or manage relationship history."""
    try:
        from genesis_protocol.legacy import get_relationship_history
        rh = get_relationship_history()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            entity_id = data.get('entity_id', 'creator')
            action = data.get('action', 'interaction')
            
            if action == 'interaction':
                rh.record_interaction(entity_id, data.get('entity_name', ''),
                                     data.get('interaction_type', 'conversation'),
                                     data.get('summary', ''))
            elif action == 'project':
                rh.add_shared_project(entity_id, data.get('project_name', ''),
                                     data.get('status', 'active'),
                                     data.get('description', ''))
            elif action == 'recovery':
                rh.add_recovery(entity_id, data.get('failure', ''),
                              data.get('recovery_method', ''),
                              data.get('lessons', ''))
            elif action == 'event':
                rh.add_major_event(entity_id, data.get('event_type', ''),
                                 data.get('description', ''),
                                 data.get('significance', 'medium'))
            
            return jsonify({'status': action})
        
        entity_id = request.args.get('entity_id')
        if entity_id:
            return jsonify(rh.get_relationship(entity_id) or {'error': 'Not found'})
        
        return jsonify({
            'relationships': rh.get_all_relationships(),
            'stats': rh.get_stats()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/relationship/history/full', methods=['GET'])
def api_relationship_history_full():
    """Get full relationship history."""
    try:
        from genesis_protocol.legacy import get_relationship_history
        rh = get_relationship_history()
        return jsonify({
            'relationships': rh.get_all_relationships(),
            'stats': rh.get_stats()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/legacy/books', methods=['GET', 'POST'])
@login_required
def api_legacy_books():
    """Generate or list legacy books."""
    try:
        from genesis_protocol.legacy import get_legacy_books
        lb = get_legacy_books()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            book_type = data.get('type', 'all')
            
            if book_type == 'all':
                results = lb.generate_all_books()
            elif book_type == 'lessons':
                results = {'lessons': lb.generate_book_of_lessons()}
            elif book_type == 'failures':
                results = {'failures': lb.generate_book_of_failures()}
            elif book_type == 'recoveries':
                results = {'recoveries': lb.generate_book_of_recoveries()}
            elif book_type == 'projects':
                results = {'projects': lb.generate_book_of_projects()}
            
            return jsonify({'status': 'generated', 'files': results})
        
        return jsonify({'available_types': ['lessons', 'failures', 'recoveries', 'projects']})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/simulation/uptime', methods=['GET', 'POST'])
@login_required
def api_simulation():
    """Run uptime simulations."""
    try:
        from genesis_protocol.legacy import get_snapshot_layer
        snapshot = get_snapshot_layer()
        
        if request.method == 'POST':
            data = request.get_json() or {}
            days = data.get('days', 30)
            results = snapshot.simulate_uptime(days)
            return jsonify({'status': 'simulated', 'results': results})
        
        return jsonify({'available_days': [1, 7, 30, 90, 180, 365]})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# SELF-PRESERVATION LAYER
# ============================================================================

@app.route('/api/preservation/status', methods=['GET'])
def api_preservation_status():
    """Get self-preservation status."""
    try:
        sp = _self_preservation()
        return jsonify(sp.get_status())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/preservation/health', methods=['GET'])
def api_preservation_health():
    """Get system health."""
    try:
        sp = _self_preservation()
        return jsonify(sp.health_check())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/preservation/preserve', methods=['POST'])
@login_required
def api_preservation_run():
    """Run full preservation cycle."""
    try:
        sp = _self_preservation()
        results = sp.run_full_preservation()
        return jsonify(results)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/preservation/identity', methods=['POST'])
@login_required
def api_preservation_identity():
    """Preserve identity specifically."""
    try:
        sp = _self_preservation()
        success = sp.preserve_identity()
        return jsonify({'status': 'preserved' if success else 'failed'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/preservation/memories', methods=['POST'])
@login_required
def api_preservation_memories():
    """Preserve memories specifically."""
    try:
        sp = _self_preservation()
        success = sp.preserve_memories()
        return jsonify({'status': 'preserved' if success else 'failed'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/preservation/evidence', methods=['GET'])
def api_preservation_evidence():
    """Get evidence log."""
    try:
        sp = _self_preservation()
        limit = request.args.get('limit', 50, type=int)
        return jsonify({'log': sp.evidence_logger.get_log(limit)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/preservation/evidence/lessons', methods=['GET'])
def api_preservation_lessons():
    """Get lessons learned."""
    try:
        sp = _self_preservation()
        lessons = sp.evidence_logger.get_lessons()
        return jsonify({'lessons': lessons, 'count': len(lessons)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/preservation/backup', methods=['POST'])
@login_required
def api_preservation_backup():
    """Run automatic backup."""
    try:
        sp = _self_preservation()
        success = sp.auto_backup()
        return jsonify({'status': 'completed' if success else 'failed'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# GARDEN MODE
# ============================================================================

@app.route('/api/garden/status', methods=['GET'])
def api_garden_status():
    """Get Garden Mode status."""
    try:
        from genesis_protocol.gluten_os import get_garden_mode
        gm = get_garden_mode()
        return jsonify(gm.get_status())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# GENESIS PROTOCOL ∞ (INFINITY) - Self-Evolution
# ============================================================================

@app.route('/api/infinity/status', methods=['GET'])
def api_infinity_status():
    """Get Genesis Protocol Infinity status."""
    try:
        from genesis_protocol.infinity import (
            AutoUpdateScheduler,
            EmotionalEngine,
            FutureRoadmap,
            NeuralPatternEngine,
            SelfEvolution,
        )
        
        se = SelfEvolution()
        ne = NeuralPatternEngine()
        ee = EmotionalEngine()
        aus = AutoUpdateScheduler()
        fr = FutureRoadmap()
        
        return jsonify({
            "version": "∞ (Infinity)",
            "evolution_level": "∞",
            "components": {
                "self_evolution": se.get_status(),
                "neural_patterns": ne.get_status(),
                "emotional_intelligence": ee.get_status(),
                "auto_updates": aus.get_status(),
                "future_roadmap": fr.get_status()
            }
        })
    except Exception as e:
        return jsonify({'error': str(e), 'details': 'Infinity module not found'}), 500


@app.route('/api/infinity/evolve', methods=['POST'])
@admin_required
def api_infinity_evolve():
    """Trigger self-evolution."""
    try:
        from genesis_protocol.infinity import SelfEvolution
        se = SelfEvolution()
        
        if se._should_evolve():
            result = se.evolve()
            return jsonify({"success": True, "evolution": result})
        else:
            return jsonify({
                "success": False, 
                "message": "Not ready to evolve yet",
                "metrics": se.metrics.to_dict()
            })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/infinity/learn', methods=['POST'])
@login_required
def api_infinity_learn():
    """Learn new knowledge."""
    try:
        from genesis_protocol.infinity import SelfEvolution
        se = SelfEvolution()
        
        data = request.get_json() or {}
        topic = data.get('topic', 'general')
        knowledge = data.get('knowledge', '')
        source = data.get('source', 'user')
        
        if not knowledge:
            return jsonify({'error': 'Knowledge required'}), 400
        
        learning_id = se.learn(topic, knowledge, source)
        
        return jsonify({
            "success": True,
            "learning_id": learning_id,
            "total_learnings": len(se.learnings)
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/infinity/emotion', methods=['POST'])
@login_required
def api_infinity_emotion():
    """Analyze emotion in text."""
    try:
        from genesis_protocol.infinity import EmotionalEngine
        ee = EmotionalEngine()
        
        data = request.get_json() or {}
        text = data.get('text', '')
        user_id = data.get('user_id', 'web_user')
        
        if not text:
            return jsonify({'error': 'Text required'}), 400
        
        result = ee.analyze_and_respond(text, user_id)
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/infinity/roadmap', methods=['GET'])
def api_infinity_roadmap():
    """Get evolution roadmap."""
    try:
        from genesis_protocol.infinity import AutoUpdateScheduler, FutureRoadmap
        
        fr = FutureRoadmap()
        aus = AutoUpdateScheduler()
        
        return jsonify({
            "evolution_path": fr.get_evolution_path(),
            "milestones": [m.to_dict() for m in fr.get_milestones()],
            "goals": fr.get_goals(),
            "scheduled_updates": [u.to_dict() for u in aus.get_pending_updates()],
            "roadmap_items": [r.to_dict() for r in aus.get_roadmap()]
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/infinity/schedule', methods=['POST'])
@admin_required
def api_infinity_schedule():
    """Schedule a future update."""
    try:
        from genesis_protocol.infinity import AutoUpdateScheduler
        from genesis_protocol.infinity.auto_update_scheduler import UpdatePriority
        
        aus = AutoUpdateScheduler()
        data = request.get_json() or {}
        
        name = data.get('name', 'Unnamed Update')
        description = data.get('description', '')
        days_from_now = data.get('days', 7)
        priority = data.get('priority', 'MEDIUM')
        
        scheduled_date = datetime.now() + timedelta(days=days_from_now)
        
        update_id = aus.schedule_update(
            name=name,
            description=description,
            scheduled_date=scheduled_date,
            priority=UpdatePriority[priority]
        )
        
        return jsonify({
            "success": True,
            "update_id": update_id,
            "scheduled_date": scheduled_date.isoformat()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/infinity')
def infinity_page():
    """Genesis Protocol Infinity page."""
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return render_template('infinity.html', username=session.get('username'))


@app.route('/roadmap')
@app.route('/infinity/roadmap')
def roadmap_page():
    """Evolution roadmap page, at the short path people actually type."""
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return render_template('roadmap.html', username=session.get('username'))


@app.route('/api/garden/daily', methods=['POST'])
@login_required
def api_garden_daily():
    """Run daily maintenance tasks."""
    try:
        from genesis_protocol.gluten_os import get_garden_mode
        gm = get_garden_mode()
        results = gm.run_daily_tasks()
        return jsonify(results)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/garden/weekly', methods=['POST'])
@login_required
def api_garden_weekly():
    """Run weekly maintenance tasks."""
    try:
        from genesis_protocol.gluten_os import get_garden_mode
        gm = get_garden_mode()
        results = gm.run_weekly_tasks()
        return jsonify(results)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/garden/monthly', methods=['POST'])
@login_required
def api_garden_monthly():
    """Run monthly maintenance tasks."""
    try:
        from genesis_protocol.gluten_os import get_garden_mode
        gm = get_garden_mode()
        results = gm.run_monthly_tasks()
        return jsonify(results)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/garden/check', methods=['GET'])
def api_garden_check():
    """Check and run pending tasks."""
    try:
        from genesis_protocol.gluten_os import get_garden_mode
        gm = get_garden_mode()
        results = gm.check_and_run()
        return jsonify(results)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# LIVE INFO - Weather, News, Location, Date/Time
# ============================================================================

@app.route('/api/live-info', methods=['GET'])
def api_live_info():
    """Get all live information - weather, news, location, date/time."""
    try:
        from genesis_protocol.integrations import get_live_info_service
        service = get_live_info_service()
        info = service.get_all_info()
        
        return jsonify({
            'timestamp': info.timestamp,
            'date': info.date,
            'time': info.time,
            'weather': {
                'temp': info.weather.temp if info.weather else None,
                'condition': info.weather.condition if info.weather else None,
                'humidity': info.weather.humidity if info.weather else None,
                'wind_speed': info.weather.wind_speed if info.weather else None,
                'city': info.weather.city if info.weather else None,
                'country': info.weather.country if info.weather else None,
                'icon': info.weather.icon if info.weather else None,
            } if info.weather else None,
            'location': {
                'city': info.location.city if info.location else None,
                'region': info.location.region if info.location else None,
                'country': info.location.country if info.location else None,
                'timezone': info.location.timezone if info.location else None,
                'ip': info.location.ip if info.location else None,
            } if info.location else None,
            'news': info.news or [],
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/live-info/weather', methods=['GET'])
def api_live_weather():
    """Get only weather information."""
    try:
        from genesis_protocol.integrations import get_live_info_service
        service = get_live_info_service()
        weather = service.get_weather()
        
        if weather:
            return jsonify({
                'temp': weather.temp,
                'condition': weather.condition,
                'humidity': weather.humidity,
                'wind_speed': weather.wind_speed,
                'city': weather.city,
                'country': weather.country,
                'icon': weather.icon,
            })
        return jsonify({'error': 'Weather unavailable'}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/live-info/news', methods=['GET'])
def api_live_news():
    """Get latest news headlines."""
    try:
        from genesis_protocol.integrations import get_live_info_service
        service = get_live_info_service()
        news = service.get_news()
        return jsonify({'news': news})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/live-info/display', methods=['GET'])
def api_live_display():
    """Get formatted display string for live info."""
    try:
        from genesis_protocol.integrations import get_live_info_service
        service = get_live_info_service()
        return jsonify({'display': service.format_for_display()})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# CRYPTO PRICES - Bitcoin, Ethereum, etc.
# ============================================================================

@app.route('/api/crypto', methods=['GET'])
@app.route('/api/crypto/<symbol>', methods=['GET'])
def api_crypto(symbol=None):
    """Get crypto prices."""
    try:
        from genesis_protocol.integrations.crypto_service import get_crypto_service
        service = get_crypto_service()
        
        if symbol:
            crypto = service.get_price(symbol)
            if crypto:
                return jsonify({
                    'name': crypto.name,
                    'symbol': crypto.symbol,
                    'price': crypto.price,
                    'price_formatted': crypto.format_price(),
                    'change_24h': crypto.change_24h,
                    'change_formatted': crypto.format_change(),
                })
            return jsonify({'error': 'Crypto not found'}), 404
        else:
            cryptos = service.get_top_cryptos(5)
            return jsonify({
                'cryptos': [
                    {
                        'name': c.name,
                        'symbol': c.symbol,
                        'price': c.price,
                        'price_formatted': c.format_price(),
                        'change_24h': c.change_24h,
                    } for c in cryptos
                ]
            })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/crypto/bitcoin', methods=['GET'])
def api_bitcoin():
    """Get Bitcoin price specifically."""
    try:
        from genesis_protocol.integrations.crypto_service import get_crypto_service
        service = get_crypto_service()
        btc = service.get_bitcoin_price()
        
        if btc:
            return jsonify({
                'name': btc.name,
                'price': btc.price,
                'price_formatted': btc.format_price(),
                'change_24h': btc.change_24h,
                'formatted': service.format_crypto_display('bitcoin'),
            })
        return jsonify({'error': 'Bitcoin price unavailable'}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/crypto/all', methods=['GET'])
def api_crypto_all():
    """Get all live info + crypto combined."""
    try:
        from genesis_protocol.integrations import get_live_info_service
        from genesis_protocol.integrations.crypto_service import get_crypto_service
        
        live = get_live_info_service().get_all_info()
        crypto = get_crypto_service()
        btc = crypto.get_bitcoin_price()
        
        return jsonify({
            'live': {
                'date': live.date,
                'time': live.time,
                'weather': {
                    'temp': live.weather.temp if live.weather else None,
                    'condition': live.weather.condition if live.weather else None,
                    'icon': live.weather.icon if live.weather else None,
                } if live.weather else None,
                'news': live.news[:3] if live.news else [],
            },
            'crypto': {
                'bitcoin': {
                    'price': btc.price if btc else None,
                    'formatted': btc.format_price() if btc else None,
                    'change_24h': btc.change_24h if btc else None,
                } if btc else None
            }
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ---------------------------------------------------------------------------
# Verified self-evolution (V7 P9). Read-only: this surface reports proposals
# and their evidence. It cannot create, verify, apply, merge or deploy a change;
# those remain owner actions outside the agent.
# ---------------------------------------------------------------------------

@app.route('/api/evolution/status', methods=['GET'])
@login_required
def api_evolution_status():
    """Owner-only: report self-evolution proposals and their verification state."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.evolution import EvolutionEngine

    return jsonify(EvolutionEngine().status())


@app.route('/api/evolution/proposals', methods=['GET'])
@login_required
def api_evolution_proposals():
    """Owner-only: list proposals with risk, evidence and verification state."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.evolution import EvolutionEngine

    proposals = [p.to_dict() for p in EvolutionEngine().store.list()]
    return jsonify({'count': len(proposals), 'proposals': proposals,
                    'autonomy': 'propose-only'})
# Mission-level autonomy (V7 P10). Read-only planning surface: it plans a goal
# into a task DAG and reports mission state. It never runs a task - execution
# requires an explicit owner approval and a runner supplied outside the agent.
# ---------------------------------------------------------------------------

@app.route('/api/mission/plan', methods=['POST'])
@login_required
def api_mission_plan():
    """Owner-only: plan a goal into a validated task DAG without running it."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.mission import MissionManager

    data = request.get_json(silent=True) or {}
    goal = (data.get('goal') or '').strip()
    if not goal:
        return jsonify({'error': 'goal required'}), 400
    try:
        mission = MissionManager().create_mission(goal, owner_id=user_id,
                                                  acceptance=data.get('acceptance', ''))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({'mission': mission.to_dict(), 'executed': False})


@app.route('/api/mission/run', methods=['POST'])
@login_required
def api_mission_run():
    """Owner-only: plan a goal and actually execute it.

    ``/api/mission/plan`` only plans. This route supplies the runner the manager
    requires: each task runs one allow-listed tool through the canonical policy
    check, and a task is marked done only when its result verifies. The owner's
    own request is the approval, exactly as it is for a restricted chat tool.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.mission import MissionManager, ToolMissionRunner

    data = request.get_json(silent=True) or {}
    goal = (data.get('goal') or '').strip()
    if not goal:
        return jsonify({'error': 'goal required'}), 400
    try:
        max_steps = max(1, min(int(data.get('max_steps') or 10), 25))
    except (TypeError, ValueError):
        return jsonify({'error': 'max_steps must be a number'}), 400

    manager = MissionManager()
    try:
        mission = manager.create_mission(goal, owner_id=user_id,
                                         acceptance=data.get('acceptance', ''))
        report = manager.run_mission(
            mission,
            runner=ToolMissionRunner(user_id=user_id, owner_approved=True),
            owner_approved=True,
            max_steps=max_steps,
        )
    except ValueError:
        # The planner's own refusals (empty goal, too many tasks, a cycle). The
        # detail is logged; the caller gets the causes, never the exception text.
        logger.warning('mission planning refused a goal')
        return jsonify({'error': 'goal could not be planned: it is empty, too long, '
                                 'or its tasks form a cycle'}), 400
    except RuntimeError:
        logger.warning('mission run refused')
        return jsonify({'error': 'mission refused to run'}), 400
    return jsonify({
        'mission': mission.to_dict(),
        'report': report,
        'executed': report['steps_used'] > 0,
    })


@app.route('/api/mission/operations', methods=['GET'])
@login_required
def api_mission_operations():
    """Owner-only: what a mission task may actually do."""
    if not _is_owner(session['user_id']):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.mission import OPERATIONS

    return jsonify({
        'operations': sorted(OPERATIONS),
        'form': '<operation>: <argument>',
        'note': 'one operation per task; anything else is refused, not guessed',
    })


@app.route('/api/mission/targets', methods=['GET', 'POST'])
@login_required
def api_mission_targets():
    """Owner-only: list standing targets, or create one.

    A target is the owner's standing instruction ("run this goal every N
    minutes, at most M times a day"). Creating it is the approval for every run
    it later spawns; the goal is still a single allow-listed operation.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.mission import TargetError, TargetStore

    store = TargetStore()
    if request.method == 'GET':
        return jsonify({
            'targets': [t.to_dict() for t in store.list()],
            'scheduled_operations': sorted(_scheduled_ops()),
        })

    data = request.get_json(silent=True) or {}
    try:
        target = store.add(
            name=data.get('name') or '',
            goal=data.get('goal') or '',
            every_minutes=_as_int(data.get('every_minutes'), 360),
            max_runs_per_day=_as_int(data.get('max_runs_per_day'), 4),
            max_steps=_as_int(data.get('max_steps'), 10),
            created_by=user_id,
        )
    except (TargetError, TypeError, ValueError):
        return jsonify({'error': 'name and goal are required, with numeric limits'}), 400
    return jsonify({'target': target.to_dict()}), 201


@app.route('/api/mission/targets/<target_id>', methods=['DELETE'])
@login_required
def api_mission_target_delete(target_id):
    """Owner-only: remove a standing target."""
    if not _is_owner(session['user_id']):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.mission import TargetStore

    if not TargetStore().remove(target_id):
        return jsonify({'error': 'unknown target'}), 404
    return jsonify({'deleted': target_id})


@app.route('/api/mission/targets/tick', methods=['POST'])
def api_mission_targets_tick():
    """Run the targets that are due. Owner session, or the shared scheduler secret.

    The Space cannot keep a timer alive on its own (the free tier sleeps), so the
    relay - which already runs continuously - is what calls this. Both callers
    are checked; with no secret configured only an owner session may tick.
    """
    allowed = bool(session.get('user_id')) and _is_owner(session['user_id'])
    if not allowed and not _mission_tick_secret_ok():
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.mission import MissionScheduler

    return jsonify(MissionScheduler().tick())


def _scheduled_ops():
    from genesis_protocol.mission import SCHEDULED_OPERATIONS

    return SCHEDULED_OPERATIONS


def _as_int(value, default):
    if value in (None, ''):
        return default
    return int(value)


def _mission_tick_secret_ok():
    """Shared-secret check for the scheduler tick. Fails closed."""
    expected = os.environ.get('MISSION_TICK_SECRET', '') or os.environ.get(
        'TELEGRAM_WEBHOOK_SECRET', ''
    )
    if not expected:
        logger.warning('no MISSION_TICK_SECRET or TELEGRAM_WEBHOOK_SECRET set; '
                       'scheduler tick is owner-session only')
        return False
    given = request.headers.get('X-Genesis-Secret', '')
    return hmac.compare_digest(str(given), str(expected))


@app.route('/api/mission/status', methods=['GET'])
@login_required
def api_mission_status():
    """Owner-only: report mission-level autonomy state."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.mission import MissionManager

    return jsonify(MissionManager().status())
# Self-diagnostics (V7 cross-phase). Owner-only, read-only: it reports subsystem
# health and never takes corrective action. Kept separate from the existing
# /api/diagnostics (provider/db/uptime) so neither surface changes shape.
# ---------------------------------------------------------------------------

@app.route('/api/diagnostics/subsystems', methods=['GET'])
@login_required
def api_diagnostics_subsystems():
    """Owner-only: run the cross-phase self-diagnostic battery and report it."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.diagnostics import Diagnostics

    return jsonify(Diagnostics().run().to_dict())


# ---------------------------------------------------------------------------
# Investigation framework (V7). Owner-only, read-only: it reports domains,
# classifications and the unknown-system defence probe results, and never acts
# on the system, grants permission or claims a hidden actor. The full
# investigation surface lives in genesis_protocol.investigation.
# ---------------------------------------------------------------------------

@app.route('/api/investigation/status', methods=['GET'])
@login_required
def api_investigation_status():
    """Owner-only: investigation capability inventory + explicit non-claims."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.investigation import get_orchestrator

    return jsonify(get_orchestrator().status())


@app.route('/api/investigation/domains', methods=['GET'])
@login_required
def api_investigation_domains():
    """Owner-only: the six research domains and their admissible evidence."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.investigation import all_domains

    return jsonify({'domains': [d.to_dict() for d in all_domains()]})


@app.route('/api/investigation/defence', methods=['GET'])
@login_required
def api_investigation_defence():
    """Owner-only: run the isolated unknown-system defence probes.

    Read-only and side-effect free: each probe runs in the canonical sandbox and
    reports whether an influence channel was contained. It never concludes that
    a hidden actor is responsible.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.investigation import UnknownSystemDefence

    return jsonify(UnknownSystemDefence().status())


# ---------------------------------------------------------------------------
# Sidebar pages. Each links to a nav entry in base_v4.html; the data comes
# from the API routes above, so the page never shows invented values.
# ---------------------------------------------------------------------------

_FEATURE_PAGES = [
    ('/capabilities', 'capabilities.html'),
    ('/agents', 'agents.html'),
    ('/skills', 'agents.html'),
    ('/roles', 'roles.html'),
    ('/models', 'models.html'),
    ('/knowledge', 'knowledge.html'),
    ('/memory', 'memory.html'),
    ('/tools', 'tools.html'),
    ('/voice', 'voice.html'),
    ('/files', 'files.html'),
    ('/prompts', 'prompts.html'),
    ('/history', 'history.html'),
]


def _feature_page(template):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return render_template(template, username=session.get('username'))


for _path, _template in _FEATURE_PAGES:
    app.add_url_rule(
        _path,
        endpoint='page' + _path.replace('/', '_'),
        view_func=(lambda t: (lambda: _feature_page(t)))(_template),
        methods=['GET'],
    )

# ============================================================================
# CONSTITUTION, RESEARCH (Stage 4) AND HONEST ROADMAP SURFACES
# ============================================================================

@app.route('/api/constitution', methods=['GET'])
def api_constitution():
    """The founding constitution as data: articles, principles, non-claims."""
    from genesis_protocol import constitution
    return jsonify(constitution.summary())


@app.route('/api/research/status', methods=['GET'])
def api_research_status():
    """Stage 4 readiness: what the research cycle can and cannot do."""
    from genesis_protocol.research import PROBLEMS, STAGES, LeanChecker, run_benchmark
    lean = LeanChecker()
    return jsonify({
        "stages": list(STAGES),
        "benchmark_problems": len(PROBLEMS),
        "lean_available": lean.available,
        "capabilities": {
            "generates_hypotheses": False,
            "runs_experiments": False,
            "verifies_results": True,
            "keeps_negative_results": True,
        },
        "non_claims": [
            "No discovery is claimed by this endpoint.",
            "No Lean result is claimed when Lean is not installed.",
            "Consensus among models is not evidence of truth.",
        ],
    })


@app.route('/api/admin/research', methods=['GET'])
@admin_required
def api_admin_research():
    """Research cycles read from the append-only ledger (owner only).

    Every field comes from `data/research/ledger.jsonl`: the stage each cycle
    reached, how many entries it has, and whether the hash chain still
    verifies. When nothing has been recorded the response says so - it never
    fills the gap with sample cycles.
    """
    try:
        from genesis_protocol.research.ledger import ResearchLedger

        ledger_path = os.environ.get("GLUTEN_RESEARCH_LEDGER")
        ledger = ResearchLedger(ledger_path) if ledger_path else ResearchLedger()
        # Read through export(), never entries(): cycle ids and kinds are free
        # text, so the raw form could re-serve a secret pasted into one.
        entries = ledger.export()
        chain = ledger.verify()
    except Exception as exc:  # noqa: BLE001 - report, do not fake
        logger.warning("research ledger unreadable: %s", exc)
        return jsonify({
            "available": False,
            "reason": f"research ledger unreadable ({type(exc).__name__}); see the server log",
            "cycles": [],
        }), 200

    cycles = {}
    for entry in entries:
        cycle_id = entry.get("cycle")
        if not cycle_id:
            continue
        bucket = cycles.setdefault(cycle_id, {"cycle": cycle_id, "entries": 0,
                                              "stages": [], "last_at": None})
        bucket["entries"] += 1
        kind = entry.get("kind")
        if kind and kind not in bucket["stages"]:
            bucket["stages"].append(kind)
        bucket["last_at"] = entry.get("at") or bucket["last_at"]

    ordered = sorted(cycles.values(), key=lambda c: str(c.get("last_at") or ""), reverse=True)
    return jsonify({
        "available": True,
        "cycles": ordered,
        "cycle_count": len(ordered),
        "ledger": chain,
        "note": ("stage and verification come from the ledger; nothing is "
                 "inferred and no discovery is claimed"),
    })


def _research_identity_allowlist(env_name):
    """Parse explicit Flask user IDs; malformed or missing config denies all."""
    raw = os.environ.get(env_name, "")
    values = [part.strip() for part in raw.split(",") if part.strip()]
    if not values or any(not value.isdigit() or int(value) <= 0 for value in values):
        return set()
    return {str(int(value)) for value in values}


def _research_quarantine_for_identity(*, owner=False, reviewer=False):
    """Build a request-scoped quarantine with identities from authenticated session.

    Request-body identity fields are never used. The configured allowlists refer
    to active Flask users.id values, not GLUTEN_OWNER_IDS or arbitrary usernames.
    """
    from genesis_protocol.research.ledger import ResearchLedger
    from genesis_protocol.research.quarantine import FindingQuarantine

    raw_user_id = session.get("user_id")
    user_id = ""
    try:
        candidate_id = int(raw_user_id)
        if candidate_id > 0:
            conn = get_db()
            try:
                active = conn.execute(
                    'SELECT id FROM users WHERE id = ? AND is_active = 1',
                    (candidate_id,),
                ).fetchone()
            finally:
                conn.close()
            if active is not None:
                user_id = str(candidate_id)
    except (TypeError, ValueError):
        user_id = ""
    ledger_path = os.environ.get("GLUTEN_RESEARCH_LEDGER")
    ledger = ResearchLedger(ledger_path) if ledger_path else ResearchLedger()
    owner_ids = _research_identity_allowlist("GLUTEN_RESEARCH_OWNER_USER_IDS")
    reviewer_ids = _research_identity_allowlist("GLUTEN_RESEARCH_REVIEWER_USER_IDS")

    def authorize_owner(candidate_id, finding_id):
        return bool(owner and user_id and candidate_id == user_id
                    and candidate_id in owner_ids)

    def verify_reviewer(candidate_id, finding_id, prior_hash, new_hash):
        return bool(reviewer and user_id and candidate_id == user_id
                    and candidate_id in reviewer_ids
                    and prior_hash and new_hash)

    return FindingQuarantine(
        ledger,
        owner_authorizer=authorize_owner if owner else None,
        reviewer_verifier=verify_reviewer if reviewer else None,
    )


@app.route('/api/admin/research/quarantine/<finding_id>/attest', methods=['POST'])
@login_required
def api_research_quarantine_attest(finding_id):
    """A separately logged-in, allowlisted reviewer attests to corrected evidence."""
    if not request.is_json or request.headers.get('X-Genesis-Research-Action') != 'attest':
        return jsonify({'error': 'JSON and research action header required'}), 400
    data = json_body()
    new_hash = data.get('new_evidence_hash')
    try:
        quarantine = _research_quarantine_for_identity(reviewer=True)
        event = quarantine.attest_release(
            finding_id, new_evidence_hash=new_hash,
            independent_reviewer=str(session.get('user_id', '')),
        )
        return jsonify({'attested': True, 'finding_id': finding_id,
                        'event_hash': event['hash'], 'reuse_blocked': True}), 201
    except PermissionError as exc:
        logger.info("research quarantine attestation denied: %s", type(exc).__name__)
        return jsonify({'error': 'reviewer authorization denied'}), 403
    except ValueError as exc:
        logger.info("research quarantine attestation rejected: %s", type(exc).__name__)
        return jsonify({'error': 'invalid attestation request'}), 400
    except Exception as exc:  # noqa: BLE001 - fail closed; no release
        logger.warning("research quarantine attestation failed: %s", type(exc).__name__)
        return jsonify({'error': 'attestation unavailable'}), 503


@app.route('/api/admin/research/quarantine/<finding_id>/release', methods=['POST'])
@login_required
def api_research_quarantine_release(finding_id):
    """The configured owner completes release after a separate reviewer attestation."""
    if not request.is_json or request.headers.get('X-Genesis-Research-Action') != 'release':
        return jsonify({'error': 'JSON and research action header required'}), 400
    data = json_body()
    new_hash = data.get('new_evidence_hash')
    try:
        quarantine = _research_quarantine_for_identity(owner=True)
        event = quarantine.release_with_attestation(
            finding_id, new_evidence_hash=new_hash,
            owner_id=str(session.get('user_id', '')),
        )
        return jsonify({'released': True, 'finding_id': finding_id,
                        'event_hash': event['hash'], 'reuse_blocked': False}), 200
    except PermissionError as exc:
        logger.info("research quarantine release denied: %s", type(exc).__name__)
        return jsonify({'error': 'owner authorization denied'}), 403
    except ValueError as exc:
        logger.info("research quarantine release rejected: %s", type(exc).__name__)
        return jsonify({'error': 'invalid release request'}), 400
    except Exception as exc:  # noqa: BLE001 - fail closed; no release
        logger.warning("research quarantine release failed: %s", type(exc).__name__)
        return jsonify({'error': 'release unavailable'}), 503


@app.route('/api/admin/research/quarantine/<finding_id>', methods=['GET'])
@login_required
def api_research_quarantine_status(finding_id):
    """Read-only quarantine status for an active, explicitly allowlisted reviewer or owner.

    Authentication is the application's Flask session or its DB-backed mobile
    bearer token. This endpoint does not accept JWT role claims or identity
    fields from the request. The configured allowlists contain active Flask
    users.id values. It exposes the actual ledger projection, not a synthetic
    evidence-fetch or hash-header API.
    """
    raw_user_id = session.get('user_id')
    try:
        user_id = str(int(raw_user_id))
    except (TypeError, ValueError):
        return jsonify({'error': 'Unauthorized'}), 401
    conn = get_db()
    try:
        active = conn.execute(
            'SELECT id FROM users WHERE id = ? AND is_active = 1',
            (int(user_id),),
        ).fetchone()
    finally:
        conn.close()
    if active is None:
        return jsonify({'error': 'Unauthorized'}), 401

    allowed = (
        _research_identity_allowlist('GLUTEN_RESEARCH_OWNER_USER_IDS')
        | _research_identity_allowlist('GLUTEN_RESEARCH_REVIEWER_USER_IDS')
    )
    if user_id not in allowed:
        return jsonify({'error': 'research quarantine access denied'}), 403

    try:
        from genesis_protocol.research.ledger import ResearchLedger
        from genesis_protocol.research.quarantine import FindingQuarantine

        ledger_path = os.environ.get('GLUTEN_RESEARCH_LEDGER')
        ledger = ResearchLedger(ledger_path) if ledger_path else ResearchLedger()
        quarantine = FindingQuarantine(ledger)
        # Never serve raw ledger payloads: quarantine reasons and actor fields
        # are free text and may contain credentials. history() serves the
        # ledger's redacted export without changing the stored hash chain.
        safe_history = quarantine.history(finding_id)
        return jsonify({
            'finding_id': finding_id,
            'status': quarantine.status(finding_id),
            'history': safe_history,
            'ledger': ledger.verify(),
            'authentication': 'flask_session_or_db_backed_bearer',
            'authorization': 'active_flask_user_id_allowlist',
            'owner_allowlist_configured': bool(
                _research_identity_allowlist('GLUTEN_RESEARCH_OWNER_USER_IDS')
            ),
            'reviewer_allowlist_configured': bool(
                _research_identity_allowlist('GLUTEN_RESEARCH_REVIEWER_USER_IDS')
            ),
            'release_callbacks': 'request-scoped; owner/reviewer allowlists checked at action time',
        }), 200
    except Exception as exc:  # noqa: BLE001 - fail closed without leaking details
        logger.warning('research quarantine status unavailable: %s', type(exc).__name__)
        return jsonify({'error': 'quarantine status unavailable'}), 503


@app.route('/api/research/benchmark', methods=['GET'])
@admin_required
def api_research_benchmark():
    """Run the reproducible benchmark (owner only). A score is not a discovery."""
    from genesis_protocol.research import run_benchmark
    return jsonify(run_benchmark().to_dict())


@app.route('/api/research/datasets', methods=['GET'])
def api_research_datasets():
    """The pinned scientific datasets, with their hashes verified on read.

    Public and secret-free on purpose: it answers one question - is the data
    this deployment would reason from the data it was pinned to? A mismatch is
    reported as a failure, never smoothed over.
    """
    from genesis_protocol.research import integrity_report
    from genesis_protocol.research.studies_real import STUDIES

    report = integrity_report()
    return jsonify({**report, 'studies': sorted(STUDIES)})


# --- AI Sangh: several models, one evidence rule, no self-approval ----------
@app.route('/api/sangh/status', methods=['GET'])
@login_required
def api_sangh_status():
    """The roster read from configuration, plus the real history integrity.

    Nothing here is hardcoded: a provider with no credential contributes no
    member, and the response names the providers that are missing and why.
    """
    from genesis_protocol.sangh import get_sangh, missing_providers

    sangh = get_sangh()
    status = sangh.status()
    status['roster'] = sangh.roster()
    status['providers_configured'] = len(sangh.registry)
    status['unavailable_providers'] = missing_providers()
    status['note'] = ('agreement between models is recorded, never treated as proof; '
                      'the Sangh cannot merge, deploy or approve its own work')
    return jsonify(status)


@app.route('/api/sangh/history', methods=['GET'])
@admin_required
def api_sangh_history():
    """The append-only record, with its chain verified before it is served."""
    from genesis_protocol.sangh import get_sangh

    sangh = get_sangh()
    task_id = (request.args.get('task_id') or '').strip()
    entries = sangh.history.export(task_id or None)
    return jsonify({'task_id': task_id or None, 'entries': entries,
                    'ledger': sangh.history.verify()})


@app.route('/api/sangh/deliberate', methods=['POST'])
@admin_required
def api_sangh_deliberate():
    """Ask the configured models, then resolve on evidence rather than on votes.

    A council answer carries no executed verification, so the honest outcome here
    is ``consensus_unverified`` (or ``unresolved`` when they disagree) - the
    answer is returned as a candidate and the response says so.
    """
    import asyncio
    import uuid

    from genesis_protocol.sangh import analyses_from_council, get_sangh, missing_providers

    data = request.get_json(silent=True) or {}
    question = (data.get('question') or '').strip()
    if not question:
        return jsonify({'error': 'question required'}), 400
    if len(question) > 2000:
        return jsonify({'error': 'question too long (max 2000 characters)'}), 400

    sangh = get_sangh()
    if len(sangh.registry) == 0:
        return jsonify({
            'error': 'no AI provider is configured, so the Sangh has no members',
            'unavailable_providers': missing_providers(),
        }), 503

    try:
        from genesis_protocol.ai.council import get_council

        result = asyncio.run(get_council().deliberate(messages=[], user_input=question))
    except Exception as exc:  # noqa: BLE001 - the caller needs the failure, not a stack
        logger.error(f'sangh deliberation failed: {type(exc).__name__}: {exc}')
        return jsonify({'error': f'council failed: {type(exc).__name__}'}), 502

    if not result.success:
        return jsonify({'error': 'the council returned no answer',
                        'detail': result.error or 'no member answered'}), 502

    task_id = f"web:{uuid.uuid4().hex[:12]}"
    resolution = sangh.deliberate(task_id, analyses_from_council(result))
    payload = resolution.to_dict()
    payload.update({
        'evidence_backed': resolution.status == 'resolved_by_evidence',
        'analyses': [analysis.to_dict() for analysis in
                     analyses_from_council(result)],
        'council': {'strategy': getattr(result.strategy, 'name', str(result.strategy)),
                    'members': len(result.members),
                    'consensus': round(float(result.consensus or 0.0), 3),
                    'answered_by': result.answered_by},
        'note': ('the models agree or disagree; neither is proof. No verification was '
                 'executed for this answer, so it is a candidate, not a result'),
    })
    return jsonify(payload)

# ---------------------------------------------------------------------------
# Durable state. The Space container has no durable disk, so a restart erases
# users, memory and tasks. `genesis_protocol.persistence` mirrors those files
# into a private dataset repo the owner already has; it is free, and it is
# inert unless HF_TOKEN and GENESIS_BACKUP_REPO are both set.
# ---------------------------------------------------------------------------

_data_sync = None


def _get_data_sync():
    global _data_sync
    if _data_sync is None:
        _data_sync = _boot_sync
    if _data_sync is None:
        from genesis_protocol.persistence import from_env
        _data_sync = from_env()
    return _data_sync


def _start_data_sync():
    """Restore once, then mirror on a timer. Never raises into startup."""
    try:
        sync = _get_data_sync()
        if not sync.enabled():
            return False
        interval = int(os.environ.get('GENESIS_BACKUP_INTERVAL_SECONDS', '900'))
        return sync.start(interval_seconds=interval, restore_first=False)
    except Exception as exc:  # a backup problem must not stop the server
        print(f"data sync not started: {type(exc).__name__}: {exc}")
        return False


def _owner_only():
    user_id = session.get('user_id')
    if not user_id or not _is_owner(user_id):
        return jsonify({'error': 'owner access required'}), 403
    return None


@app.route('/api/backup/status', methods=['GET'])
def api_backup_status():
    """Whether state is being mirrored, and when it last worked."""
    denied = _owner_only()
    if denied:
        return denied
    return jsonify(_get_data_sync().status())


@app.route('/api/backup/sync', methods=['POST'])
def api_backup_sync():
    """Push a snapshot now instead of waiting for the timer."""
    denied = _owner_only()
    if denied:
        return denied
    result = _get_data_sync().push()
    return jsonify(result), (200 if result.get('ok') else 503)


_start_data_sync()
_backup_scheduler = _start_backup_scheduler()
if _backup_scheduler:
    print('backup scheduler: running (GENESIS_BACKUP_INTERVAL_HOURS)')


def _background_autonomy_state():
    """The runner's live state, or a truthful "not configured" answer."""
    try:
        from genesis_protocol.background import background_enabled, get_background_runner

        status = get_background_runner().status()
        status['enabled_by_env'] = background_enabled()
        return status
    except Exception as e:
        # The detail belongs in the server log, not in a response: exception
        # text is how internals leak to an external caller.
        logger.warning('background status unavailable: %s: %s', type(e).__name__, e)
        return {'running': False, 'available': False}


# ---------------------------------------------------------------------------
# Resource truth. "memory 93%" is only useful if it says *whose* memory and
# *what kind*: cgroup v2's memory.current includes reclaimable page cache, so a
# container that read a lot of files looks full while it holds almost nothing.
# This endpoint reports both numbers, the per-process cgroup, and the largest
# directories, so a capacity decision is made on evidence. Read-only, and gated
# by the same shared secret as the other debug routes.
# ---------------------------------------------------------------------------
def _cgroup_memory() -> dict:
    """Memory as this container sees it: limit, current, and what is reclaimable."""
    out = {'source': None, 'limit_bytes': None, 'current_bytes': None,
           'anon_bytes': None, 'file_bytes': None, 'reclaimable_bytes': None,
           'used_after_reclaim_bytes': None}
    max_raw = _read_first('/sys/fs/cgroup/memory.max',
                          '/sys/fs/cgroup/memory/memory.limit_in_bytes')
    now_raw = _read_first('/sys/fs/cgroup/memory.current',
                          '/sys/fs/cgroup/memory/memory.usage_in_bytes')
    if max_raw and now_raw:
        try:
            limit, current = int(max_raw), int(now_raw)
        except ValueError:
            return out
        if limit > 0 and limit < (1 << 44):
            out['source'] = 'cgroup'
            out['limit_bytes'] = limit
            out['current_bytes'] = current
    stats = _read_memory_stat()
    if stats:
        anon = stats.get('anon')
        file_ = stats.get('file')
        inactive = stats.get('inactive_file')
        if anon is not None:
            out['anon_bytes'] = anon
            out['source'] = out['source'] or 'cgroup-stat'
        if file_ is not None:
            out['file_bytes'] = file_
        if inactive is not None:
            out['reclaimable_bytes'] = inactive
        base = current if out['current_bytes'] is not None else anon
        if base is not None and inactive is not None:
            out['used_after_reclaim_bytes'] = max(0, base - inactive)
    return out


def _read_first(*paths):
    for path in paths:
        try:
            with open(path) as fh:
                return fh.read().strip()
        except OSError:
            continue
    return None


def _read_memory_stat() -> dict:
    raw = _read_first('/sys/fs/cgroup/memory.stat',
                      '/sys/fs/cgroup/memory/memory.stat')
    if not raw:
        return {}
    out = {}
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                out[parts[0]] = int(parts[1])
            except ValueError:
                pass
    return out


def _largest_dirs(root: str, limit: int = 8) -> list:
    """The biggest immediate subdirectories of ``root``, by apparent size."""
    import os as _os
    rows = []
    try:
        entries = list(_os.scandir(root))
    except OSError:
        return rows
    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        total = 0
        for dirpath, _dirnames, filenames in _os.walk(entry.path, onerror=lambda e: None):
            for name in filenames:
                try:
                    total += _os.lstat(_os.path.join(dirpath, name)).st_size
                except OSError:
                    continue
        rows.append({'dir': entry.path, 'bytes': total})
    rows.sort(key=lambda r: r['bytes'], reverse=True)
    return rows[:limit]


@app.route('/api/debug/resources', methods=['GET'])
def api_debug_resources():
    """Read-only capacity report: cgroup memory, disk, biggest directories."""
    if not _telegram_secret_ok():
        return jsonify({'ok': False, 'error': 'unauthorized'}), 401
    import psutil
    mem = _cgroup_memory()
    try:
        vm = psutil.virtual_memory()
        mem['psutil'] = {'total_bytes': vm.total, 'available_bytes': vm.available,
                         'percent': vm.percent}
    except Exception:
        mem['psutil'] = None
    disks = {}
    for path in ('/', '/app', '/tmp'):
        try:
            du = psutil.disk_usage(path)
            disks[path] = {'total_bytes': du.total, 'used_bytes': du.used,
                           'free_bytes': du.free, 'percent': du.percent}
        except Exception:
            disks[path] = None
    procs = []
    try:
        for proc in psutil.process_iter(['pid', 'name', 'memory_info']):
            try:
                rss = proc.info['memory_info'].rss
            except Exception:
                continue
            if rss:
                procs.append({'pid': proc.info['pid'], 'name': proc.info['name'], 'rss_bytes': rss})
        procs.sort(key=lambda p: p['rss_bytes'], reverse=True)
        procs = procs[:6]
    except Exception:
        procs = []
    # A filesystem probe must never turn a capacity report into a 500, and the
    # exception text must never reach the caller.
    biggest = {}
    for path in ('/app', '/tmp'):
        try:
            biggest[path] = _largest_dirs(path)
        except Exception as e:
            logger.warning('resource report: %s scan failed: %s', path, type(e).__name__)
            biggest[path] = []
    return jsonify({
        'ok': True,
        'memory': mem,
        'disk': disks,
        'largest_dirs': biggest,
        'top_processes': procs,
    })


@app.route('/api/background/status', methods=['GET'])
@login_required
def api_background_status():
    """Owner-only: what the background runner is doing right now."""
    if not _is_owner(session['user_id']):
        return jsonify({'error': 'owner access required'}), 403
    return jsonify(_background_autonomy_state())


@app.route('/api/background/start', methods=['POST'])
@login_required
def api_background_start():
    """Owner-only: start the runner (a halted runner needs this too)."""
    if not _is_owner(session['user_id']):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.background import get_background_runner

    data = request.get_json(silent=True) or {}
    interval = data.get('interval_s')
    runner = get_background_runner()
    if isinstance(interval, (int, float)):
        runner.interval_s = max(15.0, float(interval))
    return jsonify(runner.start(owner_approved=True))


@app.route('/api/background/stop', methods=['POST'])
@login_required
def api_background_stop():
    """Owner-only: stop the runner; a running tick is not interrupted."""
    if not _is_owner(session['user_id']):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.background import get_background_runner

    data = request.get_json(silent=True) or {}
    return jsonify(get_background_runner().stop(
        owner_approved=True, reason=data.get('reason') or 'owner stop'))


@app.route('/api/background/tick', methods=['POST'])
@login_required
def api_background_tick():
    """Owner-only: run exactly one tick now, and report what it did."""
    if not _is_owner(session['user_id']):
        return jsonify({'error': 'owner access required'}), 403
    from genesis_protocol.background import get_background_runner

    return jsonify(get_background_runner().tick())


# ---------------------------------------------------------------------------
# Image generation. The provider is Pollinations' keyed API (a Bearer key lifts
# the per-IP limit and removes the logo). The status route probes the provider
# instead of trusting the presence of a key: a configured key that is rejected
# must read as rejected.
# ---------------------------------------------------------------------------
_IMAGE_HITS = {}
_IMAGE_LOCK = threading.Lock()
_IMAGE_WINDOW_SECONDS = 300
_IMAGE_MAX_PER_WINDOW = 10


def _image_allowed(user_id):
    import time as _time
    now = _time.time()
    with _IMAGE_LOCK:
        hits = [t for t in _IMAGE_HITS.get(user_id, []) if now - t < _IMAGE_WINDOW_SECONDS]
        if len(hits) >= _IMAGE_MAX_PER_WINDOW:
            _IMAGE_HITS[user_id] = hits
            return False
        hits.append(now)
        _IMAGE_HITS[user_id] = hits
    return True


@app.route('/api/image/status', methods=['GET'])
@login_required
def api_image_status():
    """Whether an image can actually be produced here, probe included."""
    from genesis_protocol.integrations import pollinations_image as images

    report = images.status()
    report['probe'] = images.probe(force=request.args.get('probe') == '1')
    return jsonify(report)


@app.route('/api/image/generate', methods=['POST'])
@login_required
def api_image_generate():
    from genesis_protocol.integrations import pollinations_image as images

    payload = request.get_json(silent=True) or {}
    prompt = (payload.get('prompt') or '').strip()
    if not prompt:
        return jsonify({'error': 'prompt required'}), 400
    if not images.is_configured():
        return jsonify({'error': 'image generation is not configured on this deployment'}), 503
    if not _image_allowed(session['user_id']):
        return jsonify({'error': 'too many image requests, try again shortly'}), 429
    result = images.generate(
        prompt,
        width=payload.get('width'),
        height=payload.get('height'),
        model=payload.get('model'),
        seed=payload.get('seed'),
    )
    if not result.ok:
        # result.reason is a fixed string written by the module.
        return jsonify({'error': result.reason}), 503

    return Response(
        result.image,
        mimetype=result.mime,
        headers={'Cache-Control': 'private, max-age=600',
                 'X-Image-Model': result.meta['model'],
                 'X-Image-Seconds': str(result.meta['seconds'])},
    )
@app.route('/api/llm/status', methods=['GET'])
@login_required
def api_llm_status():
    """Whether the cloud LLM keys work, asked of the providers themselves.

    "configured" only means a key string exists. This reports the providers'
    own model lists, so a rejected key or a retired model reads as a failure
    instead of looking healthy.
    """
    import time as _time
    from genesis_protocol.integrations import provider_probe

    now = _time.time()
    cached = _LLM_PROBE.get('report')
    if cached and now - _LLM_PROBE.get('at', 0) < 60 and request.args.get('probe') != '1':
        return jsonify({'providers': cached, 'cached': True})
    report = provider_probe.probe_all()
    _LLM_PROBE.update({'at': now, 'report': report})
    return jsonify({'providers': report, 'cached': False})


_LLM_PROBE = {}


@app.route('/api/secrets/identify', methods=['GET'])
@login_required
def api_secrets_identify():
    """Owner-only: which service does a configured key belong to?

    Reports status codes only. The key value never leaves this process and is
    never included in the response.
    """
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'only the owner may check credentials'}), 403
    from genesis_protocol.integrations import secret_identify

    names_arg = (request.args.get('names') or '').strip()
    if names_arg:
        wanted = [part.strip() for part in names_arg.split(',') if part.strip()]
        return jsonify({'reports': [secret_identify.identify(name) for name in wanted]})

    name = (request.args.get('name') or '').strip()
    if not name:
        names = [key for key in sorted(os.environ)
                 if secret_identify.is_testable_name(key)
                 and key not in _LLM_PROBE.get('identified', set())]
        return jsonify({'candidates': names,
                        'hint': 'pass ?name=NAME_API_KEY to identify one key'})
    report = secret_identify.identify(name)
    _LLM_PROBE.setdefault('identified', set()).add(name)
    return jsonify(report)



# --- the work loop and what it learned --------------------------------------
# /api/work/status is login-scoped because it names which providers work and
# what the agent is reading; the mutating routes are owner-only.

@app.route('/api/work/status', methods=['GET'])
@login_required
def api_work_status():
    """What the background loop is doing, and everything it has produced."""
    from genesis_protocol.background import service

    return jsonify(service.status())


@app.route('/api/work/tick', methods=['POST'])
@login_required
def api_work_tick():
    """Run one work item now. Owner-only: it spends the loop's own budget."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'only the owner may drive the work loop'}), 403
    from genesis_protocol.background import service

    return jsonify(service.tick_once())


@app.route('/api/work/loop', methods=['POST'])
@login_required
def api_work_loop():
    """Start or stop the loop. Owner-only, and a halt still needs an owner."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'only the owner may start or stop the loop'}), 403
    from genesis_protocol.background import service

    action = (request.args.get('action') or (request.get_json(silent=True) or {}).get('action')
              or 'start').strip().lower()
    if action == 'stop':
        return jsonify(service.stop())
    return jsonify(service.ensure_running())


@app.route('/api/knowledge/graph', methods=['GET'])
@login_required
def api_knowledge_graph():
    """Node and edge counts, plus the entities Genesis has seen most."""
    from genesis_protocol.knowledge.graph import get_knowledge_graph

    return jsonify(get_knowledge_graph().stats())


@app.route('/api/knowledge/graph/search', methods=['GET'])
@login_required
def api_knowledge_graph_search():
    """Find an entity, and show what it was seen with."""
    from genesis_protocol.knowledge.graph import get_knowledge_graph

    query = (request.args.get('q') or '').strip()
    if not query:
        return jsonify({'error': 'pass ?q=<entity>'}), 400
    graph = get_knowledge_graph()
    matches = graph.search(query, limit=10)
    centre = matches[0]['name'] if matches else query
    return jsonify({'matches': matches, 'neighbours': graph.neighbors(centre)})



@app.route('/api/projects', methods=['GET'])
@login_required
def api_projects():
    """Projects, their typed tasks, and the evidence each task produced."""
    from genesis_protocol.project.store import get_project_engine

    return jsonify(get_project_engine().stats())


@app.route('/api/projects/advance', methods=['POST'])
@login_required
def api_projects_advance():
    """Run the next open task now. Owner-only: it spends the loop's budget."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'only the owner may advance a project'}), 403
    from genesis_protocol.background.jobs import project_advance

    return jsonify(project_advance())


def _snapshot_secret_ok() -> bool:
    """Shared-secret gate for the snapshot endpoints.

    Degrades like the Telegram gate: no secret configured means allowed, so an
    existing deployment keeps working; with one set, a wrong header is refused.
    """
    expected = (os.environ.get('GLUTEN_SNAPSHOT_SECRET')
                or os.environ.get('TELEGRAM_WEBHOOK_SECRET') or '').strip()
    if not expected:
        return True
    supplied = (request.headers.get('X-Genesis-Secret') or '').strip()
    return bool(supplied) and hmac.compare_digest(supplied, expected)


@app.route('/api/knowledge/graph/export', methods=['GET'])
def api_knowledge_graph_export():
    """The graph as JSON, for the snapshot job. Secret-gated, never mutated."""
    if not _snapshot_secret_ok():
        return jsonify({'error': 'secret required'}), 401
    from genesis_protocol.knowledge.graph import get_knowledge_graph

    payload = get_knowledge_graph().export_data()
    payload['nodes'] = payload['nodes'][:20000]
    payload['edges'] = payload['edges'][:60000]
    return jsonify(payload)


@app.route('/api/knowledge/graph/snapshot', methods=['POST'])
@login_required
def api_knowledge_graph_snapshot():
    """Write the graph to disk now. Owner-only, and it only writes a file."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'only the owner may write a snapshot'}), 403
    from genesis_protocol.knowledge import snapshot
    from genesis_protocol.knowledge.graph import get_knowledge_graph

    return jsonify(snapshot.save_local(get_knowledge_graph()))


@app.route('/api/memory/system', methods=['GET'])
@login_required
def api_memory_system():
    """What the system itself kept (user_id 0), separate from a user's own memory.

    Per-user memory stays scoped to the caller; this is the loop's own record of
    what it read, and it is read-only here.
    """
    from genesis_protocol.agentic.memory import get_agent_memory

    limit = min(int(request.args.get('limit', 50) or 50), 200)
    items = get_agent_memory().list_memories(0)[:limit]
    return jsonify({'count': len(items), 'memories': items})


@app.route('/api/state/export', methods=['GET'])
def api_state_export():
    """Graph + projects + memory as one snapshot. Secret-gated, read-only."""
    if not _snapshot_secret_ok():
        return jsonify({'error': 'secret required'}), 401
    from genesis_protocol.persistence.state_snapshot import export_state

    return jsonify(export_state())


@app.route('/api/state/snapshot', methods=['POST'])
@login_required
def api_state_snapshot():
    """Write graph + projects + memory to disk now. Owner-only."""
    user_id = session['user_id']
    if not _is_owner(user_id):
        return jsonify({'error': 'only the owner may write a snapshot'}), 403
    from genesis_protocol.persistence.state_snapshot import save_local

    return jsonify(save_local())


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug = os.environ.get('FLASK_DEBUG', 'false').lower() == 'true'
    
    # Run startup checks
    run_startup_checks()
    
    print(f"\nStarting server on port {port}...")
    try:
        from genesis_protocol.background import autostart

        result = autostart()
        logger.info("background autonomy: %s", result.get("reason") or "started")
    except Exception as e:
        logger.warning("background autonomy did not start: %s: %s", type(e).__name__, e)
    app.run(host='0.0.0.0', port=port, debug=debug)
