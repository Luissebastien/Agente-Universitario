# Roadmap del sistema RAG de Agente U

**Estado actual:** roadmap de investigación y desarrollo. No representa autorización
para implementar todas sus fases. Es una hoja de ruta para investigar, decidir y
avanzar ordenadamente; cada fase se autoriza por separado.

---

## Qué es y qué no es Agente U (recordatorio de alcance)

Agente U **no** es principalmente un chatbot ni un sistema de avisos de novedades.
Su cadena de valor es:

```
Moodle y otras fuentes autorizadas
  → sincronización y conservación
  → ingestión y procesamiento de documentos
  → preparación de conocimiento
  → sistema de consulta y recuperación (RAG)
  → IA
  → generación de productos académicos útiles
```

El RAG es la **capa de conocimiento reutilizable**. Sus consumidores serán varios
productos académicos (planes, resúmenes, guías, preparación de evaluaciones,
explicaciones…), no una única interfaz de chat. Detectar e ingerir un material no
implica avisar al estudiante de que se publicó: eso es infraestructura, no producto.

---

## Principios rectores (DECISIONES, no negociables en este roadmap)

Estos principios ya rigen el sistema y se mantienen en todas las fases:

1. **Moodle es la fuente de verdad** de los datos académicos.
2. **Los originales se conservan** inmutables; el procesamiento genera *derivados*, nunca los reemplaza.
3. **Datos estructurados y documentos siguen distinguibles** (no se funden en un solo blob).
4. **La procedencia se conserva** de punta a punta: toda afirmación debe poder trazarse al **recurso y su versión** de origen (no se exige la página exacta; ver Fase 1).
5. **Separación entre cursos**: el conocimiento de un curso no contamina a otro. Es un invariante de seguridad, no una opción.
6. **La IA no inventa**: sin evidencia, se dice "no hay evidencia"; nunca se rellena.
7. **El sistema sabe indicar incertidumbre y ausencia de evidencia.**
8. **No implementar complejidad antes de probar que hace falta** (empezar por lo más simple que funcione y medir).
9. **El RAG es reutilizable por varios productos**, desacoplado de cualquier interfaz.
10. **Consultas y generación de productos son consumidores** del sistema de conocimiento, no parte de su núcleo.

---

## Cómo leer este documento

Cada afirmación está etiquetada:

- **[DECISIÓN]** — ya resuelto y vigente en el código (o acordado como principio).
- **[PROPUESTA]** — opción razonada que requiere aprobación; no es un requisito todavía.
- **[PENDIENTE]** — pregunta abierta que debe decidirse antes o durante la fase.

Cada fase declara: **objetivo**, **qué investigar/decidir**, **entregable verificable**,
**criterio de terminado (DoD)**, **dependencias** y si **requiere investigación antes de programar**.

> Las fases están numeradas para referencia, **no** para ejecutarse en ese orden
> estricto. La secuencia recomendada y el grafo de dependencias están al final.

---

## Fase 0 — Evaluación del estado actual *(completada: es un diagnóstico, no desarrollo)*

Inventario factual del código existente (verificado leyendo el repositorio el 2026-11-29).
Fuente del esquema: `src/database/db.py` (constante `_SCHEMA`, SQLite stdlib, sin migraciones,
sin extensiones vectoriales).

### Ya existe y es reutilizable por el RAG **[DECISIÓN]**

| Capacidad | Dónde | Por qué sirve al RAG |
|---|---|---|
| **Modelo de Recurso Universal** | `src/ingestion/` — `resources` (identidad estable `origin+source_type+external_reference`) | Clave natural de cada unidad de conocimiento |
| **Versionado por contenido** | `resource_versions` (`content_hash` SHA-256, `version_number`, `ingested_at`) | Permite re-embeddear **solo** lo que cambió; detección de cambio a nivel de versión ya resuelta |
| **Originales inmutables** | `FilesystemStorage` content-addressed (SHA-256), escritura atómica, dedup gratis | Se puede reprocesar sin volver a descargar |
| **Texto extraído determinista** | `extracted_documents` (append-only, `extracted_text`, `metadata` JSON con `pages`/`method`/`scanned`) | Entrada directa del chunking; metadata para filtros |
| **Procedencia estructurada** | FKs `course_id`/`section_id`/`module_id`, `source_url`, `mimetype`, `size_bytes`, `posted_at`, `ingested_at` | Metadata de cita y de filtrado por curso |
| **Aislamiento por curso** | `course_id` en todo el esquema; `get_course_materials(course_id)` filtra por curso | Base del invariante de no-contaminación |
| **Superficie de lectura única** | `AcademicReadModel` (solo SELECT; `get_course_materials`, `get_extracted_document`) | Punto de integración limpio para el retriever |
| **Pipeline operativo** | `src/scheduler/` con presupuestos, aislamiento por ítem (DEC-048), reintentos acotados, purga de fin de trimestre | El indexado/embedding puede ser otro Job del mismo patrón |

