# Padrón funcional de perfiles — UniFood Campus

**Actualizado:** 4 de diciembre de 2026, 11:58 (UTC−05:00)<br>
**Estado:** fixture DEMO sintético provisionado en `uniFoodBD` para pruebas locales; no es padrón de personas reales ni autoriza un piloto.

## Alcance y regla de identidad

Este documento organiza los perfiles solicitados y el ámbito operativo que les corresponde, según las rutas y permisos ya presentes en el proyecto. No inventa datos de personas reales; la sección DEMO separa identidades sintéticas aprobadas y no utilizables como cuentas reales. Una persona real puede tener varias memberships y distintos roles según el contexto autorizado; el rol no debe tratarse como atributo global e inmutable de la identidad.

El preflight encontró una identidad preexistente y se conservó sin asignarle roles. Tras el bootstrap hay **7 usuarios totales (6 DEMO nuevos), 4 memberships, 4 roles de membership, 3 scopes de establecimiento y 1 grant SaaS**. También se conservaron el campus/tenant/establecimiento DEMO anteriores. El fixture nuevo no identifica personas reales ni verifica buzones.

## Matriz funcional

| Perfil | Funcionalidades objetivo | Ámbito que debe autorizarse | Vista y endpoints existentes relevantes | Estado de cuenta |
|---|---|---|---|---|
| **Estudiante** | Explorar cafeterías y menús; crear pedidos/reservas digitales; consultar y seguir sus pedidos; cancelar cuando las reglas lo permitan; reportar una incidencia. Puede revisar el estado del pago. El piloto no tiene pasarela: el pago se registra manualmente por personal autorizado, sin confirmación bancaria automática. | Su identidad y sus propios pedidos; elegir únicamente establecimiento y tanda que el catálogo habilite. No puede consultar ni operar pedidos ajenos. | `/`, `/login`, `/student/dashboard`; `POST /api/v1/orders`; `GET /api/v1/orders/{order_id}`; `POST /api/v1/orders/{order_id}/cancel`; incidencias en `POST /api/v1/orders/{order_id}/incidents`. | **DEMO activa**; la cuenta de una persona real sigue pendiente. |
| **Caja** | Registrar pedidos asistidos; consultar pedidos y pagos; registrar, confirmar o rechazar cobros manuales; consultar historial; solicitar una devolución. No concilia pagos tardíos en el flujo de administración. | Solo los establecimientos incluidos en su membership activa y permisos. Cada pedido asistido queda ligado al establecimiento autorizado. | `/cashier/dashboard`; `POST /api/v1/orders/assisted`; `GET /api/v1/dashboard/orders/{order_id}`; `POST /api/v1/dashboard/orders/{order_id}/payment`; `POST /api/v1/dashboard/orders/{order_id}/payment/reject`; `GET /api/v1/dashboard/orders/{order_id}/payments`; `POST /api/v1/dashboard/orders/{order_id}/refund-requests`. | **Membership DEMO activa** en Cafetería VITUTE; persona real pendiente. |
| **Cocina** | Visualizar la cola/KDS; consultar el detalle operativo; preparar pedidos y avanzar sus estados permitidos. | Solo establecimientos de cocina expresamente asignados; no consulta otras organizaciones o locales. | `/kitchen/dashboard`; `GET /api/v1/dashboard/orders/{order_id}`; `POST /api/v1/dashboard/orders/{order_id}/preparation`. | **Membership DEMO activa** en Cafetería VITUTE; persona real pendiente. |
| **Entrega** | Consultar pedidos listos; solicitar/mostrar credencial privada QR, validarla y registrar la entrega una sola vez. El flujo está implementado y desplegado; aún falta recorrido autenticado live con pedido elegible y cámara física. | Solo establecimientos de entrega expresamente asignados; validar únicamente pedidos de ese ámbito. | `/delivery/dashboard`; emisión `POST /api/v1/orders/{order_id}/pickup-credential`; validación/consumo `POST /api/v1/dashboard/orders/{order_id}/delivery`. | **Membership DEMO activa** en Cafetería VITUTE; persona real pendiente. |
| **Administrador del concesionario** | Gestionar establecimientos propios, categorías, productos, tandas e inventario; asignar personal existente; revisar métricas/pagos y conciliar casos pendientes dentro de su ámbito. No crea identidades nuevas ni administra campus o tenants globales con este permiso. | Tenant/concesionario propio y solo establecimientos permitidos para su membership. El campus es compartido y no convierte al usuario en propietario de datos de otro concesionario. | `/business/dashboard`, `/business/catalog`; `/api/v1/admin/establishments/...` (CRUD de establecimientos, catálogo, tandas y asignación de personal); `GET /api/v1/dashboard/payments/reconciliation`; `POST /api/v1/dashboard/orders/{order_id}/payments/reconcile`. | **Membership DEMO de tenant activa** en VITUTE; responsable real pendiente. |
| **Administrador SaaS** | Gestionar concesionarios/tenants y campus; supervisar el servicio global únicamente dentro del alcance explícitamente aprobado. La administración global no implica una excepción de RLS ni acceso irrestricto a datos personales. | Grant SaaS explícito, mínimo, auditado y separado de los roles operativos; especificar módulos, acciones y duración. | `/platform/dashboard`, `/platform/catalog`; `GET/POST /api/v1/admin/tenants`, `PATCH /api/v1/admin/tenants/{tenant_id}`; `GET/POST /api/v1/admin/campuses`, `PATCH /api/v1/admin/campuses/{campus_id}`. Otras acciones de configuración/supervisión requieren especificación y verificación de sus endpoints y permisos. | **Grant DEMO activo** con alcance limitado; operador real pendiente. |

