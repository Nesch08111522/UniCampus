# Acceso a cuentas DEMO — UniFood Campus

**Actualizado:** 4 de diciembre de 2026, 11:58 (UTC−05:00)  
**Destino:** `uniFoodBD` / PostgreSQL 17 local / `127.0.0.1:5432`  
**Clasificación:** datos sintéticos para pruebas locales; no es un padrón real.

## Importante antes de iniciar sesión

Las seis cuentas siguientes son identidades **DEMO**, creadas a petición de la usuaria para probar las vistas. Los correos `@unifood.com` son valores de identificación dentro de esta base local: no se comprobó que existan buzones ni se envió correo. No uses estas cuentas, claves ni datos para producción ni para representar a personas reales.

La aplicación está disponible en [http://127.0.0.1:8000/login](http://127.0.0.1:8000/login). El host escucha en loopback en esta laptop; estos enlaces no están publicados en Internet.

## Cuentas y permisos

| Perfil DEMO | Correo de acceso | Vista después del login | Ámbito |
|---|---|---|---|
| Estudiante | `demo.estudiante@unifood.com` | `/student/dashboard` | Sin membership operativa; solo funciones de estudiante y datos propios. |
| Caja | `demo.caja@unifood.com` | `/cashier/dashboard` | Solo la Cafetería VITUTE. |
| Cocina | `demo.cocina@unifood.com` | `/kitchen/dashboard` | Solo la Cafetería VITUTE; sin permisos financieros. |
| Entrega | `demo.entrega@unifood.com` | `/delivery/dashboard` | Solo la Cafetería VITUTE. |
| Administrador del concesionario | `demo.negocio@unifood.com` | `/business/dashboard` | Tenant VITUTE; no concede acceso a otros concesionarios. |
| Administrador SaaS | `demo.saas@unifood.com` | `/platform/dashboard` | Grant global de prueba limitado a `tenants:manage`, `campuses:manage`, `support:manage`, `metrics:read`. No es superusuario ni tiene `BYPASSRLS`. |

## Cómo recuperar las claves DEMO

Las claves se generaron aleatoriamente durante el bootstrap y se guardaron **cifradas con DPAPI para la cuenta Windows actual**. El archivo protegido es [`backups/unifood-demo-credentials-20261204.dpapi`](../backups/unifood-demo-credentials-20261204.dpapi); su ACL se restringió a la cuenta local y `SYSTEM`. No hay contraseñas en este documento, en el README, en la auditoría ni en la salida compartida.

En PowerShell, ejecutado bajo la misma cuenta Windows que creó el archivo, este bloque descifra el contenido solo en memoria y lo muestra en esa consola:

```powershell
$cipher = Get-Content -Raw .\backups\unifood-demo-credentials-20261204.dpapi
$secure = ConvertTo-SecureString -String $cipher
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
    [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
}
```

El resultado incluye filas `perfil | correo | contraseña`. No pegues esa salida en el chat, no la guardes en un `.md` sin cifrar y no la agregues a `.env`. El cifrado DPAPI está ligado a este perfil de Windows; no copies el archivo a otra máquina o usuario esperando poder descifrarlo.

## Datos DEMO provisionados

- Campus: **Universidad Tecnológica del Perú – Sede Trujillo**, código `UTP-TRUJILLO`.
- Tenant: **VITUTE**. El UUID se genera en PostgreSQL; el código de referencia `TENANT-UTP-TRUJILLO` se registra en el evento de auditoría porque el modelo actual no posee una columna `tenant_code`.
- Establecimiento: **Cafetería VITUTE**, slug `cafeteria-universidad-trujillo`. La referencia `TRUX-CAF-VITUTE` está en la descripción/auditoría; el esquema no tiene una columna independiente para ese identificador. La ubicación interior y el horario quedaron señalados como pendientes y no se inventaron.
- Catálogo: una categoría y un producto sintético de **S/ 10,00**, con tanda de prueba y 30 unidades. No se crearon pedidos, cobros ni pagos.

El bootstrap dejó intactos el usuario y los registros de demostración que ya existían. La base está actualmente en Alembic `0013_pickup_credential_lifecycle`; el dump pre-bootstrap está validado/restaurado en un clon, pero no incluye las seis cuentas añadidas después. Véase el [informe de estado](estado-2026-12-04.md).

## Verificación realizada

En la verificación previa, los seis perfiles iniciaron sesión contra `uniFoodBD`, `/api/v1/auth/me` confirmó el rol derivado y `GET /api/v1/dashboard` respondió HTTP 200; logout devolvió 204 y la sesión quedó revocada (401). Tras el despliegue 0013 se verificaron recursos HTTP y rechazo anónimo, pero no se repitió el login autenticado. No se crearon pedidos ni pagos; KDS y cola de entrega permanecen vacíos.

Esto verifica credenciales, derivación y API básica para **cuentas sintéticas**; los tests aislados cubren lógica QR, pero no se certificó emisión/entrega live autenticada, permisos de cámara ni operación con personas reales. Tampoco existe pasarela de pago. Para un piloto real se requieren identidades individuales, buzones verificados, autorización nominal y onboarding seguro de personal.
