# Hallazgos de seguridad pendientes

Lo que la revisión de seguridad encontró y **no** se corrigió todavía.

Los cinco controles que sí se implementaron están en el código marcados como
`SEC-001` a `SEC-005`, con su prueba en `tests/unit/test_security_controls.py`.
Este fichero recoge el resto: lo que es real, está verificado y sigue abierto.

No es una lista de deseos. Cada entrada se comprobó sobre el código, dice en
qué fichero y línea está, y explica por qué se dejó fuera. Lo que no se pudo
confirmar no está aquí.

Orden de la lista: por lo que costaría explicar que no se arregló, no por
dificultad. `SEC-011` es la primera que hay que mirar antes de conectar el
LLM; `SEC-006` y `SEC-009` son las primeras del día a día.

---

## SEC-015 · 75 advisories en cuatro dependencias fijadas · **lo más grave que queda abierto**

**Dónde** `constraints.txt`
**Gravedad** Alta
**Evidencia** `python .github/osv-audit.py`, ejecutado el 17/11/2026

El propio proyecto ya trae el auditor (`.github/osv-audit.py`, que consulta
OSV sin instalar ninguna dependencia nueva) y lo corre en CI cada lunes. Al
ejecutarlo hoy sobre las 52 versiones fijadas:

| Paquete | Fijado | Advisories | Mínimo al que hay que subir |
|---|---|---|---|
| `pillow` | 12.3.0 | **43** | 13.0.0 |
| `pypdf` | 6.19.0 | 18 | 6.21.4 |
| `filelock` | 4.0.10 | 13 | 4.2.1 |
| `certifi` | 2026.7.22 | 1 | 2026.10.18 |

Lo que lo hace grave no es el número, es **cuáles** son. `pillow` decodifica
cada imagen incrustada en un documento del curso y cada página de PDF que se
renderiza para el OCR; `pypdf` parsea cada PDF. Son las dos librerías que
reciben directamente el contenido no confiable. Entre los 43 advisories de
Pillow hay desbordamientos de montículo que llegan a ejecución de código
(`GHSA-5x8w-8jj5-q52h`, decodificación JPEG de FlashPix), inyección de
argumentos en la llamada a Ghostscript (`GHSA-w889-685w-c8fh`) y **varios
bypass de la protección contra bombas de descompresión** —la misma clase de
fallo que `SEC-001` acaba de cerrar a mano para los contenedores zip, pero en
formatos de imagen, y alcanzable desde `Image.open()`.

El de `certifi` merece mención aparte: la versión fijada incluye raíces de
emSign con **claves de CA intermedias comprometidas**. Eso debilita la
verificación TLS, que es exactamente lo que `SEC-002` acaba de volver
obligatorio. Forzar HTTPS y dejar ese `certifi` sin actualizar es medio
control.

**Qué haría falta** Subir las cuatro versiones en `constraints.txt` y correr
la suite. Es un cambio de una línea por paquete.

**Por qué no ahora** `pillow` 13.0.0 es un salto de versión mayor, y toda la
pila de OCR (`python-doctr`, `torch`, `torchvision`) depende de él. Subirlo
puede romper la extracción de formas que la suite de 586 pruebas no cubre,
porque lo que esas pruebas usan son imágenes sintéticas pequeñas. Hay que
subirlo y volver a pasar el banco de OCR sobre ficheros reales, y eso no
entraba en el alcance de los cinco controles acordados.

**Es lo siguiente que hay que hacer**, por delante de `SEC-009`.

---

## SEC-006 · Los `.xls` no pasan por ninguna guardia de contenedor

**Dónde** `src/extraction/extractors.py`, `XlsExtractor.extract`
**Gravedad** Media

`assert_zip_within_limits` se aplica a los cinco formatos que son
contenedores zip (DOCX, PPTX, XLSX, ODT, ODS). Un `.xls` no lo es: es OLE2,
un formato con su propia tabla de sectores, y no tiene directorio central que
se pueda leer sin descomprimir. Así que `xlrd.open_workbook` recibe los bytes
sin más comprobación que las dos que ya existían: el límite de 64 MB en la
descarga y, desde `SEC-001`, el tope de caracteres al persistir.

