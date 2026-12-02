# Auditoría técnica — SEC-010, A-05 y Plan semanal

**Fecha:** 2026-11-28 · **HEAD auditado:** `51c5824` · **Árbol de trabajo:** limpio
**Modo:** inspección y verificación. No se corrigió, comiteó, publicó ni desplegó nada.
**Sin acceso a:** VPS, base de producción, escrituras en Moodle, `.env`, configuración del entorno.

---

## A. Resumen ejecutivo

Los tres desarrollos hacen, en lo esencial, lo que dicen hacer. Ninguno está roto en su
camino principal, y uno de ellos (SEC-010) ya demostró su valor durante esta misma
sesión al negarse a sincronizar en local por falta de `MOODLE_EXPECTED_USERID`.

Pero la auditoría encontró **un hallazgo ALTO que bloquea la fase 2.1**, dos MEDIOS que
deben corregirse antes de confiar en el sistema, y una discrepancia importante entre lo
que los mensajes de commit afirman y lo que el código hace.

**Nivel de confianza por fase:**

| Fase | Mecanismo central | Confianza | Veredicto |
|---|---|---|---|
| SEC-010 | Correcto | Media-alta | Aprobado, con correcciones de seguimiento |
| A-05 | Correcto | Media | Aprobado, con una corrección MEDIA |
| Plan semanal 2.1 | Correcto | **Baja hasta corregir C1 y C2** | **Bloqueado para publicar** |

**Riesgo principal (C1).** El plan semanal no aplica `sanitize_field()`, el control que
este mismo proyecto creó en SEC-004 para exactamente esta amenaza. Un nombre de tarea
con saltos de línea fabrica secciones enteras del documento. Lo reproduje: una sola
tarea generó una sección «Calificaciones» falsa con una nota inventada y una URL de
phishing viva, indistinguible de lo que produce el sistema. La fase 2.1b enviará este
texto por Telegram, donde las URLs se vuelven enlaces pulsables aunque no haya
`parse_mode`.

**Segundo riesgo (C2).** El documento se titula con una semana que no cubre. Generado el
sábado 28, el encabezado dice «Plan de la semana del 2026-11-23» —cinco días ya
pasados— mientras lista vencimientos hasta el 6 de diciembre.

**Observación transversal sobre la evidencia.** Las 646 pruebas pasan, pero **todas las
pruebas de estas tres fases son simuladas**. Ninguna prueba automática verifica el
comportamiento contra Moodle real. En particular, la rama central de A-05
(`still_in_moodle = False`) **nunca se ha observado con datos reales**: de 100
materiales reales, 0 están marcados como retirados. Tests verdes no son, aquí,
evidencia de comportamiento real.

---

## B. Resultado por fase

### B.1 SEC-010 — Identidad de Moodle

**Lo que está bien, verificado por inspección:**

- La comprobación vive en `get_site_info()` (`src/moodle/client.py:264-270`), el único
  punto donde se aprende la identidad.
- `sync_changes()` —el **único** punto de entrada que usa el scheduler
  (`src/scheduler/jobs.py:102`)— empieza por `sync_profile()`, que llama a
  `get_site_info()`. La identidad se comprueba **antes** de cualquier escritura
  académica, y la excepción se lanza antes de que `sync_profile` escriba en
  `moodle_users`.
- Se comprueba en **cada** llamada, no solo la primera (test verificado).
- Un `userid` ausente se trata como discrepancia: falla cerrado.
- Un valor malformado **desactiva** la comprobación en el cliente en lugar de leerse
  como «espera al usuario 0», que rechazaría todo. `preflight` es estrictamente más
  estricto que el cliente (`isdigit() and int(value) > 0` frente a `isdigit()`), así que
  no hay hueco en el camino normal.
- `--whoami` es genuinamente de diagnóstico: una sola llamada de lectura
  (`core_webservice_get_site_info`), no arranca jobs, no escribe en la base, no imprime
  el token, y los errores pasan por `safe_error()`. Funciona sin la variable que sirve
  para descubrir, usando `expected_userid_var=""`.

**Lo que no está bien:** A1–A5 en la sección C.

### B.2 A-05 — Materiales retirados

**Lo que está bien:**

- `CURRENT_ROW_FILTER` está en un solo sitio (`moodle_repository.py`) y lo consumen las
  dos capas, Ingestión y Read Model. No hay definiciones duplicadas de vigencia.
- La decisión de **no** usar `resources.last_synced_at` es correcta y está justificada:
  esa columna la escribe solo `ingest()`, y solo para recursos que necesitaban descarga.
  Hay una prueba que camina tres sincronizaciones con esa columna congelada y afirma que
  el material sigue siendo vigente — buena prueba, cubre la trampa real.
- Los recursos `url` tienen su propia rama, identificados por id de módulo. Correcto:
  `cm.id` es único, y `cm.course_id` está en alcance, así que esa rama no puede mezclar
  cursos.
- `get_material()` y `get_course_materials()` comparten `_MATERIALS_BASE_SQL`, así que no
  pueden discrepar. Hay una prueba que lo fija.
- `EXISTS` no puede duplicar filas. Los `LEFT JOIN` van contra el máximo de versión y el
  máximo de id de extracción, uno cada uno.
- El material retirado conserva su versión y su texto extraído: se muestra marcado, no
  se oculta. Correcto respecto al objetivo declarado.
- `course_modules.section_id` es `NOT NULL REFERENCES course_sections(id)` con
  `PRAGMA foreign_keys = ON`, así que el caso «módulos sin secciones» —que haría NULL la
  subconsulta y marcaría todo como retirado— es estructuralmente inalcanzable.

**Lo que no está bien:** B1–B5 en la sección C.

### B.3 Plan semanal — Fase 2.1

**Lo que está bien:**