### Necesita mejora antes de confiar en él

- **Detección de idioma** **[DECISIÓN: implementar]**: hoy no se detecta. Los documentos serán
  mayoritariamente **español o inglés**, y el sistema debe saber cuál es cuál (para etiquetar,
  filtrar, enrutar el modelo y no mezclar idiomas en la recuperación). `langdetect` ya está
  disponible; se implementa en la preparación de documentos (Fase 3) y el idioma pasa a ser
  **metadata de cada unidad** del contrato (Fase 1).
- **`posted_at` de recursos `url`** (A-08): Moodle sí da `timemodified` para módulos `url`,
  pero el sync solo guarda la URL. Son ~75 de 100 recursos.

> **Nota — granularidad de página (decidido):** no se persigue cita a nivel de página. La cita a
> nivel de **recurso/documento** (con curso, origen y versión) satisface el no-negociable de
> trazabilidad. No es una mejora diferida: es un requisito **descartado** a propósito.

### No existe en absoluto (lo que el roadmap construye) **[DECISIÓN de hecho]**

Chunking, embeddings, índice vectorial, retrieval, reranking, evaluación de RAG, integración
LLM y construcción de contexto. `src/rag/` y `src/llm/` son **paquetes vacíos**. No hay ningún
SDK de proveedor, ni extensión vectorial de SQLite, ni modelo de embeddings (hay `torch` CPU
por la OCR, pero sin modelos de embedding). **No hay saneado del texto de documentos contra
prompt-injection** (`sanitize_field`/SEC-004 solo cubre campos de notificación, no `extracted_text`).

**DoD (ya cumplido):** este inventario, con rutas concretas y marcas claras de "no existe".

---

## Fase 1 — Contrato de conocimiento y datos del RAG

**Objetivo.** Definir, **sin escribir código**, la "unidad de conocimiento" que el RAG indexa y
consume, su metadata y sus fuentes. **Fase cerrada el 2026-12-01.** El contrato completo vive en
[`docs/rag-contrato-datos.md`](rag-contrato-datos.md); aquí va el resumen para mantener el roadmap coherente.

**Decisiones cerradas [DECISIÓN]:**
- **Unidad indexable** `(resource_version_id, chunk_index)`; el índice inicial usa la **versión vigente** de cada recurso.
- **Cita a nivel de recurso/documento** (curso, origen, versión); **sin página**.
- **Idioma** como metadata **por documento** (`es`/`en`/`mixto`/`desconocido`); sirve de filtro; **nunca** se excluye por idioma.
- **Metadata mínima:** `course_id`, `resource_id`, `resource_version_id`, `source_type`, `source_url`,
  `section_id`, `module_id`, `posted_at`, `language`, `mimetype`, `content_hash`, `extractor_version`,
  `chunk_index`, `chunking_version`, `indexed_at`. Sin inventar título/autor; **ampliable**.
- **Taxonomía de fuentes (no solo Moodle):** datos estructurados de Moodle · documentos de Moodle ·
  **materiales aportados por el usuario** (incl. material del profesor fuera de Moodle) · futuras fuentes.
  Los **datos estructurados no se vectorizan** por defecto: se consultan de forma determinista y se
  **combinan** como contexto.
- **Versionado:** índice activo = versión vigente; una versión **sustituida** sale del índice; el
  **material retirado** de Moodle permanece indexado, **marcado y filtrable**.
- **Relaciones entre cursos:** capacidad conceptual de vínculos **explícitos y auditables** entre cursos
  autorizados (teoría↔laboratorio), **sin** heurística automática.
