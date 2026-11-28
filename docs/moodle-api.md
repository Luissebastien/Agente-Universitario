# Qué se le puede pedir a Moodle

Catálogo de lo que la API de servicios web ofrece a Agente U, para decidir de
dónde sale la información de un entregable sin tener que adivinarlo.

> **No existía documentación previa de esto.** Es el primer documento sobre el
> tema en el repositorio; antes, lo único que decía qué se consulta era el
> propio código (`src/moodle/sync.py` y `src/moodle/client.py`).

## De dónde sale esta lista

No es la lista genérica de Moodle: es **lo que tu token tiene permitido en tu
instancia**, consultado el **2026-11-28** con `core_webservice_get_site_info`,
que devuelve las funciones autorizadas para el token que se esté usando.

```
Moodle 5.0.11 (Build: 20261005)
430 funciones disponibles para este token
```

Para regenerarla:

```sh
python -c "from moodle.client import MoodleClient; \
  c=MoodleClient.from_env(); \
  print(len({f['name'] for f in c.get_site_info()['functions']}))"
```

Requiere `MOODLE_URL` y `MOODLE_TOKEN` en el entorno. Si cambias de token o la
universidad cambia la configuración del servicio, **la lista cambia**: los
permisos van con el token, no con Moodle.

---

## 1. Lo que Agente U ya usa

Nueve funciones, todas de lectura. Es la base sobre la que está construido
todo lo que hay hoy.

| Función | Para qué | Dónde |
|---|---|---|
| `core_webservice_get_site_info` | Perfil e identidad del usuario | `sync.sync_profile` |
| `core_enrol_get_users_courses` | Cursos matriculados | `sync.sync_courses` |
| `core_course_get_enrolled_courses_by_timeline_classification` | Clasificar curso en activo/pasado/futuro | `sync.sync_course_classification` |
| `core_course_get_contents` | Secciones, módulos y **ficheros** de un curso | `sync.sync_course_contents` |
| `core_course_get_updates_since` | Detección incremental de cambios | `sync.sync_changes` |
| `mod_assign_get_assignments` | Tareas y sus fechas | `sync.sync_assignments` |
| `mod_assign_get_submission_status` | Estado de entrega propio | `sync.sync_assignment_submission_status` |
| `gradereport_user_get_grade_items` | Calificaciones | `sync.sync_grades` |
| `core_calendar_get_action_events_by_courses` | Eventos de calendario | `sync.sync_calendar` |

Los ficheros no se descargan por la API de servicios web sino por
`webservice/pluginfile.php`, con el token como parámetro — ver
`MoodleClient.download_file`, que además restringe el destino al host
configurado.

---

## 2. Lo que está disponible y aún no se usa

Agrupado por lo que aportaría a un entregable académico.

### 2.1 Contenido de actividades, más allá del fichero

Hoy se ingieren los **ficheros** de un curso. Estas devuelven el contenido de
la actividad en sí, que es donde los profesores escriben instrucciones:

| Función | Qué da |
|---|---|
| `mod_page_get_pages_by_courses` | El HTML de una página de Moodle |
| `mod_resource_get_resources_by_courses` | Metadatos del recurso y su descripción |
| `mod_folder_get_folders_by_courses` | Carpetas y su descripción |
| `mod_url_get_urls_by_courses` | Enlaces externos publicados por el profesor |
| `mod_book_get_books_by_courses` | Libros de Moodle (multi-capítulo) |
| `mod_label_get_labels_by_courses` | Etiquetas — texto suelto en la página del curso |
| `mod_imscp_get_imscps_by_courses` | Paquetes de contenido |

**Relevante para la Fase 2:** las descripciones de actividad son instrucciones
del profesor, y hoy no se recogen. Son exactamente el tipo de dato que un
entregable debería respetar.

### 2.2 Tareas: lo que falta del módulo

| Función | Qué añade |
|---|---|
| `mod_assign_get_grades` | Nota y retroalimentación de una entrega |
| `mod_assign_get_submissions` | Entregas (sujeto a permisos; como estudiante, normalmente solo las propias) |
| `mod_assign_get_user_flags` | Prórrogas y extensiones concedidas |

`mod_assign_get_user_flags` importa: una prórroga cambia la fecha efectiva, y
hoy los recordatorios usan `duedate` sin saber si hay extensión.

### 2.3 Cuestionarios

12 funciones, de las que destacan:

| Función | Qué da |
|---|---|
| `mod_quiz_get_quizzes_by_courses` | Cuestionarios, fechas de apertura y cierre |
| `mod_quiz_get_user_attempts` | Intentos propios |
| `mod_quiz_get_user_best_grade` | Mejor nota |
| `mod_quiz_get_attempt_review` | Revisión de un intento, **si el profesor la permite** |

Los cuestionarios hoy son invisibles para Agente U, y tienen fechas límite
igual que las tareas.

### 2.4 Foros