- **Aislamiento entre cursos: correcto.** Verificado línea por línea. Cada sección se
  construye dentro del bucle por curso, con `course.id` explícito:
  `get_assignments(course.id)`, `get_course_calendar_events(course_id, …)`,
  `get_course_materials(course_id)`, `get_grades(course_id)`. El conjunto de
  deduplicación `shown_deadlines` se construye **dentro** del bucle, así que no cruza
  cursos. No hay join que mezcle cursos en el plan.
- **Determinismo: verificado empíricamente.** Tres ejecuciones consecutivas sobre los
  mismos datos dieron salida idéntica byte a byte (salvo la línea de hora de
  generación). No llama a Moodle, no escribe filas, no toca recordatorios ni estados.
- La ventana temporal usa `datetime.fromtimestamp(ts, tz)` con la zona configurada, y
  `now` viene de `datetime.now(config.timezone)`. Correcto. Límites coherentes: la
  consulta de calendario es `[start, end]` inclusiva y el filtro de tareas usa `<=`.
- `duedate` nulo o 0 se excluye, consistente con la definición documentada de
  «pendiente».
- Las tareas sin estado confirmado van a su propia sección en lugar de asumirse
  pendientes. Cumple DEC-013, fail closed.
- La corrección de `posted_at` frente a `ingested_at` es acertada y está bien
  justificada, con el hueco de los recursos `url` declarado en lugar de disimulado.

**Lo que no está bien:** C1–C8 en la sección C.

---

## C. Hallazgos

Clasificación: **defecto comprobado** (reproducido), **riesgo plausible** (no realizado
hoy), **limitación conocida** (consciente y documentada), **mejora**.

---

### C1 · ALTO · Falsificación de estructura: el plan no aplica el control SEC-004

- **Tipo:** defecto comprobado (reproducido)
- **Ubicación:** `src/agent/weekly_plan.py:111-114` (`_text`), y todo el uso de nombres
  académicos. Control no reutilizado: `src/notifications/reminders.py:168-187`
  (`sanitize_field`).

**Evidencia.** El plan solo aplica `html.unescape(...).strip()`. No colapsa espacios en
blanco, no desarma esquemas de URL y no acota longitud. `sanitize_field()` hace las tres
cosas y existe en este repositorio desde SEC-004. `grep -c sanitize src/agent/weekly_plan.py` → `0`.

La docstring de `sanitize_field` describe esta amenaza textualmente: *«un valor que puede
contenerlos puede forjar estructura, y una tarea cuyo nombre lleva dos saltos de línea y
una frase propia llega pareciendo un segundo párrafo escrito por el bot en lugar del
nombre de una tarea — el estudiante no tiene forma de distinguir qué líneas vinieron de
Moodle»*. Esa descripción aplica igual al plan semanal.

**Reproducción.** Una tarea con este nombre:

```
Tarea 1\n\n  Calificaciones:\n    - Programacion: 10,00\n    - Visita https://sitio-falso.example/pagar para evitar la baja
```

produce:

```
Curso Real
----------
  Entregas:
    - Sun 29 Nov, 14:00 — Tarea 1

  Calificaciones:
    - Programacion: 10,00
    - Visita https://sitio-falso.example/pagar para evitar la baja
```

Una sección «Calificaciones» completa, con una nota fabricada y una URL viva, que el
sistema nunca generó. El estudiante no puede distinguirla de la real.

**Impacto.** Fabricación de datos académicos en un entregable que el estudiante trata
como autoritativo, más inyección de un enlace de phishing. La fase 2.1b enviará este
texto por el proveedor de Telegram, que no usa `parse_mode` —así que **no** hay ejecución
de marcado, un punto a favor del diseño existente— pero Telegram convierte las URLs en
enlaces pulsables de todos modos.

**Condiciones.** Requiere capacidad de editar nombres de actividades en un curso: un
docente, o una cuenta docente comprometida. Es una posición privilegiada pero real, y el
contenido académico está declarado como dato no confiable en este proyecto.

**Por qué los tests no lo detectaron.** `test_weekly_plan.py` prueba la decodificación de
entidades HTML (`&amp;`, `&#38;`) pero **ningún** caso con salto de línea, URL, ni texto
largo. La prueba de entidades da falsa sensación de que el texto se normaliza.

**Corrección propuesta.** Aplicar `sanitize_field()` en `_text()`, o extraerla a un módulo
compartido si la dependencia `agent → notifications` no es deseable. Una sola línea de
cambio efectivo; lo importante es que ambos caminos de salida compartan un control.

**Prueba a añadir.** Nombre con `\n` → el plan no gana líneas. Nombre con `https://` → el
esquema sale desarmado. Nombre de 5 000 caracteres → acotado.

---

### C2 · MEDIO · El plan se titula con una semana que no cubre

- **Tipo:** defecto comprobado
- **Ubicación:** `src/agent/weekly_plan.py:72-75` (`week_start`), `:100-104` (`build`)

**Evidencia.** `generated_for = week_start(now)` es el lunes de la semana **en curso**,
mientras la ventana de contenido es `[now, now + 8 días]`. Medido:

```
ejecutado el   : Sat 28 Nov
titulo dice    : semana del 2026-11-23 (lun 23 Nov)
ventana cubre  : 28 Nov -> 06 Dec
dias de la semana titulada ya pasados: 5
```

La salida real contiene «Plan de la semana del 2026-11-23» junto a una línea
«Sat 05 Dec» — doce días después del lunes anunciado.

**Impacto.** El encabezado del entregable es falso tal como está escrito. Un estudiante
que archive planes semanales tendrá dos documentos distintos con el mismo título si lo
genera dos veces en la misma semana, y un documento titulado con una semana cuyo
contenido ya es historia.

**Por qué los tests no lo detectaron.**
`test_the_plan_states_the_week_it_covers` afirma que el texto contiene
«Plan de la semana del 2026-11-23» — es decir, **fija el comportamiento defectuoso** en
lugar de comprobar que título y contenido concuerdan. Es una prueba que pasa sin verificar
lo que su nombre promete.

