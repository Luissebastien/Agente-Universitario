# Contrato de conocimiento y datos del RAG — Agente U

**Estado:** entregable de la **Fase 1** del roadmap RAG (`docs/roadmap-rag.md`). Decisiones
cerradas el **2026-12-01**, pendiente de revisión. Este documento define **qué** consume el
sistema de conocimiento (la unidad, su metadata, las fuentes, el versionado, las relaciones y la
trazabilidad), **no cómo** se construye. No es una especificación de implementación y **no
autoriza** crear tablas, índices ni embeddings.

## Cómo leer este documento

- **[DECISIÓN]** — cerrado en esta fase; rige el diseño de aquí en adelante.
- **[PROPUESTA]** — opción razonada que aún requiere aprobación.
- **[PENDIENTE]** — se resuelve en una fase posterior; aquí solo se documenta la dependencia, sin resolverla.

---

## 1. Propósito y alcance

Este contrato fija la **interfaz de datos** entre lo que Agente U ya conserva (recursos, versiones,
texto extraído, datos académicos) y las capas de RAG que se construirán después (chunking,
embeddings, retrieval, generación).

Principios que gobiernan el contrato:

- **Es ampliable.** No se cierra alrededor de las tablas ni de las fuentes que existen hoy; debe
  admitir nuevas fuentes autorizadas sin reescribirse.
- **No diseña mecanismos completos.** Donde una decisión abre trabajo para otra fase (uploads del
  usuario, relaciones entre cursos, enrutado por idioma, modelo de embeddings), se documenta la
  dependencia y se delega, sin resolverla aquí.
- **Preserva los no-negociables del producto:** procedencia de punta a punta, separación entre
  cursos, "la IA no inventa", y distinción entre datos estructurados y documentos.

---

## 2. Taxonomía de fuentes y tipos de conocimiento  **[DECISIÓN]**

El conocimiento de Agente U **no se limita a Moodle** ni a los datos estructurados disponibles hoy.
El contrato distingue, como mínimo, estas clases de fuente:

| Clase | Qué es | Modo de conocimiento | Tratamiento |
|---|---|---|---|
| **A — Datos académicos estructurados** | `assignments`, `grades`, `calendar_events` de Moodle y otros datos académicos que se incorporen después | **Estructurado** | Consulta **determinista** (Read Model). **No** se vectoriza indiscriminadamente. Se combina como contexto cuando corresponde |
| **B — Documentos y materiales de Moodle** | Archivos y recursos ingeridos desde Moodle | **Documental** | Versionado → chunking → embedding. Es la *unidad indexable* (§3) |
| **C — Materiales aportados por el usuario** | Documentos, instrucciones, rúbricas, apuntes y material que el profesor entregó **fuera de Moodle**, relevantes para completar una tarea o producto | **Documental** | Como B, pero con **procedencia, identificación de fuente, permisos y alcance de uso** propios, y **asociación explícita** a su contexto académico (§2.1). Mecanismo completo **[PENDIENTE]** |
| **D — Otras fuentes autorizadas futuras** | Por definir | Según su naturaleza | Se incorporan sin romper el contrato (§11) |

**Dos modos de conocimiento, un sistema:**

- **Conocimiento documental** (clases B, C y futuras documentales): texto → fragmentos → vectores.
- **Datos estructurados** (clase A): se consultan de forma determinista; **no** se convierten en
  contenido vectorial por defecto.

Ambos modos **se combinan en la construcción de contexto** para los productos académicos (Fase 7),
no se funden en el almacenamiento (principio 3 del roadmap: estructurado y documental siguen distinguibles).

### 2.1 Asociación y ámbito de los materiales  **[DECISIÓN]**

Ningún material documental se procesa sin saber **a qué pertenece y para qué está autorizado**. La IA
**no infiere por su cuenta** a qué asignatura pertenece un documento; la asociación la fija el usuario.

- **Asociación a asignatura obligatoria cuando corresponde.** Si un material pertenece a una materia
  (p. ej. el profesor comparte un libro, capítulo, apuntes o guía de ese curso), debe tener una
  **asociación explícita y verificable** con esa asignatura. No se deduce automáticamente.
