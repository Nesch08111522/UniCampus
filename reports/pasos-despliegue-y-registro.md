# Bitácora de despliegue KDS/QR y guía de altas

**Corte:** 4 de diciembre de 2026, 12:05 (UTC−05:00)
**Destino:** PostgreSQL 17 local, `127.0.0.1:5432/uniFoodBD`
**Estado:** Fases 9 y 10 desplegadas en `0013_pickup_credential_lifecycle`; seis cuentas DEMO locales ya provisionadas. La guía conserva los pasos históricos de 0012 y no es un alta de personas reales.

## 1. Estado de despliegue y qué falta para el uso por perfiles

El servicio Windows `postgresql-x64-17` está activo y el puerto 5432 escucha. `uniFoodBD` responde en PostgreSQL 17.12 y quedó en Alembic `0013_pickup_credential_lifecycle`; están presentes columnas KDS y de ciclo de credencial.

La configuración efectiva apunta a `uniFoodBD`/5432: API y `reservation-worker` Docker como `unifood_app`, migrador como `unifood_migrator`. Ambos servicios están activos y confirmaron revisión 0013. Portada, health, CSS y JS respondieron 200; dashboard, cocina, emisión QR y entrega sin sesión dieron 401. El login/logout de seis cuentas DEMO se había verificado antes de 0013; no se repitió autenticación live en este corte.

El despliegue del esquema está completado. Continúa pendiente corregir de forma planificada la separación de privilegios: `unifood_app` tiene `rolsuper=false`, `rolbypassrls=false`, no tiene `USAGE` en `unifood_private`, puede crear en `public` y es dueño de `public.orders`; `unifood_migrator` tampoco es superusuario ni tiene `BYPASSRLS`, pero es miembro de `unifood_app` y hereda permisos DDL. No revocar ni transferir ownership sin ensayar los efectos.

Se crearon `backups/uniFoodBD-pre-kds-0012-20261204-102330.dump` y el dump pre-bootstrap `backups/uniFoodBD-pre-demo-roster-20261204-105928.dump` (198,409 bytes, SHA-256 `08e6f6c484066fd1299bc9710724a1e4d8243fa302c7ccaf018bad2a5e84d15e`). Ambos pasaron `pg_restore --list`; el segundo se restauró en PostgreSQL 17 aislado y subió de 0012 a 0013. Ese snapshot es anterior al padrón DEMO, por lo que no es respaldo completo del estado sintético actual. No se ejecutó seed automático ni se crearon pedidos/pagos en el despliegue.

## 2. Respaldo pre-KDS ya generado; procedimiento si se necesita repetir

El respaldo de esta puesta en producción ya se hizo y verificó: `backups/uniFoodBD-pre-kds-0012-20261204-102330.dump` (202,960 bytes), `pg_dump` y `pg_restore --list` con código 0, ACL restringido. No repitas el procedimiento para continuar el despliegue actual. El rol `unifood_backup` quedó deshabilitado (`NOLOGIN NOBYPASSRLS`, contraseña retirada) y sus grants explícitos fueron revocados.

### 2.1 Identificar una cuenta PostgreSQL DBA

En pgAdmin, abre la conexión al PostgreSQL 17 local, selecciona la base `uniFoodBD` y abre **Query Tool**. La cuenta `pgadmin4@pgadmin.org` que aparece en la información de pgAdmin es la cuenta de la aplicación pgAdmin; no prueba que la conexión PostgreSQL sea superusuario. Ejecuta esta comprobación como el rol PostgreSQL conectado:

```sql
SELECT
    current_database() AS database_name,
    current_user AS connected_role,
    current_setting('server_version_num') AS server_version_num,
    r.rolsuper,
    r.rolbypassrls,
    has_schema_privilege(current_user, 'public', 'USAGE') AS public_usage,
    has_schema_privilege(current_user, 'unifood_private', 'USAGE') AS private_usage
FROM pg_roles AS r
WHERE r.rolname = current_user;
```

Debe mostrar `uniFoodBD`, PostgreSQL 17 y una cuenta DBA autorizada. No pegues contraseñas ni URLs en el chat. Si esta consulta muestra que el rol no tiene privilegios suficientes, no es posible elevarlo desde la conexión actual: el administrador autorizado del servidor Windows/PostgreSQL debe preparar el rol temporal siguiente.

### 2.2 Rehabilitar temporalmente el rol de backup si se requiere otra copia

El dump pre-KDS ya está generado. `unifood_backup` existe, pero quedó con `NOLOGIN NOBYPASSRLS`, contraseña retirada y grants revocados. **No ejecutes el bloque ahora.** Solo para un respaldo futuro, una cuenta DBA puede reactivarlo y volver a conceder permisos mínimos:

```sql
ALTER ROLE unifood_backup LOGIN BYPASSRLS;
GRANT CONNECT ON DATABASE "uniFoodBD" TO unifood_backup;
GRANT USAGE ON SCHEMA public, unifood_private TO unifood_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA public, unifood_private TO unifood_backup;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public, unifood_private TO unifood_backup;
```