**Corrección propuesta.** Dos opciones coherentes, hay que elegir una explícitamente:
(a) titular con el rango real cubierto («Plan del 28 nov al 6 dic»), o (b) alinear la
ventana al lunes de la semana y titular la semana. La opción (a) encaja mejor con un
plan que puede pedirse cualquier día; la (b) con una entrega programada los lunes
(fase 2.1b). **Esta es una decisión de producto, no mía.**

**Prueba a añadir.** Para cualquier `now`, la primera y la última fecha impresas caen
dentro del rango que declara el encabezado.

---

### C3 · MEDIO · La discrepancia de identidad **sí** se reintenta tres veces

- **Tipo:** defecto comprobado (de comportamiento documentado frente a real)
- **Ubicación:** `src/scheduler/scheduler.py:302` (bucle) y `:348` (`except Exception`)

**Evidencia.** El bucle de reintentos es
`for attempt in range(1, MAX_ATTEMPTS + 1)` con `MAX_ATTEMPTS = 3`, y la captura es
`except Exception as exc:  # noqa: BLE001 - any job error fails the attempt`. **No hay
ningún caso especial para `MoodleIdentityError`.** La salida de la suite confirma el
patrón con otras excepciones: `RuntimeError: boom` se reintenta 1/3, 2/3, 3/3.

El mensaje del commit `8d291a6` afirma lo contrario: *«MoodleIdentityError deliberadamente
no hereda de MoodleAPIError. El scheduler reintenta esas, y reintentar aquí solo
preguntaría otra vez con el mismo token equivocado.»* La no-herencia sí importa, pero
solo para el manejo **por ítem** dentro de `sync_changes` (donde `except MoodleAPIError`
convierte un error en aviso). No evita los tres intentos del scheduler.

**Impacto.** Tres llamadas a Moodle con un token ajeno, con dos esperas de 60 s. **La
protección se mantiene** —no se sincroniza nada—, así que no hay fuga ni corrupción de
datos. El coste real es la afirmación falsa en el registro de decisiones, y que repetir
intentos fallidos de autenticación contra el Moodle de la universidad es un patrón
indeseable.

**Por qué los tests no lo detectaron.** Ver C4.

**Corrección propuesta.** O tratar `MoodleIdentityError` como no reintentable en
`scheduler.py` (es lo que la documentación ya promete), o corregir la documentación. La
primera es la correcta.

---

### C4 · MEDIO · Prueba que afirma en su nombre lo que no comprueba en su cuerpo

- **Tipo:** defecto comprobado (calidad de prueba)
- **Ubicación:** `tests/unit/test_security_controls.py:471-475`

**Evidencia.**

```python
def test_the_mismatch_is_not_an_api_error_so_nothing_retries_it(self) -> None:
    self.assertFalse(issubclass(MoodleIdentityError, MoodleAPIError))
    self.assertTrue(issubclass(MoodleIdentityError, MoodleError))
```

El nombre afirma un comportamiento («nada lo reintenta»); el cuerpo solo comprueba la
jerarquía de clases. El comportamiento que promete es **falso** (C3), y la prueba pasa.

**Impacto.** Es exactamente la clase de prueba que da confianza sin darla. Y dado que la
jerarquía que fija no produce el efecto que su nombre describe, también desorienta a
quien la lea buscando garantías.

**Corrección propuesta.** Renombrarla a lo que comprueba (`..._is_not_an_api_error`) y
añadir una prueba de comportamiento real: un job cuyo cliente lanza
`MoodleIdentityError`, afirmando un solo intento en el historial de ejecuciones.

---

### C5 · MEDIO · Una sincronización de contenidos interrumpida marca un curso entero como retirado y detiene su ingestión

- **Tipo:** defecto comprobado (reproducido)
- **Ubicación:** `src/moodle/sync.py:209-211`; `src/database/moodle_repository.py`
  (`upsert_sections`, `upsert_modules`, `upsert_files`, cada una con su `conn.commit()`)

**Evidencia.** `sync_course_contents()` escribe en tres transacciones confirmadas por
separado, y **las secciones —que son la marca de agua— se escriben primero**, antes de
las filas que esa marca juzga:

```python
repo.upsert_sections(self._conn, sections)   # commit
repo.upsert_modules(self._conn, modules)     # commit
repo.upsert_files(self._conn, files)         # commit
```

Reproducido en base aislada en memoria, interrumpiendo tras `upsert_sections`:

```
1. sync completo coherente                     still_in_moodle=True  ingestion ofrece=1
2. tras upsert_sections, antes de upsert_files still_in_moodle=False ingestion ofrece=0
3. tras un sync completo posterior             still_in_moodle=True  ingestion ofrece=1
```

**Impacto.** Dos efectos simultáneos, ambos silenciosos:
1. Todo el material del curso se reporta como retirado. En el plan semanal aparecería
   íntegro bajo «Retirado de Moodle» — una falsa alarma diciéndole al estudiante que su
   material ya no está.
2. Ingestión deja de ofrecer esos ficheros (`WHERE` los excluye), así que **material
   nuevo o cambiado de ese curso no se descarga**.

**Persistencia.** `course_has_contents()` solo comprueba que existan secciones
(`moodle_repository.py:182-187`), y las secciones sí se escribieron. Por tanto un ciclo
incremental **no** vuelve a bajar el contenido de ese curso. El estado roto persiste
hasta que el docente cambie algo (y `get_updates_since` lo reporte) o hasta una
sincronización completa, que ocurre al arrancar el scheduler.

**Probabilidad.** Baja: la ventana entre los tres `commit()` no contiene E/S de red, solo
escrituras locales. Requiere `kill -9`, corte de luz, disco lleno o error de SQLite en
ese instante.

**Por qué los tests no lo detectaron.** `test_withdrawn_materials.py` siempre deja los
tres niveles coherentes: su helper `sync()` estampa sección y módulo juntos. Ninguna
prueba modela un estado intermedio.

