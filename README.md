# UniFood Campus

Aplicación web local para cafeterías universitarias, basada en FastAPI, PostgreSQL, Alembic, Docker Compose y HTML/CSS/JavaScript. Mantiene un monolito modular con `controller`, `logic_rules`, `processor`, `persistence`, `integrations` y `ui`.

La cocina agrupa la cola autorizada por iniciar, en preparación y listos. El refresco usa cinco segundos por defecto y se puede configurar con `data-refresh-ms` en el `body` (mínimo 5000 ms); se pausa en pestañas ocultas y mientras el foco está en la cola. Tras un fallo de consulta se informa la recuperación. Ejecuta `node --test tests/ui/kitchen_dashboard.test.cjs` para las pruebas de red y foco; estas no sustituyen el recorrido real con navegador y PostgreSQL aislado.

La vista de estudiante permite cancelar un pedido pendiente mediante la API y evita que respuestas tardías mezclen menús de establecimientos. Caja conserva en la pestaña la clave y los datos del pedido asistido ante una respuesta incierta, para reintentarlo sin duplicarlo; la clave se limita al usuario y establecimiento del contexto. El escáner de entrega detiene también una cámara concedida después de abandonar la vista. Administración descarta respuestas antiguas al cambiar de establecimiento. Pruebas frontend: `node --test tests/ui/*.test.cjs`.

Validación de esta revisión: siete pruebas Node aprobadas; suite PostgreSQL aislada 255 aprobadas y dos omitidas (aprovisionamiento positivo en revisión no admitida y lanzador exclusivo de Windows). La prueba positiva de aprovisionamiento se ejecutó por separado en PostgreSQL aislado 0014 y pasó; en 0016 se comprobó que el rechazo de seguridad permanece. En navegador se recorrieron reserva digital, pago manual sintético, cocina, emisión y entrega manual de credencial, pedido asistido y cancelación, y reactivación de categoría, producto y tanda. Se corrigieron el acceso al seguimiento desde el historial y la tarjeta de inventario en pantalla estrecha. Falta validar cámara física y accesibilidad con dispositivos y lectores de pantalla reales; no se actualizó la base operativa.

> **Corte: 4 de diciembre de 2026, 15:57 (UTC−05:00).** Fases 9 (KDS) y 10 (entrega/QR) siguen desplegadas en `uniFoodBD` a `0013_pickup_credential_lifecycle`; los cambios locales de reportes se validaron en clon PostgreSQL y las migraciones candidatas `0014` y `0015` no se han aplicado a la base operativa. El sistema sigue **NO LISTO para piloto con personas reales**. El árbol local ahora incluye reactivación administrativa de categorías/productos/tandas, validación SQL de ventana de tanda mediante `0015_reservation_batch_window` y un procesador Transactional Outbox integrado al worker con reintentos y errores persistidos. La suite completa debe repetirse en un clon aislado después de estos cambios.
> Fase 10 usa token privado aleatorio, hash SHA-256, vencimiento, validación de un solo uso y cámara/alternativa manual. No se completó recorrido visual autenticado ni prueba con cámara física; la base no tiene un pedido pagado listo para probar una entrega live.

Consulta el [informe actualizado del 4 de diciembre](reports/estado-2026-12-04.md), el [informe histórico de fases 0–8](reports/estado-2026-12-03.md), la lista priorizada en [`TODO.md`](TODO.md), la [guía local de acceso, roles y bootstrap](reports/guia-acceso-local-y-roles.md), los [pasos de despliegue y registro](reports/pasos-despliegue-y-registro.md) y la [guía de acceso a cuentas DEMO](reports/acceso-cuentas-demo.md). Las claves DEMO están en un archivo DPAPI local, no en estos documentos.

## Estado operativo verificado

