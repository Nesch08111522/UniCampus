# Auditoría técnica integral — UniFood Campus

**Fase:** 0 — auditoría de solo lectura  
**Fecha:** 1 de diciembre de 2026  
**Resultado:** diagnóstico parcial y bloqueado para aprobar la siguiente fase de implementación  
**Alcance:** código, configuración, pruebas, requisitos disponibles y evidencia de ejecución compartida por la usuaria. Durante esta auditoría no se modificó código ni se ejecutaron Docker, PostgreSQL o migraciones. Este documento es el único artefacto nuevo de la Fase 0.

> **Nota de seguimiento:** el diagnóstico original es un corte estático. Las correcciones y verificaciones posteriores están documentadas en la sección 7.1; no equivalen a validación en PostgreSQL real ni a aprobación para producción.

## 1. Resumen ejecutivo

El repositorio conserva una base de monolito modular con FastAPI, SQLAlchemy, Alembic, PostgreSQL, interfaz estática y capas `controller`, `processor`, `logic_rules`, `persistence` y `ui`. Ya hay flujos funcionales parciales para registro e inicio de sesión, catálogo público, creación de pedidos digitales con reserva de inventario, seguimiento, reglas de estado, selección de pertenencia y rutas de panel protegidas por rol.

La plataforma **no está lista para considerarse un SaaS multitenant validado ni para aprobar una fase de operación**. En la auditoría inicial falló la observación del claim `tenant_id`; después se corrigió el contexto y la prueba API `test_rls_tenant_scope_is_derived_from_active_membership` quedó cubierta y pasa en SQLite, con captura del claim derivado. Eso no prueba las políticas reales de PostgreSQL. Además, Docker configura PostgreSQL 16 mientras que el objetivo indicado es PostgreSQL 17; la migración y el arranque todavía no se han validado contra una base real.

El pedido digital crea una reserva de cinco minutos y descuenta inventario dentro de una transacción. Se añadió liberación transaccional idempotente para reservas vencidas del mismo tenant cuando se procesa un nuevo checkout; todavía falta un worker periódico, así que no se libera hasta que ese flujo se ejecute. La migración SQL correspondiente no se ha aplicado ni validado en PostgreSQL. Los defectos iniciales de ventana de tandas futuras y replay con cuerpo distinto se corrigieron y tienen cobertura local; los agotados visibles son intencionales y se mantienen marcados/no comprables. El replay no devuelve la credencial privada de recojo, por lo que perder la primera respuesta puede dejar al estudiante sin ella.

Las rutas por rol existen, pero los dashboards revisados son páginas de bienvenida genéricas, no interfaces operativas completas de caja, cocina, entrega o administración. Los modelos contemplan pagos, auditoría y Outbox; en la superficie HTTP registrada no se acreditó un flujo completo de pago manual, KDS, entrega o administración. La cobertura de PostgreSQL, RLS, aislamiento entre tenants y concurrencia queda pendiente.

## 2. Alcance, método y límites de evidencia

Se revisaron por lectura estática los archivos de infraestructura, configuración, autenticación, controladores, procesadores, reglas, modelos, RLS, migraciones, UI, pruebas y documentación disponibles. Los hallazgos distinguen expresamente:

- **Inspección estática:** el texto/código contiene el comportamiento citado; esto no demuestra que se ejecute correctamente en Docker o PostgreSQL.
- **Prueba ejecutada:** resultado de consola compartido por la usuaria en esta tarea.
- **No verificado:** no se conectó a PostgreSQL ni se ejecutaron Docker, migraciones, workers, navegador o pruebas de concurrencia durante la auditoría.

La terminal integrada ha fallado al crear procesos con `CreateProcessSecurityEnvironment failed (HRESULT = 0x80070020)`. La usuaria sí pudo ejecutar pytest desde PowerShell normal, pero no se pudo enumerar de manera confiable el árbol completo del repositorio en esta auditoría. La estructura que sigue es la confirmada por archivos leídos y referencias de código, no una afirmación de inventario exhaustivo.

