# UniFood Campus — estado y trabajo pendiente

**Actualizado:** 3 de diciembre de 2026, 21:08 (UTC−05:00)

**Estado global:** `not_ready` — `uniFoodBD` quedó migrada a PostgreSQL 17 y en Alembic `0011`; API y worker ya conectan al destino. No habilitar piloto con personas reales: faltan memberships/roles autorizados, credenciales de personal y cierre de brechas funcionales de las fases 2–8.
**Alcance especificado:** fases 0–8. El plan anuncia 14, pero el documento recibido termina en la Fase 8.

## Evidencia vigente

- Corte 21:01: Compose muestra API, `reservation-worker` y PostgreSQL activos. `/`, `/api/v1/health`, `/api/v1/catalog/sites` y `/api/v1/catalog/establishments` respondieron HTTP 200; las nueve páginas privadas y `GET /api/v1/dashboard` devolvieron HTTP 401 sin cookies.
- Desde los contenedores API y worker, SQLAlchemy conectó a la base `uniFoodBD` con el rol `unifood_app`; la comprobación de privilegios devolvió `rolsuper=false` y `rolbypassrls=false` en ambos casos.
- Destino local: PostgreSQL 17.12, Alembic `0011_fail_closed_rls_claims`, 29 tablas públicas, 28 con RLS y `FORCE ROW LEVEL SECURITY`, 112 políticas. El usuario runtime comprobó que GUCs de identidad y payload/firma falsificados se rechazan por `public.unifood_context_claims()` dentro de una transacción con `ROLLBACK`.
- Conteos agregados, sin leer filas personales: 1 usuario, 0 `user_memberships`, 0 `membership_roles` y 0 grants SaaS. Por eso no existen credenciales verificadas para caja, cocina, entrega, administración de concesionario ni SaaS.
- El origen Docker PostgreSQL 16 continúa saludable en `127.0.0.1:5433`, con su volumen preservado para rollback. El respaldo del origen y el respaldo previo del destino fueron comprobados con `pg_restore --list`; la restauración se hizo sin `--clean` y se conservaron ambos archivos locales.
- La suite completa independiente sobre clon PostgreSQL: **185 passed, 1 skipped, 1 warning**. Ese resultado corresponde al clon y no es una certificación integral del destino nuevo ni de todos los recorridos de negocio.
- Pruebas focalizadas de paneles/RBAC/servicio: **29 passed, 1 warning** en clon PostgreSQL. Cubren páginas por perfil, derivación, selección de contexto, rechazo de rutas/acciones ajenas y reglas de servicio; el smoke HTTP real dio 401 a las rutas protegidas sin sesión.
- Prueba focalizada del checkout/API: **2 passed, 1 warning**. `node --check`, `compileall`, `docker compose config --quiet` y Ruff selectivo de reglas `F` en los archivos revisados finalizaron correctamente en la verificación previa.
- Ruff global: **513 hallazgos**: 427 E501, 51 B008, 25 I001, 9 F401 y 1 UP035. Esta deuda sigue pendiente.
- El Python del host no tiene FastAPI instalado; las suites se ejecutan en el runner Docker con `requirements-dev.txt`.
- Las credenciales y claves compartidas durante la configuración deben tratarse como expuestas y rotarse coordinadamente. Cambiar `UNIFOOD_SECRET_KEY` por separado rompe la validación de firmas; exige rekey coordinado de la clave privada de RLS y todos los procesos.

Ver [informe detallado de auditoría](reports/estado-2026-12-03.md) y [README](README.md).

## Matriz breve por fase

| Fase | Estado | Siguiente criterio de salida |
|---|---|---|
| 0 Auditoría integral | Auditada parcialmente | Recibir APF1/APF2 y completar matriz de trazabilidad |
| 1 Docker/entorno | Destino PostgreSQL 17 operativo; origen PG16 preservado | Ensayar restauración completa/rollback y documentar RPO/RTO antes del piloto |
| 2 Identidad/sesiones | Parcial | Alta/invitación de personal, recuperación verificada y cuentas autorizadas con credenciales emitidas de forma segura |
| 3 Multitenancy/RLS | `0010`/`0011` desplegadas en destino y prueba runtime de claims falsa rechazada | Provisionar datos/personas autorizadas y ejecutar recorrido de aislamiento por dos tenants/establecimientos; conservar la prueba integral en clon |
| 4 Dashboards | Vistas/endpoints implementados y tests de rol aprobados; activación real bloqueada | Provisionar usuarios autorizados y recorrer cada perfil/contexto real en navegador |
| 5 Catálogo | Parcial | Reactivación visible, onboarding de personal, permisos/UI probados |
| 6 Reservas | Parcial | Validar ventana temporal en función SQL; cubrir worker/ledger/concurrencia en PostgreSQL |
| 7 Pedidos | Parcial | Comparar canal en replay, añadir acciones UI asistidas/cancelación, completar incidencias |
| 8 Caja/pagos | Parcial | Completar UI de conciliación/devoluciones y verificar estados tardíos en flujo real |
| 9–14 | No especificadas | Obtener los prompts/criterios originales; no inventar requisitos |

## Prioridad inmediata

### P0 — RLS desplegada; preparar el piloto de forma segura

