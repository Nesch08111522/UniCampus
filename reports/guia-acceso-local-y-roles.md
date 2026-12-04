# Guía local de acceso PostgreSQL, roles y bootstrap DEMO

**Actualizada:** 4 de diciembre de 2026, 11:58 (UTC−05:00)
**Destino previsto:** PostgreSQL 17 en `127.0.0.1:5432`, base `uniFoodBD`
**Estado:** roles/runtime revisados; KDS y entrega/QR desplegados en 0013; fixture DEMO es sintético. No se almacenan contraseñas en este archivo.

## 1. Estado verificado y bloqueo actual

El servicio PostgreSQL 17 está activo y `uniFoodBD` quedó en `0013_pickup_credential_lifecycle`. API/worker están activos con `unifood_app`, `rolsuper=false`, `rolbypassrls=false`; se verificó RLS FORCE en `orders` y `order_lines`. El runtime no tiene `USAGE` en `unifood_private`; además es dueño de `public.orders` y tiene `CREATE` en `public`. El migrator `unifood_migrator` también tiene `rolsuper=false`/`rolbypassrls=false`, sí tiene `USAGE` y lectura de la clave privada, pero es miembro de `unifood_app` y hereda sus permisos DDL; no es una separación limpia de roles.

Se crearon y validaron un dump pre-KDS y otro pre-bootstrap; ambos pasaron `pg_restore --list` y tienen ACL restringido. El bootstrap DEMO se ejecutó una sola vez y añadió seis cuentas sintéticas, memberships limitadas, tenant/campus/local y catálogo de prueba. No creó pedidos ni pagos; la identidad previa y los registros DEMO antiguos se conservaron. Login, dashboard API y logout se probaron para los seis perfiles.

No puedo elevar ese rol desde esta conexión: crear roles, asignar `BYPASSRLS` o conceder permisos exige una cuenta DBA/superusuario ya autorizada. No es seguro intentar convertir una cuenta runtime en superusuario ni adivinar credenciales guardadas en pgAdmin.

## 2. Reglas para claves y archivos secretos

Este documento contiene nombres de variables y marcadores, **no valores secretos**. No agregues aquí contraseñas, URL con contraseña, `UNIFOOD_SECRET_KEY`, claves de PostgreSQL, hashes, tokens de sesión/CSRF ni contraseñas DEMO.

- Mantén la URL y secretos solo en archivos locales protegidos. El `.gitignore` del proyecto excluye `.env` y `.env.*`, pero aun así no los subas, adjuntes ni pegues en el chat.
- No pongas una URL DBA en el `.env` principal de forma permanente: Compose puede usar `UNIFOOD_DATABASE_URL` como fallback de conexión para API/worker. La API y el worker deben seguir usando el rol runtime restringido.
- Para una contraseña temporal, genera un valor aleatorio único con un gestor de contraseñas y úsalo solo para el proceso local de respaldo/bootstrap. No reutilices la clave de pgAdmin ni una contraseña compartida previamente.
- `UNIFOOD_SECRET_KEY` es una clave de aplicación distinta de la contraseña PostgreSQL. No la cambies como parte de este procedimiento: UniFood la usa en el contexto firmado de RLS; rotarla exige un rekey coordinado, reinicio planificado de todos los procesos y pruebas/rollback.
- Las contraseñas aleatorias DEMO ya están generadas y verificadas; su bundle se cifró con DPAPI para el perfil Windows actual. Sigue [Acceso a cuentas DEMO](acceso-cuentas-demo.md) para recuperarlas localmente; no las pegues en documentos o logs.

Variables que pueden aparecer en `.env` (los valores son privados):

| Variable | Uso | Regla |
|---|---|---|
| `UNIFOOD_DATABASE_URL` | Conexión Python/host y entrada del proceso de bootstrap | No dejarla apuntando a un superusuario para el runtime |
| `UNIFOOD_DOCKER_DATABASE_URL` | Conexión runtime de API/worker en Docker, si está configurada | Debe usar el rol de aplicación restringido |
| `UNIFOOD_MIGRATION_DATABASE_URL` / `UNIFOOD_DOCKER_MIGRATION_DATABASE_URL` | Migraciones Alembic | Separada de la aplicación; no usarla como rol de API |
| `UNIFOOD_SECRET_KEY` | Firmas/contexto de seguridad de la aplicación | Secreto local; no imprimir ni rotar aisladamente |
| `UNIFOOD_ENV` | Entorno de ejecución | El CLI DEMO solo acepta `development` o `test` |
| `UNIFOOD_DEMO_SEED` | Seed general del arranque Compose | Mantener `false`; este bootstrap dedicado no usa el seed general |

## 3. Roles y separación de responsabilidades

