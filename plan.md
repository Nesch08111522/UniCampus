# UniFood Campus — Plan de implementación local

## Propósito y alcance

Construir una plataforma web SaaS multitenant para organizar cafeterías universitarias, pedidos digitales y asistidos, preparación, pagos manuales del piloto y entrega. El desarrollo, los datos y la ejecución permanecerán en el equipo local de Nancy. No se habilitarán servicios Manus, sincronización ni publicación.

La arquitectura seguirá APF2: **monolito modular** para el piloto, interfaces REST versionadas y procesos de trabajo en segundo plano; PostgreSQL como única base de datos. No se dividirá el núcleo en microservicios durante el T1. El diseño objetivo considera un piloto integrado T1; las funciones y metas de T2/T3 se dejarán como incrementos explícitos, no como capacidades ya operativas.

## Base de requisitos y decisiones

- La línea base de requisitos es el catálogo APF1: 141 requisitos funcionales y 54 no funcionales. APF2 lo declara fuente principal; los conflictos del Excel no reemplazan ese catálogo.
- Cada concesionario es un `tenant`. Una sede/campus es una ubicación compartida, no un tenant; puede albergar locales de varios concesionarios. Cada establecimiento pertenece a un único tenant y a una sede.
- Pedidos digitales y pedidos asistidos por caja pasan por las mismas reglas de disponibilidad y la cola del establecimiento.
- Las raciones se reservan por tanda dentro de transacciones cortas en PostgreSQL. La reserva inicial expira a los cinco minutos; las cantidades se liberan una sola vez. El sistema no confirma parcialmente pedidos con productos insuficientes y usa idempotencia para reintentos.
- Los estados de pedido y de pago son independientes. En el incremento inicial no se simulará una pasarela: caja registra y confirma manualmente los pagos recibidos. Solo pedidos con la condición de pago satisfecha llegan al KDS.
- El código corto mostrado al público no es la credencial privada de recojo. La entrega requiere una credencial aleatoria, autorización del personal para ese establecimiento y una única transición a «Entregado».
- En el backend, el tenant se deriva de la sesión autenticada y de una pertenencia autorizada, nunca de un `tenant_id` arbitrario enviado por el cliente. PostgreSQL RLS refuerza este límite; la cuenta de aplicación no será superusuario ni tendrá `BYPASSRLS`.
- La comunicación fiable entre cambios transaccionales y efectos secundarios usa Transactional Outbox, idempotencia, reintentos y registro de errores; no se supone entrega «exactly once».
- No se habilitarán créditos/becas, billetera institucional, identidad institucional, biometría, recomendaciones médicas, pagos reales ni pronóstico automático como parte del piloto. El pronóstico futuro requiere al menos ocho semanas de datos y aprobación humana.

## Stack técnico propuesto

- **Backend/API:** Python 3.12+, FastAPI, Pydantic, SQLAlchemy 2 y psycopg 3.
- **Persistencia:** PostgreSQL; migraciones Alembic; índices, claves compuestas y restricciones de integridad. RLS se activará y forzará en todas las tablas de tenant.
- **Interfaz:** aplicación web adaptable con plantillas HTML, CSS y JavaScript modular servida por FastAPI; rutas separadas por rol (estudiante, caja, cocina, entrega, administrador del concesionario y administrador SaaS). La interfaz no tendrá conexión directa a PostgreSQL.
- **Operación local:** configuración reproducible mediante archivos de entorno de ejemplo y Docker Compose para PostgreSQL y la aplicación cuando Docker esté disponible. Las claves reales se mantienen solo en `.env` ignorado por Git.
- **Pruebas:** pytest para reglas puras, API, aislamiento de tenants, reservas concurrentes, idempotencia, estados, entrega y outbox. Las pruebas de integración requieren PostgreSQL real; las pruebas de capacidad (120 req/s, 1 000 sesiones) se medirán por separado y no se presumirán cumplidas por el piloto local.

El equipo local y sus herramientas no pudieron verificarse porque el terminal falla al crear procesos (`0x80070020`). Antes de declarar comandos reproducibles se comprobarán las versiones de Python, Docker y PostgreSQL disponibles, la estructura real de la carpeta y cualquier manifiesto preexistente. La elección de stack se considera propuesta de implementación basada en el requisito explícito de PostgreSQL y el uso web multiplataforma; podrá adaptarse a código existente si se descubre una base de proyecto.

## Diseño de interfaz

La UI debe sentirse propia de una cafetería universitaria, no como una plantilla genérica de administración: navegación operativa sencilla, prioridad visual para menús, disponibilidad por tanda, estados de pedido legibles y cola KDS de alta densidad. Paleta propuesta: tinta verde profunda `#18332E`, verde hoja `#26745A`, marfil frío `#F4F7F4`, amarillo maíz `#E8AF45`, coral `#D86750` y rojo accesible `#A53D42`. Tipografía del sistema para que la app funcione sin depender de fuentes remotas. Foco de teclado visible, etiquetas explícitas, texto además del color, controles táctiles amplios, diseño móvil y respeto de `prefers-reduced-motion`.

## Estructura del proyecto

```text
Sistema Unidireccional/
├── plan.md                       # arquitectura, decisiones y stack
├── TODO.md                       # criterios de aceptación y estado real
├── pyproject.toml / requirements.txt
├── docker-compose.yml            # PostgreSQL y aplicación local
├── .env.example                  # solo nombres y valores ficticios
├── .gitignore
├── migrations/                   # esquema, roles, RLS e índices PostgreSQL
├── src/unifood/
│   ├── controller/               # routers REST, validación HTTP y errores
│   ├── logic_rules/              # reglas de dominio puras y transiciones
│   ├── processor/                # casos de uso y coordinación transaccional
│   ├── persistence/              # modelos, sesiones, repositorios y RLS
│   ├── integrations/             # adaptadores de pagos/notificaciones futuros
│   ├── ui/                       # plantillas, CSS, JS y manifiesto PWA
│   └── main.py                   # composición y ciclo de vida del servicio
└── tests/
    ├── unit/                     # reglas sin infraestructura
    ├── integration/              # PostgreSQL, API y RLS
    └── concurrency/              # sobreventa, idempotencia y doble entrega
```

Los directorios `controller`, `logic_rules`, `processor` y `ui` conservan la separación modular solicitada; `persistence` y `integrations` encapsulan las dependencias de base de datos y proveedores externos.

## Límites de aceptación técnica

Los objetivos APF2 de rendimiento (p95 ≤ 2 s a 120 solicitudes/s durante 30 min), propagación (≤ 5 s para ≥95 % de eventos), disponibilidad mensual (99,5 % en horario 06:00–22:00), RPO 15 min y RTO 2 h son metas a demostrar con infraestructura y mediciones apropiadas. Una ejecución en portátil no prueba por sí sola alta disponibilidad, restauración puntual ni rendimiento de producción. La interfaz apuntará a WCAG 2.2 AA y se validará por herramientas y revisión manual.
