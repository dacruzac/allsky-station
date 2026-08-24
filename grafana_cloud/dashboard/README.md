# Dashboard de Grafana del observatorio

## Resultado

La definición deja un solo panel **Brillo instrumental relativo**, con las
series horarias global y cenital. Las muestras horarias consecutivas se unen
con una línea, pero un hueco superior a 90 minutos corta la gráfica para no
unir una noche con la siguiente.

También deja el título **Cobertura nubosa**, incorpora **Viento y rachas** y
elimina el panel sin configurar y los duplicados de esas series.

## Aplicación recomendada: actualización automática

Este método conserva los demás paneles del dashboard actual, incluido
**Imagen actual**. Requiere un token temporal de una cuenta de servicio con
permisos de lectura y escritura de dashboards.

Desde PowerShell, en esta carpeta:

```powershell
$env:GRAFANA_URL = "https://SU_INSTANCIA.grafana.net"
python .\actualizar_dashboard_grafana.py --uid UID_DEL_DASHBOARD
```

El UID es el texto que aparece después de `/d/` en la URL del dashboard. El
script solicita el token de forma oculta, actualiza el dashboard completo por
la API y no guarda el token. Al terminar se puede revocar el token temporal.

Si el título del dashboard es exactamente `Observatorio All-Sky`,
se puede omitir `--uid`.

## Alternativa: importar el dashboard limpio

En **Dashboards → New → Import**, suba
`estacion_allsky_dashboard.json`, seleccione la fuente Prometheus y pulse
**Import**. Esta opción no requiere editar ningún panel, pero reemplaza el
dashboard por la definición mínima de métricas y por ello no conserva paneles
personalizados como **Imagen actual**.
