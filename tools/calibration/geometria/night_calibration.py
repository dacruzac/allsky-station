"""Calibración nocturna multiobjeto, independiente del observatorio operativo."""
from __future__ import annotations

import csv
import importlib.util
import json
import math
import warnings
from collections import defaultdict
from dataclasses import dataclass, asdict
from datetime import datetime, timezone as datetime_timezone
from pathlib import Path

import cv2
import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, SkyCoord, get_body
from astropy.time import Time
from astropy.utils import iers
from astropy.utils.data import CacheMissingWarning

from geometry_core import (DEFAULT_ELEVATION_M, DEFAULT_LATITUDE, DEFAULT_LONGITUDE,
    DEFAULT_TIMEZONE, MODELS, create_base_overlay, diagnostics, evaluate_solution,
    fit_model, generate_grid_overlay_exports, horizontal_vector, metric_summary,
    predict, timestamp_from_path, write_module)

iers.conf.auto_download = False
iers.conf.iers_degraded_accuracy = "warn"
warnings.filterwarnings("ignore", category=CacheMissingWarning)
warnings.filterwarnings("ignore", category=iers.IERSWarning)
warnings.filterwarnings("ignore", category=iers.IERSStaleWarning)
warnings.filterwarnings("ignore", message="Tried to get polar motions for times after IERS data is valid.*")
warnings.filterwarnings("ignore", message="\\(some\\) times are outside of range covered by IERS table.*")

SYSTEM_OBJECTS = {
    "Sol": ("sun", "sun", -26.74), "Luna": ("moon", "moon", -12.7), "Mercurio": ("mercury", "planet", -0.5),
    "Venus": ("venus", "planet", -4.0), "Marte": ("mars", "planet", -1.0),
    "Júpiter": ("jupiter", "planet", -2.5), "Saturno": ("saturn", "planet", 0.5),
}
STAR_DATA = {
    "Sirio": (101.2872, -16.7161, -1.46), "Canopo": (95.9879, -52.6957, -0.74),
    "Arturo": (213.9153, 19.1824, -0.05), "Vega": (279.2347, 38.7837, 0.03),
    "Capella": (79.1723, 45.9980, 0.08), "Rigel": (78.6345, -8.2016, 0.13),
    "Procyon": (114.8255, 5.2250, 0.38), "Betelgeuse": (88.7929, 7.4071, 0.42),
    "Achernar": (24.4286, -57.2368, 0.46), "Altair": (297.6958, 8.8683, 0.77),
    "Aldebarán": (68.9800, 16.5093, 0.85), "Antares": (247.3519, -26.4320, 1.06),
    "Spica": (201.2983, -11.1613, 0.98), "Pollux": (116.3297, 28.0262, 1.14),
    "Fomalhaut": (344.4128, -29.6222, 1.16), "Deneb": (310.3579, 45.2803, 1.25),
    "Regulus": (152.0929, 11.9672, 1.35), "Bellatrix": (81.2828, 6.3497, 1.64),
    "Elnath": (81.5729, 28.6075, 1.65), "Castor": (113.6494, 31.8883, 1.58),
}
STAR_EPOCH = "J2000.0"
MARK_FIELDS = ("session_date","image","timestamp_local","timestamp_utc","timezone","object_type","object_name","visual_magnitude","ra_deg","dec_deg","azimuth_deg","altitude_deg","x_observed","y_observed","quality","notes")
GOOD = "GOOD"
# Las sesiones antiguas con otros estados se pueden leer, pero la interfaz
# nocturna actual sólo crea puntos GOOD: marcar o simplemente no marcar.
STATUSES = (GOOD,)
WEIGHTS = {"star":1.0,"planet":1.0,"moon":0.5,"sun":0.5}

@dataclass
class NightMark:
    session_date: str; image: str; time: datetime; object_type: str; object_name: str
    magnitude: float; ra_deg: float | None; dec_deg: float | None; az: float; alt: float
    x: float | None=None; y: float | None=None; quality: str=GOOD; notes: str=""