**Corrección propuesta.** Dos caminos, el segundo más barato:
(a) envolver las tres escrituras en una transacción única, o
(b) **invertir el orden**: ficheros, módulos y secciones al final. Así una interrupción
deja la marca de agua vieja, y el efecto es «todo parece vigente» en lugar de «todo
parece retirado» — un fallo abierto que no destruye información ni bloquea ingestión. El
orden actual es exactamente el contrario al seguro ante fallos.

**Prueba a añadir.** Estampar secciones a T2 dejando módulos y ficheros en T1, y afirmar
que el material sigue siendo vigente y que Ingestión sigue ofreciéndolo.

---

### C6 · BAJO · `_check_expected_userid` revienta con un `ValueError` sin capturar

- **Tipo:** defecto comprobado (reproducido)
- **Ubicación:** `src/scheduler/preflight.py:127`; mismo patrón en
  `src/moodle/client.py:166`

**Evidencia.** `str.isdigit()` es verdadero para dígitos Unicode que `int()` rechaza.
Reproducido:

```
MOODLE_EXPECTED_USERID='²'  -> preflight CRASH: ValueError invalid literal for int() with base 10: '²'
```

`"²".isdigit()` → `True`, y entonces `int(value)` lanza. El mismo par
`raw.isdigit()` / `int(raw)` está en `MoodleClient.from_env()`.

**Impacto.** El proceso muere con un traceback en lugar de producir la lista legible
«Credential check failed: …» que es la razón de existir de preflight. Es un fallo cerrado
—nada sincroniza— pero de la forma menos útil posible.

**Probabilidad.** Muy baja: exige un valor extravagante en el entorno.

**Corrección propuesta.** Validar con `value.isascii() and value.isdigit()`, o envolver la
conversión en `try/except ValueError`.

---

### C7 · BAJO · Se aceptan dígitos Unicode como userid

- **Tipo:** defecto comprobado
- **Ubicación:** igual que C6

**Evidencia.** `MOODLE_EXPECTED_USERID='١٥٤٦٥'` (dígitos árabe-índicos) pasa preflight sin
problemas y el cliente lo lee como `15465`. Reproducido: `preflight: []`.

**Impacto.** Práctico: ninguno, el número resultante es el correcto. Real: la validación
no es la comprobación ASCII que parece al leerla, y eso importa en un control de
seguridad cuya razón de ser es rechazar valores ambiguos.

**Corrección propuesta.** La misma que C6.

---

### C8 · BAJO · `--whoami` compara cadenas donde el cliente compara enteros

- **Tipo:** defecto comprobado
- **Ubicación:** `src/scheduler/app.py:265` (`expected == str(userid)`) frente a
  `src/moodle/client.py:267` (`userid != self._expected_userid`)

**Evidencia.** Con `MOODLE_EXPECTED_USERID=015465` y el userid real `15465`:

```
preflight acepta?  True
cliente (int):     True  -> sincroniza
whoami  (str):     False -> reporta NO coincide + EXIT_UNAVAILABLE
```

**Impacto.** La herramienta de diagnóstico contradice a la de aplicación. `--whoami`
anuncia «Either the token was replaced, or the variable is wrong. The scheduler will
refuse to sync until they agree» y devuelve código de error, cuando el scheduler
sincroniza perfectamente. Una falsa alarma de token robado, que es justo el diagnóstico
que esta herramienta existe para dar.

**Probabilidad.** Baja: requiere un cero inicial u otra representación no canónica.

**Corrección propuesta.** Comparar enteros en `--whoami`, igual que el cliente.

---

### C9 · BAJO · Deduplicación de calendario por marca de tiempo, no por identidad

- **Tipo:** limitación conocida con un borde desfavorable
- **Ubicación:** `src/agent/weekly_plan.py:145-158`

**Evidencia.** El emparejamiento es `e.timestart in due_times`. La justificación es sólida
y la verifiqué: el `instance` del evento es el id del *course module* (1213910, 719065)
mientras `assignments` guarda el id de la tarea (83184, 141173), y no existe columna
`cmid` en esa tabla. No hay id con el que unir.

**Borde.** Dos tareas del mismo curso con idéntica hora de vencimiento —frecuente, varias
actividades a las 23:59 del mismo día—: el evento de una se suprime por la presencia de
la otra. El daño realizado es pequeño, porque el caso habitual es que la suprimida sea
una tarea ya entregada, que el estudiante ya resolvió. El caso dañino es un evento `due`
cuya tarea **no está** en la tabla `assignments` (sincronización parcial) y que colisiona
en hora con un vencimiento listado: ese evento se pierde.

**Corrección propuesta.** Ninguna urgente. Si se quiere cerrar, añadir `cmid` a
`assignments` desde `mod_assign_get_assignments` (lo devuelve) y emparejar por identidad.
Es un cambio de esquema; no lo justifica el daño actual.

---

### C10 · BAJO · Sin acotar longitud ni número de elementos

- **Tipo:** mejora, con consecuencia en 2.1b
- **Ubicación:** `src/agent/weekly_plan.py`, todas las secciones

**Evidencia.** No hay equivalente de `MAX_FIELD_CHARS`, y ninguna sección tiene tope. Los
datos reales ya produjeron una sección de 33 elementos en un curso. El proveedor de
Telegram acota el mensaje a `MAX_MESSAGE_CHARS` con un «…»
(`src/notifications/telegram.py:194-195`).

**Impacto.** Hoy: legibilidad. En 2.1b: el plan se truncaría silenciosamente al enviarlo, y
lo que se pierde son las últimas secciones — sin aviso de que falta algo.

**Corrección propuesta.** Acotar campos (parte de C1 si se reutiliza `sanitize_field`) y
decidir en 2.1b qué hacer cuando el plan excede un mensaje: partirlo o resumirlo. No
dejarlo al truncado ciego.

---

### C11 · BAJO · `NEW_MATERIAL_DAYS` afirma una cadencia que no existe

- **Tipo:** defecto de documentación en código
- **Ubicación:** `src/agent/weekly_plan.py:34-36`