## Padrón DEMO sintético — PROVISIONADO (solo pruebas locales)

La usuaria autorizó el 4 de diciembre de 2026 la creación de datos sintéticos en la base local de pruebas. Son identidades de demostración, no personas reales. Los correos `@unifood.com` son valores de acceso dentro de esta base: no se comprobó que existan esos buzones ni se envió correo. No se usarán en producción.

El bootstrap se ejecutó una sola vez como transacción controlada en la revisión `0012_kds_preparation_timestamps`; la base está ahora en `0013_pickup_credential_lifecycle`. Antes se creó `backups/uniFoodBD-pre-demo-roster-20261204-105928.dump` (198,409 bytes); `pg_restore --list` pasó, el ACL se restringió a la cuenta Windows local y SYSTEM, y el restore aislado avanzó de 0012 a 0013. El dump es pre-bootstrap; no se cambió `UNIFOOD_DEMO_SEED` ni se modificó la identidad preexistente.

### Entorno y catálogo DEMO

| Campo | Valor aprobado |
|---|---|
| Campus activo | `Universidad Tecnológica del Perú – Sede Trujillo` — código `UTP-TRUJILLO` |
| Tenant activo | `VITUTE`; código `TENANT-UTP-TRUJILLO` registrado en auditoría; ID PostgreSQL UUID |
| Establecimiento activo | `Cafetería VITUTE` — slug `cafeteria-universidad-trujillo`; referencia `TRUX-CAF-VITUTE` en descripción/auditoría |
| Categoría | `DEMO Categoría de prueba` |
| Producto | `DEMO Producto de prueba` — S/ 10,00; activo y disponible |
| Tanda | `DEMO Tanda de prueba 7 días` — 3 dic 2026 21:00 a 10 dic 2026 23:59 UTC−05; 30 pedidos máximos y 30 unidades disponibles |
| Pedidos y pagos | No crear; el fixture no genera ninguno |

Ubicación interna y horario del establecimiento están pendientes de validación; no se inventaron. El fixture nuevo se agregó aparte; no elimina el campus, tenant, local ni la identidad que ya existían.

### Cuentas sintéticas provisionadas

Las seis cuentas están activas y tienen hashes. No se guarda ninguna contraseña, hash ni token en este documento. Las contraseñas aleatorias están cifradas mediante DPAPI para el perfil Windows local; se verificaron logins, derivación y cierre de sesión. Consulta [Acceso a cuentas DEMO](acceso-cuentas-demo.md) para descifrarlas localmente.

