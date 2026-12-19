# Bretoira

![Bretoira](static/brand/bretoira_logo.gif)

*el camino de montaña entre la niebla*

**Bretoira** es una aplicación para corredores de asfalto y de montaña que analiza tus entrenamientos a partir de los archivos `.fit` de tu reloj (Garmin, Polar, Suunto, Coros…), sigue tu carga y tu fatiga a lo largo de las semanas y te propone el entrenamiento de los próximos 7 días según la carrera que estás preparando.

Corre **en tu ordenador**: tus archivos se analizan en local y no se suben a ningún servidor. Solo se conecta a Garmin Connect o a intervals.icu si tú lo configuras, para bajar tus actividades y enviar tus sesiones.

---

## Qué hace

- **Análisis de cada sesión**: mapa, gráficos (FC, potencia, ritmo, cadencia corregida, altitud, tiempo de contacto, oscilación vertical, zancada, eficiencia aeróbica), 3 zonas de pulso, curva de potencia, vueltas y todos los datos del archivo en tablas. Incluye una **explicación en lenguaje claro** de la sesión.
- **Historial y carga**: TSS, forma (CTL), fatiga (ATL), frescura (TSB), ACWR, rampa, monotonía y strain, volumen semanal, distribución de intensidad (80/20), Potencia Crítica y su evolución, curva de potencia actual, HRV, desacople aeróbico y deriva del tiempo de contacto.
- **Calor (WBGT)**: el estrés térmico real de cada sesión (temperatura, humedad, viento y sol), con su nivel de riesgo y una calculadora para tus carreras.
- **Ritmo umbral**: tres zonas por ritmo con el pulso como techo, prueba de meseta, esfuerzo percibido (RPE) y carga por pulso (TRIMP).
- **Sesiones en cinta**: se reconocen o las marcas tú, y dejan de mezclarse con lo que corres fuera.
- **Entrenamiento cruzado**: elíptica, bici estática y cardio cuentan para tu carga, por ejemplo si estás lesionado, sin mezclarse con lo que corres.
- **Plan de entrenamiento**: según tu carrera objetivo (maratón, media, 10K, rápida o trail), la fecha, el tiempo que buscas, tus días disponibles y tu estado actual. Bretoira te propone los próximos 7 días, o le pides a una IA un plan de varias semanas y lo importas. Cada sesión viene en tramos con duración, ritmo y potencia, y se envía al **calendario de Garmin a través de intervals.icu**, desde donde llega a tu reloj.
- **En el móvil**: app para Android que guarda tus sesiones y funciona sin el ordenador y sin internet. También desde el navegador (Android y iPhone), en el wifi de casa o con Tailscale.
- **Otras marcas**: Apple Watch, Polar, Suunto, COROS, Amazfit, Huawei y Wahoo, a través de intervals.icu.
- **Integración con Garmin Connect**: sincronización automática de tus carreras con la **clave API personal** de Garmin, importación desde un enlace o desde el `.zip` exportado, y búsqueda de las actividades que faltan.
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

### Varios usuarios

Arriba a la derecha está el selector de **Usuario**; con **Gestionar** puedes añadir, renombrar o borrar usuarios. Cada uno tiene **su propio** historial, configuración, objetivo, plan, archivos `.fit` y **sus claves de Garmin y de intervals.icu**; nada se comparte ni se compara entre ellos.

- **A la vez**: cada pestaña trabaja con su usuario (la dirección acaba en `?u=…`), así que puedes tener dos abiertas con personas distintas. La sincronización automática con Garmin recorre a todos los que tengan clave.
- **Tus datos de antes** quedan en el primer usuario («Usuario 1»; cámbiale el nombre con **Renombrar**). Ese no se puede borrar.
- **Borrar un usuario** elimina para siempre sus sesiones, archivos y claves; hay que escribir su nombre para confirmarlo.
- **En el ordenador no hay contraseñas**: los usuarios separan los datos, no los protegen. Cualquiera que use tu sesión de Windows puede abrirlos. Desde el móvil sí hace falta contraseña (siguiente apartado).

### App para Android (sin el ordenador encendido)

La app guarda en el teléfono una copia de todo lo ya analizado: historial, sesiones, gráficos, zonas, curva de potencia, carga y plan. El ordenador sigue descargando y analizando; solo tiene que estar encendido **mientras sincronizas**.

