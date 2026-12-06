# Prompt de implementación frontend — UniFood Campus

## Contexto

Trabaja sobre el repositorio existente UniCampus/UniFood Campus. No reconstruyas el backend ni reemplaces la arquitectura actual sin una migración progresiva aprobada.

El backend existente usa Python 3.12+, FastAPI, SQLAlchemy, PostgreSQL, Alembic, RBAC, RLS, sesiones revocables, CSRF, idempotencia, reservas de inventario, pagos manuales, KDS, QR, incidencias, reportes y Transactional Outbox.

El frontend actual está implementado con HTML, CSS y JavaScript vanilla servido por FastAPI desde `src/unifood/ui/static/`. No existe actualmente una aplicación React/Vite operativa que deba darse por sentada.

El documento de referencia adjunto describe una propuesta visual con React, TypeScript, Vite, Tailwind, Lucide, Motion, GSAP y Three.js. Debe tratarse como propuesta de UX/UI, no como una instrucción para borrar o reemplazar el frontend actual.

## Objetivo inmediato

Completar y validar el frontend funcional del MVP manteniendo las pantallas actuales y conectándolas exclusivamente con los endpoints reales de FastAPI. Priorizar la experiencia operativa de cocina y después mejorar estudiante, caja, entrega y administración.

## Cómo se visualiza la cocina

La ruta de interfaz es:

```text
/kitchen/dashboard
```

La página carga el frontend compartido:

```text
/src/unifood/ui/static/dashboard.js
```

La cocina no usa un endpoint independiente de listado. El endpoint principal es:

```http
GET /api/v1/dashboard
```

Cuando la sesión tiene rol `kitchen`, la respuesta contiene la cola filtrada por:

- Establecimiento autorizado.
- Tenant autorizado.
- Pago confirmado.
- Estados `enabled`, `in_preparation` y `ready`.
- Orden FIFO para operación de cocina.

Las acciones de cocina son:

```http
POST /api/v1/dashboard/orders/{order_id}/preparation
```

Payload para iniciar preparación:

```json
{"next_status":"in_preparation"}
```

Payload para marcar listo:

```json
{"next_status":"ready"}
```

Todas las escrituras requieren:

```http
X-CSRF-Token: <token de la cookie unifood_csrf>
```

## Flujo de demostración recomendado

1. Iniciar sesión con una cuenta DEMO de cocina documentada en `reports/acceso-cuentas-demo.md`.
2. Seleccionar el tenant y establecimiento autorizados si la cuenta tiene más de un contexto.
3. Abrir `/kitchen/dashboard`.
4. Crear un pedido DEMO desde estudiante o caja.
5. Confirmar el pago manual desde caja usando:

```http
POST /api/v1/dashboard/orders/{order_id}/payment
```

6. Actualizar el dashboard de cocina.
7. Ejecutar:

```http
POST /api/v1/dashboard/orders/{order_id}/preparation
```

con `in_preparation`.
8. Ejecutar nuevamente el endpoint con `ready`.
9. Abrir `/delivery/dashboard` para emitir/validar la credencial de recojo según el flujo existente.

No crear pagos reales, no enviar correos y no ejecutar estas pruebas sobre `uniFoodBD` operativa. Usar una base DEMO o PostgreSQL aislado.

## Endpoints que el frontend debe respetar

### Autenticación y contexto

```http
POST /api/v1/auth/login
POST /api/v1/auth/logout
GET  /api/v1/auth/me
GET  /api/v1/dashboard
```

### Catálogo

```http
GET /api/v1/catalog/sites
GET /api/v1/catalog/establishments
GET /api/v1/catalog/establishments/{id}/menu
```

### Estudiante

```http
POST /api/v1/orders
GET  /api/v1/orders/{order_id}
POST /api/v1/orders/{order_id}/cancel
POST /api/v1/orders/{order_id}/pickup-credential
```

### Caja

```http
POST /api/v1/orders/assisted
POST /api/v1/dashboard/orders/{order_id}/payment
POST /api/v1/dashboard/orders/{order_id}/payment/reject
POST /api/v1/dashboard/orders/{order_id}/cancel
GET  /api/v1/dashboard/orders/{order_id}/payments
GET  /api/v1/dashboard/payments/reconciliation
POST /api/v1/dashboard/orders/{order_id}/payments/reconcile
POST /api/v1/dashboard/orders/{order_id}/refund-requests
```

### Cocina

```http
GET  /api/v1/dashboard
POST /api/v1/dashboard/orders/{order_id}/preparation
POST /api/v1/orders/{order_id}/incidents
```

### Entrega

```http
GET  /api/v1/dashboard
POST /api/v1/orders/{order_id}/pickup-credential
POST /api/v1/dashboard/orders/{order_id}/delivery
```

### Detalle e incidencias operativas

