@echo off
REM Bretoira — análisis y plan de entrenamientos de carrera y trail
REM Copyright (C) 2026 Javier Casas
REM
REM Este programa es software libre: puede redistribuirlo y/o modificarlo bajo
REM los términos de la Licencia Pública General Affero de GNU (GNU AGPL),
REM versión 3, publicada por la Free Software Foundation.
REM
REM Si modifica este programa o lo usa en otro, el resultado también debe
REM publicarse con su código fuente bajo esta misma licencia (incluso si solo
REM se ofrece a otros como servicio web).
REM
REM Se distribuye SIN NINGUNA GARANTÍA. Vea el archivo LICENSE para el texto
REM completo de la licencia (en inglés, versión oficial).
REM
REM SPDX-License-Identifier: AGPL-3.0-only
setlocal
cd /d "%~dp0"
title Bretoira

echo ============================================
echo   Bretoira
echo ============================================
echo.

REM --- Paso 1: comprobar que Python este instalado ---
where python >nul 2>nul
if errorlevel 1 (
    echo [X] No se encontro Python instalado en esta computadora.
    echo.
    echo     Instalalo desde: https://www.python.org/downloads/
    echo     IMPORTANTE: durante la instalacion, marca la casilla
    echo     "Add python.exe to PATH" antes de darle a "Install Now".
    echo.
    echo     Despues de instalarlo, volve a hacer doble clic en este archivo.
    echo.
    pause
    exit /b 1
)

echo [OK] Python encontrado.
echo.

REM --- Paso 2: instalar dependencias (solo tarda la primera vez) ---
echo Instalando/actualizando componentes necesarios, un momento...
python -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo.
    echo [X] Hubo un problema instalando los componentes necesarios.
    echo     Revisa que tengas conexion a internet e intenta de nuevo.
    pause
    exit /b 1
)

echo [OK] Todo listo.
echo.
echo Iniciando la aplicacion... se va a abrir tu navegador automaticamente.
echo NO CIERRES esta ventana negra mientras uses Bretoira de FIT.
echo Para salir, cerra esta ventana o presiona Ctrl+C.
echo.

python app.py

pause
