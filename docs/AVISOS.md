# Avisos con la app cerrada

La vigilancia de stops y alertas, el correo y el resumen diario.

## Alertas que avisan con la app cerrada

Las alertas de precio existían desde la fase 5, pero se evaluaban **dentro del
handler de `GET /api/portfolio/alerts`**: la comparación ocurría al pintar la
pestaña. Es decir, una alerta solo saltaba cuando ya estabas mirando — y si
estás mirando, no necesitas la alerta. El caso que importa es el contrario: el
precio cruza el umbral un martes por la mañana y te enteras el jueves.

### Un comando del sistema, no un demonio fingido

La evaluación se sacó a `app/analysis/alertas.py`, sin HTTP, para que la llamen
igual el endpoint y **`scripts/revisar_alertas.py`**, que es el comando que
programa `./start.sh vigilancia instalar`.

No hay hilo planificador dentro del servidor a propósito. Esta es una app local
que arrancas cuando la usas: un planificador dentro de un proceso que puede
estar apagado no vigila nada **y además mentiría**, porque la pestaña diría
«vigilando» con el servidor parado. El calendario es trabajo del sistema
operativo, que para eso está siempre encendido.

```bash
./start.sh vigilancia instalar   # y ya está: cada 15 minutos, a todas horas
```

En macOS escribe un LaunchAgent (`~/Library/LaunchAgents/local.stock-insights.vigilancia.plist`,
cada 900 s, con el python del `.venv` y el log en `~/Library/Logs/stock-insights-vigilancia.log`)
y lo carga con `launchctl`: `launchd` es más fiable que `cron` para tareas de usuario, y
ejecuta la pasada pendiente al despertar el Mac. En Linux no instala nada: imprime la línea
de cron exacta. `estado` dice si está programada, cuándo fue la última pasada y si el
correo está configurado; `probar` manda un correo y una notificación de prueba y dice si
salieron; `quitar` la descarga y borra el LaunchAgent. Si el repo está en Documentos,
Escritorio o Descargas, macOS puede no dejar a `launchd` leerlo («Operation not
permitted» en el log): muévelo a otra carpeta o da «Acceso total al disco» a ese python.

Con `--solo-cache` no gasta ni una llamada a la API (usa lo ya guardado, que puede estar
viejo y lo dice); sin esa opción, cada pasada en sesión gasta **una cotización por símbolo
con alerta activa y otra por posición abierta** (la caché de 60 s las comparte) — ocho
símbolos cada quince minutos son ~220 llamadas al día, que caben de sobra en el tier
gratuito de Finnhub.

### Un horario en ET, a prueba del cambio de hora

El comando se programa a todas horas y **decide solo** qué toca (`app/avisos.py`,
`horario`), con la hora de Nueva York (`zoneinfo`, `ZONA_MERCADO`):

| Cuándo (ET) | Qué hace |
|---|---|
| Lunes a viernes, 9:30–16:20 | Revisión completa: alertas y stops, y avisa de lo nuevo. Los 20 minutos tras el cierre captan el precio de las 16:00. |
| Laborable, desde las 16:10 | Además, el resumen del día, una vez (ver abajo). |
| Resto (noches, fines de semana) | No descarga nada. Deja la marca y avisa de las alertas que saltaron con la app abierta, que ya están apuntadas. Si el resumen del día sigue pendiente (el Mac despertó a las 19:00), repasa los stops para él: es lo único que descarga. |

`--siempre` fuerza la revisión completa a cualquier hora. El cron de antes
(`*/15 13-21 * * 1-5`) iba en la hora de la máquina y había que ajustarlo a mano: en un
Mac con la hora de Madrid, por ejemplo, 13-21 son las 7:00-15:45 de Nueva York, y se
perdía el cierre; y los dos países no cambian la hora el mismo día. Con la hora de Nueva York, el lunes
después del cambio las 20:12 UTC son las 15:12 y no tienen resumen, y el viernes anterior
eran las 16:12 y sí: hay test para los dos lados del cambio. No conoce los festivos: uno
se revisa como un día más (con los precios del último cierre, y su fecha) y también tiene
resumen.