def location(latitude=DEFAULT_LATITUDE, longitude=DEFAULT_LONGITUDE, elevation=DEFAULT_ELEVATION_M):
    return EarthLocation.from_geodetic(longitude, latitude, elevation)

def object_position(name, time, latitude=DEFAULT_LATITUDE, longitude=DEFAULT_LONGITUDE, elevation=DEFAULT_ELEVATION_M):
    """Topocentric apparent AltAz, plus ICRS RA/Dec where available."""
    loc, obstime = location(latitude,longitude,elevation), Time(time)
    if name in SYSTEM_OBJECTS:
        body, kind, mag = SYSTEM_OBJECTS[name]
        coord = get_body(body, obstime, loc)
        icrs = coord.icrs
        altaz_source = coord
    else:
        ra, dec, mag = STAR_DATA[name]; kind = "star"
        icrs = SkyCoord(ra=ra*u.deg, dec=dec*u.deg, frame="icrs")
        altaz_source = icrs
    # Keep the topocentric get_body coordinate for Moon and planets.
    altaz = altaz_source.transform_to(AltAz(obstime=obstime, location=loc, pressure=0*u.hPa))
    return {"object_type":kind,"visual_magnitude":float(mag),"ra_deg":float(icrs.ra.deg),"dec_deg":float(icrs.dec.deg),"azimuth_deg":float(altaz.az.deg),"altitude_deg":float(altaz.alt.deg)}

def image_paths(folder):
    paths=[]
    for ext in ("*.jpg","*.jpeg","*.JPG","*.JPEG"):
        paths.extend(Path(folder).glob(ext))
    return sorted({str(p) for p in paths}, key=lambda p: timestamp_from_path(p,DEFAULT_TIMEZONE))

def visible_objects(images, latitude=DEFAULT_LATITUDE, longitude=DEFAULT_LONGITUDE, elevation=DEFAULT_ELEVATION_M, minimum_altitude=10):
    times=[timestamp_from_path(p,DEFAULT_TIMEZONE) for p in images]
    answer=[]
    for name in list(SYSTEM_OBJECTS)+list(STAR_DATA):
        positions=[object_position(name,t,latitude,longitude,elevation) for t in times]
        maximum=max(p["altitude_deg"] for p in positions)
        if maximum > minimum_altitude:
            p=max(positions,key=lambda v:v["altitude_deg"])
            answer.append({"name":name,"object_type":p["object_type"],"visual_magnitude":p["visual_magnitude"],"max_altitude_deg":maximum})
    return sorted(answer,key=lambda x:(-x["max_altitude_deg"],x["visual_magnitude"]))

