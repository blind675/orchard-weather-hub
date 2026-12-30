from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from orchard_dashboard.adapters.file_import import FileImport
from orchard_dashboard.adapters.official_api import OfficialApi
from orchard_dashboard.analytics import dashboard_snapshot
from orchard_dashboard.db import connect, insert_observations, record_gaps, upsert_station
from orchard_dashboard.models import Observation, SourceBatch
from orchard_dashboard.hybrid import enqueue_batch, valid_bearer
from orchard_dashboard.normalize import parse_export_header, parse_live_payload

STATION={"id":"S1","name":"Test","device_type":"iMetos 3.3","timezone":"Europe/Bucharest"}

def obs(name,value,when,agg="avg",key=None,unit="°C"):
 return Observation("S1",key or f"ch:1:{name}",name,unit,agg,when,when.isoformat(),value,"test","test",datetime.now(timezone.utc))

def config(stale=120):
 return {"station":STATION,"collection":{"stale_after_minutes":stale},"thresholds":{"frost_temperature_c":1.0,"heat_temperature_c":35.0,"leaf_wetness_minutes_3h":60,"dry_soil_watermark_kpa":70,"status":"unconfirmed"}}

def test_farmer_summary(tmp_path):
 db=connect(tmp_path/'farm.db'); upsert_station(db,STATION)
 now=datetime.now(timezone.utc); recent=now-timedelta(hours=3)
 insert_observations(db,[obs('HC Air temperature',3.18,recent),obs('HC Relative humidity',100,recent,unit='%')]+[obs(f'Watermark {n}',11,recent,unit='kPa') for n in (1,2,3)])
 text=dashboard_snapshot(db,config(240))['interpretation']
 assert '3,2 °C' in text and 'condens' in text and 'kPa' in text and '24 de ore' not in text
 assert 'condens' not in dashboard_snapshot(db,config(120))['interpretation']
 insert_observations(db,[obs('Wind speed',1,now,unit='m/s')])
 assert 'condens' not in dashboard_snapshot(db,config(120))['interpretation']


def test_export_header():
 assert parse_export_header("Watermark 1 [kPa] | avg | ch 10003")==('Watermark 1','kPa','avg','ch:10003:Watermark 1')
 assert parse_export_header("ET0 [mm] | derived hourly")==('ET0','mm','derived_hourly','derived:ET0')

def test_live_payload_keeps_missing_values_missing():
 payload={"grid":{"headers":[{"headerName":"Date/Time","field":"datetime"},{"headerName":"HC Air temperature [°C]","groupId":"sensor_x_x_18_506","children":[{"headerName":"avg","field":"sensor_x_x_18_506_a"}]}],"data":[{"datetime":"2026-01-01 12:00:00","sensor_x_x_18_506_a":2.5},{"datetime":"2026-01-01 12:15:00","sensor_x_x_18_506_a":None}]}}
 batch=parse_live_payload(payload,"S1","Europe/Bucharest","test","fixture")
 assert len(batch.observations)==1 and batch.observations[0].value==2.5

def test_file_import_and_dedup(tmp_path:Path):
 p=tmp_path/"x.csv";p.write_text("Timestamp (Europe/Bucharest),HC Air temperature [°C] | avg | ch 18\n2026-01-01 12:00:00,2.5\n",encoding="utf-8")
 batch=FileImport("S1","Europe/Bucharest",p).fetch();assert len(batch.observations)==1
 db=connect(tmp_path/"x.db");upsert_station(db,STATION)
 assert insert_observations(db,batch.observations)==(1,1)
 assert insert_observations(db,batch.observations)==(1,0)

def test_gap_detection(tmp_path:Path):
 db=connect(tmp_path/"x.db");upsert_station(db,STATION);now=datetime.now(timezone.utc)
 insert_observations(db,[obs("X",1,now-timedelta(hours=2)),obs("X",2,now)])
 assert record_gaps(db,"S1",45)==1
 assert record_gaps(db,"S1",45)==0

def test_stale_suspends_agronomic_rules(tmp_path:Path):
 db=connect(tmp_path/"x.db");upsert_station(db,STATION);old=datetime.now(timezone.utc)-timedelta(hours=3)
 insert_observations(db,[obs("HC Air temperature",-5,old),obs("HC Relative humidity",90,old,unit="%"),obs("Wind speed",1,old,unit="m/s")])
 snap=dashboard_snapshot(db,config());assert snap["stale"] is True
 assert [x["code"] for x in snap["warnings"]]==["stale"]

def test_frost_rule_when_fresh(tmp_path:Path):
 db=connect(tmp_path/"x.db");upsert_station(db,STATION);now=datetime.now(timezone.utc)-timedelta(minutes=5)
 insert_observations(db,[obs("HC Air temperature",0.5,now),obs("HC Relative humidity",90,now,unit="%"),obs("Wind speed",1,now,unit="m/s")])
 snap=dashboard_snapshot(db,config());assert "frost" in [x["code"] for x in snap["warnings"]]

def test_official_api_disabled(monkeypatch):
 monkeypatch.delenv("FC_PUB",raising=False);monkeypatch.delenv("FC_PRIV",raising=False)
 api=OfficialApi("S1","Europe/Bucharest","https://api.fieldclimate.com/v2","FC_PUB","FC_PRIV")
 assert api.enabled is False
 with pytest.raises(RuntimeError):api._headers("GET","station/S1")


def test_outbox_is_durable_and_secret_comparison(tmp_path:Path):
 now=datetime.now(timezone.utc)
 cfg={"hybrid":{"cloud_ingest_url":"https://weather.example/api/ingest","outbox_dir":str(tmp_path)}}
 path=enqueue_batch(cfg,SourceBatch("S1",[obs("X",1,now)],{}))
 assert path and path.exists() and path.suffix==".gz"
 assert valid_bearer("Bearer secret","secret") is True
 assert valid_bearer("Bearer wrong","secret") is False


def test_cloud_ingest_requires_auth_and_deduplicates(tmp_path:Path,monkeypatch):
 from fastapi.testclient import TestClient
 import orchard_dashboard.app as app_module
 cloud_cfg=config()
 cloud_cfg["collection"]["gap_after_minutes"]=45
 cloud_cfg["hybrid"]={"ingest_token_env":"TEST_INGEST_TOKEN"}
 app_module.config=cloud_cfg
 app_module.db_path=tmp_path/"cloud.sqlite3"
 monkeypatch.setenv("TEST_INGEST_TOKEN","top-secret-test-value")
 now=datetime.now(timezone.utc)
 item={
  "station_id":"S1","sensor_key":"ch:1:X","sensor_name":"X","unit":"°C","aggregation":"avg",
  "timestamp_utc":now.isoformat(),"timestamp_local":now.isoformat(),"value":1.5,
  "source_adapter":"test","provenance":"fixture","retrieved_at":now.isoformat()
 }
 payload={"schema_version":1,"station_id":"S1","observations":[item]}
 with TestClient(app_module.app) as client:
  assert client.post("/api/ingest",json=payload).status_code==401
  headers={"Authorization":"Bearer top-secret-test-value"}
  first=client.post("/api/ingest",json=payload,headers=headers)
  second=client.post("/api/ingest",json=payload,headers=headers)
 assert first.status_code==201 and first.json()["inserted"]==1
 assert second.status_code==201 and second.json()["inserted"]==0
