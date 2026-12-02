# Corrección de hallazgos de auditoría — Agente U

**Fecha:** 2026-11-29 · **Base:** HEAD `51c5824` (fases 2.0/2.1 ya auditadas)
**Alcance:** C1, sync interrumpido (C5), C2, identidad/reintentos (C3+C4), y propuesta de registro de decisiones (C21).
**Estado:** implementado y probado en el árbol de trabajo. **Sin commit, sin push, sin despliegue, sin tocar `.env`, producción ni Moodle real.** Pendiente de tu revisión.

**Suite completa:** `Ran 678 tests in 7.4s — OK (skipped=11)`. Antes eran 646; **+32 pruebas**, todas de comportamiento. Las 11 omitidas son las de integración de siempre (doble barrera de entorno).

---

## A. C1 — Saneado del plan semanal

### Qué se corrigió

El plan ahora reutiliza `sanitize_field()` de SEC-004, el mismo control que ya usaban las notificaciones. El único punto de entrada de texto externo, `_text()`, pasó de:

```python
return html.unescape(value or "").strip()
```

a:

```python
return sanitize_field(html.unescape(value or ""))
```

El orden importa y es deliberado: **primero** se decodifican las entidades HTML, **después** se sanea. Así `&#10;` no cuela un salto de línea y `&#104;ttps://` no cuela un esquema por detrás del defang. `sanitize_field` colapsa todo espacio en blanco a un espacio (elimina saltos de línea → no hay inyección de encabezados ni secciones), desarma esquemas de URL (`https://` → `hxxps://`) y acota a 300 caracteres.

- **Importación directa** de `notifications.reminders` (cero cambios en ese módulo). No hay ciclo: `notifications` no importa `agent`. El acoplamiento `agent → notifications` se asume como coste menor frente a reutilizar el control exacto; si más adelante se quiere desacoplar, es un refactor aparte.

### Campos protegidos

Todos los que vienen de Moodle y se imprimen: **nombre de curso, nombre de tarea** (entregas, sin confirmar y vencidas), **nombre de evento**, **nombre de material** (nuevo y retirado), **nombre de ítem de calificación y valor de la nota**.

### Lógica intacta (requisito explícito)

El texto saneado se usa **solo para mostrar**. La deduplicación del calendario sigue usando los `duedate` numéricos crudos; el filtro de calificaciones sigue leyendo `grade_formatted` crudo (`"-"` como "sin calificar"). Ninguna decisión se toma sobre texto saneado.

### Pruebas adversariales (`SanitizationTests`, 9)

- `test_the_reproduced_attack_forges_no_section` — **el caso reproducido en la auditoría**. Verifica: no aparece un encabezado `Calificaciones:` suelto, no hay `https://` (sí `hxxps://`), y toda la carga cae en **una sola línea**.
- Inyección de líneas; entidades `&#10;` como salto; `&#104;ttps://` tras el defang; `&amp;` legítimo; **todos los campos** (curso, evento, material, nota) y no solo el nombre de tarea; Unicode legible; contenido legítimo intacto (`Taller 3 - Vectores`); nombre de 5 000 caracteres acotado.

### Resultado de la reproducción original

El payload `"Tarea 1\n\n  Calificaciones:\n    - Programacion: 10,00\n    - Visita https://..."` ahora se renderiza como **una línea**: `... — Tarea 1 Calificaciones: - Programacion: 10,00 - Visita hxxps://... ` dentro de la línea de la entrega. Sin sección falsa, sin nota inventada presentada como propia, sin enlace activo. **Neutralizado.**

---

## B. Sync interrumpido (C5)

### Causa

`sync_course_contents()` escribía en **tres transacciones confirmadas por separado** (`upsert_sections` → `upsert_modules` → `upsert_files`), y las secciones —la marca de agua que decide la vigencia— se confirmaban primero. Una interrupción después de ese commit dejaba el sello de sección nuevo por encima de módulos y ficheros con el sello viejo → el Read Model marcaba el curso entero como retirado e Ingestión dejaba de ofrecer sus ficheros, mientras `course_has_contents()` seguía viendo secciones y saltaba la recuperación en el ciclo incremental.

### Solución (mínima)

**Una sola transacción.** Se añadió un parámetro `commit: bool = True` a los tres upserts (los demás llamadores no cambian) y `sync_course_contents` los envuelve en `with self._conn:`, pasando `commit=False`:

```python
with self._conn:
    repo.upsert_sections(self._conn, sections, commit=False)
    repo.upsert_modules(self._conn, modules, commit=False)
    repo.upsert_files(self._conn, files, commit=False)
```

No hay arquitectura nueva ni cambio de almacenamiento. El orden (secciones→módulos→ficheros) se conserva, así que las claves ajenas se satisfacen en cada sentencia.

### Estrategia de consistencia y recuperación

- **Atómico:** una interrupción en cualquier etapa revierte las tres tablas. No existe el estado intermedio.
- **No marca el curso como sincronizado:** en una primera sincronización interrumpida no quedan secciones → `course_has_contents()` es `False` → el siguiente ciclo hace sync completo.
- **No marca válido como retirado:** una re-sincronización interrumpida deja intactos los datos buenos anteriores (rollback), con sellos coherentes entre sí.
- **No omite la recuperación:** como el job falla, su checkpoint no avanza, así que el siguiente ciclo vuelve a detectar y re-sincronizar; y en el caso de primera sincronización, `course_has_contents()` fuerza el full-fetch.
- **Preserva los datos previos** hasta que la nueva sincronización se complete.

### Pruebas (`test_sync_atomicity.py`, 8)

Interrupción en cada etapa (`upsert_sections` / `upsert_modules` / `upsert_files`), afirmando: nada persistido y `course_has_contents` False; la interrupción en módulos **también** revierte las secciones (la ventana exacta del defecto); recuperación con un reintento limpio; una re-sincronización interrumpida **preserva** el snapshot previo intacto; **no marca material válido como retirado** e Ingestión lo sigue ofreciendo; sincronización normal y re-sincronización sin duplicados.

---

## C. Plan semanal (C2)

### Definición del período

Semana **fija de lunes a domingo**, `[lunes 00:00, lunes siguiente 00:00)` en `America/Santo_Domingo`. Ya **no** es una ventana móvil de 8 días (`PLAN_DAYS` eliminado; ahora `WEEK_DAYS = 7`). El título refleja exactamente el período: `Plan de la semana: lunes AAAA-MM-DD a domingo AAAA-MM-DD`. `WeeklyPlan` ahora lleva `period_start` y `period_end` en lugar del `generated_for` ambiguo.

### Tratamiento de vencidas

Nueva sección **"Pendientes vencidas de semanas anteriores"**: tareas con vencimiento **anterior** al lunes de la semana, que Moodle confirma **no** entregadas. Regla de certeza (DEC-013, fail closed): una vencida con estado **desconocido** o **entregada** no se presenta como pendiente — se omite. Orden: más reciente primero (la que acaba de vencer es la más accionable). Una entrega que venció **dentro** de la semana pero antes de hoy sigue en "Entregas de la semana" con su fecha, no en vencidas: no confundir "vencida de semanas anteriores" con "trabajo de esta semana".

La lógica de buckets vive en una sola pasada (`_assignments`), así que los tres grupos y el conjunto de deduplicación del calendario no pueden divergir.

### Zona horaria

`week_start()` opera en la zona del momento dado. Santo Domingo no tiene horario de verano desde 2000, así que la aritmética con `timedelta` es exacta (en una zona con DST sería frágil; queda anotado).

### Pruebas de límites (`DeadlineTests`, `OverdueTests`, `PeriodTests`)

Generación lunes / sábado / domingo → mismo período; lunes siguiente → período siguiente; primer instante del lunes y último día del domingo **dentro**; lunes siguiente **fuera** (no se extiende a 8 días); una entrega ya pasada esta semana sigue contando; entregada / desconocida / vencida-desconocida / vencida-entregada; orden de vencidas; título y contenido coherentes (toda fecha impresa cae dentro del período que anuncia el título).

### Verificado sobre datos reales (solo lectura local, sin llamar a Moodle)

Regenerado desde la base temporal ya sincronizada: el título dice `lunes 2026-11-23 a domingo 2026-11-29`, y la sección de vencidas aflora 5 entregas de laboratorio realmente pendientes, de la más reciente a la más antigua. Dos generaciones consecutivas: **idénticas** (determinismo).

---

## D. Identidad de Moodle (C3 + C4)

### Comportamiento anterior

El bucle de reintentos capturaba `except Exception` sin distinguir, así que `MoodleIdentityError` se reintentaba **3 veces** — contradiciendo el mensaje del commit de SEC-010. La prueba que lo "respaldaba" solo comprobaba `issubclass`, no el reintento que su nombre afirmaba.