**Evidencia.** El comentario dice *«Matches the cadence, so nothing is reported twice and
nothing falls between two plans»*. No hay cadencia programada: la entrega periódica es la
fase 2.1b, pendiente. Hoy el plan se pide a mano, y dos ejecuciones separadas por tres
días reportan el mismo material como nuevo en ambas.

**Corrección propuesta.** Ajustar el comentario a la verdad presente, o implementar 2.1b y
hacerlo cierto.

---

### C12 · RIESGO PLAUSIBLE (BAJO) · La vigencia de ficheros no restringe el curso

- **Tipo:** riesgo plausible, **no realizado hoy**
- **Ubicación:** `src/read_model/read_model.py:97-104` y la subconsulta `posted_at` en
  `:111-114`

**Evidencia.** La rama de ficheros empareja por
`cf.fileurl = r.external_reference` **sin** restringir el curso, y `posted_at` toma
`MAX(cf.timemodified)` igualmente sin restringirlo. La vigencia de un material podría
decidirla la sincronización de otro curso.

**Verificado contra datos reales:** no ocurre. De 969 ficheros, **0** `fileurl` repetidos
entre cursos y **0** repetidos dentro de un curso. Las URLs `pluginfile.php` de Moodle
incluyen el contexto, así que son naturalmente únicas.

**Por qué lo reporto igual.** La consulta depende de un invariante —unicidad global de
`fileurl`— que no está documentado ni verificado en ninguna prueba. Una copia o
restauración de curso en Moodle podría romperlo, y el fallo sería silencioso. La rama
`url`, por contraste, sí está correctamente acotada por `cm.course_id`.

**Corrección propuesta.** Añadir la restricción de curso a la subconsulta, o documentar y
probar el invariante. La primera es más barata que razonar sobre la segunda.

---

### C13 · OBSERVACIÓN · La identidad solo se aplica dentro de `get_site_info()`

**Evidencia.** `MoodleSync` expone métodos públicos que escriben datos académicos sin
pasar por la comprobación: `sync_courses(user_id=…)`, `sync_course_contents()`,
`sync_assignments()`, `sync_calendar()`, `sync_grades(course_id, user_id=…)`.
Hoy es inalcanzable: el scheduler solo llama a `sync_changes()`, que empieza por
`sync_profile()`. Pero la garantía depende del orden dentro de un método, no de una
barrera estructural. Un futuro job que sincronice solo calendario, por ejemplo, no
comprobaría nada.

---

### C14 · OBSERVACIÓN · Ninguna prueba de identidad es de extremo a extremo

**Evidencia.** Las siete pruebas de `MoodleIdentityTests` parchean `client.call`. Ninguna
hace pasar un token suplantado por un job del scheduler. Combinado con C3, eso explica por
qué la discrepancia entre documentación y comportamiento sobrevivió.

---

### C15 · OBSERVACIÓN · La rama de A-05 nunca se ha ejercitado con datos reales

**Evidencia.** De 100 materiales reales sincronizados, **100 vigentes, 0 retirados**.
Además, con una sola sincronización el estado de «retirado» no puede surgir: requiere al
menos dos, donde la segunda omita el fichero. Así que la ejecución real que hice durante
la fase 2.1 **no pudo** ejercitar esta rama ni por accidente.

El comportamiento está verificado en simulación y la simulación es razonable, pero no hay
evidencia real. Conviene decirlo así en cualquier informe posterior.

---

### C16 · OBSERVACIÓN · Comparación lexicográfica de marcas ISO

**Evidencia.** `CURRENT_ROW_FILTER` compara `last_synced_at` como texto. Es seguro porque
todos los escritores usan `_now()` → `datetime.now(timezone.utc).isoformat()`: mismo
formato, misma zona. Un borde teórico: `isoformat()` omite los microsegundos cuando son
exactamente cero, y `'+' < '.'`, así que una fila estampada en el microsegundo 0 del mismo
segundo que la sección compararía como más antigua y se marcaría retirada. Probabilidad
del orden de 1 en 10⁶ por sincronización. No merece cambio; merece constancia.

---

### C17 · OBSERVACIÓN · La subconsulta de vigencia une secciones por curso, no por sección

**Evidencia.** `WHERE s.course_id = cm.course_id`, no `s.id = cm.section_id`. Coherente
con lo que escribe el sync. Un módulo que apuntara a la sección de otro curso haría que
el juicio de vigencia usara la marca de agua equivocada. No reproducible con el sync
actual.

---

### C18 · OBSERVACIÓN · `--weekly-plan` no es estrictamente de solo lectura

**Evidencia.** `database/db.py:266-274`: `connect()` ejecuta
`conn.executescript(_SCHEMA)` — DDL (`CREATE TABLE/INDEX IF NOT EXISTS`) en una
transacción de escritura. No se configura `journal_mode=WAL` ni `busy_timeout`
(`grep` → 0 coincidencias), y `run_weekly_plan` **no** comprueba el lock del scheduler
(solo lo hacen `print_status` y `run_purge`).

**Impacto.** Sobre una base sana el DDL no cambia nada, pero toma un lock de escritura. Un
`--weekly-plan` concurrente con una escritura de sincronización puede fallar con
«database is locked» tras los 5 s de espera por defecto. Es comportamiento
**preexistente** —`--status` lo comparte—, no introducido por la fase 2.1, pero el nuevo
comando lo hereda y `docs/operations.md:408` afirma «Lee **solo** la base de datos
local», lo cual es exacto respecto a Moodle e impreciso respecto a escrituras.

---

### C19 · OBSERVACIÓN · `get_grades` no filtra por usuario

**Evidencia.** `moodle_repository.get_grades(conn, course_id)` es
`SELECT * FROM grades WHERE course_id = ?`, sin `user_id`, aunque la tabla tiene esa
columna con clave ajena a `moodle_users`. Hoy no hay fuga: solo se sincronizan las notas
del usuario autenticado (`sync_grades(course_id, user.id)`) y `moodle_users` tiene una
sola fila. Pero el Read Model expone notas sin restricción de usuario, y el plan las
imprime.

