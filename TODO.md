# UniFood Campus — estado y trabajo pendiente

## Frontend KDS — revisión actual

- [x] Agrupar pedidos de cocina por estado, mantener el foco durante el refresco automático y mostrar recuperación de conexión; pruebas Node de comportamiento: 2 aprobadas.
- [x] Ejecutar la suite en Compose PostgreSQL aislado: 255 aprobadas y dos omitidas; la prueba DEMO positiva también pasó por separado en 0014 y el rechazo en 0016 se verificó explícitamente.
- [ ] Revisar por separado la compatibilidad y la política de seguridad del aprovisionador DEMO con 0015/0016 antes de admitir esas revisiones; no modificar la lista de seguridad sin validación.
- [x] Añadir cancelación de estudiante, reintento idempotente de caja, protección contra respuestas tardías, seguimiento desde historial y limpieza de cámara pendiente; siete pruebas frontend Node aprobadas.
- [x] Recorrer en navegador con datos DEMO aislados: reserva y pago manual sintético, cocina, emisión y entrega manual de credencial, cancelación asistida y reactivación de categoría/producto/tanda.
- [ ] Validar cámara física, teclado completo, lectores de pantalla y dispositivos reales; el navegador automatizado no sustituye esas pruebas.

**Actualizado:** 4 de diciembre de 2026, 12:48 (UTC−05:00)

**Estado global:** `not_ready` para personas reales. Fases 9 y 10 siguen desplegadas en `uniFoodBD` (`0013_pickup_credential_lifecycle`), último estado operativo conocido. Fase 12 está implementada parcialmente en el árbol local para reportes y soporte; la suite local y un runner PostgreSQL aislado r3 la validaron (238 passed; `alembic_version=0014_phase12_reporting`). La revisión 0014 no se aplicó a `uniFoodBD`, que permanece en 0013; faltan superficies de administración SaaS/concesionario y recorridos visuales/autenticados.
**Alcance especificado:** se recibieron criterios completos para Fases 9, 10 y 12. Fases 11, 13 y 14 no cuentan con especificación recibida.

## Evidencia vigente