El archivo oficial APF2 en DOCX no pudo extraerse con el lector disponible. La matriz de la sección 6 es, por ello, **temática y provisional**: se apoya en las decisiones APF2 resumidas en `pasted_content_2.txt` y en el alcance recibido, no en identificadores formales APF2 verificados. No se inventan IDs RF/MEJ.

## 3. Estructura identificada

### Elementos de raíz y despliegue

Se identificaron `Dockerfile`, `docker-compose.yml`, `.env.example`, `requirements.txt`, `pyproject.toml`, `README.md`, `TODO.md`, `start-local.ps1` y `start-local.cmd`. El contenedor ejecuta Alembic antes de Uvicorn; Compose configura el volumen nombrado `unifood_pgdata` y enlaza puertos a `127.0.0.1`.

### Código de aplicación visible

- `src/unifood/main.py`: composición FastAPI, portada estática y routers registrados.
- `controller`: rutas de autenticación, catálogo, pedidos, health y dashboards; esquemas HTTP y dependencias.
- `processor`: autenticación, catálogo, seed demo y servicio de pedidos.
- `logic_rules`: permisos/roles y reglas de transición/cantidad/entrega.
- `persistence`: configuración SQLAlchemy, modelos y aplicación de RLS.
- `ui/static`: HTML, CSS y JavaScript del flujo de estudiante y páginas genéricas por rol.
- `db/migrations/versions`: migraciones `0001_initial_schema.py`, `0002_active_membership_context.py` y `0003_read_only_owner_rls.py` en el estado de archivos revisado; la 0003 no se aplicó durante esta auditoría.
- `tests/api` y `tests/unit`: pruebas de autenticación, catálogo, pedido, reglas, seed, permisos y construcción de políticas.

`main.py` registra health, auth, catálogo, pedidos y dashboards. No se acreditó en esos routers una API completa de pagos, KDS, delivery o administración. La enumeración íntegra de carpetas `integrations`, `workers` y cualquier módulo no montado queda pendiente por la limitación de inventario; no se concluye que un archivo no exista solo porque no fue accesible.

## 4. Clasificación del estado por funcionalidad