### Comportamiento corregido

Señal explícita y desacoplada:

- `jobs.py` define `FatalJobError` (en la frontera que el scheduler ya importa, así que el scheduler no importa ninguna excepción de dominio).
- `MoodleSyncJob.run` traduce `MoodleIdentityError` → `FatalJobError`.
- `scheduler.py` captura `FatalJobError` **antes** del `except Exception` genérico, lo marca `_AttemptFailed(fatal=True)`, y el bucle hace `break` en vez de `continue`.

El job sigue **fallando** (no "éxito"), así que los jobs dependientes (ingestión, extracción) se suprimen exactamente igual que ante un reintento agotado, y la notificación de fallo se envía una vez.

### Reintentos reales (verificado)

- Ante `FatalJobError`: **1 intento**, estado `failed`, dependientes bloqueados, 1 notificación.
- Ante un error recuperable (`RuntimeError`): **3 intentos** (sin cambios).

### Pruebas

- `test_scheduler.FatalErrorTests` (4): no se reintenta; falla y notifica una vez; bloquea dependientes; y el contraste —un error recuperable **sí** se reintenta 3 veces.
- `test_scheduler_jobs`: `MoodleIdentityError` → `FatalJobError` en el job.
- `test_security_controls`: el test engañoso se **renombró** a `test_the_mismatch_is_not_a_moodle_api_error` y su comentario ahora dice que solo comprueba jerarquía y que el no-reintento se prueba por comportamiento en los otros dos sitios.

---

## E. Pruebas

| | |
|---|---|
| Suite completa | **678 pasan, 0 fallan, 11 omitidas** (`OK (skipped=11)`) |
| Omitidas | Integración (Moodle/OCR reales), por doble barrera de entorno — intactas |
| Nuevas (+32) | `test_weekly_plan` 31→50 (+19); `FatalErrorTests` (+4); `test_scheduler_jobs` (+1); `test_sync_atomicity` (+8, archivo nuevo) |
| Modificadas | `test_security_controls` (1 renombrada/aclarada) |
| Regresiones | Ninguna. Las 646 previas que debían seguir pasando, pasan |
| Calidad | Todas afirman comportamiento, no nombres ni jerarquías: cuentas de intentos reales, estado de ejecución, supresión de dependientes, rollback efectivo, texto neutralizado, período vs. título |

Comprobaciones específicas pedidas: sync interrumpido **no** altera el camino normal (`test_a_successful_sync...`, `..._resync_updates_without_duplicating`); plan **determinista** con datos fijos (`test_the_plan_is_deterministic...` + verificación real); plan **no** genera secciones falsas (`SanitizationTests`); período y título **coinciden** (`PeriodTests`).

---

## F. Cambios

```
 src/agent/weekly_plan.py             | 202 +++---   C1 + C2
 src/database/moodle_repository.py    |  21 +      C5 (commit flag)
 src/moodle/sync.py                   |  20 +      C5 (transacción atómica)
 src/scheduler/jobs.py                |  28 +      C3 (FatalJobError + traducción)
 src/scheduler/scheduler.py           |  19 +      C3 (fatal → break)
 docs/operations.md                   |  ~        C2 (doc del período + vencidas + saneado)
 tests/unit/test_weekly_plan.py       | 347 +++    C1 + C2 (reescrito)
 tests/unit/test_scheduler.py         |  46 +      C3 (FatalErrorTests)
 tests/unit/test_scheduler_jobs.py    |  11 +      C3 (identidad→fatal)
 tests/unit/test_security_controls.py |   9 +      C4 (test renombrado)
 tests/unit/test_sync_atomicity.py    | nuevo      C5
```

**Estado de Git:** HEAD sigue en `51c5824`; **nada commiteado**. Árbol: 9 ficheros modificados + 2 sin seguimiento (`test_sync_atomicity.py` y los dos informes `.md`). Sin cambios ajenos al alcance autorizado.

> Nota de proceso: `docs/operations.md` se actualizó porque describía la ventana de 8 días que C2 reemplaza — es completar C2, no un hallazgo nuevo. Todo lo demás se mantuvo dentro del alcance. No se corrigió ningún otro hallazgo de la auditoría (C6–C22 siguen pendientes).

---

## G. Propuesta de registro público de decisiones (C21) — no implementada

**Problema.** `.gitignore` excluye `.ai/`, así que `DEC-066`, `DEC-072`, `A-05`, `A-08` y demás se citan desde código y docs versionados pero **no se pueden resolver** al clonar el repositorio.