Eso deja un hueco estrecho pero real: un `.xls` de menos de 64 MB puede
declarar un número de filas y columnas que `xlrd` intente materializar.

**Qué haría falta** Leer la cabecera OLE2 y comprobar el número de sectores
declarado antes de entregar los bytes, o migrar a una librería que exponga
las dimensiones de la hoja sin cargarla. Lo segundo es más limpio y más
trabajo.

**Por qué no ahora** `xlrd` se midió con ~88 % de éxito sobre ficheros reales
(ver `pyproject.toml`); tocarlo sin volver a correr ese banco de pruebas
cambiaría la tasa de extracción sin querer, y ese banco no estaba en el
alcance de esta revisión.

---

## SEC-007 · Los extractores de Office no se pueden interrumpir

**Dónde** `src/extraction/extractors.py:105` (`interruptible: bool = False`),
y `src/extraction/extract.py:191`
**Gravedad** Media

Solo `PdfExtractor` declara `interruptible = True` (línea 250). Los demás
heredan el valor base, que es `False`, así que `should_stop()` no se consulta
nunca dentro de ellos. El presupuesto de 1800 s tampoco ayuda: se comprueba
**entre** documentos, no dentro de uno.

Con `SEC-001` el daño queda muy acotado —ya no hay documentos que tarden
minutos— pero el defecto estructural sigue: un apagado limpio del scheduler
espera a que termine el documento en curso, y no hay forma de acortarlo.

**Qué haría falta** Que los extractores de Office acepten `should_stop` y lo
consulten cada N párrafos, filas u hojas, como ya hace `PdfExtractor` entre
páginas.

**Por qué no ahora** Cambia la firma de `Extractor.extract` para cinco clases
y el contrato de `ExtractionInterrupted` (que a propósito no lleva resultado
parcial). Es un cambio de diseño, no un parche de seguridad, y mezclarlo con
los cinco controles habría hecho ilegible el diff.

---

## SEC-008 · Un documento que agota los recursos se reintenta tres veces

**Dónde** `src/extraction/extract.py:27` (`MAX_FAILED_ATTEMPTS = 3`)
**Gravedad** Baja

El reintento acotado existe por una buena razón: la primera descarga del
modelo de OCR falla, un problema de almacenamiento se resuelve solo. Pero no
distingue un fallo transitorio de uno determinista. Un documento que falla
por tamaño va a fallar igual las tres veces, y el coste se multiplica por
tres.

Con `SEC-001` cada intento es ahora instantáneo, así que el coste real es
despreciable. Queda anotado porque la lógica sigue siendo incorrecta: un
`ZipBombError` es determinista por definición y no debería reintentarse ni
una vez.

**Qué haría falta** Tratar `ZipBombError` e `ImageTooLargeError` como fallos
definitivos, igual que ya se hace con `unsupported`, en lugar de dejarlos
dentro del contador de reintentos.

---

## SEC-009 · `error_reason` lleva el texto crudo de la excepción a la base de datos y a Telegram

**Dónde** `src/extraction/extract.py:134` y
`src/notifications/service.py:174-179`
**Gravedad** Media

El fallo se registra como `f"{type(exc).__name__}: {exc}"`. El texto de una
excepción de `lxml`, `openpyxl` u `odfpy` suele incluir un fragmento del
documento que la provocó: una etiqueta, un valor de celda, a veces una ruta.
Ese texto entra en la base de datos sin tocar.

Y de ahí puede salir: la notificación de fallo de un job interpola `{error}`
directamente en el cuerpo del mensaje. El docstring dice que el llamante debe
haberlo redactado, y `scheduler/redaction.py` quita los secretos conocidos
—pero no sanea saltos de línea ni URLs. Ese camino **no** pasa por
`sanitize_field`, así que el control `SEC-004` no lo cubre: la misma
suplantación que `SEC-004` cierra en los recordatorios sigue abierta aquí, por
una vía más estrecha (hace falta provocar un fallo de extracción).