En pgAdmin, abre las propiedades de `unifood_backup` y define una contraseña aleatoria temporal en **Definition**. `BYPASSRLS` es un atributo privilegiado: úsalo solo para el respaldo, no lo concedas a `unifood_app`, no lo pongas como valor permanente en `.env` ni en Markdown. Luego del dump, vuelve a deshabilitarlo y revoca sus grants como se muestra más abajo.

### 2.3 Generar y comprobar un dump futuro

El dump de este despliegue ya está en `backups/uniFoodBD-pre-kds-0012-20261204-102330.dump`; pasó `pg_restore --list` y tiene ACL restringido. Si en otro momento se necesita otra copia, reactiva primero el rol y escribe la contraseña cuando `pg_dump` la solicite; no la agregues como argumento ni variable de historial:

```powershell
New-Item -ItemType Directory -Force .\backups | Out-Null
$dump = Join-Path (Get-Location) ("backups\uniFoodBD-pre-kds-0012-{0}.dump" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
& 'C:\Program Files\PostgreSQL\17\bin\pg_dump.exe' -W -h 127.0.0.1 -p 5432 -U unifood_backup -d uniFoodBD -F c -f $dump
if ($LASTEXITCODE -ne 0) { throw 'pg_dump falló; detenerse y no desplegar.' }
& 'C:\Program Files\PostgreSQL\17\bin\pg_restore.exe' --list $dump *> $null
if ($LASTEXITCODE -ne 0) { throw 'El archivo no pasa pg_restore --list; detenerse y no desplegar.' }
if ((Get-Item -LiteralPath $dump).Length -le 0) { throw 'El dump está vacío.' }
$who = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls $dump /inheritance:r /grant:r "$($who):(F)" 'SYSTEM:(F)' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'No se pudo restringir el ACL del respaldo.' }
Get-FileHash -Algorithm SHA256 -LiteralPath $dump
```

Guarda el dump localmente; contiene filas y material sensible. `pg_restore --list` valida el índice del archivo, no sustituye un ejercicio completo de restauración. No uses `--clean`, `DROP`, `TRUNCATE`, seed ni elimines respaldos anteriores. Al completar el dump, un DBA puede desactivar el rol temporal de respaldo:

```sql
ALTER ROLE unifood_backup NOLOGIN NOBYPASSRLS;
REVOKE SELECT ON ALL TABLES IN SCHEMA public, unifood_private FROM unifood_backup;
REVOKE USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public, unifood_private FROM unifood_backup;
REVOKE USAGE ON SCHEMA public, unifood_private FROM unifood_backup;
REVOKE CONNECT ON DATABASE "uniFoodBD" FROM unifood_backup;
```

Cuando el dump esté validado localmente, informa solo «respaldo listo»; no adjuntes el archivo ni compartas su hash si no es necesario. Entonces se puede continuar con la migración usando la URL de `unifood_migrator` que ya está configurada.

## 3. Procedimiento histórico de despliegue KDS 0012 (ya ejecutado)

Se verificó el dump y antes de ese upgrade `uniFoodBD` estaba en `0011_fail_closed_rls_claims`. Los pasos siguientes se completaron el 4 de diciembre de 2026 entre 10:24 y 10:25. **No los repitas ahora**: el destino ya avanzó a `0013_pickup_credential_lifecycle` y API/worker están activos.

1. Reconstruye las imágenes requeridas sin iniciar dependencias:

   ```powershell
   docker compose build migrate api reservation-worker
   ```

2. Ejecuta únicamente el migrador, sin iniciar el PostgreSQL 16 de Compose ni otros servicios. La configuración efectiva ya comprobada apunta el migrador Docker a `host.docker.internal:5432/uniFoodBD`:

   ```powershell
   docker compose run --rm --no-deps migrate
   if ($LASTEXITCODE -ne 0) { throw 'Migración fallida: no iniciar API/worker; revisar logs y estado Alembic.' }
   ```

3. En pgAdmin, confirma la revisión y las dos columnas de preparación:

   ```sql
   SELECT version_num FROM public.alembic_version;

   SELECT column_name
   FROM information_schema.columns
   WHERE table_schema = 'public'
     AND table_name = 'orders'
     AND column_name IN ('preparation_started_at', 'ready_at')
   ORDER BY column_name;
   ```

   Resultado esperado: revisión `0012_kds_preparation_timestamps` y ambas columnas. Si no coincide, detente; no repitas la migración a ciegas.

4. Levanta solo API y worker, después de confirmar `0012`. `--no-deps` evita iniciar el PostgreSQL 16 local de Compose, cuyo volumen de rollback debe permanecer preservado:

   ```powershell
   docker compose up -d --no-deps api reservation-worker
   docker compose ps --all
   Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/
   Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/v1/health
   ```

   Deben aparecer API y worker activos, la portada y health con HTTP 200. Después verifica sin sesión que los endpoints privados devuelven 401; no uses una URL manual para atribuir permisos. Si falla, consulta `docker compose logs --tail=100 api reservation-worker` localmente y oculta secretos antes de compartir cualquier salida. No ejecutes `docker compose down -v`.

