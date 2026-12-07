# Bretoira

![Bretoira](static/brand/bretoira_logo.gif)

*el camino de montaña entre la niebla*

**Bretoira** es una aplicación para corredores de asfalto y de montaña que analiza tus entrenamientos a partir de los archivos `.fit` de tu reloj (Garmin, Polar, Suunto, Coros…), sigue tu carga y tu fatiga a lo largo de las semanas y te propone el entrenamiento de los próximos 7 días según la carrera que estás preparando.

Corre **en tu ordenador**: tus archivos se analizan en local y no se suben a ningún servidor. Solo se conecta a Garmin Connect si tú lo configuras, para bajar tus actividades.

---

## Qué hace

- **Análisis de cada sesión**: mapa, gráficos (FC, potencia, ritmo, cadencia corregida, altitud, tiempo de contacto, oscilación vertical, zancada, eficiencia aeróbica), zonas de pulso y de potencia, curva de potencia, vueltas y todos los datos del archivo en tablas. Incluye una **explicación en lenguaje claro** de la sesión.
- **Historial y carga**: TSS, forma (CTL), fatiga (ATL), frescura (TSB), ACWR, rampa, monotonía y strain, volumen semanal, distribución de intensidad (80/20), Potencia Crítica y su evolución, curva de potencia actual, HRV, desacople aeróbico y deriva del tiempo de contacto.
- **Plan de entrenamiento**: según tu carrera objetivo (maratón, media, 10K, rápida o trail), la fecha, el tiempo que buscas, tus días disponibles y tu estado actual. Bretoira te propone los próximos 7 días, o le pides a una IA un plan de varias semanas y lo importas. Cada sesión viene en tramos con duración, ritmo y potencia, y se envía al **calendario de Garmin a través de intervals.icu**, desde donde llega a tu reloj.
- **Integración con Garmin Connect**: sincronización automática de tus carreras con la **clave API personal** de Garmin (o con tu cuenta), importación desde un enlace o desde el `.zip` exportado, y búsqueda de las actividades que faltan.
- **Prompt para una IA entrenadora**: arma un texto listo para pegar en ChatGPT, Claude, Gemini, etc., con tus datos **anonimizados** (sin nombres, lugares, GPS ni identificadores), para pedir una segunda opinión sin instalar ninguna IA.
- **Exportación** a JSON completo, CSV y JSON compacto para IA.

> Bretoira **no usa inteligencia artificial**: todos los cálculos son modelos de fisiología del deporte (Potencia Crítica de 2 parámetros, modelo de carga de Banister/Coggan, TRIMP, ACWR, monotonía de Foster…). Las cifras son estimaciones útiles para ver tendencias; no reemplazan a un profesional.

---

## Instalación

### Windows (sin saber programar)

1. **Instala Python** (solo la primera vez) desde **https://www.python.org/downloads/**. En la primera pantalla del instalador marca **"Add python.exe to PATH"** y después **"Install Now"**.
2. **Descarga Bretoira**: en GitHub, botón verde **Code → Download ZIP**, y descomprimilo donde quieras (por ejemplo en `C:\Bretoira`). Evita carpetas sincronizadas con OneDrive o Dropbox.
3. Entra a la carpeta y haz **doble clic en `iniciar.bat`**. La primera vez tarda un poco instalando lo necesario; después se abre solo el navegador en **http://127.0.0.1:5000**.
4. **Deja la ventana negra abierta** mientras usas la aplicación. Para cerrarla, cierra esa ventana.

### macOS / Linux

```bash
git clone https://github.com/<tu-usuario>/bretoira.git
cd bretoira
python3 -m pip install -r requirements.txt
python3 app.py
```

y abre **http://127.0.0.1:5000**. En macOS/Linux la clave API de Garmin se guarda codificada pero **no cifrada** (el cifrado usa el sistema de Windows); protege la carpeta `data/`.

---

## Cómo se usa

### Analizar sesiones

