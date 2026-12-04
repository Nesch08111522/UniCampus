# UniFood Campus

Aplicación web local para cafeterías universitarias, basada en FastAPI, PostgreSQL, Alembic, Docker Compose y HTML/CSS/JavaScript. Mantiene un monolito modular con `controller`, `logic_rules`, `processor`, `persistence`, `integrations` y `ui`.

> **Estado al 3 de diciembre de 2026, 21:01 (UTC−05:00): NO LISTO para piloto con personas reales.** La base local de destino `uniFoodBD` en PostgreSQL 17.12/5432 recibió los datos respaldados del origen Docker y quedó en `0011_fail_closed_rls_claims`; API y worker fueron reconstruidos y conectan allí. El bloqueo actual es de onboarding y cobertura funcional: no hay memberships ni roles reales provisionados y las fases 2–8 conservan brechas documentadas.

Consulta el [informe de estado y auditoría de fases 0–8](reports/estado-2026-12-03.md) y la lista priorizada en [`TODO.md`](TODO.md).

## Estado operativo verificado

- Aplicación local solo en esta laptop: [`http://127.0.0.1:8000/`](http://127.0.0.1:8000/); login: `/login`. El binding es loopback, no hay acceso LAN configurado para otros dispositivos.
- Revalidación del 3 de diciembre, 21:01: Compose muestra API, worker y PostgreSQL activos; `/`, health y las dos rutas públicas de catálogo respondieron HTTP 200. Un smoke HTTP sin cookies devolvió 401 en los seis dashboards, ambas páginas de catálogo administrativo, selector de contexto y `GET /api/v1/dashboard`. La verificación SQLAlchemy previa confirmó `uniFoodBD` con `unifood_app`, `rolsuper=false` y `rolbypassrls=false`.
- PostgreSQL destino verificado: 17.12, revisión Alembic `0011_fail_closed_rls_claims`, 29 tablas públicas, 28 con RLS y `FORCE ROW LEVEL SECURITY`, 112 políticas. Conteos sin datos personales: 1 usuario, 0 memberships, 0 roles de membership y 0 grants SaaS.
- El frontend corregido de CSRF ya estaba en el código de API. En este corte se reconstruyeron API y worker; `0010`/`0011` se aplicaron al destino antes de recrear los servicios y sin reiniciar/eliminar PostgreSQL.
- La prueba con el rol runtime en `uniFoodBD` fijó GUCs de identidad y un payload/firma falsos dentro de una transacción con `ROLLBACK`; `public.unifood_context_claims()` rechazó el contexto. La suite integral (**185 passed, 1 skipped, 1 warning**) y las pruebas focalizadas de paneles (**29 passed, 1 warning**) se ejecutaron en el clon de auditoría; no se insertaron filas de prueba en la base destino.
- El origen PostgreSQL 16 de Docker sigue saludable en `127.0.0.1:5433`, con su volumen conservado como respaldo/rollback. No se detuvo ni borró. El destino PostgreSQL 17 se pobló mediante respaldo/restauración verificados, sin `--clean`.
- La base destino usa `UNIFOOD_DEMO_SEED=false`; no se cargaron datos demo. No compartas ni leas en salida pública el archivo `.env`.

## Corrección RLS aplicada a `uniFoodBD` — P0 mitigado y comprobado

La prueba inicial reprodujo que `unifood_app` podía falsificar `app.user_id`, `app.tenant_id` y `app.establishment_id` y leer pedidos ajenos; también se verificó el riesgo de `app.lookup_email`. Se añadieron las migraciones Alembic `0010_signed_rls_context` (claims HMAC-SHA256 ligados al XID y a un vencimiento breve; clave derivada almacenada en un esquema privado) y `0011_fail_closed_rls_claims` (rechaza campos obligatorios ausentes y ventanas de vigencia incoherentes). Todas las políticas consumen claims verificados mediante el helper SQL; el fallback de GUCs sin firma solo sirve para pasos heredados anteriores a `0010`.

En el clon independiente se comprobaron suplantación de lectura y escritura, lookup de usuarios, replay entre transacciones, campos firmados malformados, acceso a la clave y permisos/`search_path`/ownership de funciones `SECURITY DEFINER`. La suite completa allí terminó con **185 passed, 1 skipped y 1 warning**. En el destino real, tras desplegar `0011`, se verificó el rechazo del contexto falsificado con el rol runtime y la conexión SQLAlchemy de API y worker; la consulta pública de catálogo respondió 200. Como no hay dos tenants ni memberships reales y no se sembraron datos de prueba, la prueba de aislamiento entre datos de personas/tenants sigue siendo la del clon, no una certificación integral de negocio en producción.

**Rotación de secretos:** los valores de credenciales compartidos durante la configuración deben tratarse como expuestos y planearse para rotación coordinada; no se reproducen aquí. Cambiar solo `UNIFOOD_SECRET_KEY` invalida las firmas y hace que RLS falle cerrado; rotarla requiere actualizar coordinadamente la clave derivada privada y todos los procesos en una ventana probada. No cambiar esa clave de forma aislada.

## Corrección CSRF del checkout

La API de pedidos exige sesión, `Idempotency-Key` y `X-CSRF-Token`. El frontend antes omitía el header, de modo que el checkout iba a recibir 403. Se añadió `tests/unit/test_checkout_client_contract.py`, se comprobó RED antes del cambio, se añadió `X-CSRF-Token` al checkout y el test pasó. También pasaron `node --check`, las pruebas focalizadas API/contrato (**2 passed**) y la inspección del JavaScript servido tras reconstruir API.

## Estado resumido por fases

| Fase | Estado |
|---|---|
| 0 Auditoría | Auditoría de fases 0–8 documentada; falta trazabilidad APF1/APF2 |
| 1 Docker | Destino PG17.12 local en `uniFoodBD`/5432; origen Docker PG16/5433 y volumen conservados; copias verificadas |
| 2 Identidad | Parcial: registro/login/sesiones/cookies/hash; falta alta/invitación de personal y recuperación verificada de contraseña |
| 3 RLS/RBAC | `0010`/`0011` aplicadas en `uniFoodBD`; 28 tablas con RLS/FORCE, 112 políticas y prueba runtime de claims falsificadas; faltan memberships/roles reales y recorrido de aislamiento con datos autorizados |
| 4 Dashboards | Parcial: rutas/código presentes, pero no existen memberships/roles de perfil para iniciar sesión |
| 5 Catálogo | Parcial: CRUD existente; reactivación de entidades y altas de personal incompletas |
| 6 Reservas | Parcial: transacciones/ledger/worker y pruebas PostgreSQL; falta revisión de vigencia completa de tandas en la función de reserva |
| 7 Pedidos | Parcial: flujos de servicio digital/asistido; faltan acciones UI y comparar canal en replay idempotente |
| 8 Pagos | Parcial: registro manual y conciliación/cancelación de pagos en código; faltan recorridos UI completos |
| 9–14 | Sin especificación en el archivo recibido; no se inventaron requisitos |

Los pagos del piloto son **manuales**: no hay pasarela, confirmación bancaria automática, billetera ni integración externa simulada.

## Acceso a vistas y credenciales

El [padrón funcional de perfiles](reports/padron-funcional-perfiles.md) resume responsabilidades, scopes, endpoints existentes y los campos que el responsable debe completar con personas reales. Es una plantilla, no una lista nominal ni una autorización.

No se pueden proporcionar credenciales verificadas para caja, cocina, entrega, administrador de concesionario ni administrador SaaS. La consulta agregada mostró cero memberships, roles asignados y grants SaaS. No se inspeccionaron contraseñas, hashes, correos ni valores de `.env`, y no se deben inferir credenciales a partir de ellos.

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
| Caja | `GET /api/v1/dashboard`; `POST /api/v1/dashboard/orders/{order_id}/payment` y `/api/v1/dashboard/orders/{order_id}/payment/reject`; `GET /api/v1/dashboard/orders/{order_id}/payments`; `POST /api/v1/dashboard/orders/{order_id}/refund-requests` |
| Cocina | `GET /api/v1/dashboard`; avanzar estado mediante `POST /api/v1/dashboard/orders/{order_id}/preparation` |
| Entrega | `GET /api/v1/dashboard`; validar recojo mediante `POST /api/v1/dashboard/orders/{order_id}/delivery` |
| Admin. concesionario/local | `GET /api/v1/dashboard`; gestión de locales, categorías, productos, tandas y asignación de personal en `/api/v1/admin/establishments/...`; conciliación: `GET /api/v1/dashboard/payments/reconciliation`, `POST /api/v1/dashboard/orders/{order_id}/payments/reconcile` |
| Admin. SaaS | `GET /api/v1/dashboard`; `GET/POST /api/v1/admin/campuses`, `PATCH /api/v1/admin/campuses/{campus_id}`, `GET/POST /api/v1/admin/tenants`, `PATCH /api/v1/admin/tenants/{tenant_id}` |

Estas rutas privadas respondieron HTTP 401 sin sesión en la comprobación local; las pruebas de rol confirman 403 al intentar abrir una vista ajena y 200 para perfiles autorizados en el cliente de prueba. Las escrituras requieren CSRF y validación de permiso/contexto en el servidor. La pantalla de personal asigna una cuenta UniFood ya registrada a una función/establecimiento autorizado: no crea identidades ni emite contraseñas. La base tiene un usuario existente, pero su contraseña/perfil no están verificados ni se divulgarán. No hay un administrador inicial provisionado para iniciar ese flujo.

## Inicio y operación Docker

Docker Desktop y Compose v2 deben estar iniciados. Para ejecutar el lanzador de Windows:

```powershell
.\start-local.cmd
```

Si no existe `.env`, el lanzador crea uno a partir de `.env.example`, genera secretos locales y habilita datos demo sintéticos para la primera ejecución. Si ya existe, conserva el valor configurado de `UNIFOOD_DEMO_SEED`; en este equipo está desactivado. **No compartas `.env` ni ejecutes seed en una base con datos reales.**

En esta configuración, Python ejecutado en Windows usa `UNIFOOD_DATABASE_URL` hacia `127.0.0.1:5432`; API/worker de Compose usan `UNIFOOD_DOCKER_DATABASE_URL` y el migrador `UNIFOOD_DOCKER_MIGRATION_DATABASE_URL` para llegar al PostgreSQL 17 del host. El PostgreSQL 16 de Compose sigue publicado en `127.0.0.1:5433` como origen/rollback; no borres su volumen.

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

Último resultado de suite completa en el clon: **185 passed, 1 skipped, 1 warning**. Incluye upgrade desde esquema inicial hasta `0011_fail_closed_rls_claims`; el test omitido es el lanzador Windows al correr en Linux. La advertencia es `StarletteDeprecationWarning` por `httpx` con `starlette.testclient`. El contenedor PostgreSQL del clon se dejó detenido sin borrar su volumen.

En el runner Docker, `compileall` terminó correctamente; Ruff selectivo de reglas `F` en archivos tocados y Ruff completo en el helper `rls_context.py` y migración `0011` pasaron. Ruff global aún reporta **513 diagnósticos** (`427 E501`, `51 B008`, `25 I001`, `9 F401`, `1 UP035`). `docker compose config --quiet` y `node --check` también finalizaron correctamente. Esta deuda de lint y la advertencia de Starlette siguen pendientes.

## API de referencia

- `GET /api/v1/health`: liveness mínima.
- `GET /api/v1/catalog/sites`, `GET /api/v1/catalog/establishments`, `GET /api/v1/catalog/establishments/{id}/menu`: catálogo público.
- `POST /api/v1/auth/register`, `/login`, `/logout`, `/change-password`, `/deactivate`; `GET /api/v1/auth/me`; la mayoría de escrituras exigen CSRF.
- `POST /api/v1/orders`: crea reserva digital; requiere sesión, `Idempotency-Key` y `X-CSRF-Token`.
- `POST /api/v1/orders/assisted`: pedido por personal autorizado; requiere contexto, permiso y CSRF.
- `GET /api/v1/orders/{id}` y `POST /api/v1/orders/{id}/cancel`: seguimiento/cancelación de estudiante según reglas.
- `GET /api/v1/dashboard` y rutas `/api/v1/admin/...`: requieren perfil y permisos apropiados.
- `/api/docs` está disponible solo en configuración de desarrollo.

Los contratos y pantallas del código no implican que todos los flujos de negocio estén completos o visualmente certificados. Ver [informe detallado](reports/estado-2026-12-03.md) y [`TODO.md`](TODO.md).