| Área | Clasificación | Evidencia y evaluación |
|---|---|---|
| Aplicación FastAPI y monolito modular | **Implementada parcialmente** | `src/unifood/main.py:16-36` compone FastAPI y monta los routers/UI. Es una base modular; no se verificó build, arranque ni operación sostenida. |
| Configuración Python/dependencias | **Implementada sin pruebas suficientes** | `pyproject.toml:5-29`, `requirements.txt:1-16` declaran Python 3.12+, FastAPI, SQLAlchemy, PostgreSQL y pytest. Las dependencias usan rangos y el mismo `requirements.txt` incluye paquetes de prueba y ejecución; no se verificó instalación limpia ni lockfile completo. |
| Docker y persistencia local | **Implementados sin pruebas suficientes** | Compose define API, PostgreSQL, healthcheck, puertos locales y volumen persistente. No se ejecutó `docker compose up`; un volumen local no equivale a backup. |
| Versión PostgreSQL | **Presenta discrepancia/error** | `docker-compose.yml:3` fija `postgres:16-alpine`; el requisito de implementación recibido fija PostgreSQL 17. No se probó compatibilidad con 17. Un volumen inicializado en 16 requiere una actualización mayor controlada; no se debe cambiar la etiqueta de imagen sobre el volumen existente sin plan de migración y recuperación. |
| Secretos y arranque local | **Necesita refactorización** | Compose contiene valores de ejemplo para admin/app/secret (`docker-compose.yml:8-9,34`); la validación de producción de `settings.py:27-39` cubre clave/cookie, pero no demuestra que se rechacen todas las credenciales por defecto. `start-local.ps1:71-75` aleatoriza contraseñas solo cuando crea `.env`; `:76` vuelve a forzar `UNIFOOD_DEMO_SEED=true`. |
| Registro/login/logout | **Implementados y verificados parcialmente** | El ciclo de auth pasó pruebas API con SQLite. `authentication_service.py` usa contraseñas hasheadas, tokens opacos almacenados como digest, expiración, revocación y rechazo de usuarios inactivos. No hay prueba de PostgreSQL ni de toda la política de sesión/cuenta. |
| Roles y redirección | **Implementados y verificados parcialmente** | Roles se derivan de pertenencias activas y el servidor devuelve `role`/`redirect_path`; algunas pruebas verifican cajero/estudiante y denegación cruzada de dashboards. Los paneles son placeholders, no operaciones completas. |
| Contexto tenant/establecimiento | **Corregido y verificado localmente; PostgreSQL pendiente** | `SessionRecord.active_membership_id` se valida contra las pertenencias activas propias; `test_rls_tenant_scope_is_derived_from_active_membership` captura tenant/usuario en SQLite. Sigue pendiente probar el contexto con policies RLS reales en cada transacción PostgreSQL. |
| RLS y aislamiento | **Parcial; sin validación PostgreSQL** | `rls.py:20-40` aplica `ENABLE/FORCE` y políticas tenant; `owner_read` limita lectura propia de pedidos/pertenencias a `SELECT`. La prueba `tests/unit/test_rls_policies.py` inspecciona SQL generado en memoria, no ejecuta PostgreSQL. El catálogo público permite lectura de establecimientos/productos/tandas activos cross-tenant (`rls.py:63-88`), excepción que debe confirmarse como intencional y minimizarse. |
| Modelo multitenant | **Implementado parcialmente; integridad por revisar** | `models.py` emplea FKs compuestas con tenant en distintas entidades. `BatchProduct` no ata explícitamente que batch y product pertenezcan al mismo establecimiento; `SessionRecord.active_membership_id` tampoco tiene una FK compuesta que pruebe que la pertenencia es del mismo usuario. La validación de aplicación reduce el segundo riesgo, pero DB no lo impone. |
| Catálogo y tandas | **Ventana de tandas corregida localmente; agotados intencionales** | Catálogo y checkout filtran tandas futuras; la prueba API rechaza el checkout de una tanda futura. Los productos agotados se mantienen visibles intencionalmente: la UI los etiqueta «Agotado» y bloquea su compra. No se ha ejercitado este flujo con PostgreSQL. |
| Pedido digital y reserva | **Implementados parcialmente** | `order_service.py:107-108,149-233` crea pedido y reserva en transacción, revalida producto/cantidad y descuenta stock mediante actualización condicional. El lock `FOR UPDATE` y su comportamiento no se probaron en PostgreSQL/concurrencia. El pedido retiene disponibilidad durante cinco minutos. |
| Expiración/liberación de stock | **Implementada parcialmente; worker y PostgreSQL pendientes** | El servicio ejecuta cleanup transaccional por tenant al procesar un checkout: solo pedidos `pending_payment`/pago `pending`, stock restaurado una vez, reserva `released`, pedido `expired`, AuditEvent y OutboxEvent. Tres pruebas SQLite cubren liberación única, pedido ya pagado y aislamiento entre tenants. Sin worker periódico, no se libera mientras no haya otro checkout; la función Alembic 0006 no se aplicó ni probó en PostgreSQL. |
| Idempotencia | **Replay de cuerpo corregido y verificado localmente** | El servicio compara establecimiento y líneas persistidas antes de replayar; `test_same_idempotency_key_cannot_replay_a_different_order_body` verifica `409` ante un carrito diferente. La unicidad conserva su protección en base y la carrera concurrente sigue pendiente de PostgreSQL. |
| Pagos | **Parcial/sin flujo operativo verificado** | El modelo separa `Order.payment_status` y `PaymentAttempt`, y las reglas distinguen estados. No se acreditó en la API registrada un flujo completo de pago manual autorizado, auditoría de confirmación o conciliación. No existe pasarela real, coherente con la decisión de no simularla. |
| KDS, caja asistida y entrega | **No implementados en la superficie verificada / sin pruebas suficientes** | `main.py` no registra routers operativos de caja, cocina o delivery. Los dashboards por rol son páginas de bienvenida. Las reglas puras de transición/credencial no demuestran una cola KDS persistente ni entrega atómica de un solo uso. |
| Auditoría y Outbox | **Implementados parcialmente** | El pedido crea `AuditEvent` y `OutboxEvent` dentro de la transacción (`order_service.py:235-251`). No se verificó worker, lease/reintentos, dead-letter, deduplicación ni consumo de eventos; el evento observado es de creación, no historial completo de estados. |
| Interfaz web | **Implementada parcialmente; discrepancias presentes** | Login, catálogo, carrito, checkout y seguimiento están en `app.js`. La UI usa `redirect_path` del servidor y construye datos de API con `textContent`. Los estados de interfaz no cubren los enums actuales, el formulario inicial exige 12 caracteres también en login, y el render del POST de creación recibe una respuesta sin líneas y no muestra total/expiración. |
| Credencial privada de recojo | **Presenta limitación funcional** | Se almacena un hash y se devuelve la credencial en la primera respuesta. Seguimiento/replay no la vuelve a revelar. Si la respuesta se pierde o se recarga la página, la UI no puede recuperarla; aún no hay mecanismo alternativo de reemisión/asistencia verificado. |
| Pruebas | **Suite local aprobada; PostgreSQL pendiente** | La última corrida completa reportó 98 pasadas, 9 omitidas por falta de URLs PostgreSQL y 1 warning. Las fixtures API usan SQLite y un mock no-op de RLS; no equivalen a validación real de aislamiento ni de la nueva función de migración. |
| Documentación | **Necesita actualización** | README/TODO describen que ninguna prueba se ha ejecutado, pero la usuaria ya compartió ejecuciones posteriores. Deben documentarse resultados y fechas sin declarar funciones de PostgreSQL/Docker verificadas. |

