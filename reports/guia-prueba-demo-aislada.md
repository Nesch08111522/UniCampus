# Prueba de UniFood en DEMO aislada

Esta instalación es independiente de `uniFoodBD`. Solo contiene datos y pagos manuales sintéticos. La aplicación escucha únicamente en esta computadora, en `http://127.0.0.1:18081`.

## Entrar

Abre Docker Desktop y ejecuta `iniciar-demo-aislada.cmd` en la raíz del proyecto. Para detenerla sin borrar datos, ejecuta `detener-demo-aislada.cmd`. Estos accesos usan los contenedores DEMO preparados en esta computadora; no reconstruyen una instalación en otra máquina.

Contraseña de todas las cuentas DEMO: `SoloDemoFrontend#2026`.

| Perfil | Correo | Entrada |
|---|---|---|
| Estudiante | demo.estudiante@unifood.com | http://127.0.0.1:18081/estudiantes/ |
| Caja | demo.caja@unifood.com | http://127.0.0.1:18081/empleados |
| Cocina | demo.cocina@unifood.com | http://127.0.0.1:18081/empleados |
| Entrega | demo.entrega@unifood.com | http://127.0.0.1:18081/empleados |
| Administración de negocio | demo.negocio@unifood.com | http://127.0.0.1:18081/empleados |
| Administración de plataforma | demo.saas@unifood.com | http://127.0.0.1:18081/empleados |

Estas son contraseñas sintéticas públicas de una instalación exclusivamente de pruebas; no reutilizarlas para personas ni sistemas reales. Cierra sesión antes de cambiar de perfil en el mismo navegador, o usa perfiles de navegador separados.

## Recorrido sugerido

1. Entra como estudiante, añade el producto DEMO y reserva; anota el código público. La reserva sin pago dura cinco minutos.
2. Entra como caja, localiza el pedido y registra un pago manual sintético. No hay pasarela ni transferencia.
3. Entra como cocina, inicia la preparación y marca el pedido listo.
4. Vuelve al estudiante, abre **Historial de pedidos**, selecciona el seguimiento y genera la credencial privada de recojo.
5. Entra como entrega y copia la credencial privada en el formulario del mismo pedido; valida la entrega. El código público no reemplaza la credencial.
6. En administración de negocio revisa catálogo, tandas, inventario y reportes; en plataforma revisa campus, concesionarios y soporte.

Para consultar los endpoints y sus esquemas, abre `http://127.0.0.1:18081/docs`. Las escrituras requieren una sesión y el token CSRF de esa sesión; la creación de pedidos también requiere `Idempotency-Key`. La lista de conciliación y su resolución requieren un perfil administrador, según el RBAC existente.

La tanda DEMO sembrada vence el **10 de diciembre de 2026 a las 23:59, hora de Lima**. Después crea una tanda nueva y asigna inventario desde administración. Las reservas no pagadas vencen en cinco minutos; si el pedido inicial de caja ya venció, crea otro desde caja.

## Validación realizada

Se verificaron login, `/auth/me` y `/dashboard` para seis perfiles; catálogo, reserva y repetición idempotente; exclusión de pedidos impagos de cocina; rechazo por permisos y CSRF; pago manual sintético; preparación, listo y rechazo de salto inválido; emisión, entrega y rechazo de credencial inválida o reutilizada; pedido asistido y cancelación; consultas administrativas, conciliación y campus. También se recorrió el flujo principal en navegador. La cámara física no fue probada.