| Perfil | Nombre visible | Correo DEMO | Contexto/scope aprobado | Estado |
|---|---|---|---|---|
| Estudiante | Estudiante Demo | `demo.estudiante@unifood.com` | Sin membership operativa; perfil de estudiante | `PROVISIONADO / DEMO` |
| Caja | Operador de Caja Demo | `demo.caja@unifood.com` | Tenant VITUTE; solo `cafeteria-universidad-trujillo` | `PROVISIONADO / DEMO` |
| Cocina | Operador de Cocina Demo | `demo.cocina@unifood.com` | Tenant VITUTE; solo `cafeteria-universidad-trujillo`; sin permisos financieros | `PROVISIONADO / DEMO` |
| Entrega | Personal de Entrega Demo | `demo.entrega@unifood.com` | Tenant VITUTE; solo `cafeteria-universidad-trujillo` | `PROVISIONADO / DEMO` |
| Administrador del concesionario | Administrador de Negocio Demo | `demo.negocio@unifood.com` | Tenant VITUTE; alcance del concesionario, no SaaS | `PROVISIONADO / DEMO` |
| Administrador SaaS | Administrador de Plataforma Demo | `demo.saas@unifood.com` | Grant global limitado a `tenants:manage`, `campuses:manage`, `support:manage`, `metrics:read`; no es acceso irrestricto a RLS | `PROVISIONADO / DEMO` |

El procedimiento ya completado creó y verificó el dump antes de ejecutar una sola vez `demo_roster_bootstrap.py --confirm-target uniFoodBD`, con guardas de privilegios, revisión `0012`, ventana y colisiones. El archivo de claves cifrado es local y DPAPI; el bootstrap no debe repetirse ni ejecutarse sobre producción.

Las escrituras requieren validación backend de autorización/contexto y protección CSRF. Los permisos efectivos se resuelven a partir de la identidad, membership, roles y ámbito autorizado, nunca de un `tenant_id` o `establishment_id` confiado al navegador.

## Hoja para completar con personas autorizadas

Añadir una fila por persona y por contexto/función que deba recibir. No completar con nombres o correos de ejemplo. Para cuentas con varios roles, registrar una fila por combinación de rol y ámbito.

| Nombre completo | Correo real | Perfil/rol | Tenant/concesionario | Establecimiento(s) autorizados | Permisos SaaS explícitos (si aplica) | Aprobador/fecha | Estado de onboarding |
|---|---|---|---|---|---|---|---|
| Pendiente de padrón autorizado | Pendiente | Pendiente | Pendiente/no aplica | Pendiente/no aplica | No aplica salvo aprobación SaaS | Pendiente | `NO_PROVISIONADO` |

### Criterios antes de provisionar

1. Validar que cada nombre/correo corresponde a una persona real autorizada y que el responsable del tenant aprobó el acceso.
2. Confirmar el tenant y enumerar los establecimientos; no crear scopes por inferencia de compartir campus.
3. Designar por nombre al administrador inicial de cada concesionario. La administración SaaS requiere además confirmación explícita y alcance mínimo aprobado.
4. Antes de crear cuentas reales, implementar/verificar un flujo de invitación/alta que compruebe el correo y establezca contraseña por canal seguro. No escribir contraseñas, hashes, tokens o secretos en este padrón.
5. Para personas reales, crear y auditar memberships, roles y scopes mediante el flujo administrativo validado; el fixture DEMO ya provisionado no sustituye un padrón nominal ni debe ejecutarse otra vez.
6. Marcar una fila real como `PROVISIONADO` solo tras validar persona, autorización, login y ámbito; dejar evidencia no secreta (fecha, aprobador y auditoría).

## Limitaciones actuales

Las rutas y acciones enumeradas reflejan implementación existente, no certificación de extremo a extremo. La suite focalizada de dashboards/RBAC/servicio reportó 29 pasadas y 1 advertencia en el clon PostgreSQL. En `uniFoodBD`, los seis perfiles DEMO autenticaron y el dashboard API devolvió 200; no se recorrió visualmente cada panel, no hay pedidos/pagos y no se han dado de alta personas reales. El dominio de correo no se verificó; las cuentas son solo para pruebas locales.