- Backup predespliegue: `backups/uniFoodBD-pre-kds-0012-20261204-102330.dump`, 202,960 bytes; `pg_dump` terminó y `pg_restore --list` pasó; ACL restringido. El rol `unifood_backup` se dejó `NOLOGIN NOBYPASSRLS` y se revocaron sus grants.
- Backup pre-bootstrap: `backups/uniFoodBD-pre-demo-roster-20261204-105928.dump`, 198,409 bytes, SHA-256 `08e6f6c484066fd1299bc9710724a1e4d8243fa302c7ccaf018bad2a5e84d15e`; `pg_restore --list`, ACL local + SYSTEM y restauración completa pasaron. En el clon PostgreSQL 17 restaurado, Alembic avanzó de 0012 a 0013. **El dump precede al bootstrap DEMO** y no incluye las seis cuentas sintéticas añadidas después; no es una restauración íntegra del estado actual.
- PostgreSQL Windows `postgresql-x64-17` activo en 5432. `uniFoodBD`/PostgreSQL 17.12 está ahora en `0013_pickup_credential_lifecycle`; columnas de vigencia/uso, función de emisión y `FORCE RLS` se verificaron.
- API y `reservation-worker` Docker se reconstruyeron/recrearon con `--no-deps`; ambos confirmaron `uniFoodBD`, rol `unifood_app`, revisión 0013 y runtime sin `SUPERUSER`/`BYPASSRLS`. No se inició PostgreSQL 16 de Compose y su volumen se conserva.
- Smoke HTTP postdespliegue: portada, health, CSS y JS respondieron 200; panel/dashboard, emisión y entrega sin sesión devolvieron 401. El JavaScript servido contiene marcadores de cámara/QR. No se creó pedido, pago ni credencial; tampoco se probó una entrega live.
- URL efectiva de migraciones Compose apuntó a `uniFoodBD:5432` como `unifood_migrator`; `docker compose run --rm --no-deps migrate` aplicó 0013 sin error con `UNIFOOD_DEMO_SEED=false`.
- `unifood_app`: `rolsuper=false`, `rolbypassrls=false`, `USAGE` de `unifood_private=false`, `CREATE` en `public=true` y dueño de `public.orders`. `unifood_migrator`: `rolsuper=false`, `rolbypassrls=false`, `USAGE`/lectura de la clave RLS privada; es miembro de `unifood_app` y hereda permisos DDL. La membresía rompe la separación limpia entre runtime y migraciones y debe corregirse en una tarea controlada.
- Conteo tras bootstrap: 7 usuarios totales (6 DEMO añadidos), 2 tenants/campus/establecimientos, 4 `user_memberships`, 4 `membership_roles`, 3 `establishment_memberships`, 1 grant SaaS, 1 producto y 1 tanda; 0 órdenes y 0 pagos. La identidad preexistente no se tocó.
- Suite completa del árbol local (4 dic., 12:42): **193 passed, 46 skipped, 1 warning en 18.95 s**. Se ejecutó desde un directorio temporal, con URLs PostgreSQL ficticias y sin cargar `.env`; los 46 skips requieren configuración PostgreSQL aislada.
- Suite completa en PostgreSQL aislado (4 dic., runner `unifood-phase12-rls-20261204-r3`): **238 passed, 1 skipped, 1 warning en 35.77 s**. `alembic_version` se consultó en solo lectura y confirmó `0014_phase12_reporting`; el hash de `dashboards.py` coincidió entre el checkout y la imagen. El volumen exclusivo r3 quedó preservado y los contenedores terminaron detenidos.
- Diagnóstico de r2: la imagen se creó a las 12:35:44 y `dashboards.py` se guardó a las 12:35:51; el runner contenía una copia anterior. Al reconstruir r3 desde el checkout actual, las dos aserciones de navegación y la suite completa pasaron; no se cambiaron para ocultar el fallo.
- Pruebas focalizadas de paneles/RBAC/servicio: **29 passed, 1 warning** en clon PostgreSQL. Cubren páginas por perfil, derivación, selección de contexto, rechazo de rutas/acciones ajenas y reglas de servicio; el smoke HTTP real dio 401 a las rutas protegidas sin sesión.
- Tests focalizados de KDS, QR, transiciones, RLS/concurrencia y migraciones en PostgreSQL aislado: **89 passed, 1 warning**. `node --check` de ambos JS, `compileall`, `docker compose config --quiet`, `git diff --check` y Ruff selectivo de regla `F` finalizaron correctamente.
- El escaneo global previo reportó 510 diagnósticos Ruff; la limpieza global no se afirma. La suite aún registra la advertencia `StarletteDeprecationWarning` por `httpx` con `starlette.testclient`.
- El Python global no tiene FastAPI; el entorno del proyecto `.venv` ejecuta la suite local y `Dockerfile.test` ejecuta la suite PostgreSQL con `requirements-dev.txt`.
- Las credenciales y claves compartidas durante la configuración deben tratarse como expuestas y rotarse coordinadamente. Cambiar `UNIFOOD_SECRET_KEY` por separado rompe la validación de firmas; exige rekey coordinado de la clave privada de RLS y todos los procesos.
- `UNIFOOD_DEMO_SEED=false`; no se ejecutó el seed automático de Compose. El bootstrap DEMO explícito se ejecutó una sola vez después del dump. Claves en un archivo DPAPI local con ACL restringido; no hay claves en Markdown.

Ver [informe actualizado del 4 de diciembre](reports/estado-2026-12-04.md), [informe histórico](reports/estado-2026-12-03.md), [pasos para despliegue y altas](reports/pasos-despliegue-y-registro.md), [acceso a cuentas DEMO](reports/acceso-cuentas-demo.md) y [README](README.md).