- Aplicación local solo en esta laptop: [`http://127.0.0.1:8000/`](http://127.0.0.1:8000/); login: `/login`. Binding loopback, sin acceso LAN configurado. API y worker están activos.
- El servicio Windows `postgresql-x64-17` está ejecutándose; `uniFoodBD` responde como PostgreSQL 17.12 y su revisión actual es `0013_pickup_credential_lifecycle`.
- Después del reinicio, API y `reservation-worker` confirmaron desde sus contenedores `uniFoodBD`, rol `unifood_app`, revisión 0013, `rolsuper=false`, `rolbypassrls=false` y `FORCE ROW LEVEL SECURITY` en `orders` y `order_lines`. Migrator se conectó como `unifood_migrator`.
- El dump `backups/uniFoodBD-pre-demo-roster-20261204-105928.dump` (**198,409 bytes**, SHA-256 `08e6f6c484066fd1299bc9710724a1e4d8243fa302c7ccaf018bad2a5e84d15e`) pasó `pg_restore --list`, ACL restringido y restauración completa en PostgreSQL 17 aislado; allí Alembic avanzó de 0012 a 0013. **El dump se tomó antes del bootstrap DEMO** y no sirve como restauración completa del padrón sintético posterior.
- `unifood_app`: `rolsuper=false`, `rolbypassrls=false`, sin `USAGE` en `unifood_private`, con `CREATE` en `public` y dueño de `public.orders`. `unifood_migrator`: `rolsuper=false`, `rolbypassrls=false`, con `USAGE`/lectura de la clave privada y miembro de `unifood_app`; hereda así propiedad/permisos DDL. Esta membresía hace que la separación runtime/migrator no sea limpia y requiere revisión.
- El build de `migrate`, API y worker pasó; Alembic aplicó `0013` con `docker compose run --rm --no-deps migrate`. API y worker se recrearon con `--no-deps`; PostgreSQL 16 de Compose no se inició y su volumen permanece conservado.
- El smoke live posterior a 0013 dio 200 para `/`, `/api/v1/health`, `app.css`, `app.js` y `dashboard.js`; `/api/v1/dashboard`, `/kitchen/dashboard`, emisión QR y entrega sin sesión dieron 401. El JS servido contiene marcadores de cámara/QR. No se generó pedido, pago ni credencial real durante la verificación.
- Antes del bootstrap DEMO se creó `backups/uniFoodBD-pre-demo-roster-20261204-105928.dump` (**198,409 bytes**, SHA-256 `08e6f6c484066fd1299bc9710724a1e4d8243fa302c7ccaf018bad2a5e84d15e`); `pg_dump` y `pg_restore --list` pasaron y el ACL se limitó a la cuenta local y SYSTEM. El backup de la app falló por falta de lectura del esquema privado; se completó con la cuenta DBA local, sin cambiar grants.
- La base conserva la identidad preexistente y los registros de demostración anteriores. Conteo posterior: 7 usuarios (6 DEMO nuevos), 2 tenants, 2 campus, 2 establecimientos, 4 memberships, 4 roles de membership, 3 scopes de establecimiento y 1 grant SaaS. El fixture nuevo añadió 1 producto y 1 tanda; no creó pedidos ni pagos.
- En PostgreSQL aislado, los tests focalizados de KDS, credenciales QR, transiciones, RLS/concurrencia y migraciones dieron **89 passed, 1 warning**. La última corrida registrada de la suite completa dio **220 passed, 4 failed, 1 skipped, 1 warning**; en esa corrida cuatro pruebas de `tests/api/test_phase12_reports.py` recibieron 404. En la revisión final hay una implementación candidata de reportes en el árbol local y el router está incluido en el `main.py` fuente, pero no se volvió a ejecutar la suite tras esos cambios. La API desplegada aún responde 404 para reportes y la migración 0014 no está aplicada. Ninguna de las pruebas anteriores escribió en `uniFoodBD`.
- El contenedor PostgreSQL 16 de Compose está detenido; su volumen se conserva. El destino PostgreSQL 17 del servicio Windows continúa activo. La restauración previa del destino fue verificada y se hizo sin `--clean`.
- `UNIFOOD_DEMO_SEED=false`: no se ejecutó el seed automático de Compose; el padrón sintético se provisionó explícitamente con el bootstrap de una sola vez. El bundle de claves quedó cifrado por DPAPI y con ACL local. No compartas ni leas en salida pública el archivo `.env`.

## Corrección RLS aplicada a `uniFoodBD` — P0 mitigado y comprobado

La prueba inicial reprodujo que `unifood_app` podía falsificar `app.user_id`, `app.tenant_id` y `app.establishment_id` y leer pedidos ajenos; también se verificó el riesgo de `app.lookup_email`. Se añadieron las migraciones Alembic `0010_signed_rls_context` (claims HMAC-SHA256 ligados al XID y a un vencimiento breve; clave derivada almacenada en un esquema privado) y `0011_fail_closed_rls_claims` (rechaza campos obligatorios ausentes y ventanas de vigencia incoherentes). Todas las políticas consumen claims verificados mediante el helper SQL; el fallback de GUCs sin firma solo sirve para pasos heredados anteriores a `0010`.

En el clon independiente se comprobaron suplantación de lectura y escritura, lookup de usuarios, replay entre transacciones, campos firmados malformados, acceso a la clave y permisos/`search_path`/ownership de funciones `SECURITY DEFINER`. La última corrida completa registrada dio **220 passed, 4 failed, 1 skipped y 1 warning**; cuatro pruebas de reportes recibieron 404 en esa ejecución. El árbol local ahora contiene código candidato de reportes, pero no se ha vuelto a probar ni desplegar; el API live aún responde 404 y la base sigue en 0013. En `uniFoodBD` se verificó conexión runtime, RLS y barreras HTTP; no se ejecutó un recorrido de aislamiento de negocio cruzado live, así que la prueba integral sigue siendo la del clon y no una certificación para producción.

**Rotación de secretos:** los valores de credenciales compartidos durante la configuración deben tratarse como expuestos y planearse para rotación coordinada; no se reproducen aquí. Cambiar solo `UNIFOOD_SECRET_KEY` invalida las firmas y hace que RLS falle cerrado; rotarla requiere actualizar coordinadamente la clave derivada privada y todos los procesos en una ventana probada. No cambiar esa clave de forma aislada.

## Corrección CSRF del checkout

La API de pedidos exige sesión, `Idempotency-Key` y `X-CSRF-Token`. El frontend antes omitía el header, de modo que el checkout iba a recibir 403. Se añadió `tests/unit/test_checkout_client_contract.py`, se comprobó RED antes del cambio, se añadió `X-CSRF-Token` al checkout y el test pasó. También pasaron `node --check`, las pruebas focalizadas API/contrato (**2 passed**) y la inspección del JavaScript servido tras reconstruir API.

## Estado resumido por fases

| Fase | Estado |
|---|---|
| 0 Auditoría | Auditoría de fases 0–8 documentada; falta trazabilidad APF1/APF2 |
| 1 Docker | Destino PG17.12 local en `uniFoodBD`/5432; origen Docker PG16/55433 por defecto y volumen conservado; copias verificadas |
| 2 Identidad | Parcial: login/logout/sesiones/hash y seis cuentas DEMO probadas; falta invitación/recuperación verificada para personas reales |
| 3 RLS/RBAC | `0010`/`0011` aplicadas; 6 identidades sintéticas, 4 memberships y grant SaaS mínimo. El aislamiento de negocio sigue cubierto por clon, no por dos tenants reales |
| 4 Dashboards | Se verificó login, derivación y API dashboard 200 para los seis perfiles DEMO; recorrido visual de navegador y perfiles reales siguen pendientes |
| 5 Catálogo | Catálogo de prueba VITUTE con producto/tanda; CRUD y reactivación visible implementados; onboarding real de personal sigue pendiente |
| 6 Reservas | Parcial: transacciones/ledger/worker y pruebas PostgreSQL; la función SQL local valida establecimiento, activación y ventana temporal mediante migración 0015; falta aplicarla y validarla en un clon actualizado |
| 7 Pedidos | Parcial: flujos de servicio digital/asistido; faltan acciones UI y comparar canal en replay idempotente |
| 8 Pagos | Parcial: registro manual y conciliación/cancelación de pagos en código; faltan recorridos UI completos |
| Outbox | Procesador local habilitado en `reservation-worker`: `SKIP LOCKED`, reintentos, `last_error`, `processed_at` y handlers internos observables; no hay proveedores externos simulados ni integrados |
| 9 Cocina/KDS | Implementada y desplegada; cola aislada, condicionada a pago, polling y acciones. No hay pedido pagado ni recorrido visual de tableta verificado |
| 10 Entrega/QR | Implementada y desplegada en 0013; credencial privada hasheada, 30 min, un uso, cámara/manual. No se probó emisión/entrega live con un pedido elegible ni cámara física |
| 11–14 | Sin especificación recibida; no se inventaron requisitos |

Los pagos del piloto son **manuales**: no hay pasarela, confirmación bancaria automática, billetera ni integración externa simulada.

## Acceso a vistas y credenciales

El [padrón funcional de perfiles](reports/padron-funcional-perfiles.md) documenta responsabilidades, scopes y el fixture DEMO. Las cuentas creadas no identifican a personas reales y no autorizan un piloto.

Se provisionaron seis perfiles DEMO en `uniFoodBD` con emails sintéticos `@unifood.com`, permisos mínimos por rol y un grant SaaS limitado. No se verificó la existencia de esos buzones ni se envió correo; no son cuentas reales de personas. Las claves aleatorias están cifradas con DPAPI en [`unifood-demo-credentials-20261204.dpapi`](backups/unifood-demo-credentials-20261204.dpapi); consulta la [guía para descifrarlas localmente](reports/acceso-cuentas-demo.md). No se guardan contraseñas en Markdown, ni se deben copiar tokens, hashes o valores de `.env`.

| Vista | URL local | Acceso necesario |
|---|---|---|
| Catálogo / registro | `/` y `/login` | Registro público para crear una cuenta propia de estudiante; no concede roles de personal |
| Estudiante | `/student/dashboard` | Sesión válida de estudiante |
| Caja | `/cashier/dashboard` | Membership activa con permisos de caja y establecimiento autorizado |
| Cocina | `/kitchen/dashboard` | Membership activa con permisos de cocina |
| Entrega | `/delivery/dashboard` | Membership activa con permisos de entrega |
| Administrador de concesionario | `/business/dashboard`, `/business/catalog` | Membership tenant-admin/contexto autorizado |
| Administrador SaaS | `/platform/dashboard`, `/platform/catalog` | Grant SaaS explícito y auditado |
| Selección de contexto | `/context/select` | Usuario autenticado con más de un contexto autorizado |

Las páginas usan una plantilla común con navegación, métricas reales y acciones distintas por rol. Los endpoints principales son:

| Perfil | APIs principales |
|---|---|
| Estudiante | `GET /api/v1/dashboard`; `POST /api/v1/orders`; `GET /api/v1/orders/{order_id}`; `POST /api/v1/orders/{order_id}/cancel` |
| Caja | `GET /api/v1/dashboard`; `POST /api/v1/dashboard/orders/{order_id}/payment`, `/payment/reject` y `/cancel` para pedidos asistidos; `GET /api/v1/dashboard/orders/{order_id}/payments`; `POST /api/v1/dashboard/orders/{order_id}/refund-requests` |
| Cocina | `GET /api/v1/dashboard` (cola pagada y aislada); `POST /api/v1/dashboard/orders/{order_id}/preparation` (inicio/listo); `POST /api/v1/orders/{order_id}/incidents` |
| Entrega | `GET /api/v1/dashboard`; credencial del pedido mediante `POST /api/v1/orders/{order_id}/pickup-credential`; validar/consumir mediante `POST /api/v1/dashboard/orders/{order_id}/delivery` |
| Admin. concesionario/local | `GET /api/v1/dashboard`; gestión de locales, categorías, productos, tandas y asignación de personal en `/api/v1/admin/establishments/...`; conciliación: `GET /api/v1/dashboard/payments/reconciliation`, `POST /api/v1/dashboard/orders/{order_id}/payments/reconcile` |
| Admin. SaaS | `GET /api/v1/dashboard`; `GET/POST /api/v1/admin/campuses`, `PATCH /api/v1/admin/campuses/{campus_id}`, `GET/POST /api/v1/admin/tenants`, `PATCH /api/v1/admin/tenants/{tenant_id}` |

Las pruebas de clon confirman 403 en vistas ajenas y 200 para perfiles permitidos; en la base local se comprobó login, rol, dashboard API y logout para las cuentas sintéticas. Las escrituras siguen exigiendo CSRF y permiso/contexto backend. La cuenta de negocio DEMO no equivale a una persona administradora real; la identidad preexistente se conservó sin asignarle permisos. El panel de personal no crea identidades ni emite invitaciones.

## Inicio y operación Docker

Docker Desktop y Compose v2 deben estar iniciados. Para ejecutar el lanzador de Windows:

```powershell
.\start-local.cmd
```

Si no existe `.env`, el lanzador crea uno a partir de `.env.example`, genera secretos locales y puede habilitar datos demo sintéticos para la primera ejecución. En este equipo `UNIFOOD_DEMO_SEED=false`; ya se aplicó un fixture manual DEMO de una sola vez. No borres/recrees `.env` para reiniciar el sistema ni repitas el bootstrap. **No compartas `.env` ni ejecutes seed en una base con datos reales.**

En esta configuración, Python ejecutado en Windows usa `UNIFOOD_DATABASE_URL` hacia `127.0.0.1:5432`; API/worker de Compose usan `UNIFOOD_DOCKER_DATABASE_URL` y el migrador `UNIFOOD_DOCKER_MIGRATION_DATABASE_URL` para llegar al PostgreSQL 17 del host. El PostgreSQL 16 de Compose se publica por defecto en `127.0.0.1:55433` para evitar el rango reservado que rechazaba el binding de `5433`; puedes cambiarlo mediante `POSTGRES_PORT` si necesitas otro puerto. No borres su volumen. `UNIFOOD_DEMO_SEED=false`; el fixture manual DEMO ya fue aplicado una sola vez y no debe repetirse.

Comandos útiles:

```powershell
docker compose ps
docker compose logs -f api reservation-worker postgres
docker compose down
```

`docker compose down` detiene/retira contenedores y conserva el volumen. No uses `docker compose down -v` ni elimines el volumen PostgreSQL. `GET /api/v1/health` es una comprobación mínima de liveness; no sustituye pruebas de funcionalidad ni de seguridad.

## Pruebas PostgreSQL aisladas

Se agregó `docker-compose.test.yml`, `Dockerfile.test` y `Dockerfile.test.dockerignore` para ejecutar tests en un proyecto Compose y volumen distintos del operativo. El runner usa PostgreSQL 16, fuerza seed falso y conecta las pruebas de seguridad al rol runtime `unifood_app`:

```powershell
docker compose -p unifood-rls-audit -f docker-compose.yml -f docker-compose.test.yml run --build --rm rls-tests
```

El host del clon usa `127.0.0.1:55439`. Al terminar, detén el PostgreSQL de pruebas sin borrar el volumen:

```powershell
docker compose -p unifood-rls-audit -f docker-compose.yml -f docker-compose.test.yml stop postgres
```

Última suite completa registrada en el clon: **220 passed, 4 failed, 1 skipped, 1 warning**. Cuatro pruebas de `test_phase12_reports.py` recibieron 404 en esa corrida; el omitido es el lanzador Windows al correr en Linux. Después se encontraron en el árbol local un controlador/servicio/UI de reportes, pruebas y la migración candidata `0014_phase12_reporting`, pero no se volvió a correr la suite. La API desplegada aún devuelve 404 para esas rutas y la base sigue en `0013_pickup_credential_lifecycle`; no desplegar 0014 sin revisar y validar esos artefactos. La suite focalizada de Fases 9/10 y migraciones dio **89 passed, 1 warning**. La advertencia es `StarletteDeprecationWarning` por `httpx` con `starlette.testclient`. El PostgreSQL del clon se detuvo sin borrar su volumen.

En el runner Docker, Ruff selectivo de regla `F` pasó en los archivos Python de KDS/QR/migración. En la revisión final, `compileall`, `docker compose config --quiet`, `node --check` de ambos JS y `git diff --check` finalizaron sin errores; Git emitió avisos de conversión LF/CRLF. El escaneo global previo registró 510 diagnósticos de estilo; no se afirma que el repositorio completo esté sin deuda de lint. La última corrida completa tuvo cuatro fallos de reportes y una advertencia Starlette; el código candidato de reportes posterior sigue sin validación.

## API de referencia

- `GET /api/v1/health`: liveness mínima.
- `GET /api/v1/catalog/sites`, `GET /api/v1/catalog/establishments`, `GET /api/v1/catalog/establishments/{id}/menu`: catálogo público.
- `POST /api/v1/auth/register`, `/login`, `/logout`, `/change-password`, `/deactivate`; `GET /api/v1/auth/me`; la mayoría de escrituras exigen CSRF.
- `POST /api/v1/orders`: crea reserva digital; requiere sesión, `Idempotency-Key` y `X-CSRF-Token`.
- `POST /api/v1/orders/assisted`: pedido por personal autorizado; requiere contexto, permiso y CSRF.
- `POST /api/v1/dashboard/orders/{id}/cancel`: cancela un pedido asistido pendiente desde caja, libera la reserva y registra auditoría/Outbox; requiere CSRF, contexto y `orders:assisted_create`. La función SQL se actualiza mediante `0016_assisted_order_cancellation`.
- `GET /api/v1/orders/{id}` y `POST /api/v1/orders/{id}/cancel`: seguimiento/cancelación de estudiante según reglas.
- `GET /api/v1/dashboard` y rutas `/api/v1/admin/...`: requieren perfil y permisos apropiados.
- `/api/docs` está disponible solo en configuración de desarrollo.

Los contratos y pantallas del código no implican que todos los flujos de negocio estén completos o visualmente certificados. Ver [informe detallado](reports/estado-2026-12-03.md) y [`TODO.md`](TODO.md).