| Función | Qué da |
|---|---|
| `mod_forum_get_forums_by_courses` | Foros del curso |
| `mod_forum_get_forum_discussions` | Hilos |
| `mod_forum_get_discussion_posts` | Mensajes de un hilo |

Los anuncios del profesor suelen vivir en el foro de novedades. **Y es
contenido escrito por terceros**, así que entra de lleno en SEC-011: haría
falta marcar su procedencia antes de que lo lea un modelo.

### 2.5 Calendario, más completo

| Función | Qué añade sobre lo que ya se usa |
|---|---|
| `core_calendar_get_calendar_upcoming_view` | La vista "próximos" tal como la ve el usuario |
| `core_calendar_get_calendar_monthly_view` | Mes completo |
| `core_calendar_get_calendar_events` | Consulta por rango arbitrario |
| `core_calendar_get_calendar_export_token` | Token para exportar a iCal |

### 2.6 Cursos y matrículas

| Función | Qué da |
|---|---|
| `core_course_get_courses_by_field` | Buscar curso por id, nombre corto, categoría |
| `core_course_get_categories` | Árbol de categorías (facultad, departamento) |
| `core_enrol_get_enrolled_users` | Compañeros y profesores del curso |
| `core_course_check_updates` | Alternativa a `get_updates_since` |

`core_enrol_get_enrolled_users` devuelve **datos personales de terceros**. No
hay ninguna necesidad actual que lo justifique.

---

## 3. Lo que se puede hacer y no deberíamos

La API no es solo de lectura. Estas existen y están autorizadas para el token:

| Función | Qué haría |
|---|---|
| `core_calendar_create_calendar_events` | Crear eventos |
| `core_calendar_delete_calendar_events` | **Borrar** eventos |
| `core_comment_add_comments` | Publicar comentarios |
| `core_message_send_instant_messages` | Enviar mensajes en tu nombre |
| `enrol_self_enrol_user` | Matricularte en un curso |
| `core_user_update_user_preferences` | Cambiar preferencias |
| `core_user_add_user_private_files` | Subir ficheros |

**Agente U no llama a ninguna, y la Fase 2 no debería cambiarlo.** El sistema
procesará texto escrito por terceros y lo pasará a un modelo; una herramienta
de escritura cuyo argumento pudiera proceder de ese texto es precisamente lo
que SEC-011 pide que no exista.

Si alguna vez hiciera falta escribir, el control correcto no es la cautela al
programar: es **un token de solo lectura**, generado con un servicio Moodle
limitado a las funciones de lectura. Eso lo decide la configuración del
servicio en Moodle, no este código.

---

## 4. Límites conocidos

**No hay señal de borrado.** `core_course_get_updates_since` informa de lo que
cambió, nunca de lo que desapareció. Está documentado en
`sync.sync_changes` y es la causa de A-05 — ver la nota técnica de DEC-066 en
`.ai/decisions.md`.

**Los permisos van con el token.** Esta lista vale para el token actual. Otro
usuario, u otra configuración del servicio en la universidad, da otra lista.

**`get_updates_since` tiene avisos.** Cuando devuelve `warnings`, los cambios
de ese módulo son invisibles para la API; el código trata un aviso como
"cambió" para fallar cerrado.

**Las funciones `_view_*`** (`mod_page_view_page`, etc.) registran una visita
en el log de Moodle. Son escrituras disfrazadas de lectura: marcarían el
recurso como visto por ti sin que lo hayas abierto.

**Los módulos `url` no traen fecha de publicación almacenada.** El sync guarda
la dirección en `course_modules.url` y no crea fila en `course_files`, así que
no queda ningún `timemodified` para ellos. Consecuencia concreta: el plan
semanal no puede decir si un enlace es nuevo, y por no inventarlo lo omite de
"material nuevo" (DEC-072). Son la mayoría de los recursos ingeridos — 75 de
100 en la medición del 2026-11-28.

Se cierra en el sync, no en el plan: `core_course_get_contents` devuelve para
un módulo `url` un `contents[]` con `timemodified`, que hoy se descarta.
Pendiente como **A-08**.

---

## 5. Lista completa

Las 430 se obtienen del propio Moodle con el comando de arriba. Por grupos:

| Grupo | Nº | Grupo | Nº |
|---|---:|---|---:|
| `core_*` | 174 | `mod_feedback_*` | 14 |
| `tool_*` | 26 | `mod_data_*` | 11 |
| `mod_assign_*` | 24 | `mod_wiki_*` | 10 |
| `mod_quiz_*` | 19 | `mod_scorm_*` | 9 |
| `mod_workshop_*` | 19 | `gradereport_*` | 8 |
| `mod_forum_*` | 18 | `mod_h5pactivity_*` | 7 |
| `mod_glossary_*` | 18 | `mod_choice_*` | 6 |
| `mod_lesson_*` | 17 | resto | ~50 |

La referencia oficial de cada una está en la propia instalación de Moodle, en
`Administración del sitio › Servidor › Servicios web › Documentación de la API`.