- **Trazabilidad y citas:** trazabilidad técnica interna completa (hasta recurso + versión); presentación
  de fuentes **natural**, estilo **compatible con APA cuando el producto lo requiera**, **sin inventar** datos;
  **prioridad de entregables útiles** (producto completo si hay evidencia; borrador con lo pendiente marcado si es parcial).
- **Asociación y disponibilidad:** cada material se asocia **explícitamente** a una **asignatura** o a un
  **ámbito** declarado (la IA **no infiere**); el **estado de disponibilidad** del recurso
  (disponible/retirado + última detección) se representa **aparte** de la vigencia de versión. Detalle en el
  contrato (§2.1, §7.1).
- **Documentos = evidencia, no instrucciones:** el contenido recuperado es fuente citable, nunca una orden;
  la defensa de prompt-injection es **requisito previo** a la generación (§9.1, Fase 9).

**Matiz de ranking (retirado) [PROPUESTA]:** no se altera el embedding de un material retirado (un vector
no se "debilita" escalándolo); se aplica una **penalización de vigencia en el *ranking*** —a igual
relevancia, gana el vigente— y la cita lo marca como retirado. Es un detalle de recuperación (Fase 5).

**Pendientes delegadas [PENDIENTE]:** enrutado por idioma y modelo/versión de embedding → Fase 2;
detección de idioma y chunking → Fase 3; mecanismo de relación entre cursos → Fase 5; mecanismo de
materiales del usuario (procedencia/permisos/alcance) → Fase 9; consulta de versiones sustituidas → futuro.

**Entregable:** [`docs/rag-contrato-datos.md`](rag-contrato-datos.md) (redactado, **pendiente de revisión**).
**DoD:** contrato aprobado. **Requiere investigación previa:** no. **Dependencias:** Fase 0.

---

## Fase 2 — Investigación de APIs y modelos de IA ⭐ *(decisión de alto impacto)*

**Esta es la decisión más cara de revertir del roadmap y se trata como fase propia.**
No se elige proveedor por popularidad ni se integra una API por intuición. **No se integra
ni se embeddea nada hasta que esta fase produzca una recomendación documentada.**

**Qué investigar** (cuando se autorice la investigación; **no se realiza ahora**):
- Dos decisiones **separables**: **(a) modelo de embeddings** y **(b) modelo generativo**.
  Pueden ser proveedores distintos.
- **Reranking** **[PENDIENTE]**: evaluar si aporta valor real al volumen de Agente U antes de adoptarlo.
- **Local vs. externo** **[PENDIENTE]**: local evita enviar datos académicos a terceros
  (privacidad) a costa de hardware; externo es más capaz pero implica enviar contenido del estudiante.
- Criterios de comparación: calidad en **español**, análisis de documentos académicos, límite
  de contexto, **coste** (embeddings, re-embeddings, generación), latencia, rate limits,
  disponibilidad, **privacidad / retención / uso para entrenamiento** (crítico: son datos del
  estudiante), facilidad de integración, formatos de entrada, manejo de PDFs, controles de
  seguridad, **dependencia de un proveedor y facilidad de cambio**, compatibilidad con la
  arquitectura actual (stdlib + SQLite), posibilidad de combinar modelos por tarea.

**Criterios de decisión mínimos antes de integrar nada:**
1. Una **matriz comparativa** de opciones con los criterios anteriores.
2. **Coste estimado** por volumen real (≈100 recursos hoy; proyección a más cursos) separando
   coste de embeddings/re-embeddings y de generación.
3. Una **prueba de calidad en español** sobre un set pequeño representativo (no "parece bueno").
4. Una **estrategia de salida**: cómo se cambia de modelo sin rehacer el sistema (la abstracción
   debe permitir reembeddear el corpus con otro modelo).

**[Recurso disponible — para el criterio 3 y para la Fase 6]:** el equipo tiene acceso a estudiantes de
la mayoría de las carreras de INTEC y puede **construir un dataset representativo multi-carrera** para la
prueba de calidad en español y la evaluación del RAG. Debe hacerse **con autorización y cuidado de
privacidad** (son datos de estudiantes; ver Fase 9). Se construye en colaboración cuando esta fase se
autorice; **pendiente de activar**.