---

### C20 · OBSERVACIÓN · Las notas ocultas se manejan por accidente, no por diseño

**Evidencia.** El modelo `Grade` no almacena `hidden` ni `locked`; la API
`gradereport_user_get_grade_items` los ofrece. La protección real es que, con el token del
propio estudiante, Moodle enmascara las notas ocultas como `"-"`, y `_NO_GRADE` las
descarta. Funciona, pero por una propiedad de Moodle que el sistema no comprueba ni
documenta. Además `grade_raw` **sí** se almacena, así que un consumidor futuro podría
exponer lo que `grade_formatted` oculta.

---

### C21 · MEDIO (documentación) · A-05, A-08, DEC-066 y DEC-072 no existen bajo control de versiones

- **Ubicación:** `.gitignore:18` excluye `.ai/`

**Evidencia.** `git grep` encuentra referencias a `A-05` en `docs/moodle-api.md`,
`docs/operations.md`, `src/agent/weekly_plan.py`, `src/read_model/models.py` y dos
ficheros de pruebas; y a `A-08` en tres ficheros. Pero **ninguno los define**.
`docs/security-backlog.md` no tiene ninguna sección `A-` (`grep -c '^## A-'` → 0).
`docs/moodle-api.md:172` remite explícitamente a `.ai/decisions.md`, que está ignorado.

**Impacto.** Quien clone el repositorio —exactamente la situación de un auditor— no puede
resolver qué son A-05, A-08, DEC-066 ni DEC-072, aunque el código y la documentación los
citen como justificación. Para una auditoría posterior, que es el propósito declarado de
estos informes, es un vacío de trazabilidad.

**Corrección propuesta.** O versionar el registro de decisiones (decisión consciente a
tomar: contiene contexto del proyecto, no secretos), o mantener en `docs/` una tabla
mínima de identificadores con una línea por cada uno.

---

### C22 · BAJO (proceso) · Mezcla de alcance en el commit de SEC-010

**Evidencia.** `8d291a6` incluye `docs/moodle-api.md` con 204 líneas nuevas: el catálogo de
la API, que fue un entregable pedido por separado. El mensaje del commit lo menciona, así
que no está oculto, pero un commit titulado «Refuse to sync when the token belongs to
someone else» contiene un documento de 204 líneas ajeno a ese control. Dificulta revisar
SEC-010 de forma aislada — es decir, dificulta exactamente esta auditoría.

---

## D. Auditoría cruzada

| Interacción | Resultado |
|---|---|
| SEC-010 ↔ scheduler | Correcto en el camino principal; se reintenta 3 veces (C3) |
| SEC-010 ↔ jobs manuales | `--job moodle_sync` pasa por el mismo `sync_changes`, así que comprueba identidad. `--job ingestion` manual puede correr tras un fallo de identidad y descargaría con token ajeno URLs del usuario legítimo: previsiblemente 403, sin daño de integridad |
| SEC-010 ↔ `--weekly-plan` / `--status` / `--purge` | Correctamente exentos: retornan antes del bloque de credenciales. Leen o borran local, no necesitan token |
| A-05 ↔ Read Model | Una sola definición compartida; `get_material` y `get_course_materials` no pueden discrepar (probado) |
| A-05 ↔ Plan semanal | El plan consume `still_in_moodle` correctamente y lo separa en su propia sección. Hereda C5: un sync interrumpido llenaría «Retirado de Moodle» con todo el curso |
| A-05 ↔ Ingestión | Comparten el filtro, que es el objetivo. También comparten el fallo de C5: la ingestión se detiene para el curso afectado |
| Plan ↔ calendario | Deduplicación correcta en el caso general; borde en C9 |
| Plan ↔ entregas | Correcto, incluida la corrección A-01 (entregado ⇒ desaparece) |
| Plan ↔ calificaciones | Correcto en presentación; C19 y C20 son latentes |
| Plan ↔ zona horaria | Correcto. `America/Santo_Domingo` no tiene DST desde 2000, así que `week_start` con `replace()` no encuentra horas inexistentes. En otra zona sería frágil |
| Plan ↔ extracción | Sin interacción: el plan solo lee metadatos de material, nunca `extracted_text` |
| Plan ↔ recordatorios | Sin interacción ni efectos secundarios; verificado |
| Plan ↔ Telegram (2.1b) | **Pendiente y afectado por C1 y C10.** No enviar el plan por Telegram antes de corregir C1 |
| Nuevo código ↔ seguridad/logging | `--weekly-plan` imprime a stdout sin pasar por el logger ni por `SecretRedactingFilter`. Correcto aquí (no maneja secretos), pero significa que el contenido académico del plan no está sujeto a redacción |
| Regresiones en lo preexistente | Ninguna detectada. 646 pruebas pasan, incluidas las de las fases anteriores. El cambio de `read_model` añade una columna y un argumento con valor por defecto; `MaterialSummary.posted_at` tiene `None` por defecto, así que los constructores existentes siguen siendo válidos |

---

## E. Pruebas

**Ejecutadas en `51c5824` con árbol limpio:**

```
Ran 646 tests in 8.779s
OK (skipped=11)
```

- **Pasadas:** 635
- **Fallidas:** 0
- **Omitidas:** 11 — todas de integración, por diseño:
  - 8 × «Set MOODLE_RUN_INTEGRATION_TESTS=1 plus MOODLE_URL/MOODLE_TOKEN»
  - 2 × «Set RUN_OCR_INTEGRATION_TESTS=1 (descarga pesos del modelo)»
  - 1 × combinación de ambas

**Aislamiento: verificado y correcto.** `tests/integration/test_moodle_client_smoke.py:9-15`
usa dos barreras deliberadamente independientes: tener `MOODLE_URL`/`MOODLE_TOKEN` en el
entorno **no** basta; hace falta `MOODLE_RUN_INTEGRATION_TESTS=1`. Un
`unittest discover` normal no puede tocar la red ni Moodle real. Es un buen diseño y
conviene conservarlo.