- Arrastra uno o **varios** archivos `.fit` (o los `.zip` que baja Garmin Connect, incluida la exportación completa de datos) al recuadro.
- Con **un archivo**, pulsa **"Analizar archivo"** y vas a ver el resumen, la explicación y las pestañas Mapa, Gráfico, Zonas, Curva de Potencia y Tablas. Con **"💾 Guardar en mi historial"** lo sumas a tu registro.
- Con **varios**, pulsa **"Importar N archivos al historial"**: se analizan y se guardan todos en orden de fecha.
- **Cadencia**: muchos relojes la registran contando un solo pie; Bretoira la corrige automáticamente en carrera (ambos pies).

### Conectar con Garmin Connect

Despliega **"Cuenta de Garmin Connect"** debajo del recuadro:

- **Opción 1 — Clave API personal (recomendada).** En Garmin Connect web: **Configuración → Clave de API personal** (https://connect.garmin.com/app/settings/personalApiToken) → **Crear clave** → cópiala (Garmin la muestra una sola vez) y pégala en Bretoira. Desde ese momento, **cada vez que abres Bretoira (y cada hora) se bajan solas las carreras de los últimos 6 meses** que todavía no tengas. La clave **solo permite leer** datos.
- **Opción 2 — Correo y contraseña.** Alternativa a la clave API para **bajar tus actividades**. La contraseña se usa una vez y **no se guarda**: queda un token de sesión en `data/garmin_tokens/`. Usa la librería no oficial `garminconnect`; si Garmin cambia su login, actualízala con `python -m pip install -U garminconnect`.

Además: **"Buscar actividades que faltan"** (últimos 6 meses, o todo el historial con su casilla), **"Sincronizar ahora"**, pegar el **enlace** de una actividad, o arrastrar el `.zip` de **⚙ → Exportar original**.

### Historial, carga y fatiga

En la pestaña **📈 Historial**:

- **Tu configuración**: FTP, FC máxima y FC en reposo. Si no las cargas, se usan las que guarda tu reloj en cada archivo.
- **Estado de carga y fatiga** de hoy, con colores y explicación: forma, fatiga, frescura, ACWR (0,8–1,3 óptimo; >1,5 riesgo), rampa, monotonía y strain.
- Gráficos de evolución: curvas de potencia por mes, Potencia Crítica, eficiencia aeróbica, PMC, ACWR, monotonía, volumen e intensidad semanal, HRV, deriva del tiempo de contacto, FC, potencia, cadencia.
- **Sesiones guardadas**: en cada fila, **Ver** (análisis completo y explicación), **Prompt IA**, **JSON IA** y **Borrar**.
- **🧹 Borrar sesiones duplicadas**: detecta la misma actividad guardada dos veces, aunque venga con otro número de Garmin (misma hora de inicio y distancia), y deja la más completa.

**TSS**: 100 = una hora a tu umbral. Se calcula por potencia (IF = potencia normalizada / FTP) o, si no hay, por pulso.

### Plan de entrenamiento

Todo está en la pestaña **🗓️ Plan de entrenamiento**.

**Tu objetivo.** Arriba eliges tu carrera (tipo, distancia, desnivel si es trail, fecha y tiempo objetivo), **los días que puedes entrenar** y el día de la tirada larga. Es el mismo objetivo para las dos formas de planificar:

- **🗓️ Propuesta de Bretoira · 7 días.** Pulsa **«Guardar y proponer mi semana»**. Bretoira:
  - muestra la carrera como un **dorsal** con la cuenta atrás, la **fase** (base, construcción, específica, puesta a punto o semana de carrera) y si tu **objetivo es realista** con tu nivel actual;
  - propone **cada día** (descanso, rodajes, tirada larga y sesiones de calidad variadas: pirámides, fartlek, series, crucero a umbral, tempo, bloques a ritmo de carrera, cuestas…), ajustando el volumen a tu fatiga;
  - detalla cada sesión en **tramos** con duración o distancia, **ritmo y potencia**, y un esquema de intensidad. **↻ Otra propuesta** cambia la sesión de un día.
- **🤖 Plan hecho con IA.** Para planes de varias semanas:
  1. Elige desde cuándo y cuántas semanas, y añade otras indicaciones si quieres (molestias, terreno, gimnasio…).
  2. Pulsa **«🤖 Generar prompt para la IA»**: junta tu objetivo, tu estado de forma y carga, las últimas 12 semanas, tus sesiones de las 6 semanas anteriores, tu perfil de potencia y una tabla de equivalencias potencia–ritmo sacada de tus sesiones. Pégalo en ChatGPT, Claude, Gemini…; la IA responde con un **JSON en el formato de Bretoira**.
  3. Pega la respuesta completa (o un archivo `.json`) y pulsa **«⬆ Importar plan»**. Bretoira lo muestra por semanas, con esquema, tramos, ritmos y potencias; si la IA solo dio el ritmo (o solo la potencia) calcula el otro con tus datos, y avisa de lo que no haya entendido.

  Consejo: pide planes de 1 a 4 semanas; con más, algunas IA cortan la respuesta. Si pasa, pídele que «continúe el JSON».

Los dos planes se pueden **exportar en JSON** (y volver a importar).

### Enviar las sesiones al calendario de Garmin (con intervals.icu)

Garmin no deja que programas personales escriban en su calendario: solo lo permite a empresas asociadas. Una de ellas es [intervals.icu](https://intervals.icu) (gratis), así que Bretoira la usa de puente:

```
Bretoira  →  intervals.icu  →  Garmin Connect  →  tu reloj
```

**Configuración (una sola vez):**

1. Crea tu cuenta en intervals.icu.
2. En **Settings → Connections**, conecta **Garmin** y activa la subida de **entrenamientos planificados** (planned workouts).
3. En **Settings → Developer Settings**, copia tu **API Key** y tu **Athlete ID** (empieza por «i»).
4. En Bretoira, abre **«📅 Enviar al calendario de Garmin (con intervals.icu)»** en la pestaña del plan, pega los dos datos y pulsa **Conectar**. La clave se comprueba con intervals.icu y se guarda cifrada en `data/`.

**Uso:**

- Elige el **objetivo en el reloj**:
  - **Automático** (por defecto): **frecuencia cardiaca** en calentamiento, rodajes, tirada larga y recuperaciones; **ritmo** en los tramos de calidad (tempo, umbral, series, ritmo de carrera); **potencia** en las cuestas. Sirve para cualquier reloj con GPS y pulso.
  - **Frecuencia cardiaca**: todo por pulso, en % de tu FC máxima; intervals.icu lo pasa a pulsaciones con la FC máxima de tu perfil (revísala en intervals.icu → Settings).
  - **Ritmo**: todo por min/km.
  - **Potencia**: todo por vatios (necesita un reloj con potencia de carrera, como el Fenix 7 o posteriores, o un Stryd).
- Pulsa **📅 Al calendario** en una sesión, o **«Enviar todas las sesiones de este plan»** (de hoy en adelante; se envía el plan que estés viendo: la propuesta de Bretoira o el de la IA).
- La sesión aparece al momento en intervals.icu y en unos minutos en Garmin Connect; en el reloj, en el calendario de ese día cuando sincroniza, con sus tramos, repeticiones y objetivos.
- Si vuelves a enviar un día, se **reemplaza** la sesión que había (no se duplica).

**¿Es legítimo?** Sí: intervals.icu ofrece su API pública para que cada usuario conecte sus propias herramientas con su clave personal, y su conexión con Garmin es oficial y la autorizas tú. Bretoira solo trabaja con tu cuenta y tus datos. Si otra persona usa Bretoira, pone su propia clave.

### Prompt para tu entrenador IA

- **Una sesión**: **🤖 Prompt para IA** al analizar, o **Prompt IA** en su fila del historial.
- **Las sesiones que elijas**: marca las casillas en "Sesiones guardadas" y pulsa **🤖 Prompt con las marcadas**.
- **Tu estado general** y pedido de plan: **🤖 Prompt de mi estado para IA** en el panel de carga.

El prompt lleva **solo datos y métricas** (no las conclusiones de Bretoira) y está **anonimizado**: mantiene las fechas reales, pero no incluye el número de actividad de Garmin, nombres de actividades (que suelen llevar el lugar), coordenadas GPS, altitud absoluta ni datos personales (peso, altura, sexo, edad). Revísalo antes de enviarlo.

---

## Privacidad

- Todo se guarda en la carpeta **`data/`** de tu ordenador: historial (`history.db`), copias de tus `.fit` originales, las claves API de Garmin y de intervals.icu (cifradas con tu usuario de Windows) y el token de sesión de Garmin.
- **`data/` nunca se sube a GitHub** (está en `.gitignore`). Si compartes la carpeta del programa por otro medio, borra antes `data/`.
- Bretoira solo se conecta a internet para hablar con Garmin Connect y con intervals.icu (si los configuras) y para cargar el mapa (OpenStreetMap), las fuentes y las librerías de gráficos.

---

## Solución de problemas

- **"Windows protegió su PC" al abrir `iniciar.bat`**: pulsa "Más información" → "Ejecutar de todas formas".
- **"python no se reconoce como un comando"**: reinstala Python marcando "Add python.exe to PATH" y reinicia el ordenador.
- **El navegador no se abre solo**: entra a `http://127.0.0.1:5000`.
- **El firewall pide permiso**: Bretoira abre un servidor local solo en tu máquina; puedes permitirlo.
- **"disk I/O error" al guardar**: mueve la carpeta fuera de OneDrive/Dropbox/Google Drive.
- **Una sesión no se puede abrir con "Ver"**: falta su archivo original; vuelve a subir su `.fit` (no se duplica).
- **Garmin rechaza la clave API**: puede haber vencido; crea una nueva en Garmin Connect.
- **Garmin rechaza el correo y la contraseña (401) aunque son correctos**: es un fallo conocido de la librería de inicio de sesión con Garmin en algunos equipos. No afecta a los planes: las sesiones se envían al reloj con intervals.icu. Para bajar actividades usa la clave API (Opción 1).

---

## Estructura del proyecto

```
bretoira/
├── iniciar.bat            ← doble clic para arrancar (Windows)
├── app.py                 ← servidor local (Flask) y lectura de archivos .fit
├── analysis.py            ← métricas: potencia, CP, zonas, TSS, carga y fatiga
├── session_tools.py       ← sesiones guardadas: explicación y JSON para IA
├── training_plan.py       ← plan de 7 días y exportación a Garmin
├── ai_prompt.py           ← prompts anonimizados para IA
├── plan_exchange.py       ← formato JSON de los planes (importar / exportar)
├── intervals_client.py    ← envío de sesiones al calendario de intervals.icu
├── garmin_personal_api.py ← API personal oficial de Garmin (clave API)
├── garmin_client.py       ← conexión con correo y contraseña (garminconnect)
├── garmin_sync.py         ← sincronización y búsqueda de actividades
├── db.py                  ← historial local (SQLite)
├── requirements.txt       ← dependencias de Python
├── templates/index.html   ← página
├── static/
│   ├── app.js             ← interfaz
│   ├── style.css          ← estilos
│   └── brand/             ← logo e iconos (+ generar_logo.py)
├── LICENSE                ← GNU AGPL v3
└── data/                  ← TUS datos (se crea solo; no se sube)
```

---

## Autor y licencia

**Copyright (C) 2026 Javier Casas.**

Bretoira es **software libre** bajo la **GNU Affero General Public License v3 (AGPL-3.0)**. El texto oficial completo está en [`LICENSE`](LICENSE) y en el enlace del pie de página de la aplicación (`/licencia`).

En resumen (el texto que vale es el de `LICENSE`):

- Cualquiera puede **usar, estudiar, copiar y modificar** el programa.
- Quien **distribuya** el programa, una versión modificada o un programa que incluya este código, debe hacerlo **con el código fuente completo y bajo esta misma licencia** (copyleft). Esto vale **también si solo lo ofrece como servicio web**.
- Hay que **mantener el aviso de copyright** y la licencia.
- Se permite el uso comercial, pero siempre publicando el código fuente: nadie puede convertirlo en un producto cerrado.
- Se distribuye **sin ninguna garantía**.

### Componentes de terceros

Flask (BSD-3-Clause), fitparse (MIT), garminconnect (MIT), curl_cffi (MIT), requests (Apache-2.0), ua-generator (Apache-2.0), Leaflet (BSD-2-Clause), Chart.js (MIT), fuentes Barlow Condensed e IBM Plex (SIL Open Font License) y mapas de OpenStreetMap (© colaboradores de OpenStreetMap, ODbL). Garmin y Garmin Connect son marcas de Garmin Ltd.; Bretoira no está afiliado a Garmin.
