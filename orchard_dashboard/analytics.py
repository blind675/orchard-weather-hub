from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def latest_metric(db, station_id: str, name: str, aggregation: str = "avg") -> dict | None:
    row = db.execute("""SELECT sensor_name,unit,aggregation,timestamp_utc,timestamp_local,value
        FROM measurements WHERE station_id=? AND sensor_name=? AND aggregation=?
        ORDER BY timestamp_utc DESC LIMIT 1""",(station_id,name,aggregation)).fetchone()
    return dict(row) if row else None


def period_sum(db, station_id: str, name: str, aggregation: str, hours: int) -> float | None:
    since = _iso(datetime.now(timezone.utc)-timedelta(hours=hours))
    row = db.execute("""SELECT SUM(value) AS total FROM measurements
        WHERE station_id=? AND sensor_name=? AND aggregation=? AND timestamp_utc>=?""",
        (station_id,name,aggregation,since)).fetchone()
    return round(row["total"],2) if row and row["total"] is not None else None


def watermark_status(db, station_id: str) -> list[dict[str,Any]]:
    result=[]
    for number in (1,2,3):
        name=f"Watermark {number}"
        latest=latest_metric(db,station_id,name,"avg")
        if not latest:
            result.append({"name":name,"value":None,"trend":"necunoscut","delta_24h":None});continue
        target=datetime.fromisoformat(latest["timestamp_utc"])-timedelta(hours=24)
        earlier=db.execute("""SELECT value FROM measurements WHERE station_id=? AND sensor_name=?
            AND aggregation='avg' AND timestamp_utc BETWEEN ? AND ? ORDER BY timestamp_utc DESC LIMIT 1""",
            (station_id,name,_iso(target-timedelta(minutes=15)),_iso(target))).fetchone()
        delta=round(latest["value"]-earlier["value"],1) if earlier else None
        trend="stabil" if delta is not None else "necunoscut"
        if delta is not None and delta>=2: trend="mai uscat"
        elif delta is not None and delta<=-2: trend="mai umed"
        result.append({"name":name,"value":latest["value"],"unit":latest["unit"],
                       "timestamp_utc":latest["timestamp_utc"],"delta_24h":delta,"trend":trend})
    return result


def evaluate_rules(db, config: dict, latest: dict[str,dict|None], watermarks: list[dict]) -> list[dict]:
    thresholds=config["thresholds"]
    stale_minutes=int(config["collection"]["stale_after_minutes"])
    newest=max((datetime.fromisoformat(v["timestamp_utc"]) for v in latest.values() if v),default=None)
    age=(datetime.now(timezone.utc)-newest).total_seconds()/60 if newest else None
    if age is None or age>stale_minutes:
        return [{"code":"stale","level":"critical","title":"Date expirate",
                 "message":f"Ultima măsurătoare are {round(age)} minute." if age is not None else "Nu există măsurători.",
                 "threshold_status":"unconfirmed"}]
    warnings=[]
    temp=latest.get("temperature")
    if temp and temp["value"]<=float(thresholds["frost_temperature_c"]):
        warnings.append({"code":"frost","level":"warning","title":"Risc de îngheț",
                         "message":f"Temperatura este {temp['value']:.1f} °C, sub pragul provizoriu de {thresholds['frost_temperature_c']} °C."})
    if temp and temp["value"]>=float(thresholds["heat_temperature_c"]):
        warnings.append({"code":"heat","level":"warning","title":"Risc de căldură",
                         "message":f"Temperatura este {temp['value']:.1f} °C, peste pragul provizoriu de {thresholds['heat_temperature_c']} °C."})
    wet=period_sum(db,config["station"]["id"],"Leaf Wetness","time",3)
    if wet is not None and wet>=float(thresholds["leaf_wetness_minutes_3h"]):
        warnings.append({"code":"leaf_wetness","level":"warning","title":"Frunze umede",
                         "message":f"S-au acumulat {wet:.0f} minute de umezeală foliară în ultimele 3 ore."})
    dry=[x for x in watermarks if x.get("value") is not None and x["value"]>=float(thresholds["dry_soil_watermark_kpa"])]
    if dry:
        labels=", ".join(f"{x['name']}: {x['value']:.0f} kPa" for x in dry)
        warnings.append({"code":"dry_soil","level":"warning","title":"Sol uscat",
                         "message":f"Pragul provizoriu de {thresholds['dry_soil_watermark_kpa']} kPa este depășit ({labels})."})
    for warning in warnings: warning["threshold_status"]="unconfirmed"
    return warnings