### Por correo: los stops, las alertas y un resumen al día

Victor decidió el canal (correo, que llega al teléfono; la notificación del escritorio
se mantiene) y qué avisar (stops y alertas de precio; no las ventas del motor ni las
tesis). `app/correo.py` manda con `smtplib` y STARTTLS en el 587 (SSL si el puerto es el
465), con la configuración de `.env`: `CORREO_PARA`, `CORREO_SMTP_SERVIDOR`,
`CORREO_SMTP_PUERTO` (587 por defecto), `CORREO_SMTP_USUARIO`, `CORREO_SMTP_CONTRASENA`
(una contraseña de aplicación) y `CORREO_DE` (opcional). Igual que la notificación,
**nunca lanza**: devuelve `{enviado, motivo}`, y sin configurar dice «correo sin
configurar: falta …» con las variables que faltan. La contraseña no aparece en la salida,
el registro, el motivo de un fallo ni la marca (y un correo no lleva nunca la clave de un
proveedor: se tacha), con test. `notify.avisar` es la única puerta a los dos canales.

- **Stops.** El estado de cada posición abierta es el del repaso de Inicio y Mi cartera
  (`contexto_cartera.repaso_con_la_lista_guardada`, que vivía en el router de la cartera
  y se movió sin cambiar nada): **no hay otra regla de stop**, y un test comprueba que la
  pasada y la pestaña dicen lo mismo que `/api/portfolio` para el mismo libro. Avisa
  cuando una posición **entra** en `perforado`, una vez, con el símbolo, el precio con su
  fuente y su hora en ET, el stop y «tu regla dice vender»; se rearma si vuelve por encima
  o si cambias el stop. Un stop sin fijar se recalcula, y moverse solo no repite el aviso: la
  vigilancia baja su histórico (cada 6 h como mucho) y, sin él, dice «sin comprobar» en vez de
  volver a uno peor medido. Si no se pudo comprobar si la acción se ha desdoblado desde la
  última apertura, un perforado avisa y lo dice, y un «por encima» sale sin comprobar; con las
  alertas, igual. `sin_comprobar` avisa tras 3 revisiones seguidas, y no otra vez
  hasta pasadas 24 h — el mismo criterio que las alertas atascadas —; con el repaso
  caído, cada posición cuenta como sin comprobar. Lo ya avisado vive en la base
  (`avisos_enviados`, migración 0010) y se guarda **antes** de avisar.
- **Alertas de precio.** Las que saltan, también por correo, con su cotización (fuente y
  hora); las atascadas, igual que antes.
- **Resumen del día.** La primera pasada desde las 16:10 ET de un día laborable manda UN
  correo: cada posición (estado del stop, precio y su fecha, distancia al stop y valor),
  las alertas que saltaron ese día y una sección «Lo que falló o no se pudo comprobar»
  que nunca se omite (pasadas que fallaron, avisos que no salieron, lo que no se pudo
  mirar, o un día sin ninguna revisión completa). Sin posiciones ni alertas, uno corto
  que lo dice. Si el correo no sale (el Mac despierta sin red), se reintenta en las
  pasadas siguientes hasta 3 veces ese día. Sin correo configurado no hay resumen.