**Recomendación: un único archivo versionado `docs/decisions.md`**, y que `.ai/decisions.md` deje de ser la fuente de los identificadores publicados.

- **Ubicación:** `docs/decisions.md` (ya hay precedente: `docs/` contiene `security-backlog.md`, `moodle-api.md`).
- **Formato:** una sección por decisión, encabezado `## DEC-NNN — título (fecha)`, con **Decisión / Razón / Consecuencia** — la misma estructura que ya usa `.ai/decisions.md`, para poder mover el texto sin reescribirlo.
- **Contenido:** **solo** los identificadores que el código o la documentación versionada citan (hoy: la familia `DEC-013`, `DEC-060`–`072`, `A-01`, `A-05`, `A-08`, y referencias `SEC-*` que no tengan ya su sitio en `security-backlog.md`). Nada de datos privados: sin tokens, sin `userid` reales, sin datos académicos personales, sin detalles de la VPS.
- **Cómo evitar una segunda fuente contradictoria (requisito explícito):** no *copiar*, **mover**. El texto canónico de cada decisión referenciada vive en `docs/decisions.md`; `.ai/decisions.md` queda como cuaderno de trabajo privado (borradores, decisiones aún no publicadas, contexto operativo sensible) y, para los IDs ya publicados, **remite** a `docs/decisions.md` en vez de duplicar su texto. Una decisión, un sitio.
- **Mantenimiento:** una decisión se promueve a `docs/decisions.md` en el momento en que código o docs versionados empiezan a citarla. Un chequeo opcional de CI: `grep` de `DEC-\d+` y `A-\d+` en `src/` y `docs/` y fallar si algún ID citado no está definido en `docs/decisions.md`.

**Alternativa más barata** si no se quiere mover texto todavía: una **tabla mínima de identificadores** en `docs/decisions.md` (ID · una línea · dónde se implementa), sin el desarrollo completo. Resuelve la trazabilidad del auditor sin migrar prosa, a cambio de menos contexto.

No implementado, a la espera de tu decisión sobre cuál de las dos y qué IDs incluir.

---

## H. Estado de los hallazgos

| ID | Hallazgo | Estado |
|---|---|---|
| **C1** | Falsificación de estructura en el plan | **RESUELTO Y VERIFICADO** — control reutilizado, 9 pruebas adversariales, reproducción original neutralizada, verificado en salida real |
| **C5** | Sync interrumpido marca retirado / detiene ingestión | **RESUELTO Y VERIFICADO** — transacción atómica, 8 pruebas de interrupción y recuperación en cada etapa |
| **C2** | Título/ventana del plan incoherentes | **RESUELTO Y VERIFICADO** — semana fija lunes–domingo, sección de vencidas, título=período, verificado en datos reales + determinismo |
| **C3** | `MoodleIdentityError` se reintentaba 3 veces | **RESUELTO Y VERIFICADO** — fatal, 1 intento, dependientes bloqueados, probado por comportamiento |
| **C4** | Prueba que afirmaba más que su cuerpo | **RESUELTO Y VERIFICADO** — renombrada + pruebas de comportamiento reales añadidas |
| **C21** | Decisiones no versionadas | **PROPUESTA ENTREGADA** (no implementada, por instrucción) |
| C6–C20, C22 | Resto de la auditoría | **PENDIENTE** — fuera del alcance autorizado, sin tocar |

Ningún hallazgo se declara resuelto sin prueba que lo sustente.

---

## Decisión que te corresponde

Todo está en el árbol de trabajo, sin publicar. Cuando revises:

1. **¿Commit?** Puedo preparar los commits (sugiero separarlos: C1+C2 del plan, C5 del sync, C3+C4 de identidad) cuando lo autorices. Recuerda que el `push` anterior sigue bloqueado por el clasificador del modo automático.
2. **C21:** dime si prefieres el archivo `docs/decisions.md` con texto movido, o la tabla mínima de identificadores, y qué IDs incluir.
3. **C2 — dos matices de producto** que dejé decididos pero conviene que confirmes: (a) las vencidas se muestran **sin límite inferior** (una del inicio del trimestre aparece mientras siga pendiente); (b) el "material nuevo" quedó en ventana móvil de 7 días desde hoy, **no** alineado a la semana fija (lo dejé fuera de alcance; si lo quieres alineado, es un cambio aparte).
