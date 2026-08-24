# Anemómetro WH-SP-WS01

## Conversión adoptada

El observatorio cuenta únicamente el flanco de cierre del contacto reed mediante
`gpiozero.Button.when_pressed`. Para ese tipo de conteo se adopta la conversión
nominal publicada para el WH-SP-WS01:

```text
2 cierres/s = 1 vuelta/s = 2,4 km/h = 0,6666667 m/s
```

Por tanto, para `N` cierres observados durante `T` segundos:

```text
v_m/s = (N / T) / cierres_por_vuelta * 0,6666667
v_kt  = v_m/s * 1,943844
```

Fuentes del mismo sensor o de su reetiquetado comercial:

- [WH-SP-WS01 para la estación MI-SOL WH2081](https://www.laskakit.cz/en/wh-sp-ws01-cidlo-rychlosti-vetru-anemometr/)
- [SparkFun SEN-28869, anemómetro físicamente equivalente](https://www.sparkfun.com/anemometer.html)
- [Ficha del conjunto Weather Meter](https://cdn.sparkfun.com/assets/d/1/e/0/6/DS-15901-Weather_Meter.pdf)

Algunas fichas de conjuntos visualmente equivalentes indican dos «pulsos» por
vuelta y `0,34 m/s por Hz`, valor prácticamente equivalente al adoptado aquí
(`0,3333 m/s` por cierre/s). La prueba manual de la unidad instalada, realizada
con 100 ms de antirrebote y diez vueltas lentas, produjo exactamente veinte
cierres. Por tanto, esta unidad tiene dos cierres reales por vuelta.

La escala también es físicamente coherente con el rotor de unos 12 cm: a una
vuelta por segundo la velocidad tangencial de las cazoletas es menor que los
0,667 m/s del aire. Usar 0,34 m/s por vuelta/s haría que el borde del rotor se
moviese casi tan rápido como el viento, una relación impropia de este rotor de
arrastre. Como contraste, un anemómetro de cazoletas profesional de 21 cm y tres
pulsos por vuelta especifica 0,5588 m/s por Hz, es decir, 1,6764 m/s por vuelta/s:
[NovaLynx 200-WS-01](https://novalynx.com/manuals/200-ws-01-manual.pdf).

## Comprobación sin instrumento de referencia

Marcar una cazoleta y dar diez vueltas completas lentamente. En la unidad
instalada, el contador con 100 ms de antirrebote aumenta exactamente en veinte;
se configura `ESTACION_ALLSKY_ANEMOMETER_PULSES_PER_REVOLUTION=2`. El factor por
vuelta no cambia. Ese antirrebote de 100 ms es solo diagnóstico: comienza a
perder cierres por encima de 10 Hz (unas 5 vueltas/s o 3,3 m/s). La operación
normal usa 3 ms y un callback que no imprime cada cierre.

## Lógica de adquisición

- El callback GPIO permanece activo durante capturas, cálculo de nubes y vídeo.
- La velocidad guardada es la media desde el registro CSV anterior, normalmente
  unos 120 segundos. Se publica redondeada al nudo entero más próximo, usando
  redondeo aritmético, y se guardan también la duración real y el número de cierres.
- La racha es el máximo de la media móvil de tres segundos dentro del intervalo.
  Esta definición coincide con la variable de racha de la OMM:
  [WMO OSCAR - Wind gust](https://space.oscar.wmo.int/variables/view/wind_gust).
- Un bloqueo protege el contador frente al callback; leer y reiniciar el intervalo
  tarda solo unas operaciones en memoria y no introduce una espera en adquisición.

## Instalación

```bash
cd /ruta/real/Estacion_AllSky
python3 -m pip install -r app/requirements-sensor-wind.txt
```

El usuario del servicio debe tener acceso a GPIO (habitualmente, pertenecer al
grupo `gpio`). El perfil operativo usa GPIO 17, pull-up interno y antirrebote de
3 ms. Un antirrebote de 10 ms limitaría el conteo a unos 100 cierres/s y podría
recortar vientos fuertes.