## 5. Hallazgos técnicos prioritarios

### P0 — Seguridad y aislamiento

1. **Validar el contexto tenant con RLS real.** El fallo original de derivación se corrigió a nivel de aplicación y la prueba SQLite ahora captura el claim esperado. Sigue sin demostrarse que PostgreSQL aplique las policies al contexto de cada request; validar con rol runtime y dos tenants antes de operar.
2. **Las pruebas no ejercitan RLS real.** `set_rls_context` retorna para SQLite y varias fixtures lo sustituyen por un no-op. Una aserción de SQL generado o de kwargs no demuestra `FORCE ROW LEVEL SECURITY`, permisos ni denegación cross-tenant en PostgreSQL.
3. **El contexto visible es por tenant, no por establecimiento.** Aunque la pertenencia contiene `establishment_id`, los claims RLS revisados exponen `tenant_id` y no un claim de establecimiento. Los endpoints operativos deben combinar autorización por acción y establecimiento.
4. **El catálogo cross-tenant es una excepción de seguridad/diseño.** El SELECT público puede ser legítimo para mostrar cafeterías a estudiantes sin tenant, pero también expone datos activos y `available_quantity`; validar y limitar columnas/datos.

### P1 — Inventario y ciclo de pedidos

5. **Tandas futuras.** La ventana `starts_at <= now < ends_at` ya se verifica localmente en catálogo/checkout; mantener la cobertura y repetirla contra PostgreSQL. Los agotados se muestran intencionalmente con etiqueta y compra bloqueada.
6. **Completar expiración de reserva.** Ya existe liberación transaccional tenant-scoped en checkout y migración aditiva; crear worker periódico con rol estrictamente acotado y verificar expiración/liberación una sola vez, carrera con confirmación de pago y recuperación contra PostgreSQL. Hasta tener worker, la liberación es diferida.
7. **Idempotencia del payload.** El replay con cuerpo diferente ya responde conflicto y tiene test API local; falta probar la unicidad y la carrera de reintentos concurrentes en PostgreSQL.
8. **Recuperación de credencial.** Diseñar flujo seguro/auditado cuando se pierde la respuesta inicial, manteniendo secreto separado del código público y de los endpoints de seguimiento.
9. **Integridad de asociaciones.** Revisar FKs para que BatchProduct no relacione productos y tandas de establecimientos distintos y la FK de contexto de sesión no pueda apuntar a pertenencia de otra persona.