**Requiere investigación previa:** sí (es su naturaleza). **Entregable:** `docs/rag-decision-modelos.md`
con recomendación, coste y estrategia de salida. **DoD:** decisión documentada y aprobada; abstracción
de proveedor definida (aún sin implementar). **Dependencias:** Fase 1 (define qué se embeddea).

---

## Fase 3 — Estrategia de preparación de documentos (chunking)

**Objetivo.** Decidir cómo convertir el texto extraído en unidades indexables.

**Qué investigar:**
- Extracción/limpieza/normalización adicionales (hoy ya hay: hojas de cálculo → `" | "`, HTML →
  texto visible con `alt`, truncado a 2 M chars).
- **Segmentación/chunking** **[PROPUESTA]**: tamaño y solapamiento; por tamaño de tokens, por
  estructura o por página. El tamaño depende del tokenizador del modelo elegido (Fase 2).
- **Metadatos por segmento** e **identificación de fuente**. **[DECISIÓN de alcance]:** la cita es a
  nivel de **recurso/documento** (con curso, origen y versión); **no se citan páginas** ni se exponen
  offsets de página (requisito descartado, ver Fase 0/Fase 1). Documentar también el **flujo de
  reprocesamiento y de errores** de documentos nuevos (qué se excluye, qué se marca, nunca inventar).
- **Detección de idioma** **[DECISIÓN: implementar]**: al preparar cada documento se detecta su idioma
  (principalmente `es`/`en`) con `langdetect` (ya disponible) y se guarda como metadata de la unidad
  (Fase 1). Pendiente el detalle de documento vs. chunk y el tratamiento de idioma mixto o desconocido.
- Tablas, PDFs, OCR, multi-formato: reutilizar los extractores existentes; no reconstruirlos.
- **Reprocesamiento y detección de cambios**: al cambiar `content_hash`, re-chunkear y re-embeddear
  esa versión; apoyarse en el versionado existente.
- Documentos incompletos o con error de extracción: excluir o marcar, nunca inventar.

**Requiere investigación previa:** sí. **Entregable:** estrategia de chunking documentada + implementación
de la detección de idioma por documento. **DoD:** un documento real se segmenta de forma **reproducible**,
con metadata correcta (idioma incluido) y cada chunk trazable a su **recurso/documento**. **Dependencias:**
Fase 1 (contrato) y Fase 2 (tokenizador/límites del modelo).

---

## Fase 4 — Embeddings y almacenamiento vectorial

**Objetivo.** Elegir dónde y cómo guardar y buscar vectores. **No se asume que haga falta una base
de datos vectorial independiente.**

**Qué evaluar:**
- **Volumen esperado**: hoy el corpus es pequeño (~100 recursos). A ese volumen, **SQLite + búsqueda
  por fuerza bruta en `numpy`** (ambos ya disponibles, sin instalar nada) puede ser suficiente. **[PROPUESTA]**
- Alternativas si el volumen crece: `sqlite-vec`/`sqlite-vss`, FAISS, u otra (todas requieren
  **instalar dependencias**, hoy restringido).
- Criterios: hardware, coste operativo, mantenimiento, **búsqueda híbrida**, **filtrado por curso y
  metadata** (crítico para el aislamiento), actualización/eliminación de índices (al cambiar versión o
  retirar material), reproducibilidad, recuperación ante fallos.
- **Principio 8 aplicado** **[PROPUESTA]**: empezar con lo más simple (SQLite + `numpy`), **medir**
  latencia y recall, y migrar a una BD vectorial **solo** si se cruza un umbral definido.
- **Interfaz intercambiable** **[PROPUESTA]**: el índice se expone tras una interfaz (buscar/insertar/
  borrar por `course_id`), de modo que pasar de SQLite+`numpy` a una BD vectorial sea un cambio de
  implementación, **no una reescritura**. Esto sostiene la meta de *crecer hoy barato y escalar luego*.
- **Horizonte SaaS** **[contexto, no construir ahora]**: la meta a medio plazo es ofrecerlo como
  **servicio multiusuario** sobre una VPS ampliable. No se implementa multi-tenencia ahora, pero se tiene
  presente porque **interactúa con el aislamiento** (Fases 5 y 9): aislar por `course_id` hoy y, en el
  futuro, también por cliente/tenant.