1. En el ordenador, pulsa **📱 Ver en el móvil**, pon una **contraseña** a tu usuario y activa **En el wifi de casa**.
2. Con el teléfono en el mismo wifi, apunta con la cámara al **código QR**. En la página que se abre, pulsa **Descargar la app** e instálala. Android avisa porque no viene de Google Play: hay que permitir al navegador instalar aplicaciones.
3. Vuelve a esa página y pulsa **Abrir en la app**. Escribe tu usuario y tu contraseña y pulsa **Sincronizar**. La primera vez tarda unos minutos; después solo se copian los cambios.

- Es un **visor**: subir archivos, descargar de Garmin y crear o cambiar planes se hace en el ordenador.
- Sin internet, el mapa muestra la ruta pero no el fondo.
- Las sesiones sin archivo `.fit` original aparecen en el historial, pero no se pueden abrir.
- Cada teléfono guarda un solo usuario. **Borrar los datos de este teléfono** está en la pantalla de sincronizar.
- Necesita Android 8 o posterior. La sesión dura 30 días: después la app te pide otra vez la contraseña para sincronizar, pero los datos guardados se siguen viendo.

**Para crear tú la app** (solo si cambias el código): `python android/build.py`. Al principio de ese archivo están las herramientas que necesita. La firma se crea en `data/firma_android/`: guarda una copia, porque sin ella no podrás actualizar una app ya instalada.

### Ver Bretoira en el navegador del móvil (Android y iPhone)

El móvil abre en su navegador el Bretoira de tu ordenador, que tiene que estar **encendido, sin suspender y con Bretoira abierto**. Viene apagado.