### P1 — Operación y plataforma

10. **PostgreSQL 17 y migración segura.** La imagen actual es 16. No actualizar in situ un volumen de versión mayor; preservar datos y preparar dump/restore o herramienta de actualización probada en una copia, con plan explícito de reversa.
11. **Separar migrador de runtime.** Dockerfile ejecuta Alembic en el mismo proceso/servicio API; `env.py` y `settings.py` usan una URL única. El runtime no debe requerir privilegios DDL ni `CREATE` de esquema.
12. **Completar o delimitar flujos de caja, pago, cocina y entrega.** Los modelos y reglas no equivalen a casos de uso integrales ni dashboards operativos. No simular pasarelas o notificaciones externas.
13. **Procesar Outbox con semántica verificable.** Probar reintentos/idempotencia/errores y estado de procesamiento; no llamar “entregado una sola vez” sin consumidor transaccional y pruebas.

### P2 — Calidad y documentación

14. Alinear UI con `OrderStatus`/`PaymentStatus`, validar la longitud de contraseña según modo login/registro, manejar respuestas de catálogo fuera de orden y mostrar los mensajes globales de sesión de forma visible.
15. Añadir índices de soporte para FKs/consultas que crezcan, después de revisar cardinalidad y planes de PostgreSQL.
16. Actualizar README/TODO con secuencia exacta de pruebas; documentar backup/restore y el comportamiento del seed; clasificar el warning deprecado Starlette/httpx.

## 6. Matriz temática provisional APF2 → código

> El documento oficial APF2 DOCX no pudo extraerse y `pasted_content_2.txt` solo ofrece la síntesis/decisiones de alto nivel. La matriz no asigna IDs formales y debe cotejarse con la tabla oficial APF2 antes de usarse como trazabilidad académica final.

