# Bretoira — análisis y plan de entrenamientos de carrera y trail
# Copyright (C) 2026 Javier Casas
#
# Este programa es software libre: puede redistribuirlo y/o modificarlo bajo
# los términos de la Licencia Pública General Affero de GNU (GNU AGPL),
# versión 3, publicada por la Free Software Foundation.
#
# Si modifica este programa o lo usa en otro, el resultado también debe
# publicarse con su código fuente bajo esta misma licencia (incluso si solo
# se ofrece a otros como servicio web).
#
# Se distribuye SIN NINGUNA GARANTÍA. Vea el archivo LICENSE para el texto
# completo de la licencia (en inglés, versión oficial).
#
# SPDX-License-Identifier: AGPL-3.0-only

"""
mobile.py — ver Bretoira desde el móvil (wifi de casa o Tailscale).

El programa de siempre sigue en 127.0.0.1:5000, solo para este ordenador. Si
se activa el acceso desde el móvil, se abre ADEMÁS el puerto 5001 para otros
dispositivos. Lo que entra por ahí se marca como remoto y:

  - hay que iniciar sesión con el nombre y la contraseña de un usuario;
  - solo se ven los datos de ese usuario;
  - solo valen las funciones de una lista (app.REMOTE_ENDPOINTS): claves,
    usuarios y este mismo acceso se gestionan únicamente en el ordenador.

Hay dos interruptores: «wifi» (direcciones de la red local) y «tailscale»
(red privada cifrada, también fuera de casa). Los dos empiezan apagados.

En data/acceso.json se guardan los interruptores, las contraseñas (solo su
resumen scrypt, nunca el texto) y las sesiones abiertas (también resumidas).
"""

import hashlib
import ipaddress
import json
import secrets
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.serving import WSGIRequestHandler, make_server

import users

PORT = 5001
BIND = "0.0.0.0"
MIN_PASSWORD = 8
MAX_PASSWORD = 200
SESSION_S = 30 * 86400
MAX_FAILS = 5
LOCK_S = 5 * 60
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
# Sin "ip_address.is_private", que incluye rangos que no son de una red de casa.
HOME_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")]

_lock = threading.RLock()
_server = None
_server_error = None
_fails = {}  # quién -> (fallos, hora del último)
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


class MobileError(Exception):
    """Error con un mensaje listo para mostrar al usuario."""


# ---------------------------------------------------------------------------
# Datos guardados
# ---------------------------------------------------------------------------

def _load():
    path = users.ROOT / "acceso.json"
    conf = {}
    if path.exists():
        try:
            conf = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            conf = {}  # dañado: todo apagado y sin contraseñas, que es lo seguro
    return {"wifi": False, "tailscale": False, "passwords": {}, "sessions": {}, **conf}


def _save(conf):
    users.ROOT.mkdir(parents=True, exist_ok=True)
    path = users.ROOT / "acceso.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(conf, indent=1), encoding="utf-8")
    tmp.replace(path)


def enabled():
    conf = _load()
    return conf["wifi"] or conf["tailscale"]


def has_password(user_id):
    return user_id in _load()["passwords"]


def set_password(user_id, password):
    """Cambia la contraseña y cierra las sesiones abiertas de ese usuario."""
    password = str(password or "")
    if users.get(user_id) is None:
        raise MobileError("Ese usuario ya no existe.")
    if len(password) < MIN_PASSWORD:
        raise MobileError(f"La contraseña debe tener al menos {MIN_PASSWORD} caracteres.")
    if len(password) > MAX_PASSWORD:
        raise MobileError("La contraseña es demasiado larga.")
    hashed = generate_password_hash(password)
    with _lock:
        conf = _load()
        conf["passwords"][user_id] = hashed
        conf["sessions"] = {k: s for k, s in conf["sessions"].items() if s["user"] != user_id}
        _save(conf)


def forget_user(user_id):
    """Quita la contraseña y las sesiones de un usuario."""
    with _lock:
        conf = _load()
        conf["passwords"].pop(user_id, None)
        conf["sessions"] = {k: s for k, s in conf["sessions"].items() if s["user"] != user_id}
        _save(conf)


def close_all_sessions():
    with _lock:
        _save({**_load(), "sessions": {}})


# ---------------------------------------------------------------------------
# Inicio de sesión
# ---------------------------------------------------------------------------

def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def login(name, password, address):
    """Devuelve el token de una sesión nueva. Tras MAX_FAILS fallos seguidos
    (por dispositivo o por nombre) hay que esperar."""
    name = str(name or "").strip().casefold()[:users.MAX_NAME]
    password = str(password or "")[:MAX_PASSWORD]
    keys = (f"ip:{address}", f"name:{name}")
    now = time.time()
    with _lock:
        for k in [k for k, (_, last) in _fails.items() if now - last > LOCK_S]:
            del _fails[k]
        if any(_fails.get(k, (0, 0))[0] >= MAX_FAILS for k in keys):
            raise MobileError("Demasiados intentos. Espera 5 minutos.")
        # se cuenta ANTES de comprobar: así no sirve probar muchas a la vez
        for k in keys:
            _fails[k] = (_fails.get(k, (0, 0))[0] + 1, now)
        user = next((u for u in users.list_users() if u["name"].casefold() == name), None)
        stored = _load()["passwords"].get(user["id"]) if user else None
    # se comprueba siempre algo, para que el tiempo no delate qué nombres existen
    if not check_password_hash(stored or _DUMMY_HASH, password) or stored is None:
        raise MobileError("El usuario o la contraseña no son correctos.")
    token = secrets.token_urlsafe(32)
    with _lock:
        for k in keys:
            _fails.pop(k, None)
        conf = _load()
        if conf["passwords"].get(user["id"]) != stored:
            raise MobileError("El usuario o la contraseña no son correctos.")  # cambió entretanto
        conf["sessions"] = {k: s for k, s in conf["sessions"].items() if s["expires"] > now}
        conf["sessions"][_digest(token)] = {"user": user["id"], "expires": now + SESSION_S}
        _save(conf)
    return token