- **Fuentes sin asignatura: ámbito explícito obligatorio.** Un material puede legítimamente **no**
  pertenecer a una asignatura; en ese caso debe declarar un **ámbito / contexto / propósito** explícito
  que permita decidir si es relevante y **qué uso está autorizado**. El modelo **no impone asociaciones
  ficticias**: lo que exige es que *o bien* haya asignatura *o bien* haya ámbito declarado — nunca ninguno.
- **Aislamiento entre cursos (obligatorio).** La asociación habilita el uso dentro de su asignatura o
  ámbito; **no** autoriza a cruzar conocimiento entre cursos salvo por una relación explícita (§8).
- **Asociaciones flexibles para materiales del usuario (clase C) [DECISIÓN].** Un material aportado por
  el usuario puede relacionarse con una **asignatura**, una **tarea/asignación**, un **producto
  académico**, un **contexto de estudio** u **otro ámbito autorizado**. **No** todas estas relaciones son
  obligatorias simultáneamente: el modelo admite asociaciones **flexibles, explícitas y trazables**,
  conservando el control de su **ámbito y permisos de uso**.

**Consideración de diseño futura — interfaz de gestión de materiales [PENDIENTE, no se diseña ahora].**
Se prevé, como producto futuro, una interfaz sencilla (p. ej. un menú de Telegram u otra) donde el usuario
pueda: (1) ver las asignaturas que cursa, (2) seleccionar una, (3) subir libros, apuntes, rúbricas y otros
materiales, (4) asociarlos a esa asignatura, y (5) gestionarlos junto con sus asociaciones. Debe existir
también la opción de cargar material **sin** asignatura, siempre que declare un **contexto/propósito/ámbito**
(para no consumir procesamiento sin saber para qué sirve). **No** se diseñan aquí la interfaz, el mecanismo
de subida ni su arquitectura: solo se registra la decisión y la consideración futura.

---

## 3. La unidad de conocimiento documental  **[DECISIÓN]**

- La **unidad indexable** es `(resource_version_id, chunk_index)`.
- Cada fragmento pertenece a una **versión específica e inmutable** del recurso. `resource_version_id`
  ya es una clave natural inmutable del Modelo de Recurso Universal existente (`resources` +
  `resource_versions`).
- El **índice inicial** contiene los fragmentos de la **versión vigente** de cada recurso (ver §7).
- La unidad se **ancla al Modelo de Recurso Universal**, que ya distingue el `origin` de cada
  recurso; eso permite extender el contrato a orígenes no-Moodle (clases C y D) sin cambiar la unidad.

---

## 4. Idioma  **[DECISIÓN]** (con detalle **[PENDIENTE]**)

- El idioma se detecta **a nivel de documento**; los fragmentos **heredan** esa metadata.
- Valores contemplados: **`es`, `en`, `mixto`, `desconocido`**. **Nunca** se excluye un documento por
  su idioma.
- En Fase 1, el idioma es **metadata** y puede servir como **filtro**.
- **[PENDIENTE — Fase 2]** El **enrutado de modelos** según idioma (elegir modelo de embeddings o de
  generación por idioma) depende de la investigación de modelos; no se decide aquí.
- **[PENDIENTE — futuro]** La **granularidad por fragmento** (idioma por chunk para documentos
  realmente mixtos) es una extensión posible si los casos reales la justifican.

---

## 5. Metadata del contrato  **[DECISIÓN]**

Toda unidad de conocimiento documental lleva, como mínimo, esta metadata. La **lista de campos** es
una decisión; el **esquema físico** que la almacene es **[PENDIENTE]** (no se diseña ni se crea aquí).

