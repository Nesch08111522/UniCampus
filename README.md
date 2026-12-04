# UniFood Campus

Aplicación web local para cafeterías universitarias, basada en FastAPI, PostgreSQL, Alembic, Docker Compose y HTML/CSS/JavaScript. Mantiene un monolito modular con `controller`, `logic_rules`, `processor`, `persistence`, `integrations` y `ui`.

> **Estado al 3 de diciembre de 2026: NO LISTO para piloto con datos reales.** La corrección RLS `0010`/`0011` y sus pruebas solo se aplicaron al clon de auditoría. La base operativa sigue en `0009_manual_payments`, conserva el P0 y el API/worker operativos no fueron reconstruidos con este código. Los dashboards de personal tampoco tienen memberships/roles asignados.

Consulta el [informe de estado y auditoría de fases 0–8](reports/estado-2026-12-03.md) y la lista priorizada en [`TODO.md`](TODO.md).

## Estado operativo verificado

- Aplicación local: [`http://127.0.0.1:8000/`](http://127.0.0.1:8000/); login: `/login`.
- Revalidación del 3 de diciembre, 19:39: API y worker activos, PostgreSQL 16 saludable, `/` y `/api/v1/health` HTTP 200; Alembic operativo confirmado en `0009_manual_payments`.
- Conteos agregados verificados previamente: 1 usuario, 0 `user_memberships`, 0 `membership_roles`, 0 grants SaaS.
- El frontend corregido de CSRF ya está incluido en la imagen de API reconstruida. La reconstrucción fue solo de `api`, sin dependencias ni migraciones; el health y la portada siguieron respondiendo 200.
- Los cambios de seguridad RLS del código fuente aún no están desplegados en los contenedores operativos; no se ejecutó `0010`/`0011` sobre esta base.
- PostgreSQL del proyecto es versión 16, mientras que el plan menciona PostgreSQL 17. **No cambies la imagen del volumen existente directamente**: requiere restauración/upgrade ensayado en un clon.
- La base usa `UNIFOOD_DEMO_SEED=false`; el volumen operativo no se eliminó ni reinicializó. No compartas ni leas en salida pública el archivo `.env`.

## Corrección RLS ensayada solo en clon — P0 aún activo en la base operativa

La prueba inicial reprodujo que `unifood_app` podía falsificar `app.user_id`, `app.tenant_id` y `app.establishment_id` y leer pedidos ajenos; también se verificó el riesgo de `app.lookup_email`. Se añadieron las migraciones Alembic `0010_signed_rls_context` (claims HMAC-SHA256 ligados al XID y a un vencimiento breve; clave derivada almacenada en un esquema privado) y `0011_fail_closed_rls_claims` (rechaza campos obligatorios ausentes y ventanas de vigencia incoherentes). Todas las políticas consumen claims verificados mediante el helper SQL; el fallback de GUCs sin firma solo sirve para pasos heredados anteriores a `0010`.

En el clon independiente se comprobaron suplantación de lectura y escritura, lookup de usuarios, replay entre transacciones, campos firmados malformados, acceso a la clave y permisos/`search_path`/ownership de funciones `SECURITY DEFINER`. La suite completa allí terminó con **185 passed, 1 skipped y 1 warning**. Esto no cambia el estado de la instancia operativa: su base sigue en `0009_manual_payments` y continúa vulnerable hasta una ventana de despliegue aprobada. No se reconstruyeron ni reiniciaron el API/worker operativos con el nuevo código.

**Rotación de `UNIFOOD_SECRET_KEY`:** cambiar solo la variable del API/worker invalida las firmas y el acceso a RLS falla cerrado; no existe rotación en línea implementada. Antes de rotarla se necesita un procedimiento coordinado que actualice la clave derivada privada y la configuración de todos los procesos, en ventana de mantenimiento y con pruebas. No rotar como cambio aislado.

## Corrección CSRF del checkout

La API de pedidos exige sesión, `Idempotency-Key` y `X-CSRF-Token`. El frontend antes omitía el header, de modo que el checkout iba a recibir 403. Se añadió `tests/unit/test_checkout_client_contract.py`, se comprobó RED antes del cambio, se añadió `X-CSRF-Token` al checkout y el test pasó. También pasaron `node --check`, las pruebas focalizadas API/contrato (**2 passed**) y la inspección del JavaScript servido tras reconstruir API.

## Estado resumido por fases

| Fase | Estado |
|---|---|
| 0 Auditoría | Auditoría de fases 0–8 documentada; falta trazabilidad APF1/APF2 |
| 1 Docker | Stack local verificado; PG16 vs PG17 requerido sin plan de upgrade |
| 2 Identidad | Parcial: registro/login/sesiones/cookies/hash; falta alta/invitación de personal y recuperación verificada de contraseña |
| 3 RLS/RBAC | Bloqueada: test PostgreSQL confirma suplantación mediante GUCs runtime |
| 4 Dashboards | Parcial: rutas/código presentes, pero no existen memberships/roles de perfil para iniciar sesión |
| 5 Catálogo | Parcial: CRUD existente; reactivación de entidades y altas de personal incompletas |
| 6 Reservas | Parcial: transacciones/ledger/worker y pruebas PostgreSQL; falta revisión de vigencia completa de tandas en la función de reserva |
| 7 Pedidos | Parcial: flujos de servicio digital/asistido; faltan acciones UI y comparar canal en replay idempotente |
| 8 Pagos | Parcial: registro manual y conciliación/cancelación de pagos en código; faltan recorridos UI completos |
| 9–14 | Sin especificación en el archivo recibido; no se inventaron requisitos |

Los pagos del piloto son **manuales**: no hay pasarela, confirmación bancaria automática, billetera ni integración externa simulada.

## Acceso a vistas y credenciales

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

Una ruta escrita manualmente no otorga acceso; las páginas privadas deben responder 401/403 cuando la sesión, pertenencia o permiso no lo permite. La base tiene un usuario existente, pero su contraseña/perfil no están verificados ni se divulgarán. Para habilitar personal hace falta un procedimiento seguro de onboarding/provisión que hoy no existe.

## Inicio y operación Docker

Docker Desktop y Compose v2 deben estar iniciados. Para ejecutar el lanzador de Windows:

```powershell
.\start-local.cmd
```

Si no existe `.env`, el lanzador crea uno a partir de `.env.example`, genera secretos locales y habilita datos demo sintéticos para la primera ejecución. Si ya existe, conserva el valor configurado de `UNIFOOD_DEMO_SEED`; en este equipo está desactivado. **No compartas `.env` ni ejecutes seed en una base con datos reales.**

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