def read_marks(path):
    if not Path(path).exists(): return {}
    result={}
    with open(path,newline="",encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            key=(row["object_name"],row["image"]); t=datetime.fromisoformat(row["timestamp_local"])
            result[key]=NightMark(row["session_date"],row["image"],t,row["object_type"],row["object_name"],float(row["visual_magnitude"]),float(row["ra_deg"]) if row["ra_deg"] else None,float(row["dec_deg"]) if row["dec_deg"] else None,float(row["azimuth_deg"]),float(row["altitude_deg"]),float(row["x_observed"]) if row["x_observed"] else None,float(row["y_observed"]) if row["y_observed"] else None,row["quality"] or GOOD,row["notes"] or "")
    return result

def write_marks(path, marks):
    with open(path,"w",newline="",encoding="utf-8") as handle:
        w=csv.DictWriter(handle,fieldnames=MARK_FIELDS); w.writeheader()
        for mark in sorted(marks.values(),key=lambda m:(m.object_name,m.time)):
            w.writerow({"session_date":mark.session_date,"image":mark.image,"timestamp_local":mark.time.isoformat(),"timestamp_utc":mark.time.astimezone(datetime_timezone.utc).isoformat(),"timezone":mark.time.tzinfo.key if hasattr(mark.time.tzinfo,"key") else DEFAULT_TIMEZONE,"object_type":mark.object_type,"object_name":mark.object_name,"visual_magnitude":mark.magnitude,"ra_deg":mark.ra_deg or "","dec_deg":mark.dec_deg or "","azimuth_deg":mark.az,"altitude_deg":mark.alt,"x_observed":"" if mark.x is None else f"{mark.x:.3f}","y_observed":"" if mark.y is None else f"{mark.y:.3f}","quality":mark.quality,"notes":mark.notes})

def update_session(path, images, geometry_file, previous_calibration_file, marks):
    grouped=defaultdict(list)
    for mark in marks.values(): grouped[mark.object_name].append(mark)
    payload={"date":timestamp_from_path(images[0],DEFAULT_TIMEZONE).date().isoformat(),"image_folder":str(Path(images[0]).parent),"timezone":DEFAULT_TIMEZONE,"location":{"latitude_deg":DEFAULT_LATITUDE,"longitude_deg":DEFAULT_LONGITUDE,"elevation_m":DEFAULT_ELEVATION_M},"image_geometry_file":str(geometry_file),"previous_calibration_file":str(previous_calibration_file) if previous_calibration_file else None,"objects_tracked":sorted(grouped),"number_of_marks_per_object":{n:len(v) for n,v in grouped.items()},"number_of_good_marks":sum(m.quality==GOOD for m in marks.values())}
    Path(path).write_text(json.dumps(payload,indent=2,ensure_ascii=False),encoding="utf-8")

def load_previous_calibration(path):
    """Load a previous result produced by this same night calibrator.

    The previous solution is only a visual locator during marking. It is never
    injected into, or used to constrain, the new joint fit.
    """
    if not path:
        return None
    calibration_path = Path(path)
    try:
        metadata = json.loads(calibration_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("No se pudo leer la calibración previa seleccionada.") from exc
    if metadata.get("type") != "preliminary_night_multiobject":
        raise ValueError("Selecciona el calibration.json generado por Calibración Celeste para una noche anterior.")
    geometry_path = calibration_path.with_name("pixel_geometry.py")
    if not geometry_path.exists():
        raise ValueError("Junto al calibration.json previo debe existir pixel_geometry.py.")
    spec = importlib.util.spec_from_file_location("previous_night_pixel_geometry", geometry_path)
    if not spec or not spec.loader:
        raise ValueError("No se pudo cargar la geometría de la calibración previa.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "horizontal_to_pixel", None)):
        raise ValueError("La calibración previa no contiene horizontal_to_pixel().")
    return module

def mark_object_track(images, object_name, output_dir, geometry_file, previous_calibration=None, previous_calibration_file=None, latitude=DEFAULT_LATITUDE, longitude=DEFAULT_LONGITUDE, elevation=DEFAULT_ELEVATION_M):
    """Marca una trayectoria de forma deliberadamente simple: GOOD o sin marca."""
    marks_file=Path(output_dir)/"night_marks.csv"; session_file=Path(output_dir)/"night_session.json"
    marks=read_marks(marks_file); index=0; window="Trayectoria nocturna v1.5: "+object_name; refine="Refinar punto (segundo clic)"
    cv2.namedWindow(window,cv2.WINDOW_NORMAL)
    state={"point":None,"scale":1.,"refine":False,"crop":None,"notice":""}
    key_left,key_right,key_page_up,key_page_down=2424832,2555904,2162688,2228224

    def draw_screen_text(canvas, text, origin, scale, color, thickness=1):
        """Draw UI text after image scaling so it remains readable on screen."""
        cv2.putText(canvas, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thickness + 3, cv2.LINE_AA)
        cv2.putText(canvas, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thickness, cv2.LINE_AA)

    def close_refine():
        state.update(refine=False,crop=None)
        try: cv2.destroyWindow(refine)
        except cv2.error: pass

    def persist():
        write_marks(marks_file,marks)
        update_session(session_file,images,geometry_file,previous_calibration_file,marks)

    def click(event,x,y,_f,_d):
        if event==cv2.EVENT_LBUTTONDOWN:
            state.update(point=(x/state["scale"],y/state["scale"]),refine=True,notice="")

    def refine_click(event,x,y,_f,_d):
        if event==cv2.EVENT_LBUTTONDOWN and state["crop"]:
            left,top,zoom=state["crop"]
            state.update(point=(left+x/zoom,top+y/zoom),notice="")
            close_refine()

    cv2.setMouseCallback(window,click)
    while index<len(images):
        image=cv2.imread(images[index]); path=images[index]
        if image is None:
            index+=1
            continue
        time=timestamp_from_path(path,DEFAULT_TIMEZONE)
        pos=object_position(object_name,time,latitude,longitude,elevation)
        key=(object_name,path); old=marks.get(key)
        state.update(point=None if not old or old.x is None else (old.x,old.y),refine=False,crop=None,notice="")
        state["scale"]=min(1.,1500/image.shape[1])
        while True:
            view=image.copy(); point=state["point"]
            if previous_calibration:
                try:
                    px,py=previous_calibration.horizontal_to_pixel(pos["azimuth_deg"],pos["altitude_deg"])
                    cv2.circle(view,(int(px),int(py)),100,(255,180,0),2)
                    cv2.drawMarker(view,(int(px),int(py)),(255,180,0),cv2.MARKER_CROSS,24,2)
                except ValueError:
                    pass
            if point:
                cv2.drawMarker(view,tuple(np.rint(point).astype(int)),(0,0,255),cv2.MARKER_CROSS,28,2)
            if state["refine"] and point:
                left,top=max(0,int(point[0])-45),max(0,int(point[1])-45)
                crop=image[top:top+90,left:left+90]
                state["crop"]=(left,top,6.)
                cv2.imshow(refine,cv2.resize(crop,None,fx=6,fy=6,interpolation=cv2.INTER_NEAREST))
                cv2.setMouseCallback(refine,refine_click)
            shown=cv2.resize(view,None,fx=state["scale"],fy=state["scale"]) if state["scale"]!=1 else view
            # The interface belongs to the displayed image, not the original
            # resolution. This prevents filenames from becoming tiny when a
            # high-resolution all-sky image is reduced to fit the monitor.
            filename = f"Archivo: {Path(path).name}  |  {index+1}/{len(images)}"
            (text_width, text_height), _ = cv2.getTextSize(filename, cv2.FONT_HERSHEY_SIMPLEX, .9, 2)
            cv2.rectangle(shown, (8, 7), (min(shown.shape[1] - 8, text_width + 30), text_height + 22), (0, 0, 0), -1)
            draw_screen_text(shown, filename, (18, text_height + 12), .9, (255, 255, 255), 2)
            draw_screen_text(shown, f"{object_name} | {time.isoformat()} | az={pos['azimuth_deg']:.2f} alt={pos['altitude_deg']:.2f}", (18, text_height + 37), .52, (0, 255, 0))
            draw_screen_text(shown, "clic y segundo clic en zoom | G o Intro: guardar GOOD | Espacio/derecha: sin marcar", (18, text_height + 58), .43, (0, 255, 0))
            draw_screen_text(shown, "izquierda/P: atras | ]/AvPag: +10 | [/RePag: -10 | Supr: borrar marca | Q: terminar", (18, text_height + 78), .43, (0, 255, 0))
            if state["notice"]:
                draw_screen_text(shown, state["notice"], (18, text_height + 99), .5, (0, 0, 255))
            cv2.imshow(window,shown)
            keypress=cv2.waitKeyEx(30)
            if keypress==-1:
                continue
            if keypress in (ord("q"),ord("Q"),27):
                persist(); cv2.destroyAllWindows(); return marks
            if keypress in (ord("g"),ord("G"),13,10):
                if not state["point"]:
                    state["notice"]="Marca primero el objeto o avanza sin marcar con Espacio."
                    continue
                marks[key]=NightMark(time.date().isoformat(),path,time,pos["object_type"],object_name,pos["visual_magnitude"],pos["ra_deg"],pos["dec_deg"],pos["azimuth_deg"],pos["altitude_deg"],state["point"][0],state["point"][1],GOOD)
                persist(); close_refine(); index+=1; break
            if keypress in (ord(" "),key_right):
                close_refine(); index+=1; break
            if keypress in (ord("p"),ord("P"),key_left):
                close_refine(); index=max(0,index-1); break
            if keypress in (ord("]"),ord("+"),key_page_down):
                close_refine(); index=min(len(images),index+10); break
            if keypress in (ord("["),ord("-"),key_page_up):
                close_refine(); index=max(0,index-10); break
            if keypress in (8,3014656):
                if key in marks:
                    del marks[key]; persist(); state.update(point=None,notice="Marca eliminada.")
                else:
                    state["notice"]="Esta imagen no tenia una marca guardada."
    persist(); cv2.destroyAllWindows(); return marks


def _object_validation_mask(marks):
    mask=np.zeros(len(marks),dtype=bool)
    for name in sorted({m.object_name for m in marks}):
        indices=[i for i,m in enumerate(marks) if m.object_name==name]
        if len(indices)>=5: mask[indices[::5]]=True
    if not mask.any(): mask[::5]=True
    return mask

def _night_images(out, image_path, solution, marks, observed, predicted, geometry):
    create_base_overlay(out, image_path, solution, geometry)
    grid=cv2.imread(str(Path(out)/"grid_overlay.png")); tracks=grid.copy(); vectors=grid.copy()
    colors=[(0,0,255),(255,255,0),(0,255,0),(255,0,255),(0,165,255),(255,0,0)]
    by=defaultdict(list)
    for i,m in enumerate(marks): by[m.object_name].append(i)
    for number,(name,indices) in enumerate(sorted(by.items())):
        color=colors[number%len(colors)]; obs=observed[indices]; pred=predicted[indices]
        cv2.polylines(tracks,[np.asarray(np.rint(obs),np.int32)],False,color,2,cv2.LINE_AA)
        cv2.polylines(tracks,[np.asarray(np.rint(pred),np.int32)],False,(255,255,255),1,cv2.LINE_AA)
        for o,p in zip(obs,pred):
            cv2.circle(tracks,tuple(np.rint(o).astype(int)),3,color,-1); cv2.arrowedLine(vectors,tuple(np.rint(p).astype(int)),tuple(np.rint(o).astype(int)),color,1,tipLength=.2)
        cv2.putText(tracks,name,tuple(np.rint(obs[0]).astype(int)),cv2.FONT_HERSHEY_SIMPLEX,.55,color,2,cv2.LINE_AA)
    cv2.imwrite(str(Path(out)/"all_tracks_fit.png"),tracks); cv2.imwrite(str(Path(out)/"residual_vectors.png"),vectors)

def _error_charts(out, marks, errors, values, name, xlabel):
    canvas=np.full((700,1000,3),255,np.uint8)
    if name=="error_by_object":
        groups=defaultdict(list)
        for m,e in zip(marks,errors):groups[m.object_name].append(e)
        labels=list(groups); vals=[float(np.median(groups[x])) for x in labels]; maximum=max(vals) if vals else 1
        for i,(label,val) in enumerate(zip(labels,vals)):
            x=70+i*max(1,850//max(1,len(vals))); h=int(500*val/maximum); cv2.rectangle(canvas,(x,600-h),(x+35,600),(0,80,220),-1); cv2.putText(canvas,label[:12],(x,640),cv2.FONT_HERSHEY_SIMPLEX,.35,(0,0,0),1); cv2.putText(canvas,f"{val:.1f}",(x,590-h),cv2.FONT_HERSHEY_SIMPLEX,.35,(0,0,0),1)
    else:
        vmax=max(values)-min(values) or 1; emax=max(errors) or 1; vmin=min(values)
        for v,e in zip(values,errors):cv2.circle(canvas,(int(70+850*(v-vmin)/vmax),int(600-500*e/emax)),4,(0,0,220),-1)
        cv2.putText(canvas,xlabel,(450,680),cv2.FONT_HERSHEY_SIMPLEX,.6,(0,0,0),1)
    cv2.imwrite(str(Path(out)/(name+".png")),canvas)

def fit_night(marks_csv, output_dir, geometry, weights=None, latitude=DEFAULT_LATITUDE, longitude=DEFAULT_LONGITUDE, elevation=DEFAULT_ELEVATION_M):
    marks=[m for m in read_marks(marks_csv).values() if m.quality==GOOD and m.x is not None and m.y is not None]
    marks.sort(key=lambda m:m.time)
    if len(marks)<12: raise ValueError("Se necesitan al menos 12 marcas GOOD entre las trayectorias.")
    weights={**WEIGHTS,**(weights or {})}; image=cv2.imread(marks[0].image)
    if image is None:raise ValueError("No se pudo leer la imagen de referencia")
    height,width=image.shape[:2]; observed=np.array([[m.x,m.y] for m in marks]); world=horizontal_vector(np.array([m.az for m in marks]),np.array([m.alt for m in marks])); point_weights=np.array([weights.get(m.object_type,1.) for m in marks])
    candidates=[]
    for model in MODELS:
        for mirrored in (False,True):
            solution=fit_model(world,observed,width,height,model,mirrored,geometry["center_x"],geometry["center_y"],False,30.,point_weights)
            pred,delta,px,deg=evaluate_solution(solution,world,observed,geometry["radius_px"]); metrics=metric_summary(px,deg)
            solution.update(projection_model=model,rms_error_px=metrics["px"]["rms"],median_error_px=metrics["px"]["median"],p90_error_px=metrics["px"]["p90"],rms_error_deg=metrics["deg"]["rms"],fit_success=bool(solution["success"]),warnings="")
            candidates.append(solution)
    candidates.sort(key=lambda c:c["bic"]); best=candidates[0]; warnings=[]
    if best["model"]=="polynomial":
        regular=next((c for c in candidates if c["model"]!="polynomial" and c["bic"]-best["bic"]<6),None)
        if regular:best=regular;warnings.append("Polinómica no concluyente; se conserva modelo estándar.")
    if candidates[1]["bic"]-candidates[0]["bic"]<6:warnings.append("Proyección no concluyente (ΔBIC < 6).")
    other=min((c for c in candidates if c["mirrored"]!=best["mirrored"]),key=lambda c:c["bic"])
    if abs(other["bic"]-best["bic"])<6:warnings.append("Paridad no concluyente (ΔBIC < 6).")
    best["fisheye_radius_px"]=geometry["radius_px"]; predicted,delta,errors,angular=evaluate_solution(best,world,observed,geometry["radius_px"]); metrics=metric_summary(errors,angular)
    val=_object_validation_mask(marks); train=~val
    trained=fit_model(world[train],observed[train],width,height,best["model"],best["mirrored"],geometry["center_x"],geometry["center_y"],False,30.,point_weights[train])
    _p,_d,trpx,trdeg=evaluate_solution(trained,world[train],observed[train],geometry["radius_px"]);_p,_d,vpx,vdeg=evaluate_solution(trained,world[val],observed[val],geometry["radius_px"])
    info=diagnostics(best); info.update({"type":"preliminary_night_multiobject","night_date":marks[0].time.date().isoformat(),"location":{"latitude_deg":latitude,"longitude_deg":longitude,"elevation_m":elevation},"timezone":DEFAULT_TIMEZONE,"fisheye":{"center_x":geometry["center_x"],"center_y":geometry["center_y"],"radius_px":geometry["radius_px"],"geometry_file":geometry.get("geometry_file")},"projection_model":best["model"],"mirrored":bool(best["mirrored"]),"n_good_marks":len(marks),"objects":sorted({m.object_name for m in marks}),"errors":metrics,"validation":{"train_rms_px":metric_summary(trpx,trdeg)["px"]["rms"],"validation_rms_px":metric_summary(vpx,vdeg)["px"]["rms"],"train_rms_deg":metric_summary(trpx,trdeg)["deg"]["rms"],"validation_rms_deg":metric_summary(vpx,vdeg)["deg"]["rms"]},"warnings":warnings+["Calibración nocturna preliminar; validar con más noches/estrellas."],"parameters":{"cx":float(best["params"][0]),"cy":float(best["params"][1]),"a1_px_per_rad":float(best["params"][2]),"a3_px_per_rad3":float(best["params"][2]*best["params"][6]) if len(best["params"])>6 else 0.0}})
    out=Path(output_dir);out.mkdir(parents=True,exist_ok=True)
    (out/"calibration.json").write_text(json.dumps(info,indent=2,ensure_ascii=False),encoding="utf-8"); write_module(out/"pixel_geometry.py",best)
    with (out/"residuals.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.writer(f);w.writerow(["object_name","object_type","timestamp_local","x_observed","y_observed","x_predicted","y_predicted","dx_px","dy_px","error_px","angular_error_deg","altitude_deg","azimuth_deg"])
        for m,p,d,e,a in zip(marks,predicted,delta,errors,angular):w.writerow([m.object_name,m.object_type,m.time.isoformat(),m.x,m.y,p[0],p[1],d[0],d[1],e,a,m.alt,m.az])
    with (out/"model_ranking.csv").open("w",newline="",encoding="utf-8") as f:
        fields=["projection_model","mirrored","number_of_parameters","bic","rms_error_px","median_error_px","p90_error_px","rms_error_deg","fit_success","warnings"];w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows([{x:c.get(x,"") for x in fields} for c in candidates])
    _night_images(out,marks[0].image,best,marks,observed,predicted,geometry); generate_grid_overlay_exports(out,marks[0].image,best,geometry,info); _error_charts(out,marks,errors,None,"error_by_object","objeto");_error_charts(out,marks,errors,[m.alt for m in marks],"error_vs_altitude","altura (deg)");_error_charts(out,marks,errors,[m.az for m in marks],"error_vs_azimuth","azimut (deg)")
    per_object=defaultdict(list)
    for mark,error in zip(marks,errors): per_object[mark.object_name].append(error)
    report=["# Calibración nocturna multiobjeto","",f"- Fecha: {info['night_date']}",f"- Objetos: {', '.join(info['objects'])}",f"- Marcas GOOD: {len(marks)}",f"- Cobertura azimut: {min(m.az for m in marks):.2f}–{max(m.az for m in marks):.2f}°",f"- Cobertura altura: {min(m.alt for m in marks):.2f}–{max(m.alt for m in marks):.2f}°",f"- Modelo: {best['model']}; espejada={best['mirrored']}",f"- Norte: {info['north_angle_in_image_deg']:.2f}°",f"- Inclinación: {info['tilt_magnitude_deg']:.2f}° hacia {info['tilt_direction_azimuth_deg']:.2f}°",f"- RMS: {metrics['px']['rms']:.2f}px / {metrics['deg']['rms']:.3f}°",f"- Validación: {info['validation']['validation_rms_px']:.2f}px / {info['validation']['validation_rms_deg']:.3f}°","","## Error por objeto",""]
    report += [f"- {name}: {len(values)} puntos, RMS {math.sqrt(np.mean(np.square(values))):.2f}px" for name,values in sorted(per_object.items())]
    report += ["", "## Limitaciones", "", "Cobertura desigual por objeto, altura o azimut requiere más trayectorias antes de uso científico."]
    (out/"calibration_report.md").write_text("\n".join(report)+"\n",encoding="utf-8")
    return info