**Requiere investigación previa:** sí. **Entregable:** comparativa + diseño del esquema de índice +
**umbrales cuantitativos** de decisión ("si el corpus supera N vectores o la latencia M ms, migrar a X").
**DoD:** alternativas con criterios medibles; esquema de índice definido. **Dependencias:** Fase 2
(dimensión del embedding) y Fase 1 (metadata).

---

## Fase 5 — Retrieval y recuperación de evidencia

**Objetivo.** Diseñar cómo se recupera evidencia **antes** de implementarlo. No se asume que todas
las técnicas sean necesarias.

**Qué investigar/diseñar:**
- Búsqueda **semántica** vs **lexical** (ya hay `RapidFuzz`/`lxml`; lo lexical es barato) vs **híbrida**.
  **Híbrida [PENDIENTE]:** evaluar sus inconvenientes antes de adoptarla (ponderación lexical/semántica,
  ajuste de pesos, mantenimiento y coste de dos caminos de recuperación); no asumir que hace falta.
- **Filtro por curso obligatorio** **[DECISIÓN]**: la recuperación filtra por `course_id` **por
  construcción**; prevenir contaminación entre cursos no es opcional.
- Filtros por fuente y por versión; relación tarea↔material; ranking; **reranking** (evaluar valor, no asumir).
- **Relaciones entre cursos (p. ej. teoría ↔ laboratorio)** **[PENDIENTE, resolver pronto]**: una asignatura
  puede tener teoría y laboratorio como cursos **distintos** en Moodle. El contrato (§8) ya reserva la
  **capacidad** de vínculos **explícitos y auditables** entre cursos **autorizados**; aquí se diseña su
  **detección, validación y mantenimiento**. **Invariante:** la unión es *opt-in* y **no rompe el
  aislamiento** respecto a los demás cursos; solo empareja cursos expresamente vinculados. **No se asume**
  ninguna heurística automática (p. ej. derivar la relación del `shortname`): una señal así sería, como
  mucho, una **pista a validar** con datos reales, nunca un supuesto. El repo aún no tiene datos
  sincronizados para validarlo.
- **Comportamiento sin resultados** **[DECISIÓN]**: devolver "sin evidencia suficiente", nunca inventar.
- **El "sin evidencia" se decide en *retrieval*, antes de generar** **[DECISIÓN]**: el *gate* de suficiencia
  se evalúa sobre la evidencia recuperada (coste barato: embedding de la consulta + búsqueda vectorial) y
  **corta antes** de invocar al modelo generativo (Fase 7). Así nunca se paga una generación completa para
  descubrir a mitad que faltaba evidencia. Para evidencia *parcial*, añadir una comprobación de cobertura
  **previa** a la generación.
- Control de resultados irrelevantes y de evidencia suficiente.

**Requiere investigación previa:** sí. **Entregable:** contrato de la interfaz de retrieval
(`query + course_id → evidencia con citas`). **DoD:** diseño que **garantiza por construcción** el
filtro por curso y el caso "sin evidencia". **Dependencias:** Fase 4.

---

## Fase 6 — Evaluación del RAG *(crítica; empezar temprano)*

**Objetivo.** Poder afirmar que el sistema funciona con **evidencia reproducible**, no porque una
respuesta "parezca buena".

**Qué contemplar:**
- Dataset de prueba: preguntas reales/representativas, respuestas esperadas, evidencia correcta.
- Métricas: **recall** de recuperación, calidad de recuperación, calidad de respuesta, tasa de
  "sin evidencia" correcta, **hallucinations**, **citas y trazabilidad**, **separación entre cursos**
  (test explícito: una pregunta del curso A no debe traer evidencia del curso B), casos ambiguos,
  documentos incompletos.
- Comparación **entre modelos** y **entre estrategias de recuperación**.

**Requiere investigación previa:** sí (metodología). **Entregable:** suite de evaluación reproducible +
baseline. **DoD:** la evaluación corre de forma determinista y produce métricas comparables entre
configuraciones. **Dependencias:** conceptualmente usa 5 y 7, pero **el dataset y el arnés de
evaluación deben empezarse pronto** (junto a Fase 1/5) para no optimizar a ciegas.

---

## Fase 7 — Integración de IA y generación

**Objetivo.** Conectar el retrieval con el modelo generativo, como **capacidad reutilizable**.

