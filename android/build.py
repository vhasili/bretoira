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
build.py — crea android/bretoira.apk con las herramientas oficiales de Android,
sin Gradle ni librerías externas.

    python android/build.py

Necesita un JDK 17 y el SDK de Android (platforms;android-35 y
build-tools;35.0.1) en ~/android-tools, o en JAVA_HOME y ANDROID_HOME.

La app lleva dentro la misma página que el ordenador (templates/index.html y
static/). La firma se guarda en data/firma_android/, que nunca se sube a
GitHub: haz una copia, porque sin ella no se puede actualizar una app ya
instalada (habría que desinstalarla antes).
"""

import os
import re
import secrets
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

VERSION_CODE = 1  # súbelo en cada versión nueva
VERSION_NAME = "1.0"
PLATFORM = "android-35"
BUILD_TOOLS = "35.0.1"
MIN_SDK, TARGET_SDK = 26, 34

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TOOLS = Path.home() / "android-tools"
OUT = HERE / "build"
EXE = ".exe" if os.name == "nt" else ""
BAT = ".bat" if os.name == "nt" else ""

java_home = TOOLS / "jdk" if (TOOLS / "jdk").exists() else Path(os.environ.get("JAVA_HOME", ""))
sdk = TOOLS / "sdk" if (TOOLS / "sdk").exists() else Path(os.environ.get("ANDROID_HOME", ""))
bt = sdk / "build-tools" / BUILD_TOOLS
android_jar = sdk / "platforms" / PLATFORM / "android.jar"
ENV = {**os.environ, "JAVA_HOME": str(java_home),
       "PATH": str(java_home / "bin") + os.pathsep + os.environ["PATH"]}


def run(*args):
    subprocess.run([str(a) for a in args], check=True, env=ENV)


def web_assets(dest):
    """La página del ordenador, en modo visor, y sus archivos."""
    import jinja2
    shutil.copytree(ROOT / "static", dest / "static",
                    ignore=shutil.ignore_patterns("*.py", "*.webmanifest", "__pycache__"))
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(ROOT / "templates"), autoescape=True)
    env.globals["url_for"] = lambda endpoint, filename=None: f"/static/{filename}" if endpoint == "static" else "#"
    user = {"id": "@@USER_ID@@", "name": "@@USER_NAME@@"}
    html = env.get_template("index.html").render(
        user=user, users=[user], remote=True, viewer=True, synced="@@SYNCED@@")
    html = re.sub(r'<link rel="manifest"[^>]*>\n', "", html)
    (dest / "index.html").write_text(html, encoding="utf-8")
    shutil.copy(HERE / "web" / "sync.html", dest)
    shutil.copy(HERE / "web" / "sync.js", dest / "static")
    shutil.copy(ROOT / "LICENSE", dest / "LICENSE")


def signing_key():
    folder = ROOT / "data" / "firma_android"
    store, pw = folder / "bretoira.keystore", folder / "clave.txt"
    if not store.exists():
        folder.mkdir(parents=True, exist_ok=True)
        pw.write_text(secrets.token_urlsafe(24), encoding="ascii")
        run(java_home / "bin" / f"keytool{EXE}", "-genkeypair", "-keystore", store, "-storetype", "PKCS12",
            "-storepass:file", pw, "-alias", "bretoira", "-keyalg", "RSA", "-keysize", "3072",
            "-validity", "10000", "-dname", "CN=Bretoira")
    return store, pw


def main():
    if not android_jar.exists() or not bt.exists():
        sys.exit("Faltan las herramientas de Android (ver el principio de este archivo).")
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "classes").mkdir(parents=True)
    assets = OUT / "assets"
    web_assets(assets / "web")

    run(bt / f"aapt2{EXE}", "compile", "--dir", HERE / "res", "-o", OUT / "res.zip")
    run(bt / f"aapt2{EXE}", "link", "-o", OUT / "base.apk", "-I", android_jar,
        "--manifest", HERE / "AndroidManifest.xml", "-A", assets,
        "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
        "--version-code", VERSION_CODE, "--version-name", VERSION_NAME, OUT / "res.zip")
    run(java_home / "bin" / f"javac{EXE}", "-encoding", "UTF-8", "-source", "8", "-target", "8", "-Xlint:-options",
        "-bootclasspath", android_jar, "-d", OUT / "classes", *sorted((HERE / "src").rglob("*.java")))
    run(bt / f"d8{BAT}", "--release", "--min-api", MIN_SDK, "--lib", android_jar, "--output", OUT,
        *sorted((OUT / "classes").rglob("*.class")))
    with zipfile.ZipFile(OUT / "base.apk") as base, zipfile.ZipFile(OUT / "full.apk", "w") as full:
        for item in base.infolist():  # resources.arsc tiene que ir sin comprimir: se respeta cada archivo
            full.writestr(item.filename, base.read(item), item.compress_type)
        full.write(OUT / "classes.dex", "classes.dex", zipfile.ZIP_DEFLATED)
    run(bt / f"zipalign{EXE}", "-f", "4", OUT / "full.apk", OUT / "aligned.apk")
    store, pw = signing_key()
    final = HERE / "bretoira.apk"
    run(bt / f"apksigner{BAT}", "sign", "--ks", store, "--ks-pass", f"file:{pw}", "--ks-key-alias", "bretoira",
        "--v4-signing-enabled", "false", "--out", final, OUT / "aligned.apk")
    run(bt / f"apksigner{BAT}", "verify", final)
    shutil.rmtree(OUT, ignore_errors=True)
    print(f"Listo: {final} ({final.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