```http
GET  /api/v1/dashboard/orders/{order_id}
POST /api/v1/orders/{order_id}/incidents
```

## Requisitos frontend inmediatos

### Cocina/KDS

Mejorar la pantalla actual sin romper su contrato:

- Mostrar columnas o agrupaciones claras: por iniciar, preparando y listos.
- Mostrar código público, productos, cantidades, tanda, tiempo transcurrido e incidencias.
- Usar botones grandes y táctiles.
- Aplicar alto contraste y tipografía legible en tablet.
- Deshabilitar botones durante una solicitud.
- Mostrar errores del backend sin inventar estados.
- Actualizar mediante polling configurable respetando `document.visibilityState`.
- Mostrar un estado vacío explícito cuando no existan pedidos pagados.
- No mostrar pedidos con pago pendiente.
- Confirmar visualmente los cambios solo después de respuesta HTTP exitosa.
- Mantener navegación por teclado y foco visible.
- Respetar `prefers-reduced-motion`.

### Caja

- Mostrar claramente pedidos digitales y asistidos.
- Mostrar pago pendiente, confirmado, rechazado, conciliación y devolución.
- Mantener cancelación asistida solo para pedidos permitidos.
- No presentar la confirmación manual como pasarela de pagos.
- Mostrar siempre mensajes de error y estado del servidor.

### Entrega

- Mantener entrada manual de credencial.
- Mantener cámara QR como mejora progresiva.
- No depender de `BarcodeDetector` para completar el flujo.
- No guardar la credencial privada en localStorage, URLs, logs ni HTML persistente.
- Limpiar la credencial después de una validación exitosa.

### Estudiante

- Mostrar disponibilidad real.
- Mantener reserva, idempotencia, CSRF y estados del backend.
- Diferenciar estado del pedido de estado del pago.
- No simular pagos ni inventar tiempos.

### Administración

- Mantener la reactivación de categorías, productos y tandas.
- Mostrar disponibilidad e inventario real.
- Mantener permisos y contexto validados por backend.
- No confiar en roles o tenant enviados desde JavaScript.

## Migración visual opcional

Solo después de estabilizar los flujos actuales se puede crear una migración progresiva a React/TypeScript/Vite.

Si se adopta React:

1. Crear una carpeta frontend separada sin borrar `src/unifood/ui/static/`.
2. Configurar proxy de desarrollo hacia FastAPI.
3. Crear un cliente HTTP centralizado.
4. Centralizar CSRF, expiración de sesión y errores.
5. Migrar primero una pantalla, preferiblemente KDS.
6. Mantener la ruta HTML actual como fallback hasta validar la nueva pantalla.
7. Servir el build de Vite desde FastAPI solo después de probar Docker.
8. No introducir Three.js en caja, cocina o entrega.
9. Usar Three.js únicamente en la landing pública y con fallback sin WebGL.
10. No instalar todas las dependencias visuales si no tienen una función concreta.

## Pruebas requeridas

Crear o ampliar pruebas para:

- Login y autorización de cocina.
- `GET /api/v1/dashboard` filtrado por rol y establecimiento.
- Pedido con pago pendiente no visible en cocina.
- Pedido con pago confirmado visible en cocina.
- Transición `enabled -> in_preparation`.
- Transición `in_preparation -> ready`.
- Rechazo de transición inválida.
- Rechazo de acceso entre establecimientos.
- Error de red y recuperación mediante actualización.
- Cancelación asistida y liberación de inventario.
- Conciliación y devolución desde caja.
- QR expirado y QR reutilizado.
- Navegación por teclado en KDS.

Ejecutar al menos:

```powershell
python -m compileall -q src tests db
node --check src/unifood/ui/static/dashboard.js
node --check src/unifood/ui/static/business-admin.js
git diff --check
```

Ejecutar `pytest` solamente desde `.venv` o un Compose de pruebas PostgreSQL aislado. No apuntar pruebas a `uniFoodBD` y no borrar volúmenes operativos.

## Restricciones

- No borrar endpoints existentes.
- No reescribir reglas de negocio en JavaScript.
- No acceder directamente a PostgreSQL desde frontend.
- No confiar en permisos enviados por navegador.
- No incluir secretos ni `.env` en commits o paquetes.
- No aplicar migraciones a la base operativa sin backup y autorización separada.
- No declarar una fase aprobada sin resultados de pruebas verificables.

## Entregables

Al terminar cada bloque, entregar:

1. Diagnóstico.
2. Archivos inspeccionados.
3. Archivos modificados.
4. Endpoints utilizados.
5. Funcionalidades implementadas.
6. Pruebas ejecutadas y resultado real.
7. Limitaciones.
8. Actualización de `README.md` y `TODO.md`.
9. ZIP compartible excluyendo secretos, backups, `.git`, `.manus`, cachés y archivos compilados.