**Qué analizar:**
- Construcción de contexto con **presupuesto de tokens**; selección de evidencia (de Fase 5);
  instrucciones; **citas obligatorias**; respuestas con incertidumbre; límites de contexto; consumo
  de tokens y coste; manejo de errores de API y **fallbacks**.
- **Defensa de prompt-injection en documentos** **[PENDIENTE, crítico]**: hoy el `extracted_text`
  **no se sanea**. Antes de que texto de documentos llegue a un LLM, definir cómo se neutraliza el
  contenido hostil (un PDF puede contener instrucciones dirigidas al modelo). Reutilizar el patrón de
  `sanitize_field` como punto de partida, extendido a texto largo.
- **Reutilización** **[DECISIÓN]**: interfaz interna tipo `answer(query, course_id) → respuesta + citas`,
  no acoplada a chat ni a ninguna interfaz; varios productos la consumen.
- **Presentación de fuentes y prioridad de entregables** **[DECISIÓN — en el contrato §9–§10]**: las citas
  son **naturales** y de estilo **compatible con APA cuando el producto lo requiera** (sin inventar datos), no
  fichas técnicas; con evidencia suficiente se genera un **producto completo y listo para usar**, y con
  evidencia parcial, un **borrador** que marca claramente lo pendiente. La trazabilidad interna hasta
  recurso + versión se conserva aunque no se muestre. Aquí solo se registra el principio; la especificación
  concreta de generación es trabajo de esta fase y de la Fase 8.

**Requiere investigación previa:** parcial. **Entregable:** diseño de la capa de generación + diseño de
la defensa de prompt-injection. **DoD:** un flujo end-to-end con citas y manejo de "sin evidencia".
**Dependencias:** Fases 2, 5, 6.

---

## Fase 8 — Productos académicos y automatización *(catálogo aparte)*

**Objetivo.** Mostrar que el conocimiento sirve a **múltiples** productos: planes de estudio,
resúmenes, guías, preparación de evaluaciones, explicaciones, análisis de materiales, productos
programados, y otros que se definan.

**Orientación inicial [PROPUESTA]:** el enfoque inicial son **informes, trabajos académicos e
investigaciones** → entregables descargables en **Word y PDF**. Las **presentaciones (PowerPoint) quedan
fuera del alcance inicial**. Es orientación, no catálogo cerrado (ver contrato §10).

**[PROPUESTA]** Por **"catálogo"** se entiende la **lista priorizada de productos académicos** que el sistema
puede generar (los del párrafo anterior y otros). No se define aquí un catálogo definitivo: **esa lista y su
priorización se deciden en un documento separado**, porque el RAG es agnóstico del consumidor y los productos
son consumidores que pueden cambiar sin tocar el núcleo.

**Entregable:** lista de candidatos + criterio de priorización (impacto vs. esfuerzo vs. riesgo).
**DoD:** catálogo y prioridad acordados fuera de este roadmap. **Dependencias:** Fase 7.

---

## Fase 9 — Seguridad, privacidad y operación *(transversal; reutiliza lo que ya funciona)*

**Objetivo.** Identificar las necesidades **específicas del RAG**, reutilizando controles existentes.
No reconstruir lo que ya funciona.

**Reutilizar [DECISIÓN]:** aislamiento por `course_id`; el patrón `sanitize_field` (SEC-004);
presupuestos y aislamiento por ítem del scheduler; purga de fin de trimestre; el backlog de seguridad
existente (`docs/security-backlog.md`).

**Nuevo del RAG [PENDIENTE]:** prompt-injection en el texto de documentos (hueco conocido; los documentos
son **evidencia, no instrucciones**, y su defensa es **requisito previo** a la generación, no opcional — §9.1 del contrato);
**datos enviados a proveedores** (minimización: qué se manda y por qué); retención por el proveedor;
logs/trazabilidad de qué evidencia se usó en cada respuesta; auditoría; backups del índice;
reprocesamiento; monitorización de **coste**; fallos de modelo/proveedor.

**Requiere investigación previa:** parcial. **Entregable:** lista de controles del RAG mapeados a los
existentes (reutilizar / extender / nuevo). **DoD:** cada riesgo tiene un control asignado. **Dependencias:**
empezar temprano; cerrar la defensa de prompt-injection **antes** de Fase 7.

---

