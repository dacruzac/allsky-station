# Hardware y conexiones

## Lista de materiales

La lista editable se encuentra en [bom.csv](bom.csv). Como mínimo se necesita una Raspberry Pi, fuente estable, cámara compatible, objetivo fisheye, almacenamiento y caja exterior. La cámara debe quedar rígidamente fijada: cualquier desplazamiento invalida la calibración geométrica.

## Sensores admitidos

| Elemento | Interfaz utilizada | Configuración de referencia |
|---|---|---|
| BME280 exterior | I²C, bus 1 | dirección `0x76` |
| BME280 interior | I²C, bus 1 | dirección `0x77` |
| TSL2591 | I²C | SDA/SCL de la Raspberry Pi |
| Anemómetro WH-SP-WS01 | GPIO | GPIO 17, contacto seco, dos pulsos por vuelta |
| Temperatura de CPU | sistema | sin cableado adicional |

No conecte directamente un sensor a una tensión incompatible con la Raspberry Pi. Verifique la alimentación y el pinout del fabricante antes del montaje. Instale los dos BME280 con direcciones distintas y compruebe el bus mediante `i2cdetect -y 1`.

El anemómetro se trata como contacto seco con resistencia de polarización interna. Su factor de conversión y el número de pulsos por vuelta son parámetros del perfil y deben comprobarse con la unidad real. Consulte también [ANEMOMETRO_WH-SP-WS01.md](ANEMOMETRO_WH-SP-WS01.md).

## Montaje instrumental

- Proteja electrónica y conectores frente a humedad y condensación.
- Mantenga el BME280 exterior ventilado y protegido de radiación directa y lluvia.
- Evite que la caja o el soporte invadan el círculo útil del fisheye.
- Oriente y bloquee mecánicamente la cámara antes de obtener imágenes de calibración.
- Asegure ventilación suficiente y supervise temperatura interior y de CPU.

El diseño mecánico concreto depende del clima y de la envolvente disponibles; no se incluye un plano universal de caja estanca.