Los nombres siguientes son referencias de UniFood/Compose; comprueba los nombres reales existentes en el servidor antes de conceder permisos.

| Tipo de rol | Uso permitido | Límites obligatorios |
|---|---|---|
| DBA/superusuario PostgreSQL | Administración local, preparar acceso temporal y respaldo | Uso por una persona administradora; nunca como conexión normal de API/worker |
| `unifood_app` (runtime) | Consultas/escrituras de API y worker dentro de políticas y contexto RLS | `rolsuper=false`, `rolbypassrls=false`; actualmente es dueño de `public.orders` y puede crear en `public`, lo que requiere corregir least-privilege |
| `unifood_migrator` (migraciones) | Aplicar migraciones Alembic cuando corresponda | Actualmente es miembro de `unifood_app`, hereda su propiedad/permisos DDL y por ello la separación no es limpia; usarlo solo después del dump y planear una transferencia de ownership controlada |
| `unifood_demo_bootstrap` (opcional, temporal) | Una ejecución del bootstrap DEMO autorizado | `BYPASSRLS` real, `SELECT` y solo los `INSERT` permitidos; no usar para el dump pre-KDS, deshabilitar/revocar después |
| Administrador SaaS UniFood | Perfil de aplicación representado por un grant explícito auditado | **No** es un rol PostgreSQL, no debe tener `BYPASSRLS` y no obtiene acceso irrestricto a filas |

No alteres el rol runtime para facilitar una carga. El rol temporal `unifood_backup` ya se usó para el dump pre-KDS y quedó `NOLOGIN NOBYPASSRLS`, con contraseña retirada y grants revocados. No lo uses para API ni migraciones. Si se necesita otro dump, solo una cuenta DBA puede reactivarlo temporalmente.

## 4. Preflight de solo lectura en pgAdmin

Conéctate desde pgAdmin al servidor local y selecciona `uniFoodBD`. Ejecuta esta consulta en Query Tool; solo muestra metadatos del rol conectado:

```sql
SELECT
    current_database() AS database_name,
    current_user AS connected_role,
    current_setting('server_version_num') AS server_version_num,
    role.rolsuper,
    role.rolbypassrls,
    has_schema_privilege(current_user, 'unifood_private', 'USAGE') AS private_schema_usage,
    has_schema_privilege(current_user, 'public', 'CREATE') AS public_create,
    (SELECT pg_get_userbyid(c.relowner) = current_user
       FROM pg_class c WHERE c.oid = 'public.orders'::regclass) AS owns_orders
FROM pg_roles AS role
WHERE role.rolname = current_user;
```

Antes de un respaldo futuro, el resultado debe señalar `uniFoodBD`, PostgreSQL 17, `rolsuper=true` o `rolbypassrls=true`, y acceso `USAGE`/lectura en los esquemas y tablas requeridos. En la revisión registrada, `unifood_app=false/false/USAGE=false` y `unifood_migrator=false/false/USAGE=true`; el backup pre-KDS ya fue creado con el rol temporal, ahora deshabilitado.

## 5. Alternativa preferida: usar una cuenta DBA existente una sola vez

Si en pgAdmin ya tienes una cuenta local autorizada que pasa el preflight, úsala para crear el respaldo. No guardes su URL en el `.env` principal ni la uses para API/worker. Si no sabes qué cuenta tiene esos permisos, pídele al administrador del servidor PostgreSQL que lo confirme; el nombre de usuario `postgres` por sí solo no prueba que sea superusuario.

## 6. Referencia para futuras pruebas aisladas: rol temporal de alcance mínimo

El fixture actual ya está provisionado: **no ejecutes esta sección para repetirlo**. Solo una futura tarea aprobada sobre una base aislada podría necesitar una cuenta DBA/superusuario para crear un rol temporal. `BYPASSRLS` permite leer datos protegidos; trata este rol como privilegiado, aunque no tenga `SUPERUSER`.

Primero crea el rol sin contraseña en el Query Tool:

```sql
CREATE ROLE unifood_demo_bootstrap LOGIN BYPASSRLS;
GRANT CONNECT ON DATABASE "uniFoodBD" TO unifood_demo_bootstrap;
GRANT USAGE ON SCHEMA public, unifood_private TO unifood_demo_bootstrap;
GRANT SELECT ON ALL TABLES IN SCHEMA public, unifood_private TO unifood_demo_bootstrap;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public, unifood_private TO unifood_demo_bootstrap;
```

Después, en pgAdmin abre las propiedades de `unifood_demo_bootstrap` y configura una contraseña aleatoria, única y temporal en la pestaña **Definition**. No escribas la contraseña en la consulta SQL, en este documento ni en una conversación.