## Fase 10 — Piloto y despliegue progresivo

**Objetivo.** Validar con alcance limitado antes de ampliar. **No se despliega nada ni se accede a
Moodle real en este roadmap.**

**Qué definir:** alcance (1–2 cursos), documentos (empezar por PDFs con texto nativo; evitar escaneados),
casos de prueba (de Fase 6), métricas y **criterios de aceptación cuantitativos**, fallos que
**bloquearían** la expansión (p. ej., **cualquier contaminación entre cursos = bloqueante absoluto**),
validación y progresión hacia más cursos y productos.

**Entregable:** plan de piloto con criterios de aceptación medibles. **DoD:** criterios definidos y
acordados. **Dependencias:** Fases 6, 7, 9.

---

## Secuencia recomendada y dependencias

La numeración es de referencia; la **secuencia recomendada** es:

```
Fase 0 (hecha)
   │
   ▼
Fase 1  Contrato de conocimiento ──────────────┐
   │                                            │
   ▼                                            ▼
Fase 2 ⭐ Investigación de modelos        (Fase 6 y Fase 9 arrancan ya,
   │   (GATE: nada se integra antes)        aunque se cierren más tarde)
   ├──────────────┬───────────────┐
   ▼              ▼               ▼
Fase 3         Fase 4         (esqueleto de
chunking       vectorial       evaluación, F6)
   └──────┬───────┘
          ▼
       Fase 5  Retrieval
          ▼
       Fase 7  Generación (requiere cerrar prompt-injection de Fase 9)
          ▼
       Fase 6  Evaluación completa
          ▼
       Fase 8  Productos (catálogo aparte)   ·   Fase 10  Piloto
```

**Puntos clave de la secuencia:**
- **Fase 2 es un *gate*****:** la elección de modelo condiciona chunking (tokenizador), vectorial
  (dimensión) y coste. No se embeddea ni integra nada antes de documentarla.
- **Fases 6 (evaluación) y 9 (seguridad) son transversales**: se empiezan temprano aunque se cierren
  tarde. En particular, **la defensa de prompt-injection (Fase 9) debe estar lista antes de que
  cualquier texto de documento llegue a un LLM (Fase 7)**.
- **Fases 3 y 4 pueden avanzar en paralelo** una vez cerrada la Fase 2.

---

## Riesgos transversales a vigilar

- **Prompt-injection en documentos** (hoy sin defensa): un material puede contener instrucciones
  dirigidas al modelo. Bloqueante antes de Fase 7.
- **Contaminación entre cursos**: el filtro por `course_id` debe ser estructural, no un detalle de query.
- **Coste de re-embeddings**: elegir mal el modelo (Fase 2) obliga a reembeddear todo el corpus; de ahí
  la "estrategia de salida".
- **Privacidad**: enviar texto académico a un proveedor externo tiene implicaciones de retención y
  entrenamiento; decidir con datos, no por defecto.
- **Sobre-ingeniería**: el volumen actual es pequeño; evitar una BD vectorial o reranking hasta que la
  medición los justifique (principio 8).
- **Idioma mal detectado o mixto**: un documento bilingüe o mal clasificado puede ensuciar el filtrado y
  el enrutado por idioma. Mitigación: umbral de confianza en `langdetect`, un valor `desconocido`
  explícito y nunca descartar un documento solo por idioma (ver Fases 1 y 3).

---

## Próximo paso recomendado

**La Fase 1 está cerrada.** El contrato de conocimiento está redactado en
[`docs/rag-contrato-datos.md`](rag-contrato-datos.md), **pendiente de revisión**.

- **Paso inmediato:** revisar y aprobar el contrato (taxonomía de fuentes, metadata, versionado,
  relaciones entre cursos, trazabilidad). No requiere código ni dependencias.
- **Después, la fase de mayor impacto es la Fase 2 (investigación de modelos)**, que se autoriza por
  separado y **sin integrar ni instalar nada** hasta producir una recomendación documentada. El contrato ya
  le deja anotadas sus dependencias (modelo/versión de embedding, enrutado por idioma).
- **En paralelo** pueden prepararse las fases transversales de **evaluación (Fase 6)** —dataset de prueba—
  y **seguridad (Fase 9)** —permisos y privacidad de materiales aportados por el usuario—, sin bloquear nada.