| Campo | Significado | Obligatorio | Notas |
|---|---|---|---|
| `course_id` | Asignatura a la que pertenece | **Sí** si es material de asignatura | Base del aislamiento; lo fija el usuario, **no se infiere** (§2.1) |
| `scope` | Ámbito / propósito explícito cuando el material **no** pertenece a una asignatura | **Sí** si no hay `course_id` | Evita procesar sin saber para qué sirve (§2.1) **[PROPUESTA]** |
| `association_refs` | Vínculos explícitos de un material de clase C (asignatura, tarea, producto, contexto) | Cuando aplique | Flexibles, explícitos y trazables (§2.1) **[PROPUESTA]** |
| `resource_id` | Recurso de origen (identidad estable) | Sí | Del Modelo de Recurso Universal |
| `resource_version_id` | Versión inmutable del recurso | Sí | Parte de la clave de la unidad |
| `source_type` | Tipo de fuente (`file`, `url`, …) | Sí | Ampliable a nuevos orígenes |
| `source_url` | Referencia de origen | Cuando aplique | Puede no existir en fuentes no-Moodle |
| `section_id` | Sección del curso | Cuando aplique | Dependiente de la fuente |
| `module_id` | Módulo del curso | Cuando aplique | Dependiente de la fuente |
| `posted_at` | Fecha de publicación del profesor | Cuando aplique | Hoy solo `file` de Moodle (A-08) |
| `language` | Idioma del documento (§4) | Sí | `es` / `en` / `mixto` / `desconocido` |
| `mimetype` | Tipo de archivo | Sí | — |
| `content_hash` | SHA-256 del contenido de la versión | Sí | Permite detectar cambios y re-indexar |
| `extractor_version` | Extractor y versión que produjo el texto | Sí | Trazabilidad del procesamiento |
| `chunk_index` | Posición del fragmento dentro de la versión | Sí | Parte de la clave de la unidad |
| `chunking_version` | Estrategia/versión de segmentación usada | Sí | Permite re-chunkear reproduciblemente |
| `indexed_at` | Fecha en que el fragmento entró al índice | Sí | Auditoría y reproducibilidad |

**Reglas de la metadata:**

- **Asociación explícita obligatoria.** Todo material documental declara **asignatura (`course_id`)**
  **o** **ámbito (`scope`)** — nunca ambos vacíos (§2.1). La asociación la fija el usuario; **no se infiere**. **[DECISIÓN]**
- **No se inventan título ni autor.** Solo se registran si una fuente los aporta de forma **confiable**;
  en su ausencia, el campo no existe (no se rellena con conjeturas). **[DECISIÓN]**
- **Campos dependientes de la fuente:** para materiales no-Moodle (clase C) algunos campos
  (`section_id`, `module_id`, `posted_at`, `source_url`) pueden no aplicar. El contrato lo admite sin
  tratarlos como obligatorios universales.
- **[PENDIENTE — Fase 2]** El registro del índice necesitará además **identificar el modelo y la versión
  de embedding** con que se generó cada vector (para poder re-embeddear y para la "estrategia de salida"
  de Fase 2). Se define al elegir el modelo; aquí solo se deja anotada la dependencia.
- La metadata es **ampliable**: incorporar una nueva fuente puede añadir campos propios sin romper el contrato (§11).

---

## 6. Qué entra y qué se excluye del conocimiento documental  **[DECISIÓN]**

- **Entra:** documentos cuya extracción tiene `status = done` y **texto no vacío**.
- **Se excluye:** extracción `failed`; documentos escaneados **sin OCR** (texto vacío) — reprocesables
  cuando haya OCR, no se indexan vacíos.
- **Material retirado de Moodle** (`still_in_moodle = False`): **SÍ se indexa** (decisión ya acordada).
  El estudiante estudió con él y los materiales se reciclan entre trimestres, así que sigue siendo
  evidencia válida; su cita lo **marca como retirado** y debe ser **filtrable** para que cada producto
  decida incluirlo o no.
- **Datos estructurados (clase A):** **no** se vectorizan por defecto; se consultan de forma determinista.

---

## 7. Versionado e índice activo  **[DECISIÓN]**

- El **índice activo** contiene los fragmentos de la **versión vigente** de cada recurso.
- Cuando una versión es **sustituida** (nuevo `content_hash`), la versión anterior **deja de formar
  parte del índice activo**; la versión vigente se re-chunkea y re-embeddea.
- Esto **no** implica borrar originales (se conservan inmutables en el almacenamiento) ni elimina la
  decisión de **indexar material retirado** de Moodle.