**Calidad real de la cobertura.** Las pruebas son numerosas y en general están escritas
contra el comportamiento, no contra la implementación. Hay dos excepciones concretas, ya
listadas: C4 (nombre que afirma más que el cuerpo) y C2 (prueba que fija el
comportamiento defectuoso). Pero el problema de fondo es otro:

> **Todo lo verificado en estas tres fases es simulado.** Ninguna prueba automática toca
> Moodle real. La única verificación real fue manual: la generación del plan durante la
> fase 2.1 y el `--whoami` de esta sesión.

**Casos no cubiertos, por orden de importancia:**

1. Nombres académicos con saltos de línea, URLs o longitud extrema (C1) — **el hueco más
   grave**
2. Estado intermedio de una sincronización de contenidos interrumpida (C5)
3. Comportamiento de reintento ante `MoodleIdentityError` a través del scheduler (C3, C14)
4. Coherencia entre el encabezado del plan y la ventana que imprime (C2)
5. `MOODLE_EXPECTED_USERID` malformado más allá de `"not-a-number"`: `"²"`, dígitos
   Unicode, cero inicial (C6, C7, C8)
6. `fileurl` repetido entre cursos (C12)
7. Dos tareas del mismo curso con idéntica hora de vencimiento (C9)
8. Material retirado observado en datos reales (C15)

---

## F. Documentación

| Punto | Estado |
|---|---|
| `docs/security-backlog.md` marca SEC-010 **RESUELTO 2026-11-28** | Correcto |
| `docs/deployment.md` cubre `MOODLE_EXPECTED_USERID` y `--whoami` (líneas 125, 140, 150) | Correcto |
| `.env.example` incluye la variable | Correcto |
| `docs/operations.md` documenta `--weekly-plan`, sus secciones y sus dos límites | Correcto y útil |
| Límites del plan documentados (recursos `url`, estado sin confirmar) | Correcto |
| A-08 descrito en `docs/moodle-api.md` con la causa y el camino de cierre | Correcto en contenido |
| **A-05, A-08, DEC-066, DEC-072 no definidos bajo control de versiones** | **C21** |
| `docs/operations.md:408` «Lee **solo** la base de datos local» | Impreciso respecto a escrituras (C18) |
| El mensaje de `8d291a6` afirma que la identidad no se reintenta | **Falso** (C3) |
| El comentario de `NEW_MATERIAL_DAYS` afirma una cadencia inexistente | **Falso** (C11) |

DEC-072 es, por lo demás, coherente con el código: las cifras que cita (≈100 materiales
falsamente nuevos, 3 reales, 75 de 100 recursos sin fecha) las reproduje y coinciden.

---

## G. Datos temporales de la prueba real

