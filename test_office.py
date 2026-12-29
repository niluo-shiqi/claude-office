"""Feeds fake logs through the real parser and server.   Run: python3 test_office.py"""
import json,os,sys,tempfile,time,pathlib,datetime
d=pathlib.Path(tempfile.mkdtemp());os.environ['CLAUDE_CONFIG_DIR']=str(d)
sys.dont_write_bytecode=True;sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent));import office
ts=lambda ago=0:datetime.datetime.fromtimestamp(time.time()-ago,datetime.timezone.utc).isoformat().replace('+00:00','Z')
P=d/'projects/p';P.mkdir(parents=True);(d/'sessions').mkdir()
def alive(i,pid=os.getpid()):(d/f'sessions/{i}.json').write_text(json.dumps({'pid':pid,'sessionId':i}))
U=lambda x,ago=0:{'type':'user','timestamp':ts(ago),'message':{'content':x}}
A=lambda b,stop,ago=0:{'type':'assistant','timestamp':ts(ago),'message':{'content':b,'stop_reason':stop}}
use=lambda n,i='t1',**k:{'type':'tool_use','id':i,'name':n,'input':k}
res=lambda i='t1':[{'type':'tool_result','tool_use_id':i,'content':'x'}]
def w(p,*rows,tail=''):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(''.join(json.dumps(r)+'\n' for r in rows)+tail)
for i in('run','idle','ask','stop','think','par'):alive(i)
alive('dead',2**22-3)
w(P/'run.jsonl',U('fix it'),A([use('Bash',description='Run tests',command='SECRET')],'tool_use'))
w(P/'idle.jsonl',U('hi'),A([{'type':'text','text':'yo'}],'end_turn'))
w(P/'ask.jsonl',U('hi'),A([use('AskUserQuestion')],'tool_use'))
w(P/'stop.jsonl',U('hi'),A([use('Bash')],'tool_use'),U('[Request interrupted by user]'))
w(P/'think.jsonl',U('hi',60),A([use('Read',file_path='/a/b.py')],'tool_use',50),U(res(),40))
w(P/'dead.jsonl',U('hi'),A([use('Bash')],'tool_use'))
w(P/'par.jsonl',U('hi'),A([use('Agent',description='x')],'tool_use'))
s=P/'par/subagents'
w(s/'agent-1.jsonl',U('go'),A([use('Grep')],'tool_use'));(s/'agent-1.meta.json').write_text(json.dumps({'description':'Scout','agentType':'Explore'}))
w(s/'agent-2.jsonl',U('go'),A([{'type':'text','text':'ok'}],'end_turn'));(s/'agent-2.meta.json').write_text(json.dumps({'description':'Done one','finished':True}))
o=office.Office();st=o.state();g={a['id']:a for a in st['agents']}
exp={'run':('working','workshop'),'idle':('idle','lounge'),'ask':('asking','door'),'stop':('idle','lounge'),'think':('working','desk'),'par':('working','table'),'agent-1':('working','library'),'agent-2':('done','lounge')}
assert {k:(v['status'],v['station']) for k,v in g.items()}==exp,g
assert 'SECRET' not in json.dumps(st) and g['agent-1']['parent']=='par' and g['agent-1']['name']=='Scout'
with(P/'run.jsonl').open('a') as f:
    line=json.dumps(U(res()))+'\n'+json.dumps(A([{'type':'text','text':'done'}],'end_turn'));f.write(line[:40]);f.flush();o.state();f.write(line[40:]+'\n')
assert {a['id']:a for a in o.state()['agents']}['run']['status']=='idle'

# --- times, finishes, details ---
def one(name,*rows,status='busy',**info):
    (d/f'sessions/{name}.json').write_text(json.dumps({'pid':os.getpid(),'sessionId':name,'status':status,'startedAt':5,**info}))
    w(P/f'{name}.jsonl',*rows)
    return {a['id']:a for a in o.state()['agents']}[name]
near=lambda got,ago:abs(time.time()-ago-got)<3
def B(mid,out,b,stop,ago):
    r=A(b,stop,ago);r['cwd']='/home/x/my-app'
    r['message'].update(id=mid,model='claude-opus-5-6',usage={'input_tokens':10,'cache_read_input_tokens':900,'cache_creation_input_tokens':90,'output_tokens':out});return r