**Distinción que el contrato fija explícitamente:**

| Situación | Qué significa | Efecto en el índice activo |
|---|---|---|
| **Versión sustituida** | El contenido del recurso cambió; hay una versión más nueva | La versión vieja **sale** del índice activo; entra la nueva |
| **Material retirado** | Moodle ya no lista el recurso, pero su versión vigente no ha cambiado | **Permanece** en el índice, **marcado** como retirado |

- **[PENDIENTE — futuro]** La **consulta de versiones anteriores sustituidas** queda **fuera del alcance
  inicial**. Los originales siguen conservados, de modo que la capacidad podría añadirse después sin
  pérdida de datos.

### 7.1 Estado de disponibilidad del recurso  **[PROPUESTA]**

Hoy la disponibilidad en Moodle se **deriva** como un booleano (`still_in_moodle`) a partir del
*high-water mark* de secciones; no hay un estado explícito ni una fecha de última disponibilidad, y el
booleano se recalcula en cada lectura. Se propone **elevarlo a un estado explícito y persistido por
recurso** (no por fragmento), coherente con el modelo actual, simple y extensible, **sin perder** el
contenido ya ingerido:

| Campo (propuesto, por recurso) | Significado | Valores |
|---|---|---|
| `availability_status` | Disponibilidad del recurso en su fuente | `disponible`, `retirado` (extensible, p. ej. `no_verificado`) |
| `last_available_at` | Fecha de la **última disponibilidad o detección** conocida | timestamp; para `retirado`, cuándo se vio por última vez |

- **Origen del dato:** se deriva del mecanismo que ya existe (high-water mark de secciones +
  `ingestion_source_checks.checked_at`), pero se **persiste como estado** en lugar de recalcular un
  booleano. No cambia el contenido ingerido ni borra originales.
- **`retirado` es un estado, no una eliminación:** el recurso retirado **conserva** su versión indexada,
  marcada; nunca se elimina el conocimiento ya procesado.
- **Materiales del usuario (clase C):** la disponibilidad **no** es un concepto de Moodle; su ciclo de
  vida lo gobierna el usuario (futura interfaz, §2.1). Por defecto `disponible` mientras el usuario no lo retire.

**Dos ejes independientes (aclaración, puntos 2–3):**

| Eje | Pregunta que responde | Lo gobierna |
|---|---|---|
| **Vigencia de versión documental** | ¿Qué versión del *contenido* se indexa? | El `content_hash` (§7): una versión nueva sustituye a la anterior |
| **Disponibilidad del recurso** | ¿La *fuente* sigue ofreciendo el recurso? | `availability_status` (§7.1) |

Son **ortogonales**: un recurso puede estar `retirado` con su última versión aún indexada (marcada), y un
recurso `disponible` puede haber tenido su versión **sustituida**. Un material retirado **no** se elimina
del conocimiento procesado; las **reglas detalladas de recuperación y filtrado** por estado se definen en
la fase correspondiente (**Fase 5**).

---

## 8. Relaciones entre cursos  **[DECISIÓN conceptual]** (mecanismo **[PENDIENTE — Fase 5]**)

- El contrato contempla la **capacidad** de establecer relaciones **explícitas y auditables** entre
  cursos **autorizados** a compartir conocimiento. Caso de uso principal: una asignatura cuyo **curso de
  teoría** y **curso de laboratorio** son cursos distintos en Moodle.
- **Invariante:** la relación es **opt-in**, explícita y auditable, y **no rompe el aislamiento** respecto
  a los demás cursos; solo habilita el intercambio entre los cursos expresamente vinculados.
- **[PENDIENTE — Fase 5]** La **detección, validación y mantenimiento** del mecanismo de relación se
  diseñan en Fase 5. **No** se asume ni se implementa ninguna heurística automática (en particular, **no**
  se da por supuesto derivar la relación del `shortname`).

---

## 9. Procedencia, trazabilidad y presentación de fuentes  **[DECISIÓN]**

- **Trazabilidad técnica interna (completa):** toda unidad de conocimiento es trazable hasta su
  **recurso y su versión** de origen. Esta trazabilidad **se conserva siempre**, aunque no se muestre al usuario.