| Requisito/decisión temática APF2 | Código y evidencia identificada | Estado | Brecha para aceptación |
|---|---|---|---|
| Monolito modular con API, UI y PostgreSQL 17 | `main.py`, capas `controller/processor/logic_rules/persistence/ui`; Compose fija `postgres:16-alpine` | **Implementado parcialmente / discrepancia** | La versión no es 17; no hay prueba de Compose/arranque; inventario de árbol no exhaustivo. |
| Estudiante sin tenant; roles de estudiante, caja, cocina, entrega, negocio y SaaS | `access_rules.py`; `authentication_service.py`; dependencias y rutas en `dashboards.py`; pruebas `test_role_access.py` | **Parcial** | Redirección y gates de dashboard están probados para algunos roles, pero paneles son placeholders y la autorización de endpoints operativos no se acredita. |
| Usuario con varias pertenencias: selección validada por servidor | `SessionRecord.active_membership_id`; `/auth/select-context`; validación de pertenencia propia/activa y CSRF | **Parcial; contexto local probado** | La prueba API captura tenant/usuario desde la pertenencia activa; faltan pruebas PostgreSQL y escenarios de tenant/establecimiento inactivos. |
| Aislamiento SaaS con campus compartido, tenant concesionario y establecimiento | Modelos `Tenant`, `CampusSite`, `Establishment`, `Membership`; RLS y FKs tenant-scoped | **Parcial; PostgreSQL pendiente** | Contexto de aplicación cubierto localmente; no hay prueba RLS real; verificar catálogo público, contexto por establecimiento e integridad batch/product. |
| Catálogo/tandas, disponibilidad y precio histórico | `catalog.py`, `catalog` processor, `Product`, `Batch`, `BatchProduct`, snapshots en `OrderLine` | **Ventana futura corregida localmente** | Test API rechaza tanda futura en checkout; agotados visibles son intencionales y no comprables. Repetir la validación contra PostgreSQL. |
| Pedido digital y reserva de cinco minutos | `orders.py`, `order_service.py`, `Order`, `Reservation`, `ReservationLine`, migración `0006_reservation_expiration.py` | **Parcial; cleanup local en checkout** | Pruebas SQLite validan liberación idempotente por tenant; falta worker periódico, aplicar migration y probar en PostgreSQL/concurrencia. |
| Pedido presencial asistido, caja y cola común | Modelos/roles existentes, pero `main.py` monta únicamente health/auth/catalog/orders/dashboard | **No acreditado en superficie montada** | Implementar/verificar caso de uso de caja autorizado y mismo flujo de stock/estado/KDS; comprobar si hay módulos no montados al completar inventario. |
| Estados de pago separados y confirmación manual autorizada | `Order.payment_status`, `PaymentAttempt`, reglas `PaymentStatus` | **Implementado parcialmente en modelo/reglas** | No se acreditó API de pago manual/auditoría de confirmación/conciliación. |
| KDS, estados de preparación, aviso de listo y FIFO | `OrderStatus`, `transition_order`, índice KDS del modelo | **Sin pruebas suficientes / no acreditado como flujo operativo** | No se observó router KDS montado; regla pura no es cola/flujo persistente; falta orden explícito e historial. |
| Entrega mediante credencial privada distinta del código público, de un solo uso | `pickup_token_hash`, generación en `order_service.py`, reglas de validación | **Parcial** | El POST entrega token inicial, tracking/replay no lo recupera; no se acreditó consumo atómico de una sola vez por personal autorizado. |
| Auditoría y Transactional Outbox con worker | `AuditEvent`, `OutboxEvent`; evento `order.created` en transacción del pedido | **Parcial** | No se acreditó worker, retry, idempotencia, DLQ, ni eventos de todas las transiciones. |
| Pruebas de aislamiento, concurrencia, idempotencia, pagos duplicados y deshabilitación | Suite local: 98 passed, 9 skipped, 1 warning; API sobre SQLite | **Local aprobado; no aprobado para PostgreSQL** | Faltan rol runtime sin bypass, dos tenants en PostgreSQL, última unidad concurrente, pago duplicado, doble entrega, expiración, sesión deshabilitada y ejecución repetida del worker. |

## 7. Evidencia de pruebas y ejecución

La secuencia recibida de PowerShell es importante para no presentar un baseline antiguo como estado actual:

1. Pruebas enfocadas de auth/roles: **5 passed, 1 warning**.
2. Suite completa antes de los cambios de RLS: **31 passed, 1 warning y 1 error de fixture**; se corrigieron el fixture de test y una expectativa de mayúsculas.
3. Prueba de políticas de RLS (`tests/unit/test_rls_policies.py`): **1 passed**. Es una prueba de texto SQL generado, no una conexión PostgreSQL.
4. Suite completa posterior: **32 passed, 1 warning**. Este es el último resultado completo compartido, pero es anterior a la prueba nueva de derivación tenant.
5. Al cierre de aquella auditoría, `test_rls_tenant_scope_is_derived_from_active_membership` **falló** con `assert False`: no se observó `tenant_id` en las llamadas capturadas. Ese resultado es histórico; la sección 7.1 registra la corrección posterior y la suite completa repetida.