## Matriz breve por fase

| Fase | Estado | Siguiente criterio de salida |
|---|---|---|
| 0 Auditoría integral | Auditada parcialmente | Recibir APF1/APF2 y completar matriz de trazabilidad |
| 1 Docker/entorno | Destino PostgreSQL 17 operativo; origen PG16 preservado | Ensayar restauración completa/rollback y documentar RPO/RTO antes del piloto |
| 2 Identidad/sesiones | Parcial; seis cuentas DEMO autenticaron y cerraron sesión | Alta/invitación de personal real y recuperación verificada; las claves DPAPI solo son para prueba local |
| 3 Multitenancy/RLS | `0010`/`0011` y memberships sintéticas en uniFoodBD; privilegios runtime verificados | Recorrido de aislamiento con personas/dos tenants reales; conservar pruebas completas en clon |
| 4 Dashboards | Login/derivación y dashboard API 200 para seis perfiles DEMO | Recorrer todas las vistas en navegador y probar el padrón real, accesibilidad y contexto múltiple |
| 5 Catálogo | Fixture DEMO VITUTE con producto/tanda; CRUD existente parcial | Reactivación visible, onboarding real de personal y permisos/UI de negocio |
| 6 Reservas | Parcial | Validar ventana temporal en función SQL; cubrir worker/ledger/concurrencia en PostgreSQL |
| 7 Pedidos | Parcial | Idempotencia y cancelación asistida implementadas; falta ampliar replay con cambios de payload y completar recorridos visuales |
| 8 Caja/pagos | Parcial | Completar UI de conciliación/devoluciones y verificar estados tardíos en flujo real |
| 9 Cocina/KDS | Implementada y desplegada en uniFoodBD/0013 | Probar cola con pedido pagado controlado; recorrido visual accesible/tableta pendiente |
| 10 Entrega/QR | Implementada y desplegada en uniFoodBD/0013 | Falta recorrido autenticado de emisión/entrega con pedido elegible y prueba de cámara física |
| 11 | No especificada | Recibir el prompt original |
| 12 Administración SaaS/reportes | Parcial; reportes/soporte y migración 0014 validados en PostgreSQL aislado r3 | Completar administración de usuarios, roles/permisos, campus y establecimientos; revisar y planificar despliegue separado de 0014 con respaldo |
| 13–14 | No especificadas | Obtener los prompts originales |

## Prioridad inmediata

### P0 — RLS desplegada; preparar el piloto de forma segura

- [x] Firmar claims con HMAC ligado a transacción y expiración; verificar en PostgreSQL y mantener la clave en esquema privado fuera del alcance de `unifood_app`.
- [x] Probar suplantación de lectura/escritura, `app.lookup_email`, replay entre transacciones, claims malformadas y acceso a clave en un clon PostgreSQL; revisar ownership, `search_path` y ACL de funciones `SECURITY DEFINER`.
- [x] Crear `0010_signed_rls_context` y `0011_fail_closed_rls_claims`; pasar upgrade limpio y suite completa en clon PostgreSQL aislado.
- [x] Respaldar el origen Docker y el destino vacío; restaurar los datos en `uniFoodBD`/PostgreSQL 17 sin `--clean`, aplicar hasta `0011`, reconstruir API y worker y verificar HTTP, SQLAlchemy y el rechazo de GUCs falsificadas en destino.
- [ ] Planear rotación de credenciales/secretos expuestos. Rotar `UNIFOOD_SECRET_KEY` solo con rekey coordinado de la tabla privada, todos los procesos, pruebas y rollback; no cambiar únicamente la variable.
- [ ] Revisar exposición de red de PostgreSQL 17 y limitarla a los orígenes estrictamente necesarios para host/Docker antes de cualquier uso fuera de la laptop. No alterar el binding sin comprobar previamente el acceso desde Compose.

### P1 — Bloqueos de uso por perfiles/flujo