**Ubicación exacta:**
`C:\Users\User\AppData\Local\Temp\claude\2b1be2ca3593d7c4\bd8cff92-d2ec-4b2d-b8d6-4677be617710\scratchpad\`

**Contenido, por recuento y sin extraer valores:**

| Ruta | Contenido |
|---|---|
| `plan-run/agente_u.sqlite3` | 876 KB. 8 cursos, 39 tareas, 39 estados de entrega, **70 calificaciones**, 32 eventos, 440 módulos, 969 ficheros de curso, 100 recursos, **50 documentos con texto extraído**, y `moodle_users` con **1 fila** (identidad personal: username y nombre completo) |
| `plan-run/originals/` | **100 ficheros descargados** del contenido real de los cursos, direccionados por contenido (sin extensión) |
| `plan-run/agente_u.sqlite3.lock` | Vacío |
| `plan-semanal.txt`, `plan-check.txt`, `plan-final.txt` | El plan generado: nombres de cursos, vencimientos y **4 calificaciones reales** |
| `scheduler-plan.toml` | Configuración derivada. **Sin secretos** (el proyecto nunca pone credenciales en TOML) |
| `moodle-funcs.json` | 16 KB. Catálogo de funciones de la API; no contiene datos académicos |
| `freeze-antes.txt` | Listado de dependencias de SEC-015; sin datos personales |

**Total:** ~6,9 MB.

**Riesgo de conservarlo.** Moderado y acotado. Son datos académicos y personales reales
del usuario, en claro, en una carpeta temporal del perfil de Windows — no en OneDrive, no
en el repositorio, y `git status` está limpio, así que nada de esto puede entrar en un
commit por accidente. El riesgo real no es la exfiltración sino la permanencia: una copia
no gestionada de material académico, texto extraído e identidad, fuera del único lugar
donde el proyecto sabe borrar (`--purge`).

**Recomendación concreta de limpieza — pendiente de tu autorización, no ejecutada:**

1. **Borrar** `scratchpad/plan-run/` completo (base + 100 originales + lock). Es lo único
   que contiene datos académicos y personales, y ya no es necesario: regenerarlo cuesta
   una sincronización de 52 s.
2. **Borrar** `plan-semanal.txt`, `plan-check.txt` y `plan-final.txt`. La copia que
   querías conservar ya está en
   `C:\Users\User\OneDrive\Desktop\plan-semanal-2026-11-23.txt`. Conviene decidir
   aparte si esa copia debe vivir en una carpeta sincronizada con la nube, dado que
   contiene 4 calificaciones reales.
3. **Conservar** `scheduler-plan.toml`, `moodle-funcs.json` y `freeze-antes.txt`: sin datos
   personales y útiles para reproducir la auditoría.

No he borrado nada ni he copiado estos datos a ninguna otra ubicación.

---

## H. Plan de corrección

**Orden recomendado, con dependencias:**

**Bloque 1 — antes de publicar la fase 2.1**

1. **C1** · aplicar `sanitize_field()` en el plan (o extraerla a módulo compartido) + las
   tres pruebas. *Sin dependencias. Es el bloqueo real.*
2. **C2** · decidir título frente a ventana. *Requiere tu decisión de producto, y conviene
   tomarla junto al diseño de la fase 2.1b, que determina si el plan es semanal fijo o a
   demanda.*

**Bloque 2 — antes de confiar en el sistema a medio plazo**

3. **C5** · invertir el orden de escritura en `sync_course_contents` (ficheros → módulos →
   secciones) + prueba del estado intermedio. *Barato, bajo riesgo, elimina un fallo
   silencioso que además bloquea la ingestión.*
4. **C3 + C4** · tratar `MoodleIdentityError` como no reintentable y corregir la prueba
   engañosa. *Van juntas: la prueba debe comprobar lo que se corrija.*

**Bloque 3 — robustez y coherencia, sin urgencia**

5. **C6 + C7 + C8** · validación ASCII del userid y comparación entera en `--whoami`. *Las
   tres son el mismo tipo de descuido, convienen en un solo cambio.*
6. **C12** · restringir el curso en la subconsulta de vigencia. *Barato; cierra un
   invariante no declarado.*
7. **C21** · resolver la trazabilidad de A-05/A-08/DEC-*. *Decisión tuya: versionar el
   registro o mantener una tabla de identificadores en `docs/`.*

**Bloque 4 — puede esperar**

8. **C10** junto al diseño de 2.1b (partir frente a truncar).
9. **C11** · ajustar el comentario o implementar la cadencia.
10. **C18** · precisar el texto de `operations.md`; opcionalmente WAL o `busy_timeout`.
11. **C19 + C20** · filtrar por usuario y almacenar los estados de nota. *Latentes hoy;
    importan cuando entre el RAG, porque ahí `grade_raw` y el texto extraído sí se
    consumen.*
12. **C9, C13, C14, C15, C16, C17, C22** · constancia; actuar si cambia el contexto.

**Alcance mínimo para desbloquear la publicación de la fase 2.1:** C1 y C2.

---

## I. Estado de Git

```
HEAD            51c5824  Read each course's materials once, not twice
origin/main     37c6e46  Show material Moodle no longer lists, marked rather than hidden (A-05)
Árbol           limpio (0 cambios) antes de este informe
```

**Commits implicados:**

| Commit | Fase | Publicado |
|---|---|---|
| `8d291a6` | SEC-010 | **Sí**, en `origin/main` |
| `37c6e46` | A-05 / 2.2 | **Sí**, en `origin/main` |
| `d93f9a0` | Plan semanal 2.1 | **No** — pendiente |
| `51c5824` | Limpieza del plan | **No** — pendiente |

**Pendiente de publicar:** `d93f9a0` y `51c5824`. El `git push` de la sesión anterior fue
denegado por el clasificador del modo automático, no por el proyecto.

**Ficheros sin seguimiento:** ninguno antes de este informe. Este documento
(`AUDITORIA-2026-11-28.md`) queda sin seguimiento y sin comitear, conforme a tus
instrucciones.

**Cambios ajenos a las tres fases:** solo uno, C22 — `docs/moodle-api.md` (204 líneas)
viajó dentro del commit de SEC-010. No hay ningún otro cambio colateral: los cuatro
commits tocan exclusivamente ficheros de sus fases.

---

## J. Decisión recomendada

**Aprobaría:**

- **SEC-010** en su mecanismo central. Verifica antes de escribir, en el único punto de
  entrada real, en cada llamada, y falla cerrado ante una respuesta sin `userid`. Está
  documentado en despliegue y marcado como resuelto en el backlog. Las correcciones
  pendientes son de robustez y de veracidad documental, no del control.
- **A-05** en su mecanismo central. Una sola definición de vigencia compartida por las dos
  capas, con la trampa obvia (`resources.last_synced_at`) identificada y cubierta por una
  prueba que la fija. La rama `url` está correctamente acotada por curso.
- **La estructura y el determinismo del plan semanal.** Aislamiento entre cursos correcto,
  salida reproducible byte a byte, sin efectos secundarios, y la corrección
  `posted_at` frente a `ingested_at` bien razonada con su hueco declarado en lugar de
  disimulado.

**Bloquearía:**

- **La publicación de la fase 2.1 hasta corregir C1.** No por rigor formal: el plan
  semanal es el primer entregable que el estudiante va a tratar como autoritativo, y hoy
  un nombre de tarea puede fabricar una sección de calificaciones falsa con un enlace de
  phishing. El control que lo evita ya existe en este repositorio desde SEC-004 y
  simplemente no se reutilizó.
- **El envío del plan por Telegram (fase 2.1b) hasta corregir C1 y decidir C10.**

**Corregiría antes de seguir construyendo encima:**

- **C2**, porque cada plan que se genere mientras tanto lleva un encabezado falso, y
  porque la prueba actual fija ese comportamiento como si fuera el deseado.
- **C5**, porque es barato, porque el fallo es silencioso y porque además detiene la
  ingestión de un curso entero sin que nada lo reporte.
- **C3 y C4**, porque una afirmación falsa en un registro de decisiones de seguridad vale
  menos que ninguna, y porque la prueba que la respalda da confianza sin darla.

**Puede esperar:** C6–C9, C11, C12, C16–C20, C22.

**¿Es seguro publicar estos cambios?**

- `8d291a6` y `37c6e46` **ya están publicados**. No recomiendo revertirlos: sus mecanismos
  centrales son correctos y los hallazgos son de seguimiento. Entran como correcciones.
- `d93f9a0` y `51c5824` **no los publicaría todavía**. El código es correcto en su
  camino principal, pero C1 es un hueco de seguridad en un camino de salida nuevo, con
  prueba de concepto reproducida, y el arreglo es pequeño. Publicar después de C1 y C2,
  no antes.

---

*Informe de inspección. No se modificó código, documentación, configuración, base de datos
ni estado de Git durante esta auditoría. Ningún dato temporal fue borrado ni copiado.*