def interpretation(warnings, latest, soil, thresholds):
    codes = {w['code'] for w in warnings}
    if 'stale' in codes:
        return 'Lipsesc măsurători recente. Verifică ultima sincronizare înainte de a lua o decizie.'
    def ro(x):
        return f'{x:.1f}'.removesuffix('.0').replace('.', ',')
    notes = []
    temp, rh = latest.get('temperature'), latest.get('humidity')
    if temp:
        t = temp['value']
        if 'frost' in codes:
            action = 'Verifică temperatura în zonele joase și la nivelul mugurilor, mai ales în perioada de înflorire.'
        elif 'heat' in codes:
            action = 'Verifică dacă frunzele se ofilesc și compară cu umiditatea din zona rădăcinilor.'
        else:
            action = f"Pragul provizoriu de îngheț este de {ro(thresholds['frost_temperature_c'])} °C. Înainte de noapte, verifică minima prognozată." if t <= 5 else 'Temperatura se află între pragurile provizorii de frig și căldură.'
        notes.append(f'Temperatură: {ro(t)} °C. {action}')
    else:
        notes.append('Lipsește temperatura recentă. Riscul de îngheț nu poate fi evaluat.')
    if 'leaf_wetness' in codes:
        notes.append('Frunze: senzorul a înregistrat umezeală prelungită. Verifică dacă frunzele din interiorul coroanei s-au uscat.')
    elif rh and rh['value'] >= 95:
        notes.append(f"Aer: la {ro(rh['value'])}% umiditate relativă poate apărea condens. Verifică dacă frunzele sunt ude înainte de tratamente; umiditatea aerului nu confirmă o infecție.")
    if 'dry_soil' in codes:
        notes.append('Sol: cel puțin o sondă indică o tensiune ridicată. Verifică solul lângă acea sondă și la adâncimea rădăcinilor înainte de irigare.')
    elif len(soil) == 3:
        values = [x['value'] for x in soil]
        trend = ''
        if all(x['delta_24h'] is not None for x in soil):
            if all(x['trend'] == 'stabil' for x in soil):
                trend = ' Valorile sunt apropiate de cele de acum 24 de ore.'
            elif all(x['trend'] == 'mai uscat' for x in soil):
                trend = ' Toate cele trei sonde indică o uscare față de acum 24 de ore.'
        notes.append(f'Sol: cele trei sonde indică {ro(min(values))}–{ro(max(values))} kPa.{trend} O valoare mai mare înseamnă că rădăcinile extrag apa mai greu. Verifică și solul din jurul rădăcinilor înainte de irigare.')
    else:
        notes.append('Sol: lipsesc citiri recente de la unele sonde. Verifică umiditatea direct în zona rădăcinilor.')
    return '\n\n'.join(notes)


def chart_series(db, station_id: str, days: int) -> dict:
    days=7 if days<=7 else 30
    bucket_seconds=3600 if days==7 else 86400
    end=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0)
    if days==30:end=end.replace(hour=0)
    start=end-timedelta(days=days)
    metrics=[("temperature","HC Air temperature","avg","avg"),("humidity","HC Relative humidity","avg","avg"),
             ("wind","Wind speed","avg","avg"),("rain","Precipitation","sum","sum"),
             ("et0","ET0","derived_hourly","sum"),("watermark1","Watermark 1","avg","avg"),
             ("watermark2","Watermark 2","avg","avg"),("watermark3","Watermark 3","avg","avg")]
    buckets=[];cursor=start
    while cursor<=end:
        buckets.append(cursor);cursor+=timedelta(seconds=bucket_seconds)
    out={"labels":[_iso(x) for x in buckets],"series":{},"days":days}
    for key,name,agg,op in metrics:
        rows=db.execute("""SELECT timestamp_utc,value FROM measurements WHERE station_id=? AND sensor_name=?
            AND aggregation=? AND timestamp_utc>=? AND timestamp_utc<=? ORDER BY timestamp_utc""",
            (station_id,name,agg,_iso(start),_iso(end+timedelta(seconds=bucket_seconds)))).fetchall()
        grouped:dict[int,list[float]]={}
        for row in rows:
            idx=int((datetime.fromisoformat(row["timestamp_utc"])-start).total_seconds()//bucket_seconds)
            if 0<=idx<len(buckets):grouped.setdefault(idx,[]).append(row["value"])
        values=[]
        for i in range(len(buckets)):
            vals=grouped.get(i)
            values.append(round(sum(vals),2) if vals and op=="sum" else round(sum(vals)/len(vals),2) if vals else None)
        out["series"][key]=values
    return out


def dashboard_snapshot(db,config:dict)->dict:
    station=config["station"];sid=station["id"]
    latest={"temperature":latest_metric(db,sid,"HC Air temperature","avg"),
            "humidity":latest_metric(db,sid,"HC Relative humidity","avg"),
            "wind":latest_metric(db,sid,"Wind speed","avg")}
    newest=max((datetime.fromisoformat(v["timestamp_utc"]) for v in latest.values() if v),default=None)
    age=round((datetime.now(timezone.utc)-newest).total_seconds()/60) if newest else None
    balances={}
    for label,hours in (("24h",24),("7d",168),("30d",720)):
        rain=period_sum(db,sid,"Precipitation","sum",hours);et0=period_sum(db,sid,"ET0","derived_hourly",hours)
        balances[label]={"rain":rain,"et0":et0,"balance":round(rain-et0,2) if rain is not None and et0 is not None else None}
    watermarks=watermark_status(db,sid)
    now = datetime.now(timezone.utc)
    limit = timedelta(minutes=int(config['collection']['stale_after_minutes']))
    def fresh(row):
        return row and row.get('timestamp_utc') and timedelta(0) <= now-datetime.fromisoformat(row['timestamp_utc']) <= limit
    current = {key: row if fresh(row) else None for key,row in latest.items()}
    soil = [row for row in watermarks if fresh(row)]
    warnings=evaluate_rules(db,config,current,soil)
    gap_since=_iso(datetime.now(timezone.utc)-timedelta(days=30))
    gaps=db.execute("SELECT COUNT(*) FROM gaps WHERE station_id=? AND gap_end_utc>=?",(sid,gap_since)).fetchone()[0]
    return {"station":station,"latest":latest,"latest_age_minutes":age,
            "stale":not any(current.values()),
            "balances":balances,"watermarks":watermarks,"warnings":warnings,
            "interpretation":interpretation(warnings,current,soil,config['thresholds']),"thresholds":config["thresholds"],
            "gaps_last_30_days":gaps,"generated_at":datetime.now(timezone.utc).isoformat()}