**Qué haría falta** Aplicar `notifications.reminders.sanitize_field` al
`{error}` de `_notify_job_failed`, y acotar la longitud de `error_reason`
antes de guardarlo.

**Por qué no ahora** Es el único de los pendientes que se podría haber hecho
en la misma tanda. Se dejó fuera para no ampliar el alcance acordado de cinco
controles a mitad de camino. **Es el primero que hay que hacer.**

---

## SEC-010 · La identidad de Moodle no se fija nunca · **RESUELTO 2026-11-28**

**Dónde** `src/moodle/client.py:140` y `:246`
**Gravedad** Media

`_site_userid` se guarda la primera vez que se consulta `get_site_info()`,
pero nunca se compara con un valor esperado. Si el token de `MOODLE_URL` se
sustituye por el de otra persona —por error al copiar, o por alguien con
acceso al fichero de entorno— el sistema sincroniza los cursos, las tareas y
las calificaciones de esa otra persona sin decir nada, y el estudiante ve una
base de datos que parece suya.

**Qué haría falta** Una variable `MOODLE_EXPECTED_USERID`, comprobada en el
arranque junto al resto (`src/scheduler/preflight.py`) y en cada
`get_site_info()`. Un `userid` distinto del esperado para el proceso.

**Resuelto el 2026-11-28** (Fase 2.0). `MOODLE_EXPECTED_USERID` se exige en
`preflight.check_moodle()` y se comprueba en `MoodleClient.get_site_info()`,
que es el único punto donde se aprende la identidad del token. Un userid
distinto lanza `MoodleIdentityError`, que **no** hereda de `MoodleAPIError`
para que el scheduler no lo reintente: reintentar volvería a preguntarle al
mismo token equivocado.

Se comprueba en **cada** llamada, no solo en la primera: el token se lee del
entorno una vez por proceso, y uno sustituido no debe adoptarse porque una
llamada anterior saliera bien.

El problema de arranque —la variable es obligatoria, pero su valor solo lo
sabe Moodle— se resuelve con `--whoami`, el único modo que no la exige.
Verificado contra el Moodle real: devuelve el userid y la línea a añadir.

Lo previsto se cumplió: cambió `.env.example`, `docs/deployment.md` y el
procedimiento de instalación.

---

## SEC-011 · El texto no confiable se acumula sin marca de procedencia

**Dónde** `src/extraction/extractors.py:155` (atributo `alt`),
`src/extraction/ocr.py` (texto sacado de imágenes), y la columna
`extracted_text`
**Gravedad** Baja hoy · **Alta en cuanto se conecte el LLM**

Hoy no es explotable: `src/rag/`, `src/llm/` y `src/agent/` están vacíos, así
que nada lee `extracted_text` para tomar decisiones. Pero la base de datos ya
se está llenando de texto escrito por terceros, y **nada distingue el texto
que puso un profesor del que pondría un atacante**, ni del que escribió el
propio sistema.

Dos de los caminos de entrada son invisibles para una persona que revise el
documento en Word:

- **`alt` de las imágenes HTML.** Se lee a propósito (línea 146-155: en el
  corpus real, a veces es el único texto del recurso), y no se ve al abrir el
  recurso.
- **Texto que el OCR saca de dentro de una imagen.** Un párrafo de
  instrucciones escrito en letra del color del fondo llega al OCR igual que
  cualquier otro.

**Qué haría falta**, antes de la primera llamada a un LLM, no después:

1. Marcar cada fragmento con su procedencia (`moodle_html_alt`, `ocr_image`,
   `docx_body`, `sistema`) en lugar de concatenar todo en una cadena.
2. Que el prompt entregue el contenido de Moodle como datos delimitados, no
   como instrucciones.
