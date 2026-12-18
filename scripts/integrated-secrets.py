#!/usr/bin/env python3
"""Copy credentials into the final namespace without printing secret values."""
import base64,json,os,secrets,subprocess,sys
from pathlib import Path
context,state=sys.argv[1:]
state=Path(state)
state.mkdir(parents=True,exist_ok=True,mode=0o700)
def run(args,**kw):
 return subprocess.run(args,check=True,**kw)
def env(container):
 value=json.loads(subprocess.check_output(['docker','inspect',container,'--format','{{json .Config.Env}}']))
 return dict(x.split('=',1) for x in value if '=' in x)
def save(name,values):
 payload={'apiVersion':'v1','kind':'Secret','metadata':{'name':name,'namespace':'booking'},'type':'Opaque','data':{k:base64.b64encode(v.encode()).decode() for k,v in values.items()}}
 run(['kubectl','--context',context,'apply','--server-side','-f','-'],input=json.dumps(payload).encode())
p=env('booking-postgres');r=env('booking-redis');q=env('booking-rabbitmq')
values={k:p[k] for k in ['POSTGRES_USER','POSTGRES_DB','POSTGRES_PASSWORD']}
values.update(REDIS_PASSWORD=r['REDIS_PASSWORD'],RABBITMQ_USER=q['RABBITMQ_DEFAULT_USER'],RABBITMQ_PASSWORD=q['RABBITMQ_DEFAULT_PASS'])
if not all(values.values()):raise SystemExit('Пустые учетные данные: остановка до переключения API.')
save('booking-credentials',values)
def token(name):
 path=state/name
 if not path.exists():
  path.write_text(secrets.token_hex(32))
  path.chmod(0o600)
 return path.read_text().strip()
admin=token('admin.token');monitor=token('monitor.password');grafana=token('grafana.password')
save('booking-admin',{'token':admin})
save('postgres-monitor',{'password':monitor})
save('grafana-admin',{'password':grafana})
# Hex-only generated password; user-controlled strings are not interpolated into SQL.
assert len(monitor)==64 and all(c in '0123456789abcdef' for c in monitor)
sql="""DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='booking_monitor') THEN CREATE ROLE booking_monitor LOGIN; END IF; END $$;
ALTER ROLE booking_monitor WITH PASSWORD '%s';
GRANT pg_monitor TO booking_monitor;
"""%monitor
result=subprocess.run(['docker','exec','-i','booking-postgres','sh','-c','exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],input=sql.encode(),capture_output=True)
if result.returncode:raise SystemExit('Не удалось настроить роль booking_monitor в PostgreSQL. Пароль в вывод не включен.')
print('Учетные данные настроены; пароли в вывод не включены.')
