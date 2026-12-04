# UniFood Campus — estado y trabajo pendiente

**Actualizado:** 3 de diciembre de 2026, 19:40 (UTC−05:00)  
**Estado global:** `not_ready` — la corrección P0 se ensayó en un clon, pero la base operativa continúa en `0009_manual_payments` y no es apta para datos reales.  
**Alcance especificado:** fases 0–8. El plan anuncia 14, pero el documento adjunto termina en la Fase 8.

## Evidencia vigente

- Revalidación operativa 19:39: API y worker activos, PostgreSQL 16 saludable, `/` y `/api/v1/health` HTTP 200; Alembic confirmado en `0009_manual_payments`. El código de seguridad RLS aún no está desplegado en esos contenedores.
- Base operativa: 1 usuario, 0 memberships, 0 roles asignados a memberships y 0 grants SaaS. No se inspeccionaron datos de cuenta, hashes ni secretos.
- Se conservó el volumen original y el respaldo previo. No se ejecutaron migraciones nuevas sobre la base operativa.
- El clon independiente `unifood-rls-audit` aplicó `0010_signed_rls_context` y `0011_fail_closed_rls_claims`; PostgreSQL quedó detenido al acabar las pruebas y su volumen propio sigue conservado.
- Suite completa en clon PostgreSQL: **185 passed, 1 skipped, 1 warning**; incluye upgrade histórico desde `0001` hasta `0011` y tests de spoofing de lectura/escritura, lookup, replay, ACL de clave y validación de claims. El skip es el lanzador Windows al correr dentro de Linux. El warning es `StarletteDeprecationWarning`.
- Prueba focalizada del checkout y API de pedidos: **2 passed, 1 warning**. `node --check`, `compileall` y `docker compose config --quiet` finalizaron correctamente.
- Ruff selectivo de reglas `F` en archivos tocados y Ruff completo para `rls_context.py`/migración `0011`: sin hallazgos; `compileall`, `node --check` y `docker compose config --quiet` pasan.
- Ruff global: **513 hallazgos**: 427 E501, 51 B008, 25 I001, 9 F401 y 1 UP035. La deuda global sigue pendiente.
- El Python del host no tiene FastAPI instalado; la suite se ejecuta con el runner Docker que instala `requirements-dev.txt`.
- `UNIFOOD_SECRET_KEY` rotada sin actualizar coordinadamente la clave derivada privada hace que el validador rechace las claims (fail-closed); falta un procedimiento/migración de rotación segura.

Ver [informe detallado de auditoría](reports/estado-2026-12-03.md) y [README](README.md).

## Matriz breve por fase

| Fase | Estado | Siguiente criterio de salida |
|---|---|---|
| 0 Auditoría integral | Auditada parcialmente | Recibir APF1/APF2 y completar matriz de trazabilidad |
| 1 Docker/entorno | Parcial, Compose local activo | Ensayar persistencia/restauración; resolver plan PG16→17 en clon |
| 2 Identidad/sesiones | Parcial | Alta/invitación de personal, recuperación verificada y cuentas de roles con credenciales emitidas de forma segura |
| 3 Multitenancy/RLS | **Corrección en clon; P0 operativo bloqueante** | Desplegar 0010/0011 de forma aprobada y repetir SQL directo con el usuario runtime operativo |
| 4 Dashboards | Parcial | Provisión inicial y pruebas de cada perfil, selección múltiple y navegador |
| 5 Catálogo | Parcial | Reactivación visible, onboarding de personal, permisos/UI probados |
| 6 Reservas | Parcial | Validar ventana temporal en función SQL; cubrir worker/ledger/concurrencia en PostgreSQL |
| 7 Pedidos | Parcial | Comparar canal en replay, añadir acciones UI asistidas/cancelación, completar incidencias |
| 8 Caja/pagos | Parcial | Completar UI de conciliación/devoluciones y verificar estados tardíos en flujo real |
| 9–14 | No especificadas | Obtener los prompts/criterios originales; no inventar requisitos |