El warning comunicado es `StarletteDeprecationWarning`: el uso de `httpx` con `starlette.testclient` está deprecado y el mensaje recomienda instalar `httpx2`. No se ha investigado si la recomendación es compatible con las versiones fijadas; no se oculta ni se considera un fallo de funcionalidad.

No se ejecutaron Docker, PostgreSQL, migraciones, RLS real, tests de concurrencia, worker ni pruebas de navegador. No se consultó ni reveló `.env`.

### 7.1 Evidencia posterior a la auditoría (1 de diciembre de 2026)

- Suite completa repetida sobre el árbol actual: **98 passed, 9 skipped, 1 warning**. Los nueve omitidos requieren `UNIFOOD_TEST_ADMIN_DATABASE_URL` y `UNIFOOD_TEST_RUNTIME_DATABASE_URL` para PostgreSQL real; no cuentan como pruebas aprobadas.
- Pruebas focalizadas de expiración: **3 passed**; pruebas del grafo migratorio: **6 passed**. `py_compile` de los archivos modificados terminó con código 0.
- `alembic heads` muestra una única head, `0006_reservation_expiration`. No se ejecutó `alembic upgrade`, ni se inició Docker/PostgreSQL ni se modificó una base o volumen.
- En este equipo no se encontró Docker ni herramientas locales `psql`, `postgres`, `pg_ctl` o `initdb`; no se pudo validar el upgrade contra PostgreSQL. No se abrió ni imprimió `.env`.
- Se alineó el test de esquema/RLS con el RBAC normalizado (`campuses`, `user_memberships`, tablas de roles/permisos/grants). `0002_active_membership_context` ahora elige entre pertenencias legacy y normalizadas; la revisión RBAC evita renombrar si ambas tablas coexisten y bloquea un downgrade que perdería asignaciones/ámbitos. Las revisiones de unión `0004` y `0005` dejan un solo head. Ninguna revisión se aplicó a datos.
- La suite también verifica los filtros de tandas futuras conservando visibles los agotados, el replay idempotente, checkout, selección de contexto y casos unitarios de pago manual/cocina/entrega. Se corrigió la comparación de timestamps con y sin zona en SQLite. Esto no acredita RLS real, concurrencia ni operación sostenida.
- La revisión `0006` añade una función SQL acotada a un tenant para vencer reservas impagas, devolver stock y registrar auditoría/Outbox; el procesador la invoca antes del inventario del checkout del mismo tenant. No existe aún un worker periódico, no se ha aplicado la revisión y no se ha validado la función en PostgreSQL. La suite SQLite no sustituye esa validación.

## 8. Plan de corrección priorizado y criterios para aprobar la siguiente fase

### P0 — cerrar contexto y aislamiento

- Definir el contrato de contexto RLS por request; derivar tenant/establecimiento desde el principal y la pertenencia activa consultados en servidor, no desde payload/cookie editable.
- La prueba de derivación tenant ya pasa en SQLite; ampliar denegaciones de pertenencia ajena/inactiva y cambio de contexto, y demostrar el mismo contrato en PostgreSQL real.
- Probar contra PostgreSQL real con `FORCE ROW LEVEL SECURITY`, rol runtime `NOBYPASSRLS`, dos tenants y consultas cross-tenant positivas/negativas. Verificar lectura propia permitida donde corresponda y que no permita `INSERT/UPDATE/DELETE` por política owner.
- Revisar si el catálogo activo cross-tenant es una excepción intencional; limitar campos visibles y conservar acceso de estudiante sin tenant.

**Criterio de salida:** prueba RED pasa; luego la suite completa pasa; una suite PostgreSQL demuestra aislamiento tenant/establecimiento sin desactivar RLS ni usar superuser para la API.

### P1 — corregir operación de inventario/pedidos