a=one('long',U('go',600),A([use('Read',file_path='/a/b.py')],'tool_use',500),U(res(),400),A([use('Bash','t2',description='Test')],'tool_use',5))
assert a['status']=='working' and near(a['since'],600) and not a['finished'],a      # counts from the start of the task, not the last step
assert [s['text'] for s in a['steps']]==['Reading b.py','Test'] and near(a['steps'][0]['at'],500)
done=[U('go',600),A([{'type':'text','text':'ok'}],'end_turn',300)]
a=one('fin',*done);assert a['status']=='idle' and a['finished'] and near(a['since'],300)
a=one('int',U('go',600),A([use('Bash')],'tool_use',500),U('[Request interrupted by user]',200));assert a['status']=='idle' and not a['finished'] and near(a['since'],200)
a=one('bang',*done,U('<bash-input>ls</bash-input>',100));assert a['status']=='idle' and near(a['since'],300)     # the user's own ! command
a=one('cut',U('go',600),A([use('Bash')],'tool_use',500),status='idle');assert a['status']=='idle' and not a['finished']   # leftover of a stopped turn
a=one('quiz',U('go',600),A([use('AskUserQuestion')],'tool_use',500),status='idle');assert a['status']=='asking'
a=one('tok',U('go',600),B('m1',5,[{'type':'text','text':'x'}],'tool_use',500),B('m1',40,[use('Read')],'tool_use',500),U(res(),450),B('m2',7,[use('Read')],'tool_use',400))
assert (a['written'],a['context'],a['model'],a['project'],a['started'])==(47,1000,'Opus 5.6','my-app',5),a        # rows of one reply count once
w(P/'boss/subagents/agent-9.jsonl',U('go'),A([use('Grep')],'tool_use'))
a=one('boss',*done);assert a['status']=='waiting' and not a['finished'],a
assert office.running(os.getpid()) and not office.running(2**22-3)
assert office.model_name('claude-sonnet-4-20250514')=='Sonnet 4' and office.model_name('<synthetic>') is None
assert office.project_name('/x/scratch-2026-01-01-abc123') is None

# --- plan limits ---
def lim(x):(d/'office-limits.json').write_text(x if isinstance(x,str) else json.dumps(x));return o.state()['limits']
W=lambda k,p,ago:{'kind':k,'percentUsed':p,'resetsAt':ts(ago)}
assert o.state()['limits']==[]                                       # no add-on, no bars
two=lim([W('seven_day',41.6,-9000),W('five_hour',6,-600)]);assert [(x['name'],x['used']) for x in two]==[('5 hours',6),('Weekly',42)] and near(two[0]['resets'],-600)
assert [(x['used'],x['resets'] is None) for x in lim([W('five_hour',90,60),W('seven_day',7,-9000)])]==[(0,True),(7,False)]   # has reset since
for bad in('','{',[],{},[1],[W('five_hour',90,60)],[{'kind':'five_hour','percentUsed':None,'resetsAt':5}]):assert lim(bad)==[],bad

# --- the server itself: this computer only, nothing but the page and the state ---
import http.client,threading
from http.server import ThreadingHTTPServer
(d/'sessions/1.secret.key').write_text('TOPSECRET')
srv=ThreadingHTTPServer(('127.0.0.1',0),None);port=srv.server_address[1];srv.RequestHandlerClass=office.handler(o,port);threading.Thread(target=srv.serve_forever,daemon=True).start()
def get(path,host=None):
    c=http.client.HTTPConnection('127.0.0.1',port,timeout=5);c.request('GET',path,headers={'Host':host or f'localhost:{port}'});r=c.getresponse();return r.status,r.read().decode()
assert get('/')[0]==200 and get('/api/state',host='evil.example')[0]==403
for bad in('/office.py','/../sessions/1.secret.key','/sessions/1.secret.key'):assert get(bad)[0]==404
code,body=get('/api/state');assert code==200 and 'SECRET' not in body and 'sessionId' not in body and str(d) not in body
srv.shutdown()
print('all OK')