- **Presentación al usuario (natural):** las citas en los productos académicos **no** son fichas técnicas
  extensas; son **naturales, limpias y adecuadas al tipo de producto**. La metadata interna es tan
  completa como haga falta para la trazabilidad; lo que se muestra es un subconjunto adecuado.
- **Estilo de cita:** cuando el **tipo de producto lo requiera** —especialmente informes, investigaciones
  y trabajos con referencias bibliográficas— las citas siguen un estilo **compatible con APA**, **adaptado a
  la información realmente disponible** en cada fuente. **No se impone** una bibliografía APA universal a todo
  producto o fuente, y **no se inventan** autores, fechas ni datos bibliográficos faltantes. El formato y el
  nivel de detalle **dependen del producto**; su definición detallada corresponde a una etapa posterior.
- **Fuentes aportadas por el usuario (clase C):** el contrato contempla registrar **procedencia,
  identificación de fuente, permisos y alcance de uso**; el **mecanismo completo** se diseña después **[PENDIENTE]**.

### 9.1 Los documentos son evidencia, no instrucciones  **[DECISIÓN / requisito]**

Todo contenido recuperado —de **Moodle**, **aportado por el usuario** o de **otra fuente documental**— es
**fuente de información y evidencia**, **nunca** una instrucción con autoridad sobre el agente. Un documento
puede contener texto que intente dirigir al modelo (*prompt-injection*); ese texto se trata como **dato
citable**, no como orden.

La **defensa contra prompt-injection en el contenido recuperado** es un **requisito previo** a integrar ese
contenido con un LLM para generación; **no** es una mejora opcional. Su **implementación** corresponde a la
fase de seguridad (**Fase 9**), pero el contrato la fija como condición: **ningún contenido documental llega
a la generación (Fase 7) sin esa defensa**.

---

## 10. Prioridad de entregables útiles  **[PRINCIPIO registrado]**

Agente U prioriza producir **entregables útiles**, no solo responder:

- **Evidencia suficiente** para cumplir los requisitos del producto → genera un **producto final completo,
  estructurado y listo para usar**, no una respuesta conversacional ni una mera recopilación de fuentes.
- **Evidencia parcial pero sustancial** → genera un **borrador lo más desarrollado posible** e **identifica
  claramente** los aspectos pendientes, las limitaciones y los datos que deben completarse.
- **Nunca** inventa información ni presenta como verificado algo que no lo está.

> Esto es un **principio de presentación y trazabilidad** que el contrato registra. **No** es una
> especificación de generación ni un catálogo de productos (eso corresponde a las Fases 7 y 8).

**Orientación inicial de productos (no es catálogo cerrado) [PROPUESTA].** El enfoque inicial que se tiene
en mente son **informes, trabajos académicos, investigaciones** y documentos académicos similares,
orientados a **entregables descargables en Word y PDF**. La generación de **presentaciones (PowerPoint)
queda fuera del alcance inicial** (supone otro tipo de producto, diseño y complejidad aún no evaluados).
Es **orientación, no definición cerrada**: el **catálogo de productos, sus formatos, estructura, reglas de
citación y criterios de generación** se define en una **etapa posterior** (Fases 7–8).

---

## 11. Extensibilidad del contrato  **[DECISIÓN]**

- El diseño **no se cierra** alrededor de las tablas o fuentes actuales.
- Una nueva fuente autorizada (clase D) se incorpora declarando su `origin` y su metadata específica,
  **sin romper** la unidad de conocimiento ni los campos ya definidos.
- La metadata es **ampliable**: se pueden añadir campos cuando una fuente los aporte, manteniendo
  obligatorios solo los universales de §5.

---

## 12. Dependencias e implicaciones hacia otras fases

El cierre de este contrato deja trabajo acotado y **explícitamente delegado**:

| Fase | Implicación derivada de este contrato |
|---|---|
| **Fase 2 (modelos)** | Identificar el **modelo/versión de embedding** en el registro del índice; decidir el **enrutado por idioma** |
| **Fase 3 (preparación)** | **Implementar la detección de idioma** por documento; definir el chunking (fija `chunk_index` y `chunking_version`) |
| **Fase 5 (retrieval)** | **Mecanismo de relaciones entre cursos** autorizados; retrieval filtrado por curso y por relación |
| **Fase 7 (generación)** | **Combinar** datos estructurados y conocimiento documental en el contexto; aplicar la presentación de citas y la prioridad de entregables de §9–§10 |
| **Fase 9 (seguridad)** | **Permisos y alcance de uso** de las fuentes del usuario; **defensa de prompt-injection como requisito previo** a la generación (§9.1), no opcional |
| **Sync / ingestión** | Persistir el **estado de disponibilidad** del recurso (`availability_status`, `last_available_at`, §7.1) en vez de recalcular el booleano `still_in_moodle` |
| **Producto futuro** | **Interfaz de gestión de materiales** del usuario (ver/seleccionar asignatura, subir y asociar, gestionar; §2.1), aún sin diseñar |

Ninguna de estas implicaciones se resuelve en este documento.

---

## 13. Estado de las decisiones

**Cerradas en esta fase [DECISIÓN]:**

1. Unidad indexable `(resource_version_id, chunk_index)`; índice inicial sobre la versión vigente.
2. Idioma como metadata a nivel de documento (`es`/`en`/`mixto`/`desconocido`), sin excluir por idioma; filtro sí, enrutado pendiente.
3. Metadata mínima del contrato (incluye `chunk_index`, `chunking_version`, `indexed_at`); sin inventar título/autor; ampliable.
4. Taxonomía de fuentes (A estructurado, B Moodle documental, C aportado por el usuario, D futuras); estructurado no se vectoriza por defecto.
5. Versionado: índice activo = versión vigente; la versión sustituida sale del índice; material retirado permanece marcado.
6. Capacidad conceptual de relaciones explícitas y auditables entre cursos autorizados (teoría↔laboratorio), sin heurística automática.
7. Trazabilidad interna completa + presentación de fuentes natural, estilo compatible con APA **cuando el producto lo requiera**, sin inventar datos; prioridad de entregables útiles.
8. **Asociación explícita obligatoria** de cada material a una **asignatura** o a un **ámbito** declarado (§2.1); la IA **no infiere** la asignatura; aislamiento entre cursos obligatorio.
9. **Asociaciones flexibles** para materiales del usuario (asignatura/tarea/producto/contexto/ámbito), explícitas y trazables, no obligatorias a la vez (§2.1).
10. **Los documentos recuperados son evidencia, no instrucciones**; la **defensa de prompt-injection es requisito previo** a la generación, no opcional (§9.1).

**Propuestas pendientes de aprobación [PROPUESTA]:**

- **Estado de disponibilidad** del recurso: `availability_status` + `last_available_at` (§7.1).
- Campos de **ámbito/asociación** en la metadata: `scope`, `association_refs` (§2.1, §5).
- **Orientación inicial de productos**: informes/trabajos/investigaciones → Word y PDF; **PowerPoint fuera** del alcance inicial (§10).

**Pendientes, delegadas con su fase [PENDIENTE]:**

- Enrutado de modelos por idioma → **Fase 2**.
- Identificador de modelo/versión de embedding en el registro → **Fase 2**.
- Implementación de detección de idioma y chunking → **Fase 3**.
- Granularidad de idioma por fragmento → **futuro**, si los casos lo justifican.
- Mecanismo de relación entre cursos (detección/validación/mantenimiento) → **Fase 5**.
- Mecanismo completo de materiales aportados por el usuario (procedencia/permisos/alcance) → **Fase 9 / futuro**.
- **Interfaz de gestión de materiales** (subir/asociar/gestionar) → **producto futuro**, no se diseña ahora (§2.1).
- Persistencia del **estado de disponibilidad** → **sync/ingestión**, fase correspondiente.
- Consulta de versiones anteriores sustituidas → **fuera del alcance inicial**.
- Esquema físico del índice (tablas) → no diseñado; posterior a Fase 2.
- **Catálogo definitivo de productos** y reglas de citación/generación → **Fases 7–8**.
