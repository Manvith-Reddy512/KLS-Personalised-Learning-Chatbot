import json,subprocess,uuid
from pathlib import Path
from datetime import datetime,timezone
root=Path(__file__).resolve().parents[1]
k=['kubectl','--kubeconfig',str(root/'artifacts/kubeconfig-demo.yaml'),'-n','kls3']
def run(args,body=None):return subprocess.check_output(args,input=body,text=True)
probe='alb-proof-'+uuid.uuid4().hex[:12]
code="import httpx; u='http://private-alb-access/?probe="+probe+"'; responses=[httpx.get(u,timeout=30) for _ in range(30)]; assert all(r.status_code==200 and r.headers.get('x-kls-access-path')=='private-alb' for r in responses); print('30 requests passed through the private ALB access path')"
print(run(k+['exec','deployment/ingestion-service','--','python','-c',code]),flush=True)
pods=json.loads(run(k+['get','pods','-l','app=frontend','-o','json']))['items']; counts=[]
for pod in pods:
 name=pod['metadata']['name']
 count=int(run(k+['exec',name,'--','sh','-c',"grep -c '"+probe+"' /var/log/nginx/access.log || true"]).strip())
 counts.append({'pod':name,'node':pod['spec']['nodeName'],'probe_requests':count})
assert len(counts)==2 and all(p['probe_requests']>0 for p in counts),counts
report={'verified_at':datetime.now(timezone.utc).isoformat(),'requests':30,'path':'localhost relay -> internal ALB -> NodePort -> frontend replicas','frontend_distribution':counts}
(root/'docs/validation/private-load-balancer-distribution.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report),flush=True)

