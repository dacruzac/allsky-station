# Servicios y tareas programadas

## Adquisición con systemd

Genere plantillas adaptadas a la ruta y usuario reales, revíselas y solo entonces instálelas. Para evitar ambigüedades de `systemd` y cron, use una ruta de proyecto sin espacios:

```bash
.venv/bin/python system/render_system_files.py \
  --project-root "$PWD" --service-user "$USER" --python "$PWD/.venv/bin/python"
sudo cp runtime/generated/estacion-allsky.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now estacion-allsky.service
```

Compruebe `systemctl status estacion-allsky` y `journalctl -u estacion-allsky`. El servicio reinicia la adquisición si el proceso termina, pero no repara errores de hardware.

Instale también la configuración generada de rotación de logs:

```bash
sudo cp runtime/generated/estacion-allsky-logrotate.conf /etc/logrotate.d/estacion-allsky
sudo logrotate --debug /etc/logrotate.d/estacion-allsky
```

## Trabajos diferidos con cron

El archivo `system/estacion-allsky.cron` ofrece una planificación inicial. Los horarios de cron usan la zona del sistema y no se calculan a partir del perfil: revíselos para su noche, carga y módulos antes de instalarlo.

```bash
.venv/bin/python system/instalar_crontab.py --project-root "$PWD" \
  --python "$PWD/.venv/bin/python"
.venv/bin/python system/instalar_crontab.py --project-root "$PWD" \
  --python "$PWD/.venv/bin/python" --apply
```

La primera orden es una simulación. El instalador preserva tareas ajenas y sustituye únicamente el bloque gestionado por la estación.

## Logrotate y Grafana

El generador crea también las unidades opcionales de Grafana. Instálelas solo si esos módulos están configurados y después de ejecutar sus comprobaciones en primer plano. Los tokens de Grafana y la configuración de `rclone` deben permanecer fuera de Git.