## Prioridad inmediata

### P0 — No usar la base operativa con información sensible

- [x] Firmar claims con HMAC ligado a transacción y expiración; verificar en PostgreSQL y mantener la clave en esquema privado fuera del alcance de `unifood_app`.
- [x] Probar suplantación de lectura/escritura, `app.lookup_email`, replay entre transacciones, claims malformadas y acceso a clave; revisar ownership, `search_path` y ACL de funciones `SECURITY DEFINER`.
- [x] Crear `0010_signed_rls_context` y `0011_fail_closed_rls_claims`; pasar upgrade limpio y suite completa en clon PostgreSQL aislado.
- [ ] Preparar y aprobar despliegue coordinado: detener API/worker, construir imágenes con el firmador nuevo, migrar operativa de `0009` a `0011`, arrancar y volver a probar. No se hizo ni se considera autorizado en este corte.
- [ ] Diseñar la rotación de `UNIFOOD_SECRET_KEY` con rekey coordinado de la tabla privada y ventana de mantenimiento; no cambiar únicamente la variable de entorno.

### P1 — Bloqueos de uso por perfiles/flujo

- [ ] Diseñar alta inicial segura de administrador/tenants y provisión/invitación de personal; no crear roles por SQL manual no auditado.
- [ ] Crear memberships, membership_roles y scopes de establecimientos autorizados solo mediante flujo administrativo con auditoría y credenciales temporales emitidas con seguridad.
- [ ] Completar recuperación de contraseña solo con verificación real de correo; no simular proveedor.
- [ ] Validar dentro de la función de reserva que la tanda está vigente por fecha/hora y establecimiento.
- [ ] Asegurar que la idempotencia compara canal y payload relevante al reproducir pedidos digitales/asistidos.
- [ ] Añadir a la interfaz de caja creación asistida/cancelación; completar conciliación, rechazo y solicitudes de devolución visibles y trazables.
- [ ] Añadir UI para reactivar categorías, productos y tandas desactivadas, respetando permisos.
- [ ] Completar estados/acciones de incidencias y desplegador de Transactional Outbox con idempotencia, reintentos y vista de fallos.
- [ ] Preparar plan de PostgreSQL 16→17 con copia/restauración ensayada; no reemplazar directamente el volumen operativo.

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
- Detener conservando el volumen: `docker compose down`.
- No ejecutar `docker compose down -v` ni borrar `unifood_pgdata`.

## Ejecutar pruebas PostgreSQL aisladas

```powershell
docker compose -p unifood-rls-audit -f docker-compose.yml -f docker-compose.test.yml run --build --rm rls-tests
```

Después, detener el clon sin eliminar su volumen:

```powershell
docker compose -p unifood-rls-audit -f docker-compose.yml -f docker-compose.test.yml stop postgres
```

El clon usa un proyecto/volumen distintos, fuerza `UNIFOOD_DEMO_SEED=false` y alcanza `0011_fail_closed_rls_claims`. El último recorrido completo dio 185 pasadas, 1 omitida y 1 warning. No correr contra el servicio Compose operativo.

## Acceso actual

- Catálogo y registro de estudiante: `http://127.0.0.1:8000/` y `/login`.
- Paneles con ruta prevista en el código: `/student/dashboard`, `/cashier/dashboard`, `/kitchen/dashboard`, `/delivery/dashboard`, `/business/dashboard`, `/platform/dashboard`, `/context/select`.
- No hay credenciales verificadas de perfiles staff. La base tiene 0 memberships, roles asociados o grants SaaS; solo se puede crear una cuenta propia de estudiante por registro público. Una ruta escrita manualmente no concede permisos.
- No leer ni compartir `.env`, hashes, contraseñas, tokens de sesión ni credenciales de recojo.
