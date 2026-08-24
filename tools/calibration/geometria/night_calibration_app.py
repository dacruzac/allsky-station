"""Lanzador de escritorio para calibración nocturna multiobjeto."""
from __future__ import annotations
import json
from pathlib import Path
from tkinter import Tk, filedialog, messagebox, simpledialog
from geometry_core import calibrate_fisheye_geometry
from night_calibration import (DEFAULT_ELEVATION_M, DEFAULT_LATITUDE, DEFAULT_LONGITUDE,
    DEFAULT_TIMEZONE, SYSTEM_OBJECTS, STAR_DATA, fit_night, image_paths, load_previous_calibration,
    mark_object_track, visible_objects)

def choose(root, title): return filedialog.askdirectory(parent=root,title=title,mustexist=True)

def main():
    root=Tk();root.withdraw();root.attributes("-topmost",True)
    messagebox.showinfo("Calibración Celeste v1.5","Selecciona una carpeta de una única noche. Las imágenes originales no se modificarán.",parent=root)
    folder=choose(root,"Carpeta de imágenes nocturnas")
    if not folder:return 0
    out=choose(root,"Carpeta de resultados de la noche")
    if not out:return 0
    images=image_paths(folder)
    if not images: messagebox.showerror("Calibración nocturna","No hay JPEG con timestamp válido.",parent=root);return 1
    geometry_path=Path(out)/"fisheye_geometry.json";previous=json.loads(geometry_path.read_text(encoding="utf-8")) if geometry_path.exists() else None
    if not previous or messagebox.askyesno("Círculo fisheye","¿Quieres ajustar el círculo fisheye final ahora?",parent=root):
        geometry=calibrate_fisheye_geometry(images[0],previous)
        if geometry is None:return 0
        geometry_path.write_text(json.dumps(geometry,indent=2,ensure_ascii=False),encoding="utf-8")
    else: geometry=previous
    previous_calibration = None
    previous_calibration_path = None
    if messagebox.askyesno(
        "Calibración previa",
        "¿Quieres usar una calibración nocturna anterior como ayuda visual?\n\n"
        "Puedes continuar sin ella: no es necesaria para marcar ni ajustar esta noche.",
        parent=root,
    ):
        selected_path = filedialog.askopenfilename(
            parent=root,
            title="Seleccionar calibración nocturna previa",
            filetypes=[("calibration.json", "calibration.json"), ("JSON", "*.json")],
        )
        if selected_path:
            try:
                previous_calibration = load_previous_calibration(selected_path)
                previous_calibration_path = selected_path
            except ValueError as exc:
                messagebox.showerror("Calibración previa", str(exc), parent=root)
                return 1
    useful=visible_objects(images)
    if not useful: messagebox.showerror("Calibración nocturna","No hay objetos del catálogo por encima de 10°.",parent=root);return 1
    while True:
        category=simpledialog.askstring("Categoría","Escribe: Sol, Luna, Planeta o Estrella",parent=root,initialvalue="Estrella")
        if not category:break
        category=category.strip().lower(); items=[x for x in useful if (category.startswith("sol") and x["name"]=="Sol") or (category.startswith("luna") and x["name"]=="Luna") or (category.startswith("plan") and x["object_type"]=="planet") or (category.startswith("estre") and x["object_type"]=="star")]
        if not items:messagebox.showwarning("Objeto","No hay objetos útiles en esa categoría.",parent=root);continue
        text="\n".join(f"{i+1}. {x['name']} ({x['object_type']}, mag {x['visual_magnitude']:.1f}, max {x['max_altitude_deg']:.1f}°)" for i,x in enumerate(items))
        number=simpledialog.askinteger("Elegir objeto",text,parent=root,minvalue=1,maxvalue=len(items))
        if number is None:continue
        mark_object_track(images,items[number-1]["name"],out,geometry_path,previous_calibration,previous_calibration_path or None,DEFAULT_LATITUDE,DEFAULT_LONGITUDE,DEFAULT_ELEVATION_M)
        if not messagebox.askyesno("Otra trayectoria","¿Añadir o continuar otra trayectoria?",parent=root):break
    marks=Path(out)/"night_marks.csv"
    if marks.exists() and messagebox.askyesno("Ajuste conjunto","¿Ajustar todos los puntos GOOD de esta noche?",parent=root):
        try:
            fit_night(marks,out,geometry)
            messagebox.showinfo("Calibración nocturna","Ajuste terminado. Se han generado calibration.json, informe, residuos y overlays.",parent=root)
        except Exception as exc: messagebox.showerror("Ajuste nocturno",str(exc),parent=root);return 1
    return 0

if __name__=="__main__":raise SystemExit(main())