El bootstrap solo inserta entidades DEMO; no necesita `DELETE`, `TRUNCATE` ni DDL. Concede `INSERT` únicamente en estas tablas de `public` para la ejecución única:

```sql
GRANT INSERT ON TABLE
    public.campuses,
    public.tenants,
    public.establishments,
    public.users,
    public.user_memberships,
    public.membership_roles,
    public.establishment_memberships,
    public.saas_admin_grants,
    public.product_categories,
    public.products,
    public.batches,
    public.batch_products,
    public.auth_audit_events,
    public.audit_events
TO unifood_demo_bootstrap;
```

Esta lista cubre las inserciones del código actual; no concedas permisos de escritura sobre `orders`, `payment_attempts` u otras tablas. Si el preflight o la prueba de respaldo falla por un esquema/objeto adicional, no amplíes permisos a ciegas: revisa el esquema con el DBA y aplica el permiso mínimo que falte.

## 7. Crear y verificar respaldo antes de cualquier escritura

Usa las herramientas PostgreSQL 17 instaladas localmente. Ejecuta PowerShell desde la raíz del proyecto, con el rol DBA o temporal, y crea un nombre nuevo para no sobrescribir copias anteriores:

```powershell
$dump = Join-Path (Get-Location) ("backups\uniFoodBD-pre-kds-0012-{0}.dump" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
& 'C:\Program Files\PostgreSQL\17\bin\pg_dump.exe' -W -h 127.0.0.1 -p 5432 -U unifood_backup -d uniFoodBD -F c -f $dump
if ($LASTEXITCODE -ne 0) { throw 'pg_dump falló; no ejecutes el bootstrap.' }
& 'C:\Program Files\PostgreSQL\17\bin\pg_restore.exe' --list $dump *> $null
if ($LASTEXITCODE -ne 0) { throw 'El archivo no pasa pg_restore --list; no ejecutes el bootstrap.' }
$who = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls $dump /inheritance:r /grant:r "$($who):(F)" 'SYSTEM:(F)' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'No se pudo restringir el ACL del respaldo.' }
(Get-Item -LiteralPath $dump).Length
```

`unifood_backup` debe ser el rol temporal de solo lectura descrito en [los pasos de despliegue y registro](pasos-despliegue-y-registro.md), o reemplázalo por una cuenta DBA ya validada. `-W` solicita la contraseña interactivamente; no la agregues a los argumentos. El ACL deja el dump accesible a la cuenta Windows actual y `SYSTEM`; los dumps contienen datos y claves privadas de PostgreSQL. Si no puedes producir y leer el dump, detente. No uses `--clean`, `DROP`, `TRUNCATE`, restauraciones ni elimines respaldos existentes.

## 8. Estado del bootstrap DEMO: completado

El `demo_roster_bootstrap.py` se ejecutó una vez el 4 de diciembre de 2026 en `uniFoodBD`, tras validar el dump nuevo y la suite PostgreSQL aislada. Creó el fixture UTP–Trujillo/VITUTE, seis usuarios sintéticos, cuatro memberships, tres scopes de establecimiento, un grant SaaS y un producto/tanda. No se creó una cuenta temporal `unifood_demo_bootstrap` ni se alteraron grants.

**No vuelvas a ejecutar el bootstrap**: es de una sola ejecución, los identificadores ya existen y debe permanecer restringido a bases de prueba. Si en el futuro se necesita otro padrón, crea un plan/test con identificadores nuevos, clona primero la DB y valida un backup nuevo; no reutilices este roster ni lo ejecutes en producción.

## 9. Verificación posterior y cierre del acceso temporal

La verificación posterior ya se completó: seis login/derivaciones y dashboard API 200, seis logout 204 con `/me` 401 después. Se verificaron scopes y conteos; quedan cero pedidos y cero pagos. No se guardó ninguna clave en claro. `unifood_backup` permanece deshabilitado y sus permisos fueron revocados; no se creó otro rol temporal.

El runtime continúa con `rolsuper=false` y `rolbypassrls=false`. La separación entre `unifood_app` y `unifood_migrator` sigue como pendiente independiente y no debe cambiarse sin pruebas/rollback.

## 10. Alcance DEMO aprobado

El padrón, emails sintéticos, tenant, campus, establecimiento, catálogo, tanda y scopes SaaS están en [`padron-funcional-perfiles.md`](padron-funcional-perfiles.md). El grant SaaS es solo de aplicación, global y auditado, limitado a `tenants:manage`, `campuses:manage`, `support:manage` y `metrics:read`; no confiere `BYPASSRLS` en PostgreSQL.

Estas cuentas son sintéticas: `@unifood.com` no se verificó como dominio/buzón y no se envió correo. No hay personas reales, pedidos ni pagos en este fixture. El estado del KDS y la base no equivale a estar listo para piloto.
