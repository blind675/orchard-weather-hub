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
            AND aggregation='avg' AND timestamp_utc<=? ORDER BY timestamp_utc DESC LIMIT 1""",
            (station_id,name,_iso(target))).fetchone()
        delta=round(latest["value"]-earlier["value"],1) if earlier else None
        trend="stabil"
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


def interpretation(warnings: list[dict], balances: dict) -> str:
    if warnings and warnings[0]["code"]=="stale":
        return "Datele sunt prea vechi pentru o interpretare agronomică sigură. Verificați comunicația stației înainte de a lua o decizie."
    if warnings:
        first=" ".join(x["message"] for x in warnings[:2])
    else:
        first="Nu există avertizări active pe baza pragurilor provizorii configurate."
    seven=balances.get("7d",{})
    if seven.get("rain") is not None and seven.get("et0") is not None:
        second=f"În ultimele 7 zile, bilanțul precipitații minus ET0 este {seven['balance']:+.1f} mm."
    else: second="Bilanțul hidric nu poate fi calculat complet din datele disponibile."
    return f"{first} {second}"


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
    warnings=evaluate_rules(db,config,latest,watermarks)
    gap_since=_iso(datetime.now(timezone.utc)-timedelta(days=30))
    gaps=db.execute("SELECT COUNT(*) FROM gaps WHERE station_id=? AND gap_end_utc>=?",(sid,gap_since)).fetchone()[0]
    return {"station":station,"latest":latest,"latest_age_minutes":age,
            "stale":age is None or age>int(config["collection"]["stale_after_minutes"]),
            "balances":balances,"watermarks":watermarks,"warnings":warnings,
            "interpretation":interpretation(warnings,balances),"thresholds":config["thresholds"],
            "gaps_last_30_days":gaps,"generated_at":datetime.now(timezone.utc).isoformat()}