**El resumen no da por vigilada una alerta que nadie miró.** Con el portátil cerrado desde
las 9:45 y la alerta de MSFT en 500, el correo decía «Ninguna» y «Nada: todo se pudo
comprobar» de las seis horas siguientes. Ahora dice de cada alerta los ratos de la sesión
(9:30–16:00 ET, desde que se creó o se rearmó) en que la vigilancia no pudo mirarla durante
más de 50 minutos —tres pasadas perdidas y cinco minutos de margen, `avisos.HUECO_MAXIMO`— o
desde qué hora no la mira. Despertar a las 16:12 no lo arregla: enseña cómo cerró, no si la
cruzó y volvió atrás. Sale del registro de las pasadas del día (`avisos_enviados`, tipo
`dia`, `detalle.alertas`), no de la última evaluación de la alerta, que también la escribe
abrir la app. Mientras haya alguna no se escribe «Ninguna» ni «Nada: todo se pudo comprobar»,
y el asunto separa «N alertas sin comprobar» (no se sabe cómo acabaron) de «N alertas sin
vigilar parte del día». Las que ya saltaron otro día se cuentan aparte: no vigilan nada. Como
no conoce los festivos ni las medias sesiones, un portátil cerrado la tarde de un cierre
adelantado también sale.

**Ni un stop** (decisión de Victor, 25 dic). Con el portátil cerrado de 9:45 a 16:12, KO salía
«por encima del stop» con el precio del cierre y sin una palabra de las seis horas; con él
abierto, una caída a mediodía habría mandado «tu regla dice vender». Las posiciones que acaban
por encima, pero con un rato sin mirar, llevan «sin vigilar parte del día» en su línea y en el
asunto, y abajo, juntas las del mismo rato: «AAPL, KO (stops): no los miró la vigilancia entre
las 09:45 y las 16:00 ET». La cuenta es la de las alertas (`avisos.mirada`, los mismos 50
minutos, `detalle.stops`), con dos diferencias: un repaso a las 19:00 para el resumen pendiente
no cubre la tarde, y el rato cuenta desde que anotaste la posición o le pusiste su primer stop. Una perforada o una sin
comprobar no lo llevan: ya dicen algo peor.

Un aviso por cada cosa nueva: los de una misma pasada van juntos en un correo por tipo
(los stops que se perforan a la vez, en uno). Los textos viven en `app/avisos.py` y pasan
por los mismos tests de fugas y de glosario que el resto de la app.

### Una alerta salta una vez, y se marca antes de avisar

`triggered_at` se escribe la primera vez que se cumple y no se vuelve a tocar hasta
que la rearmas. Si se notificara en cada pasada, una alerta cumplida un lunes
mandaría un aviso cada quince minutos toda la semana, y a los dos días estarían
todas silenciadas — que es la única forma segura de no enterarse de la siguiente.

**Si salta con la app abierta, el correo llega igual** (decisión de Victor, 25 dic). Inicio y
Mi cartera también evalúan las alertas, y una pestaña que se recarga sola no prueba que la
hayas visto: la gastaba, y la vigilancia ya no avisaba. Ahora la app deja apuntado en la
propia alerta (`aviso_pendiente`, migración 0015) el motivo con la fuente y la hora de su
precio, y la siguiente pasada lo manda, sea la hora que sea porque no descarga nada: «MSFT a
505,00, por encima de 500,00 (saltó el 1 dic 2026, 10:20 ET, con la app abierta)». También el de
una que ya se cumplía al crearla. Se apunta aunque no tengas la vigilancia programada: la
primera pasada que haya las manda juntas, con su fecha. Rearmarla borra lo pendiente, y si la
app y una pasada la ven saltar a la vez sale un solo correo. Las que ya habían saltado antes de
la 0015 no mandan nada.

El sello se pone **antes** de intentar la notificación, no después, y lo pendiente se
borra también antes. Si el aviso falla, la alerta queda igualmente registrada como saltada
y se ve en la app: peor que un aviso perdido es un aviso repetido cada quince minutos hasta que lo
silencias todo. Hay un test para ese invariante, porque no se ve desde fuera.