3. Que el agente no tenga ninguna herramienta de escritura o de red cuyo
   argumento pueda venir de `extracted_text`.

**Por qué no ahora** No hay nada que proteger todavía, y un control escrito
antes de que exista el consumidor casi siempre protege lo que no hacía falta.
Pero el registro queda hecho aquí para que la decisión sea deliberada y no un
olvido: **esta entrada se revisa el día que se escriba la primera línea de
`src/llm/`.**

---

## SEC-012 · El correo personal está en la autoría de los 25 commits

**Dónde** El historial de git, campo `author`
**Gravedad** Baja (molestia duradera, no una brecha)

Los 25 commits llevan una dirección de correo personal en la autoría. En un
repositorio público eso es recolectable por cualquiera, y es la clase de dato
que alimenta el relleno de credenciales y el phishing dirigido.

El contenido académico real ya **no** está en el historial: se reescribió, y
se verificó en esta revisión que no queda ni una coincidencia de la
institución, el nombre de la asignatura ni la matrícula en ninguno de los 25
commits ni en sus mensajes. Los únicos valores presentes son sintéticos
(`campusvirtual.example.edu`, usuario `10000001`, `ESTUDIANTE DE PRUEBA`).

**Qué haría falta** `git filter-branch --env-filter` o `git-filter-repo` para
cambiar la autoría a la dirección `noreply` de GitHub, y luego un push
forzado. Reescribe los 25 hashes.

**Por qué no ahora** Un push forzado es una operación destructiva sobre el
remoto y no entra en el alcance de la asignación. Haz una copia con
`git bundle create ../respaldo.bundle --all` antes de intentarlo.

---

## SEC-013 · El repositorio sigue siendo público

**Gravedad** Baja, y se resuelve en diez segundos

Nada del contenido actual ni del historial expone datos académicos reales
(ver `SEC-012`). Lo que sigue público es el diseño del sistema y la dirección
de correo.

**Qué haría falta** En
`https://github.com/Luissebastien/Agente-Universitario/settings`, abajo, en
*Danger Zone*, «Change repository visibility» → *Private*. No hace falta
ninguna herramienta instalada.

---

## SEC-014 · El número de miembros de un zip no está acotado

**Gravedad** Baja

`assert_zip_within_limits` acota el tamaño de cada miembro, el total del
documento y el ratio de compresión, pero no cuántos miembros hay.
`zipfile.ZipFile` lee el directorio central completo en memoria antes de que
la guardia pueda opinar.

En la práctica el riesgo es pequeño: cada entrada del directorio central
ocupa unas decenas de bytes más el nombre, así que el límite de 64 MB en la
descarga ya acota el número de entradas a algo manejable. Queda anotado por
exactitud, no por urgencia.

---

## Lo que se comprobó y está limpio

Conviene que esto también esté escrito, porque es resultado de la revisión y
porque evita volver a auditarlo:

| Área | Cómo se comprobó | Resultado |
|---|---|---|
| Inyección SQL | Las 10 construcciones dinámicas de consulta, auditadas sobre el AST | Ninguna influida por datos del atacante; todo parametrizado |
| Travesía de rutas | El almacenamiento se direcciona por hash del contenido | El nombre de fichero de Moodle nunca toca una ruta del sistema |
| XXE | Los cuatro parsers de XML | Entidades externas deshabilitadas |
| TLS | Toda construcción de conexión | Nunca se desactiva la verificación |
| SSRF | `_assert_trusted_file_url` (`client.py:270-284`) | Comparación exacta de hostname; las URLs de módulos nunca se descargan |
| Deserialización | Búsqueda en todo `src/` | Cero `pickle`, `yaml.load`, `eval`, `exec`, `subprocess` |
| Marcado de Telegram | `_message_text` | No se envía `parse_mode`, así que no hay marcado que inyectar |
| Historial de git | Los 25 commits, contenido y mensajes | Sin datos académicos reales; solo valores sintéticos |