El KDS y la entrega/QR están desplegados; existe membership DEMO de cocina/entrega. La cola sigue vacía; no se probó emisión/entrega live autenticada ni cámara física. El usuario y volumen de PostgreSQL 16 de Compose siguen preservados.

## 4. Registrar estudiantes, personal y permisos

### Estudiante

La API responde en `http://127.0.0.1:8000/`; el registro público puede crear una identidad propia de estudiante con correo y contraseña elegida por esa persona. No concede permisos de personal. Para las pruebas locales ya existe `demo.estudiante@unifood.com`; su clave está en el bundle DPAPI, no en esta guía.

### Caja, cocina, entrega y administración

Para pruebas locales ya hay cuentas DEMO individuales por perfil, con scopes fijados en VITUTE y Cafetería VITUTE. Esto habilita smoke de autenticación/API, pero no representa empleados reales. El panel de personal asigna una cuenta existente a tenant/establecimiento y rol; no crea identidades ni emite invitaciones. Para un alta real se requiere un padrón nominal y autorizado, con una fila por persona:

| Campo necesario | Qué proporcionar |
|---|---|
| Nombre completo | Nombre de la persona real |
| Correo institucional | Dirección a la que pertenece la persona |
| Perfil | Estudiante, caja, cocina, entrega, administrador del concesionario o SaaS |
| Concesionario/tenant | Requerido para personal de concesionario |
| Establecimientos exactos | Requerido para caja, cocina y entrega; no asignar «todos» por defecto |
| Administrador inicial | Identificar la persona responsable del tenant; SaaS requiere autorización explícita y alcance auditado |

No envíes contraseñas en el chat ni las almacenes en Markdown. La invitación segura y recuperación verificada de personal todavía están pendientes; las cuentas DEMO no sustituyen ese flujo.

### Datos DEMO para habilitar recorridos de vistas

El fixture de campus UTP–Trujillo, VITUTE, Cafetería VITUTE, seis usuarios, catálogo y tanda ya fue ejecutado mediante el bootstrap de una sola vez. **No repitas `demo_roster_bootstrap.py`**: abortará si encuentra colisiones y no está pensado para repetirse. El inventario resultante, roles y permisos están en [`padron-funcional-perfiles.md`](padron-funcional-perfiles.md). El bundle de credenciales DPAPI y los pasos para descifrarlo están en [Acceso a cuentas DEMO](acceso-cuentas-demo.md); el archivo está limitado al perfil Windows actual.

El DEMO es solo para pruebas locales: los correos `@unifood.com` no fueron verificados y no se envió correo. No es un padrón real ni autoriza un piloto. El administrador SaaS de prueba tiene únicamente `tenants:manage`, `campuses:manage`, `support:manage`, `metrics:read`; no es superusuario ni rol PostgreSQL `BYPASSRLS`.

### Orden recomendado para completar los datos

1. Para operación real, confirmar campus, tenant, responsable, ubicación interior y horario; los datos sintéticos de VITUTE están separados de los registros DEMO anteriores.
2. Revisar catálogo, precio de S/ 10,00 y tanda de prueba de 30 unidades; son datos sintéticos, no una oferta comercial real.
3. Para una persona real, validar identidad/correo y autorización nominal; crear memberships y `establishment_memberships` con el scope mínimo. No asignar roles usando estas cuentas DEMO.
4. En pruebas controladas, recorrer: estudiante consulta catálogo/reserva; caja registra/confirma un pago manual de prueba autorizado; solo el pedido con pago confirmado entra en la cola FIFO; cocina inicia y marca listo; entrega completa la acción admitida.
5. Al terminar la prueba, cerrar sesión en cada perfil y mantener las claves solo en el bundle DPAPI protegido.
6. No probar pagos con dinero real ni crear movimientos ficticios. Fase 10 está implementada en 0013; para validar el flujo completo hace falta un pedido elegible READY/pagado y una sesión autorizada, sin simular un pago como real.

## 5. Otros pendientes importantes

- Corregir con plan y pruebas la propiedad de tablas/`CREATE` del rol runtime y la membresía de `unifood_migrator` a `unifood_app`; no revocar o transferir ownership a ciegas.
- Completar invitaciones/recuperación verificada para personas reales y recorridos UI pendientes. El árbol ahora contiene una implementación candidata de reportes y una migración 0014, pero no están validadas ni desplegadas; las rutas live todavía devuelven 404. Revisarlas y probarlas en PostgreSQL aislado antes de reconstruir o migrar; no ejecutar 0014 a ciegas. La última corrida registrada tuvo cuatro pruebas de reportes 404 y permanece deuda global de lint.
- Las fases 11–14 no fueron definidas en el material recibido. Ver el [TODO priorizado](../TODO.md) antes de iniciar trabajo fuera de alcance.