- [x] Implementar KDS de Fase 9: cola FIFO filtrada por pago/establecimiento, acciones de cocina, incidencias, tiempos persistentes, UI adaptable y pruebas PostgreSQL/RLS/concurrencia.
- [x] Implementar Fase 10: credencial privada aleatoria con hash SHA-256, expiración, uso único, autorización por canal/establecimiento, auditoría sin token, QR con cámara y alternativa manual; pruebas aisladas cubren validez, expiración, duplicados y concurrencia.
- [x] Revalidar backup/destino, aplicar `0013_pickup_credential_lifecycle`, reconstruir API/worker sin iniciar PG16 y verificar conexión a `uniFoodBD`, health/recursos estáticos y rechazo 401 sin sesión.
- [x] Provisionar una vez el fixture DEMO local después del dump validado; probar login/redirect/dashboard/logout para estudiante, caja, cocina, entrega, tenant-admin y SaaS. Credenciales protegidas con DPAPI; no repetir el bootstrap.
- [ ] Completar recorrido KDS visual autenticado con cocina DEMO y un pedido/pago sintético controlado; usar la cola vacía actual como limitación, no crear pagos como si fueran reales.
- [ ] Diseñar alta inicial segura de personas reales, validación de correo e invitación/recuperación; no asignar privilegios reales a los usuarios DEMO ni crear roles por SQL manual.
- [ ] Para un piloto real, recibir padrón nominal, tenant/establecimiento exacto, aprobadores y autorización SaaS; no se recibieron identidades reales.
- [ ] Completar recuperación de contraseña solo con verificación real de correo; no simular proveedor.
- [x] Validar dentro de la función de reserva que la tanda está vigente por fecha/hora, activa y vinculada al establecimiento; la migración `0015_reservation_batch_window` reinstala la función atómica con esas condiciones.
- [x] Asegurar que la idempotencia compara canal, establecimiento y líneas agrupadas al reproducir pedidos digitales/asistidos; falta añadir casos automatizados con cambios de payload y total.
- [x] Añadir a la interfaz de caja la creación y cancelación asistidas desde el menú/pedidos operativos, con CSRF, permisos, liberación de reserva, idempotencia y auditoría; queda pendiente el recorrido visual completo de conciliación/devolución.
- [x] Añadir UI para reactivar categorías, productos y tandas desactivadas, respetando permisos; usa los `PATCH` administrativos existentes y conserva CSRF/auditoría del backend.
- [x] Añadir consulta/paginación y resolución/reapertura auditadas de incidencias en Fase 12; validado en PostgreSQL aislado r3. El despliegue de 0014 sigue pendiente y debe planificarse con respaldo.
- [x] Habilitar el procesador de Transactional Outbox: reclamación concurrente con `SKIP LOCKED`, incremento de intentos, `processed_at`, `last_error`, máximo de reintentos y despacho idempotente por `event_id`; integrado en `reservation-worker` sin simular proveedores externos.

### P2 — Validación y preparación del piloto

- [ ] Recorrido real con navegador de registro, login, selector, catálogo, checkout, caja, cocina, entrega y administración; revisar responsive, teclado, lectores de pantalla y WCAG 2.2 AA.
- [ ] Probar visualmente reemisión QR y cámara en navegador/dispositivo; código, CSS y recursos HTTP están verificados, pero no se comprobaron permisos de cámara, compatibilidad real de `BarcodeDetector` ni controles táctiles físicos.
- [ ] Probar reemisión/asistencia de credencial ante pérdida de respuesta sin volver a revelarla en seguimiento y sin crear pagos sintéticos.
- [x] Implementar y probar reportes filtrables/CSV protegido y el centro SaaS de soporte/auditoría: suite local 193 passed/46 skipped; runner PostgreSQL aislado 238 passed/1 skipped y revisión 0014 confirmada; ambos JS pasan `node --check`.
- [x] Ejecutar migraciones/RLS en PostgreSQL aislado r3; `alembic_version=0014_phase12_reporting`. La migración solo se aplicó al clon de pruebas, nunca a `uniFoodBD`.
- [ ] Completar las superficies restantes de Fase 12: administración de campus/concesionarios/establecimientos, usuarios operativos, roles/permisos y catálogo/disponibilidad desde paneles, con pruebas y auditoría.
- [ ] Resolver los 510 diagnósticos Ruff con cambios pequeños y pruebas; actualizar dependencia/test harness para la advertencia Starlette/httpx.
- [ ] Ejecutar carga acordada (1 000 sesiones, 120 solicitudes/s, p95 ≤2 s), pruebas de reconexión y restauración con métricas; medir RPO/RTO y disponibilidad en vez de afirmarlos.
- [ ] Recibir criterios de fases 11, 13 y 14 y artefactos APF1/APF2/WP01–WP06/T0–T1; completar/validar la matriz de trazabilidad antes de aceptar alcance adicional.