**Rearmarla es un gesto tuyo:** «Volver a vigilar» en Mi cartera, o pedir la misma
otra vez. Antes, crear «KO baja de 110» en diciembre devolvía la que había saltado en
octubre, gastada, y KO caía a 100 sin un aviso. `POST /api/portfolio/alerts` no crea dos
iguales: responde `duplicada` (ya la tenías) y `rearmada` (además había saltado y vuelve a
vigilar). Es la misma fila con la cuenta a cero (`vigilancia.rearmar`), también
`created_at`, que es desde cuándo vigila, y con el precio que acabas de pedir: el de antes de un
desdoblamiento ya no se volvería a ajustar. Si al pedirla la condición ya se cumple, nueva o
rearmada, salta al recargar la lista, que es lo que hace la pantalla enseguida, y lo dice.
Rearmada el mismo día en que saltó, ese salto ya no sale en el resumen.

Y el comando **siempre escribe por salida estándar**, además de notificar: con
cron eso acaba en el log o en el correo del sistema, donde el aviso sigue
existiendo aunque el escritorio no se entere. Devuelve 0 aunque salten alertas
— que una salte no es un fallo del comando, y un código distinto de 0 haría que
cron llenara el correo de falsos problemas.

### «No se pudo comprobar» no es «no salta»

Es la distinción que sostiene todo lo demás. Una alerta tiene cinco estados, y
mezclar los cuatro últimos es la forma de creerse cubierto sin estarlo:

| Estado | Qué significa | Cómo se pinta |
|---|---|---|
| `ok` | Se comparó con un precio real | «Cumplida», o nada |
| `sin_precio` | No hay cotización que sirva: ninguna, solo una vieja que no la cumple, o la de algo que ya no cotiza | «Sin comprobar», en rojo |
| `error` | Todas las fuentes caídas, o algo se rompió al mirarla | «Error al comprobar», en rojo |
| `condicion_invalida` | La condición guardada no se entiende | «Condición inválida», en rojo |
| `desactivada` | La apagaste tú | «Desactivada», en gris |

La última fila salió de un test. La primera versión contaba las desactivadas
como «no evaluables», así que cada alerta que apagabas aparecía en el log del
cron como **«NO se ha podido comprobar»** — y a la tercera dejas de leer el log,
que es justo donde aparecerán las que sí están rotas.

Un detalle del mismo tipo: el handler viejo trataba **cualquier operador que no
fuera `lt` como `>`**, en el backend y en el frontend. Una condición guardada
con un operador raro se evaluaba al revés, en silencio y con aplomo. Ahora los
operadores desconocidos se rechazan en vez de adivinarse.

**Un precio viejo prueba que se cumplió, no que no se cumple.** Con el de hace 11 minutos
la alerta salta si ya lo cruzaba; si no, queda sin comprobar, porque en esos minutos pudo
cruzarlo, y se dice que las fuentes fallaron. De algo que ya no cotiza (comprado, excluido o
suspendido; el criterio, en `PORTFOLIO_RISK.md`) no ha fallado ninguna: si su último precio
no la cumplía, la alerta dice que no ha vuelto a cotizar desde tal día y que ya no puede
saltar, para que la quites. Igual con `--solo-cache`.

**Las alertas atascadas avisan a las tres revisiones seguidas** (`UMBRAL_ERRORES_AVISO`), y
no otra vez hasta pasadas 24 h. Son tres pasadas de la vigilancia, 45 minutos: abrir o
recargar la app apunta el fallo pero no lo cuenta, porque tres recargas durante un corte de
dos minutos bastaban para el aviso. Una que ya saltó ni avisa de atasco ni sale «sin
comprobar» en Inicio: no puede volver a saltar.

### La pestaña dice si alguien está mirando

Antes había una frase fija: «no hay notificaciones push: es una app local». Con
el comando programado dejó de ser verdad, pero tampoco se puede poner la
contraria, porque depende de si llegaste a programarlo. Así que cada pasada deja
una marca junto a la base de datos y la pestaña dice lo que encuentre:

- **Verde** — «última revisión en segundo plano hace 8 minutos», con el recuento de
  alertas y de stops repasados, y si el correo salió. Fuera de sesión dice cuándo fue la
  última revisión completa.