def session_user(token):
    """Id del usuario de una sesión abierta, o None."""
    if not token:
        return None
    with _lock:
        s = _load()["sessions"].get(_digest(token))
    if not s or s["expires"] < time.time() or users.get(s["user"]) is None:
        return None
    return s["user"]


def logout(token):
    with _lock:
        conf = _load()
        if conf["sessions"].pop(_digest(token or ""), None):
            _save(conf)


# ---------------------------------------------------------------------------
# Direcciones
# ---------------------------------------------------------------------------

def address_allowed(address):
    """¿Puede entrar este dispositivo, según los interruptores?"""
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    conf = _load()
    if ip in TAILSCALE_NET:
        return conf["tailscale"]
    if ip.is_loopback or any(ip in net for net in HOME_NETS):
        return conf["wifi"]
    return False


def _home_ip():
    """Dirección de este ordenador en el wifi de casa, o None."""
    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # no envía nada: solo pregunta por dónde saldría
            found.append(s.getsockname()[0])
        except OSError:
            pass
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    return next((ip for ip in found if any(ipaddress.ip_address(ip) in net for net in HOME_NETS[:3])), None)


def _tailscale():
    """{"installed", "ip"}: la dirección de este ordenador en Tailscale."""
    exe = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    if not Path(exe).exists():
        return {"installed": False, "ip": None}
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        st = json.loads(out)
        ips = (st.get("Self") or {}).get("TailscaleIPs") or [] if st.get("BackendState") == "Running" else []
    except (OSError, ValueError, subprocess.SubprocessError):
        ips = []
    return {"installed": True, "ip": next((ip for ip in ips if ipaddress.ip_address(ip) in TAILSCALE_NET), None)}


def _qr(url):
    try:
        import segno
    except ImportError:
        return None  # sin la librería se muestra solo la dirección
    return segno.make(url, error="m").svg_data_uri(scale=5, border=3, dark="#000", light="#fff")


def status():
    conf = _load()
    ts = _tailscale()

    def link(ip):
        url = f"http://{ip}:{PORT}/"
        return {"url": url, "qr": _qr(url)}

    home = _home_ip()
    return {
        "wifi": {"on": conf["wifi"], **(link(home) if home and conf["wifi"] else {})},
        "tailscale": {"on": conf["tailscale"], "installed": ts["installed"], "connected": bool(ts["ip"]),
                      **(link(ts["ip"]) if ts["ip"] and conf["tailscale"] else {})},
        "running": _server is not None,
        "error": _server_error,
        "users": [{**u, "password": u["id"] in conf["passwords"]} for u in users.list_users()],
        "sessions": sum(1 for s in conf["sessions"].values() if s["expires"] > time.time()),
        "min_password": MIN_PASSWORD,
    }


# ---------------------------------------------------------------------------
# Servidor del puerto 5001
# ---------------------------------------------------------------------------

class _Handler(WSGIRequestHandler):
    timeout = 60  # una conexión que no envía nada no se queda para siempre

    def log_request(self, *args):
        pass


def is_remote(environ):
    return bool(environ.get("bretoira.remote"))


def apply(app):
    """Arranca o para el puerto de los móviles según los interruptores."""
    global _server, _server_error
    with _lock:
        conf = _load()
        wanted = conf["wifi"] or conf["tailscale"]
        if wanted and _server is None:
            def remote_app(environ, start_response):
                environ["bretoira.remote"] = True
                return app(environ, start_response)
            try:
                # en Windows dos programas pueden abrir el mismo puerto sin aviso
                with socket.socket() as probe:
                    probe.settimeout(1)
                    if probe.connect_ex(("127.0.0.1", PORT)) == 0:
                        raise OSError("puerto ocupado")
                _server = make_server(BIND, PORT, remote_app, threaded=True, request_handler=_Handler)
            except (OSError, SystemExit):
                _server_error = (f"No se pudo abrir el puerto {PORT}: lo está usando otro programa "
                                 "(¿tienes otro Bretoira abierto?).")
                return
            _server_error = None
            threading.Thread(target=_server.serve_forever, daemon=True, name="bretoira-movil").start()
        elif not wanted:
            _server_error = None
            if _server is not None:
                _server.shutdown()
                _server.server_close()
                _server = None


def switch(app, which, on):
    """Enciende o apaga «wifi» o «tailscale»."""
    if which not in ("wifi", "tailscale") or not isinstance(on, bool):
        raise MobileError("Opción no válida.")
    with _lock:
        conf = _load()
        if on and not conf["passwords"]:
            raise MobileError("Primero pon una contraseña al menos a un usuario.")
        conf[which] = on
        _save(conf)
        apply(app)
    if on and _server_error:
        raise MobileError(_server_error)
