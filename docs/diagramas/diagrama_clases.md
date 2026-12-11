# Diagrama de Clases UML y Mapeo Relacional — Sistema de Parqueadero Inteligente

Este documento alinea el modelo orientado a objetos (`app_parqueadero/models.py`), la autenticación/propiedad (`auth_user`) y el esquema endurecido de MySQL/MariaDB (`database/01_esquema_y_triggers.sql`).

## Actualizaciones de Diseño Seguro y Dominio

1. **Integración de `Usuario` (`auth_user`) y propiedad vehicular:** se incorpora la entidad `Usuario` (roles `admin` / `cliente`) con relación **`0..1` a `0..*`** hacia `Vehiculos` (`id_usuario` opcional para vehículos registrados por operador y obligatorio para autogestión de clientes), cerrando vulnerabilidades IDOR.
2. **Cardinalidad `Vehiculos` -> `Estacionamientos` (`1` a `0..*`):** un vehículo puede registrar múltiples ingresos históricos, restringiendo únicamente ingresos `ACTIVO` simultáneos y reingresos con deuda `MOROSO` o `PENDIENTE`.
3. **Cardinalidad `Estacionamientos` -> `Pagos` (`1` a `0..1`):** respaldada físicamente en MySQL/MariaDB mediante `CONSTRAINT uq_pagos_estacionamiento UNIQUE (id_estacionamiento)` y `CHECK (valor_total > 0)` (impide pagos duplicados y montos nulos o negativos).
4. **Integridad referencial y auditoría inmutable:** llaves foráneas con `ON DELETE RESTRICT` (`models.PROTECT`) y 11 triggers en MySQL/MariaDB que cubren validaciones de ingreso/cierre, inmutabilidad de pagos `PAGADO` e inmutabilidad de `bitacora_movimientos`.

## Relación Clases UML ↔ Tablas MySQL/MariaDB (Criterio 4)

| Clase Django / UML | Tabla MySQL/MariaDB | Llave Primaria (PK) | Relaciones y Restricciones Clave | Triggers Asociados |
| :--- | :--- | :--- | :--- | :--- |
| `Usuario` (`django.contrib.auth.models.User`) | `auth_user` | `id` (`INT AUTO_INCREMENT`) | `username` (`UNIQUE`), `email`, `password` (PBKDF2-SHA256), `is_staff` | — |
| `Vehiculos` | `vehiculos` | `placa` (`VARCHAR(10)`) | `id_usuario` (`INT NULL`, `INDEX`), `CHECK` placa `>= 6`, tipo y marca `NOT NULL` no vacíos | — |
| `Estacionamientos` | `estacionamientos` | `id_estacionamiento` (`INT AUTO_INCREMENT`) | `FK placa_vehiculo -> vehiculos(placa) ON DELETE RESTRICT ON UPDATE CASCADE`, `CHECK (hora_salida IS NULL OR hora_salida >= hora_entrada)`, `ENUM('ACTIVO','FINALIZADO','MOROSO')` | `trg_validar_doble_ingreso`, `trg_registrar_bitacora_entrada`, `trg_validar_cierre_estacionamiento`, `trg_registrar_bitacora_salida_estado` |
| `Pagos` | `pagos` | `id_pago` (`INT AUTO_INCREMENT`) | `FK id_estacionamiento -> estacionamientos(id_estacionamiento) ON DELETE RESTRICT`, `UNIQUE (id_estacionamiento)`, `CHECK (valor_total > 0)`, `ENUM('PENDIENTE','PAGADO')`, `fecha_pago` | `trg_validar_insert_pago`, `trg_auditar_insert_pago`, `trg_proteger_pago_confirmado_update`, `trg_auditar_update_pago`, `trg_proteger_pago_confirmado_delete` |
| `BitacoraMovimientos` | `bitacora_movimientos` | `id_bitacora` (`INT AUTO_INCREMENT`) | `placa_referencia VARCHAR(10)`, `evento VARCHAR(100)`, `fecha_evento TIMESTAMP DEFAULT CURRENT_TIMESTAMP` | `trg_proteger_bitacora_update`, `trg_proteger_bitacora_delete` |

## Diagrama UML (Mermaid)

```mermaid
classDiagram
    direction LR

    class Usuario {
        -int id <<PK>>
        -str username
        -str email
        -str password_hash
        -str first_name
        -str last_name
        -bool is_staff
        +rol() str
        +set_password(raw: str) void
    }

    class Vehiculos {
        -str placa <<PK>>
        -str tipo_vehiculo
        -str marca
        -int id_usuario <<FK, NULL>>
        +normalizar_placa(placa: str) str
        +validar_placa(placa: str) str
        +clean() void
        +registrar_vehiculo(placa: str, tipo_vehiculo: str, marca: str, usuario: Usuario) Vehiculos
        +pertenece_a(user: Usuario) bool
        +tiene_estacionamiento_activo() bool
        +tiene_deuda_pendiente() bool
        +consultar_historial() QuerySet
    }

    class Estacionamientos {
        -int id_estacionamiento <<PK>>
        -str placa_vehiculo <<FK>>
        -datetime hora_entrada
        -datetime hora_salida
        -str estado_parqueo
        +clean() void
        +save() void
        +esta_activo() bool
        +esta_vencido(referencia: datetime, max_horas: int) bool
        +crear_entrada(placa: str) Estacionamientos
        +consultar_estado() dict
        +resumen_estado() str
    }

    class Pagos {
        -int id_pago <<PK>>
        -int id_estacionamiento <<FK, UNIQUE>>
        -Decimal valor_total
        -str estado_pago
        -datetime fecha_pago
        +clean() void
        +validate_unique() void
        +save() void
        +delete() void
        +esta_pagado() bool
        +asentar_pago() bool
    }

    class BitacoraMovimientos {
        -int id_bitacora <<PK>>
        -str placa_referencia
        -str evento
        -datetime fecha_evento
        +delete() void
        +consultar_por_placa(placa: str) QuerySet
        <<trigger>> trg_validar_doble_ingreso()
        <<trigger>> trg_registrar_bitacora_entrada()
        <<trigger>> trg_validar_cierre_estacionamiento()
        <<trigger>> trg_registrar_bitacora_salida_estado()
        <<trigger>> trg_validar_insert_pago()
        <<trigger>> trg_auditar_insert_pago()
        <<trigger>> trg_proteger_pago_confirmado_update()
        <<trigger>> trg_auditar_update_pago()
        <<trigger>> trg_proteger_pago_confirmado_delete()
        <<trigger>> trg_proteger_bitacora_update()
        <<trigger>> trg_proteger_bitacora_delete()
    }

    Usuario "0..1" --> "0..*" Vehiculos : posee
    Vehiculos "1" --> "0..*" Estacionamientos : registra
    Estacionamientos "1" --> "0..1" Pagos : genera
    Estacionamientos "1" ..> "0..*" BitacoraMovimientos : dispara triggers
    Pagos "1" ..> "0..*" BitacoraMovimientos : audita pagos
```

Visualización exportada en [clases.png](clases.png).