- Mantener el filtro de ventana de tanda y disponibilidad en catálogo y checkout; la regresión local pasa, pero debe repetirse contra PostgreSQL.
- Completar la expiración parcial con un worker periódico por tenant y rol de mínimo privilegio. La liberación transaccional/idempotente ya se ejecuta durante checkout; falta probarla en PostgreSQL y cubrir la carrera con confirmación de pago.
- El replay idempotente ya rechaza localmente un carrito distinto; probar unicidad y reintentos concurrentes contra PostgreSQL.
- Probar bloqueo de última ración, deadlock/reintento y doble liberación contra PostgreSQL.

**Criterio de salida:** checkout no acepta tandas futuras ni agotadas; los agotados siguen visibles pero no comprables; dos pedidos concurrentes no venden la última unidad dos veces; un worker libera reservas vencidas exactamente una vez, no modifica otro tenant y no compite incorrectamente con pagos confirmados.

### P1 — despliegue seguro con PostgreSQL 17

- Diseñar la migración de una instancia 16 a 17 con respaldo restaurable y ensayo sobre copia/nuevo volumen, conservando intacto el volumen anterior.
- Separar proceso/URL/rol de migraciones del usuario runtime; remover `CREATE` de esquema/DDL al runtime después de asegurar permisos DML mínimos.
- Hacer que Compose espere a la migración completada antes de arrancar API; usar valores secretos explícitos y no forzar el seed si la usuaria lo desactivó.
- Verificar migraciones forward y plan de recuperación sin `down -v` ni `drop_all` sobre datos existentes.

**Criterio de salida:** build, migraciones y healthcheck en PostgreSQL 17 pasan sobre volumen de prueba; se demuestra restauración y se prueba que runtime no puede DDL ni saltar RLS.

### P1 — completar flujo de negocio

- Añadir servicios/endpoints autorizados para pedido asistido, pago manual, KDS, entrega de una sola vez, auditoría de transiciones y procesamiento Outbox, sin simular proveedor de pago.
- Definir recuperación segura de la credencial de recojo tras pérdida de la primera respuesta.
- Crear dashboards operativos reales por rol y comprobar roles/ámbitos en cada endpoint, no solo en URL de dashboard.

**Criterio de salida:** pruebas de ciclo completo estudiante→caja/pago→cocina→listo→entrega demuestran autorización, transacciones, doble confirmación/entrega rechazada y evento Outbox idempotente.

### P2 — interfaz, rendimiento, resiliencia y documentación

- Sincronizar labels UI con enums; corregir mínimo de contraseña en login y visualización de líneas/total después de crear; evitar race de cambios de local.
- Revisar índices FK, consultas e historial/FIFO con planes PostgreSQL.
- Añadir backup/restore probado, monitoreo y métricas; medir los objetivos APF2 de carga solamente cuando haya entorno reproducible.
- Actualizar README/TODO, matriz formal requisito→código→prueba y estado real de cada criterio.

**Criterio de salida:** contratos UI/API completos, accesibilidad revalidada, suite limpia con warning clasificado, procedimientos de respaldo ensayados y matriz formal APF2 cotejada con el documento original.

## 9. Archivos de auditoría y pendientes documentales

- **Reporte creado:** `AUDITORIA_TECNICA_INTEGRAL.md`.
- **Código/modificaciones durante la Fase 0:** ninguno. **Seguimiento posterior:** `order_service.py`, migración `0006_reservation_expiration.py`, pruebas de expiración y `test_migration_graph.py`.
- **Migraciones ejecutadas:** ninguna.
- **Pendiente para una matriz formal:** exportar el DOCX APF2 a TXT/Markdown legible o facilitar sus tablas de requisitos/IDs; producir un listado recursivo del proyecto desde PowerShell normal para confirmar el árbol entero.
- **Riesgo actual que impide aprobar la fase:** no existe evidencia de upgrade, RLS o aislamiento ejecutados en PostgreSQL real; las pruebas de PostgreSQL siguen omitidas en este entorno.
