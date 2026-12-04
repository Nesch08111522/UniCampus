# Padrón funcional de perfiles — UniFood Campus

**Actualizado:** 3 de diciembre de 2026  
**Estado:** plantilla funcional, no padrón nominal; no provisiona cuentas ni concede permisos.

## Alcance y regla de identidad

Este documento organiza los perfiles solicitados y el ámbito operativo que les corresponde, según las rutas y permisos ya presentes en el proyecto. No inventa nombres, correos, concesionarios, establecimientos ni credenciales. Una persona real puede tener varias memberships y distintos roles según el contexto autorizado; el rol no debe tratarse como atributo global e inmutable de la identidad.

La comprobación agregada de la base encontró **1 identidad existente, 0 memberships, 0 roles asignados y 0 grants SaaS**. No se inspeccionó quién es esa persona ni se la asigna a este padrón. Por lo tanto, este documento no acredita que exista una cuenta habilitada para ningún perfil. El alta pública puede crear una identidad de estudiante, pero no debe otorgar permisos de personal.

## Matriz funcional

| Perfil | Funcionalidades objetivo | Ámbito que debe autorizarse | Vista y endpoints existentes relevantes | Estado de cuenta |
|---|---|---|---|---|
| **Estudiante** | Explorar cafeterías y menús; crear pedidos/reservas digitales; consultar y seguir sus pedidos; cancelar cuando las reglas lo permitan; reportar una incidencia. Puede revisar el estado del pago. El piloto no tiene pasarela: el pago se registra manualmente por personal autorizado, sin confirmación bancaria automática. | Su identidad y sus propios pedidos; elegir únicamente establecimiento y tanda que el catálogo habilite. No puede consultar ni operar pedidos ajenos. | `/`, `/login`, `/student/dashboard`; `POST /api/v1/orders`; `GET /api/v1/orders/{order_id}`; `POST /api/v1/orders/{order_id}/cancel`; incidencias en `POST /api/v1/orders/{order_id}/incidents`. | **Pendiente de identificar/asociar.** El registro de estudiante es público; no se concede perfil operativo. |
| **Caja** | Registrar pedidos asistidos; consultar pedidos y pagos; registrar, confirmar o rechazar cobros manuales; consultar historial; solicitar una devolución. No concilia pagos tardíos en el flujo de administración. | Solo los establecimientos incluidos en su membership activa y permisos. Cada pedido asistido queda ligado al establecimiento autorizado. | `/cashier/dashboard`; `POST /api/v1/orders/assisted`; `GET /api/v1/dashboard/orders/{order_id}`; `POST /api/v1/dashboard/orders/{order_id}/payment`; `POST /api/v1/dashboard/orders/{order_id}/payment/reject`; `GET /api/v1/dashboard/orders/{order_id}/payments`; `POST /api/v1/dashboard/orders/{order_id}/refund-requests`. | **No provisionada:** sin membership/rol ni establecimiento asignado. |
| **Cocina** | Visualizar la cola/KDS; consultar el detalle operativo; preparar pedidos y avanzar sus estados permitidos. | Solo establecimientos de cocina expresamente asignados; no consulta otras organizaciones o locales. | `/kitchen/dashboard`; `GET /api/v1/dashboard/orders/{order_id}`; `POST /api/v1/dashboard/orders/{order_id}/preparation`. | **No provisionada:** sin membership/rol ni establecimiento asignado. |
| **Entrega** | Consultar pedidos listos; validar la credencial de recojo y registrar la entrega. La cobertura final de un flujo QR de extremo a extremo debe verificarse antes de declararlo habilitado. | Solo establecimientos de entrega expresamente asignados; validar únicamente pedidos de ese ámbito. | `/delivery/dashboard`; `GET /api/v1/dashboard/orders/{order_id}`; `POST /api/v1/dashboard/orders/{order_id}/delivery`. | **No provisionada:** sin membership/rol ni establecimiento asignado. |
| **Administrador del concesionario** | Gestionar establecimientos propios, categorías, productos, tandas e inventario; asignar personal existente; revisar métricas/pagos y conciliar casos pendientes dentro de su ámbito. No crea identidades nuevas ni administra campus o tenants globales con este permiso. | Tenant/concesionario propio y solo establecimientos permitidos para su membership. El campus es compartido y no convierte al usuario en propietario de datos de otro concesionario. | `/business/dashboard`, `/business/catalog`; `/api/v1/admin/establishments/...` (CRUD de establecimientos, catálogo, tandas y asignación de personal); `GET /api/v1/dashboard/payments/reconciliation`; `POST /api/v1/dashboard/orders/{order_id}/payments/reconcile`. | **No provisionada:** sin admin de tenant/establecimiento ni scopes autorizados. |
| **Administrador SaaS** | Gestionar concesionarios/tenants y campus; supervisar el servicio global únicamente dentro del alcance explícitamente aprobado. La administración global no implica una excepción de RLS ni acceso irrestricto a datos personales. | Grant SaaS explícito, mínimo, auditado y separado de los roles operativos; especificar módulos, acciones y duración. | `/platform/dashboard`, `/platform/catalog`; `GET/POST /api/v1/admin/tenants`, `PATCH /api/v1/admin/tenants/{tenant_id}`; `GET/POST /api/v1/admin/campuses`, `PATCH /api/v1/admin/campuses/{campus_id}`. Otras acciones de configuración/supervisión requieren especificación y verificación de sus endpoints y permisos. | **No provisionada:** 0 grants SaaS. Requiere aprobación explícita del alcance. |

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
4. Usar un flujo de invitación/alta que compruebe el correo y establezca contraseña mediante un canal seguro; forzar cambio si se usa una credencial temporal. No escribir contraseñas, hashes, tokens o secretos en este padrón.
5. Crear y auditar memberships, roles y scopes a través del flujo administrativo validado; probar login, derivación, permisos y acceso cruzado. No efectuar altas por SQL manual ni en una base demo.
6. Marcar una fila como `PROVISIONADO` únicamente tras la prueba y dejar evidencia no secreta (fecha, aprobador y referencia de auditoría).

## Limitaciones actuales

Las rutas y acciones enumeradas reflejan implementación existente, no certificación de extremo a extremo. Las pruebas focalizadas de dashboards/RBAC/servicio reportaron 29 pasadas y 1 advertencia en el clon PostgreSQL; las rutas privadas reales respondieron 401 sin sesión. No se completó un recorrido de navegador con cuentas reales porque no hay memberships ni grants en la base. No entregar credenciales hasta completar el padrón autorizado y comprobar el mecanismo de alta segura.