- **Ámbar** — corrió, pero hace horas: está configurado y no está funcionando (máquina
  apagada, o launchd/cron roto; no es lo mismo que lo siguiente). También ámbar si la última
  revisión no pudo mirar las alertas o repasar los stops (con la base bloqueada por otro
  programa salía en verde «0 alertas revisadas, 0 nuevas»), y si los avisos no salen por
  correo: sin configurar, o el último no se pudo enviar. Siempre con su motivo.
- **Gris** — nunca ha corrido, con lo que hay que ejecutar: `./start.sh vigilancia instalar`.

La marca se escribe **también cuando no salta nada**, y fuera de sesión: una pasada
tranquila es justamente la prueba de que la vigilancia funciona. Del correo guarda si
estaba configurado (qué variables faltan, nunca un valor) y el último intento
(`GET /api/portfolio/alerts` → `vigilancia.correo`: `configurado`, `falta`, `ok`, `nota`,
`ultimo`; `vigilancia.stops`: `posiciones`, `perforadas`, `sin_comprobar`, `error`;
`completa` y `ultima_completa`). De las alertas, `revisadas`, `nuevas`, `ya_saltadas` (las que
ya saltaron, haya hoy precio o no), `no_evaluables` (sin contar esas) y `error_alertas`: con
él, los recuentos van en `null` y `ultima_completa` sigue siendo la anterior.

### Un bug de zona horaria que destapó el primer test

El test comparaba `triggered_at` entre dos llamadas seguidas y fallaba:

```
'2026-09-27T20:04:50.697728+00:00'   ← la pasada que la marcó
'2026-09-27T20:04:50.697728'         ← todas las siguientes
```

El mismo instante, servido de dos formas. **SQLite no guarda la zona**: un
`datetime` escrito consciente de estar en UTC vuelve a leerse ingenuo. Y un
navegador interpreta lo segundo como hora **local**, así que «cumplida a las
14:30» cambiaba de hora al recargar la página. Ahora la zona se vuelve a poner
al serializar. (`astimezone` a secas no vale: sobre un ingenuo supone hora
local, que es precisamente la suposición equivocada.)

### Lo que no se ha podido probar aquí

**El globo de notificación del escritorio no se ha visto aparecer.** Este
contenedor no tiene sesión gráfica, así que `notify-send` no existe y no hay a
quién avisar. Lo que sí está probado es el camino de al lado, que es el que se
puede verificar: el módulo `app/notify.py` **nunca lanza**, devuelve el motivo
exacto del fallo, y la pasada real imprimió

```
[2026-09-27 20:06 UTC] 3 alerta(s) revisadas. 2 han saltado ahora: …
  (no se pudo notificar al escritorio: no hay notify-send (instala libnotify-bin))
```

— la alerta llegó igual, por el sitio que nunca falla. En macOS usa `osascript`
y en Windows PowerShell; esos dos caminos están cubiertos por tests con el
subproceso simulado, no por haberlos visto funcionar. En Linux, `cron` arranca sin la
dirección del escritorio: `notify.py` busca el bus de tu sesión (`/run/user/<uid>/bus`) y
se lo pasa a `notify-send`, así que el globo sale solo con la sesión abierta y sirve la
línea de cron que ya tuvieras. También sin verlo en un escritorio de verdad.

**Tampoco se ha mandado ningún correo de verdad ni se ha cargado el LaunchAgent en
un Mac.** El SMTP es un doble (`smtplib.SMTP`/`SMTP_SSL` sustituidos) y `start.sh
vigilancia` se prueba con un `launchctl` y un `uname` falsos en un HOME temporal. En
tu Mac: `./start.sh vigilancia instalar`, `./start.sh vigilancia probar` (tiene que
llegar el correo y salir el globo) y, con la app cerrada, una alerta que tenga que
saltar en horario de mercado; `./start.sh vigilancia estado` dice qué vio la última
pasada.