1. En el ordenador, pulsa **📱 Ver en el móvil** (arriba a la derecha) y pon una **contraseña** a cada usuario que vaya a entrar.
2. Activa una opción o las dos:
   - **En el wifi de casa**: el móvil tiene que estar en el mismo wifi. La conexión no va cifrada, así que no lo actives en wifis públicos o de otras personas.
   - **También fuera de casa, con Tailscale**: red privada y cifrada. Instala [Tailscale](https://tailscale.com/download) en el ordenador y en el móvil, y entra en los dos con la misma cuenta. El móvil tiene que tener Tailscale conectado.
3. Apunta con la cámara al **código QR** y entra con tu usuario y tu contraseña (la sesión dura 30 días).
4. Para tenerlo como una app: en iPhone (Safari), **Compartir → Añadir a pantalla de inicio**; en Android (Chrome), **⋮ → Añadir a pantalla de inicio**.

**Seguridad:** cada persona ve solo sus datos. Las claves, la marca del reloj, los usuarios y las contraseñas solo se cambian desde el ordenador. Tras 5 intentos fallidos hay que esperar 5 minutos. **«Cerrar sesión en todos los móviles»** sirve si pierdes uno. No abras el puerto 5001 en el router: para entrar desde fuera, usa Tailscale.

**Si el móvil no conecta:** comprueba que está en el mismo wifi (no en el de invitados) o con Tailscale conectado. Si Windows pregunta por el cortafuegos, permite Python en redes privadas; si tu wifi de casa figura en Windows como «Red pública», cámbiala a «Red privada». Si la dirección del ordenador ha cambiado, vuelve a escanear el código.

### Elegir tu reloj (Garmin, Apple Watch, Polar, Suunto, COROS…)

Despliega **«⌚ Mi reloj»** debajo del recuadro y elige la marca. Cada usuario tiene la suya.

| Reloj | De dónde salen las carreras | Sesiones del plan en el reloj |
|---|---|---|
| **Garmin** | Garmin Connect, con su clave API | Sí |
| **Suunto, COROS, Wahoo** | intervals.icu | Sí |
| **Amazfit (Zepp)** | intervals.icu | Solo algunos modelos |
| **Apple Watch** | App del iPhone (p. ej. HealthFit) → intervals.icu | Con una app del iPhone (p. ej. HealthFit o Intervals.icu Companion) |
| **Polar** | intervals.icu | No: Polar no las admite |
| **Huawei** | intervals.icu | Sin confirmar |
| **Otra marca** | intervals.icu, si la admite | Depende de la marca |

**Para las marcas que no son Garmin** (una sola vez):

1. Crea tu cuenta gratuita en [intervals.icu](https://intervals.icu).
2. Haz que tus carreras lleguen allí: en **Settings → Connections** conecta tu marca y activa la descarga de actividades. Con **Apple Watch** no hay conexión directa (Apple Salud no tiene una API web): hace falta una app del iPhone que suba los entrenamientos a intervals.icu.
3. En **Settings → Developer Settings** copia tu **API Key** y tu **Athlete ID**, pégalos en Bretoira y pulsa **Conectar**.

Desde entonces las carreras de los últimos 6 meses se bajan solas al abrir Bretoira y cada hora, igual que con Garmin. Se baja el archivo original; si era `.gpx` o `.tcx`, el `.fit` que genera intervals.icu.

- **Las que llegan desde Strava no se pueden bajar**: Strava no lo permite. Conecta el reloj directamente con intervals.icu.
- Los datos dependen del reloj: puede que falten los umbrales, la HRV o la dinámica de carrera.
- La HRV de cada sesión descarta los latidos mal leídos (más de un 20 % distintos de los de alrededor); si pasan del 5 %, esa sesión no entra en la tendencia. Las sesiones antiguas se corrigen con **«Recalcular carga»**.
- También puedes arrastrar los `.fit` de cualquier marca.

### Conectar con Garmin Connect

Despliega **«⌚ Mi reloj»** debajo del recuadro y elige **Garmin**:

- **Clave API personal.** En Garmin Connect web: **Configuración → Clave de API personal** (https://connect.garmin.com/app/settings/personalApiToken) → **Crear clave** → cópiala (Garmin la muestra una sola vez) y pégala en Bretoira. Desde ese momento, **cada vez que abres Bretoira (y cada hora) se bajan solas las carreras de los últimos 6 meses** que todavía no tengas. La clave **solo permite leer** datos.
- Bretoira **no pide tu correo ni tu contraseña de Garmin**: solo usa la clave API oficial, que es de solo lectura.

Además: **"Buscar actividades que faltan"** (últimos 6 meses, o todo el historial con su casilla), **"Sincronizar ahora"**, pegar el **enlace** de una actividad, o arrastrar el `.zip` de **⚙ → Exportar original**.

### Historial, carga y fatiga

En la pestaña **📈 Historial**:

- **Tu configuración**: FTP, FC máxima, en reposo y de umbral, ritmo umbral y sexo (solo para el TRIMP). Si no las cargas, se usan las que guarda tu reloj en cada archivo.
- **Estado de carga y fatiga** de hoy, con colores y explicación: forma, fatiga, frescura, ACWR (0,8–1,3 óptimo; >1,5 riesgo), rampa, monotonía y strain.
- Gráficos de evolución: curvas de potencia por mes, Potencia Crítica, eficiencia aeróbica, PMC, ACWR, monotonía, volumen e intensidad semanal, HRV, deriva del tiempo de contacto, FC, potencia, cadencia.
- **Sesiones guardadas**: en cada fila, **Ver** (análisis completo y explicación), **Prompt IA**, **JSON IA** y **Borrar**.
- **🧹 Borrar sesiones duplicadas**: detecta la misma actividad guardada dos veces, aunque venga con otro número de Garmin (misma hora de inicio y distancia), y deja la más completa.

**TSS**: 100 = una hora a tu umbral. Se calcula por potencia (IF = potencia normalizada / FTP) o, si no hay, por pulso.

### Ritmo umbral, RPE y TRIMP

De tu **ritmo umbral** (Historial → Tu configuración; si lo dejas vacío, se estima con tu potencia) salen tres zonas y todos los ritmos del plan:

| Zona | Ritmo respecto al umbral | Para qué |
|---|---|---|
| 1 · Muy fácil | 45 s/km más lento, o más | Rodajes, recuperación, tiradas largas |
| 2 · Controlado | Del umbral a 10 s/km más lento | Umbral y ritmo sostenido |
| 3 · Fuerte | 5 s/km más rápido, o más | Series |

Por **pulso** también hay tres zonas, según tu **FC de umbral** (la de Tu configuración o, si no, la del reloj), no según la máxima:

| Zona | % de la FC de umbral |
|---|---|
| Z1 · Rodaje | Hasta el 88 % |
| Transición | 88–92 % |
| Z2 · Controlado | 92–100 % |
| Z3 · Alta intensidad | Más del 100 % |

Si cambias tu FC de umbral, cambian las zonas de todo el historial. Las sesiones guardadas con versiones anteriores se completan con **«Recalcular carga»**.

Al abrir una sesión, la pestaña **Zonas** enseña:

- **El pulso como techo**: cuánto tiempo pasaste en cada zona y cuánto por encima de su pulso.
- **Meseta de pulso**: en tramos constantes de unos 2 km o más, cerca de tu umbral y sin cuestas, compara el pulso de las dos mitades. 0–3 lpm: dentro del umbral. 4–7: algo por encima. 8 o más: claramente por encima.
- **Propuesta de ritmo umbral**, si los datos la apoyan. Con **«Usar este ritmo umbral»** se recalculan las zonas y el plan; Bretoira nunca lo cambia sin preguntar. Si ya habías enviado sesiones a intervals.icu, vuelve a enviarlas.
- **Condicionada por estrés térmico**: con un WBGT de 18 °C o más, la subida del pulso no baja tu umbral.

**RPE (1–10)**: si lo apuntas en un reloj Garmin al terminar, se lee solo; también puedes ponerlo o cambiarlo en la sesión. Para completar las sesiones ya guardadas, pulsa **«Recalcular carga»**.

**TRIMP** (Banister): minutos × FCr × 0,64 × e^(k × FCr), con FCr = (FC media − reposo) / (máxima − reposo) y k = 1,92 en hombres y 1,67 en mujeres. El gráfico **4f** muestra su forma, fatiga y frescura, al lado de las del TSS.

### Entrenamiento cruzado: elíptica, bici estática y cardio

Se bajan solos al sincronizar, igual que las carreras, o los subes como cualquier archivo. Si los grabaste con otro perfil del reloj, abre la sesión y elige el tipo en **«¿Fue entrenamiento cruzado?»**.

| | En una sesión de entrenamiento cruzado |
|---|---|
| Carga (TSS, TRIMP), forma, fatiga y frescura | Cuentan, calculadas por pulso |
| Horas y zonas de pulso de la semana | Cuentan |
| Kilómetros, potencia, eficiencia, técnica, HRV y ritmos del plan | No cuentan |

Se usa tu FC de umbral **de carrera**. En la bici suele ser algo más baja, así que su carga puede quedar un poco corta. Sin datos de pulso no se puede calcular la carga. Que cuente para la carga no significa que puedas entrenar con una lesión: eso debe decidirlo un profesional.

### Sesiones en cinta

Lo que mide un reloj en cinta no se puede comparar sin más con una salida real. Si el reloj grabó la sesión como cinta, Bretoira lo sabe; si la grabó como carrera normal, marca **«Esta sesión fue en cinta»** al abrirla, o la casilla **Cinta** de su fila en el historial. Para deshacerlo, desmárcala: los datos del reloj no se borran nunca. Puedes apuntar también la distancia y la inclinación que marcó la cinta.

| | En una sesión en cinta |
|---|---|
| Tiempo, pulso, HRV | Cuentan igual |
| Carga (TSS) | Cuenta, calculada por pulso |
| Distancia, ritmo, parciales y zancada | Se corrigen con la distancia de la cinta, si la apuntas |
| Desnivel y mapa | No se usan |
| Potencia, Potencia Crítica, eficiencia, técnica | Se ven en la sesión, pero no entran en tendencias, curva de potencia ni récords |
| Ritmos del plan | Salen solo de lo que corres fuera |
| Comparación con sesiones parecidas | Cinta con cinta, calle con calle |

En qué se basa (estudios consultados en PubMed):

- A ritmos submáximos, el consumo de oxígeno es parecido en cinta y fuera; la FC tiende a ser algo más baja en cinta a ritmos lentos y algo más alta a ritmos rápidos, y el rendimiento suele ser peor en cinta. [Miller y otros, 2019](https://doi.org/10.1007/s40279-019-01087-9), metaanálisis de 34 estudios.
- Entre 10,5 y 18 km/h, una cinta al 1 % iguala el coste de correr fuera en llano; por debajo de unos 12 km/h da igual el 0 % que el 1 %. [Jones y Doust, 1996](https://doi.org/10.1080/02640419608727717), solo 9 corredores.
- La técnica es comparable en general, con menos desplazamiento vertical y unos 5 ms más de contacto en cinta, con mucha variación. [Van Hooren y otros, 2020](https://doi.org/10.1007/s40279-019-01237-z), metaanálisis de 33 estudios.
- La potencia de carrera de Garmin coincide poco con los modelos teóricos, dentro y fuera. [Cerezuela-Espejo y otros, 2020](https://doi.org/10.1016/j.physbeh.2020.112972).

Por eso Bretoira no inventa un factor para convertir la potencia o la técnica. El «ritmo equivalente fuera» es un margen orientativo, calculado con la ecuación de carrera del ACSM, y no entra en ninguna estadística.

### Calor: índice WBGT

El **WBGT** (temperatura de globo y bulbo húmedo) mide el estrés térmico real al correr, juntando temperatura, humedad, viento y radiación solar:

**WBGT = 0,7 × T húmeda + 0,2 × T globo + 0,1 × T seca**

| WBGT | Nivel | Ajuste orientativo de ritmo |
|---|---|---|
| < 10 °C | Óptimo / frío | Ninguno |
| 10–15 °C | Bajo | 0–1 % |
| 15–18 °C | Moderado | 1–2 % más lento |
| 18–22 °C | Alto | 2–4 % más lento |
| 22–28 °C | Muy alto | 4–8 % más lento |
| > 28 °C | Extremo | Cambiar de día u hora, acortar o entrenar en interior |

- **Cómo se activa**: Historial → **7. Calor** → **«Activar el WBGT de mis sesiones»**. Está apagado por defecto, y cada usuario decide el suyo, porque hay que pedir el tiempo a [Open-Meteo](https://open-meteo.com/) (datos con licencia [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). Se envían la fecha, el punto de salida redondeado a unos 10 km y la altitud redondeada.
- **Dónde se ve**: en el resumen y la explicación de cada sesión, en la tabla y el gráfico del historial, y en los datos para la IA. La **calculadora** sirve para una carrera futura y no usa internet.
- **Cuánto frena**: en 1258 carreras de élite, el mejor rendimiento se dio entre 7,5 y 15 °C de WBGT; fuera de ahí se perdió un 0,3–0,4 % por grado ([Mantzios y otros, 2022](https://doi.org/10.1249/MSS.0000000000002769)). Los corredores más lentos pierden más ([Ely y otros, 2007](https://doi.org/10.1249/mss.0b013e31802d3aba)). Estudios consultados en PubMed.
- **Límites**: la temperatura de globo y la húmeda se estiman con el modelo de [Liljegren y otros, 2008](https://doi.org/10.1080/15459620802310770), con el tiempo de la zona, no el de tu calle. Las sesiones en cinta o sin GPS no llevan WBGT. Es una orientación, no un aviso médico.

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

### Enviar las sesiones al calendario del reloj (con intervals.icu)

Garmin no deja que programas personales escriban en su calendario: solo lo permite a empresas asociadas. Una de ellas es [intervals.icu](https://intervals.icu) (gratis), así que Bretoira la usa de puente:

```
Bretoira  →  intervals.icu  →  Garmin Connect  →  tu reloj
```

**Configuración (una sola vez):**

1. Crea tu cuenta en intervals.icu.
2. En **Settings → Connections**, conecta **Garmin** (o tu marca, si lo admite: mira la tabla de [Elegir tu reloj](#elegir-tu-reloj-garmin-apple-watch-polar-suunto-coros)) y activa la subida de **entrenamientos planificados** (planned workouts).
3. En **Settings → Developer Settings**, copia tu **API Key**.
4. En Bretoira, abre **«📅 Enviar al calendario del reloj (con intervals.icu)»** en la pestaña del plan, pégala y pulsa **Conectar**. El Athlete ID puede quedar vacío: solo hace falta si eres entrenador y la clave es de otra cuenta. La clave se comprueba con intervals.icu y se guarda cifrada en `data/`.

**Con varios usuarios**, cada uno conecta **su** cuenta con su propia clave: elige antes su nombre arriba, en «Usuario». Las sesiones van al calendario del dueño de la clave. Si dos usuarios usan la misma cuenta, Bretoira avisa y pone el nombre de cada uno delante, para que no se pisen.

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

- Todo se guarda en la carpeta **`data/`** de tu ordenador: historial (`history.db`), copias de tus `.fit` originales, las claves API de Garmin y de intervals.icu (cifradas con tu usuario de Windows).
- Si hay varios usuarios, los datos de los demás están en `data/usuarios/`, cada uno en su carpeta, y la lista de nombres en `data/usuarios.json`.
- La app de Android guarda la copia en su carpeta privada, sin claves de Garmin ni de intervals.icu, y fuera de las copias de seguridad de Google. Solo se conecta a direcciones de red local o Tailscale y, para el fondo del mapa, a OpenStreetMap.
- Las contraseñas para entrar desde el móvil están en `data/acceso.json`, solo como resumen (scrypt): no se pueden leer.
- **`data/` nunca se sube a GitHub** (está en `.gitignore`). Si compartes la carpeta del programa por otro medio, borra antes `data/`.
- Bretoira solo se conecta a internet para hablar con Garmin Connect y con intervals.icu (si los configuras), con Open-Meteo (solo si activas el WBGT: fecha, salida redondeada a unos 10 km y altitud redondeada; sus registros se borran a los 90 días) y para cargar el fondo del mapa (OpenStreetMap). Las fuentes y las librerías de gráficos van incluidas en el programa.

---

## Solución de problemas

- **"Windows protegió su PC" al abrir `iniciar.bat`**: pulsa "Más información" → "Ejecutar de todas formas".
- **"python no se reconoce como un comando"**: reinstala Python marcando "Add python.exe to PATH" y reinicia el ordenador.
- **El navegador no se abre solo**: entra a `http://127.0.0.1:5000`.
- **El firewall pide permiso**: pasa al activar «Ver en el móvil»; permite solo las redes privadas.
- **"disk I/O error" al guardar**: mueve la carpeta fuera de OneDrive/Dropbox/Google Drive.
- **Una sesión no se puede abrir con "Ver"**: falta su archivo original; vuelve a subir su `.fit` (no se duplica).
- **Garmin rechaza la clave API**: puede haber vencido; crea una nueva en Garmin Connect.

---

## Estructura del proyecto

```
bretoira/
├── iniciar.bat            ← doble clic para arrancar (Windows)
├── app.py                 ← servidor local (Flask) y lectura de archivos .fit
├── analysis.py            ← métricas: potencia, CP, zonas, TSS, carga y fatiga
├── session_tools.py       ← sesiones guardadas: explicación y JSON para IA
├── climate.py             ← calor: índice WBGT y tiempo de cada sesión
├── threshold.py           ← ritmo umbral: 3 zonas, meseta de pulso y RPE
├── cross_training.py      ← elíptica, bici estática y cardio
├── treadmill.py           ← sesiones en cinta: marca y ajustes
├── training_plan.py       ← plan de 7 días y exportación a Garmin
├── ai_prompt.py           ← prompts anonimizados para IA
├── users.py               ← varios usuarios independientes
├── plan_exchange.py       ← formato JSON de los planes (importar / exportar)
├── snapshot.py            ← copia de los datos para la app de Android
├── android/               ← app de Android (código, build.py y bretoira.apk)
├── mobile.py              ← acceso desde el móvil (contraseñas, sesiones, QR)
├── watches.py             ← marcas de reloj y cómo se conecta cada una
├── intervals_client.py    ← intervals.icu: baja carreras y envía sesiones al calendario
├── garmin_personal_api.py ← API personal oficial de Garmin (clave API)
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

Flask (BSD-3-Clause), fitparse (MIT), requests (Apache-2.0), segno (BSD-3-Clause), Leaflet (BSD-2-Clause), Chart.js (MIT), fuentes Barlow Condensed e IBM Plex (SIL Open Font License) y mapas de OpenStreetMap (© colaboradores de OpenStreetMap, ODbL). Garmin y Garmin Connect son marcas de Garmin Ltd.; Bretoira no está afiliado a Garmin.