- [x] Firmar claims con HMAC ligado a transacción y expiración; verificar en PostgreSQL y mantener la clave en esquema privado fuera del alcance de `unifood_app`.
- [x] Probar suplantación de lectura/escritura, `app.lookup_email`, replay entre transacciones, claims malformadas y acceso a clave en un clon PostgreSQL; revisar ownership, `search_path` y ACL de funciones `SECURITY DEFINER`.
- [x] Crear `0010_signed_rls_context` y `0011_fail_closed_rls_claims`; pasar upgrade limpio y suite completa en clon PostgreSQL aislado.
- [x] Respaldar el origen Docker y el destino vacío; restaurar los datos en `uniFoodBD`/PostgreSQL 17 sin `--clean`, aplicar hasta `0011`, reconstruir API y worker y verificar HTTP, SQLAlchemy y el rechazo de GUCs falsificadas en destino.
- [ ] Planear rotación de credenciales/secretos expuestos. Rotar `UNIFOOD_SECRET_KEY` solo con rekey coordinado de la tabla privada, todos los procesos, pruebas y rollback; no cambiar únicamente la variable.
- [ ] Revisar exposición de red de PostgreSQL 17 y limitarla a los orígenes estrictamente necesarios para host/Docker antes de cualquier uso fuera de la laptop. No alterar el binding sin comprobar previamente el acceso desde Compose.

### P1 — Bloqueos de uso por perfiles/flujo

- [ ] Diseñar alta inicial segura de administrador/tenants y provisión/invitación de personal; no crear roles por SQL manual no auditado.
- [ ] Completar el [padrón funcional de perfiles](reports/padron-funcional-perfiles.md) con personas reales aprobadas: nombre, correo, perfil, tenant y establecimientos; crear memberships, roles y scopes solo mediante flujo administrativo auditado. No generar cuentas genéricas ni contraseñas inventadas.
- [ ] Completar recuperación de contraseña solo con verificación real de correo; no simular proveedor.
- [ ] Validar dentro de la función de reserva que la tanda está vigente por fecha/hora y establecimiento.
- [ ] Asegurar que la idempotencia compara canal y payload relevante al reproducir pedidos digitales/asistidos.
- [ ] Añadir a la interfaz de caja creación asistida/cancelación; completar conciliación, rechazo y solicitudes de devolución visibles y trazables.
- [ ] Añadir UI para reactivar categorías, productos y tandas desactivadas, respetando permisos.
- [ ] Completar estados/acciones de incidencias y desplegador de Transactional Outbox con idempotencia, reintentos y vista de fallos.

### P2 — Validación y preparación del piloto

- [ ] Recorrido real con navegador de registro, login, selector, catálogo, checkout, caja, cocina, entrega y administración; revisar responsive, teclado, lectores de pantalla y WCAG 2.2 AA.
- [ ] Probar reemisión/asistencia de credencial de recojo cuando se pierde la respuesta inicial, sin volver a revelar credenciales en seguimiento.
- [ ] Resolver los 513 hallazgos Ruff con cambios pequeños y pruebas; actualizar dependencia/test harness para la advertencia Starlette/httpx.
- [ ] Ejecutar carga acordada (1 000 sesiones, 120 solicitudes/s, p95 ≤2 s), pruebas de reconexión y restauración con métricas; medir RPO/RTO y disponibilidad en vez de afirmarlos.
- [ ] Recibir fases 9–14 y artefactos APF1/APF2/WP01–WP06/T0–T1; mapear criterios antes de aceptar alcance adicional.

## Operación local segura

- Inicio Windows: ejecuta `.\start-local.cmd`.
- Revisar estado: `docker compose ps`.
- Logs locales: `docker compose logs -f api reservation-worker postgres` (revisar antes de compartir; nunca exponer secretos).
- Detener conservando el volumen Docker de origen: `docker compose down`.
- No ejecutar `docker compose down -v` ni borrar `unifood_pgdata`. El PostgreSQL 17 destino corre como servicio local de Windows, fuera del volumen Docker de PostgreSQL 16.
- API/worker en Compose usan la URL de contenedor configurada en `.env` para llegar a `host.docker.internal:5432`; Python en Windows usa la URL host `127.0.0.1:5432`. No imprimir ni compartir `.env`.

## Ejecutar pruebas PostgreSQL aisladas

```powershell
docker compose -p unifood-rls-audit -f docker-compose.yml -f docker-compose.test.yml run --build --rm rls-tests
```

Después, detener el clon sin eliminar su volumen:

```powershell
docker compose -p unifood-rls-audit -f docker-compose.yml -f docker-compose.test.yml stop postgres
```

El clon usa un proyecto/volumen distintos, fuerza `UNIFOOD_DEMO_SEED=false` y alcanza `0011_fail_closed_rls_claims`. El último recorrido completo dio 185 pasadas, 1 omitida y 1 warning. No correr contra el servicio Compose operativo ni contra datos de personas.

## Acceso actual

- Catálogo y registro de estudiante: `http://127.0.0.1:8000/` y `/login`. La portada, health y consultas públicas de catálogo responden HTTP 200.
- Paneles con ruta prevista en el código: `/student/dashboard`, `/cashier/dashboard`, `/kitchen/dashboard`, `/delivery/dashboard`, `/business/dashboard`, `/platform/dashboard`, `/context/select`.
- No hay credenciales verificadas de perfiles staff. La base tiene 0 memberships, roles asociados o grants SaaS; el registro público solo crea una identidad de estudiante, no perfiles de personal. Una ruta escrita manualmente no concede permisos.
- No se debe inventar ni compartir una credencial. Para dar de alta cada perfil hacen falta personas, correos, tenant y establecimientos autorizados.
- No leer ni compartir `.env`, hashes, contraseñas, tokens de sesión ni credenciales de recojo.