## Operación local segura

- [x] Corregir el arranque local cuando Windows rechaza el binding `127.0.0.1:5433`: Compose y el lanzador usan `POSTGRES_PORT=55433` por defecto, sin modificar volúmenes ni sobrescribir una elección explícita distinta.

- Inicio Windows: ejecuta `.\start-local.cmd`.
- Revisar estado: `docker compose ps`.
- Logs locales: `docker compose logs -f api reservation-worker postgres` (revisar antes de compartir; nunca exponer secretos).
- Detener conservando el volumen Docker de origen: `docker compose down`.
- No ejecutar `docker compose down -v` ni borrar `unifood_pgdata`. El PostgreSQL 17 destino corre como servicio local de Windows, fuera del volumen Docker de PostgreSQL 16.
- API/worker en Compose usan la URL de contenedor configurada en `.env` para llegar a `host.docker.internal:5432`; Python en Windows usa la URL host `127.0.0.1:5432`. No imprimir ni compartir `.env`.

## Pruebas PostgreSQL aisladas

- Validación final: proyecto `unifood-phase12-rls-20261204-r3`; **238 passed, 1 skipped, 1 warning**. `alembic_version` devolvió `0014_phase12_reporting`.
- Los contenedores r3 quedaron detenidos y el volumen `unifood-phase12-rls-20261204-r3_unifood_pgdata` se conserva. No se ejecutó `down -v` ni se borraron volúmenes.
- En nuevas corridas, usar un nombre de proyecto nuevo, credenciales aleatorias efímeras y un `--env-file` temporal explícito; mantener `UNIFOOD_DEMO_SEED=false`. No leer `.env`, no reutilizar credenciales temporales y nunca apuntar las pruebas a `uniFoodBD`.

## Acceso actual

- Catálogo y login: `http://127.0.0.1:8000/` y `/login`; la API de health respondió 200. El registro público crea solo una identidad de estudiante.
- Paneles: `/student/dashboard`, `/cashier/dashboard`, `/kitchen/dashboard`, `/delivery/dashboard`, `/business/dashboard`, `/platform/dashboard`, `/context/select`. Fase 10: emitir con `POST /api/v1/orders/{order_id}/pickup-credential` y validar/consumir con `POST /api/v1/dashboard/orders/{order_id}/delivery`.
- Las cuentas `demo.*@unifood.com` son sintéticas y solo existen en esta DB de prueba. Sus claves están cifradas en [`backups/unifood-demo-credentials-20261204.dpapi`](backups/unifood-demo-credentials-20261204.dpapi); sigue la [guía local de descifrado](reports/acceso-cuentas-demo.md). Los buzones no fueron verificados.
- Para cuentas reales hacen falta personas, correos institucionales individuales, tenant y establecimientos autorizados. El fixture DEMO no reemplaza ese padrón; una ruta escrita manualmente no concede permisos.
- No leer ni compartir `.env`, hashes, contraseñas, tokens de sesión ni credenciales de recojo.
